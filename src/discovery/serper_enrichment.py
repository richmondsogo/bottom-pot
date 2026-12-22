"""In-memory search LRU cache, run stats, and Serper ATS discovery/enrichment helpers."""

from __future__ import annotations

import asyncio
import inspect
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

import httpx
from loguru import logger

from src.ats.ats_api_client import ATS_CLIENTS
from src.ats.ats_page_enricher import enrich_ats_page_result
from src.ats.ats_url_parser import (
    SUPPORTED_ATS_PATTERNS,
    ParsedATSUrl,
    canonicalize_recognized_greenhouse_url,
    parse_ats_url,
)
from src.core.exceptions import SafetyError
from src.core.http_resilience import CircuitBreakerOpenError, resilience_manager
from src.core.models import JobListing, SearchParams
from src.core.settings import SERPER_ENDPOINT, settings
from src.discovery.board_registration import (
    candidate_from_board_root_url,
    candidates_from_enriched_listings,
    record_board_candidate_async,
)
from src.discovery.pipeline_helpers import resolve_teamtailor_candidate
from src.discovery.query_location import ParsedQueryLocation
from src.discovery.search_canonicalizer import build_serper_cache_key
from src.discovery.search_resilience import (
    call_storage_offload,
    gather_with_budget,
    sanitize_serper_organic_items,
)
from src.discovery.serper_batch import SerperRequestBatch, build_serper_page_payload
from src.extraction.extraction_outcome import (
    ExtractionOutcome,
    map_status_or_exception_to_outcome,
    sanitize_error_text,
)
from src.storage.cache_store import cache_store
from src.storage.company_board_registry import company_board_registry


@dataclass
class CacheEntry:
    results: list[JobListing]
    providers_searched: list[str]
    serper_queries_used: int
    stored_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    monitored_store_duration_ms: int | None = None
    direct_board_routing_duration_ms: int | None = None
    index_only: bool = False


@dataclass
class SearchRunStats:
    serper_calls: int = 0
    serper_cache_hits: int = 0
    pages_fetched: int = 0
    budget_exhausted: bool = False
    timed_out: bool = False
    had_failure: bool = False
    unavailable_sources: set[str] = field(default_factory=set)


_cache: OrderedDict[str, CacheEntry] = OrderedDict()


def cache_get(key: str) -> CacheEntry | None:
    if key not in _cache:
        return None
    entry = _cache[key]
    stored_time = entry.stored_at if entry.stored_at.tzinfo else entry.stored_at.replace(tzinfo=timezone.utc)
    age = (datetime.now(timezone.utc) - stored_time).total_seconds()
    if age > settings.cache_ttl_seconds:
        del _cache[key]
        return None
    _cache.move_to_end(key)
    return entry


def cache_set(key: str, entry: CacheEntry) -> None:
    _cache[key] = entry
    _cache.move_to_end(key)
    if len(_cache) > settings.in_memory_cache_max_entries:
        _cache.popitem(last=False)


async def enrich_ats_item(
    platform: str,
    item: dict,
    query_str: str,
    client: httpx.AsyncClient,
    *,
    record_outcome: Callable[[str, ExtractionOutcome], None],
    record_drop: Callable[[str], None],
    stats: SearchRunStats | None = None,
    prefetched_cache: dict[str, JobListing] | None = None,
) -> JobListing | None:
    """Resolve and enrich one Serper organic ATS search result."""
    raw_url = item.get("link", "")
    title = item.get("title", "")
    snippet = item.get("snippet", "")
    url = canonicalize_recognized_greenhouse_url(raw_url)
    if not url or not url.startswith("https"):
        return None

    prefetched: tuple[int, str, str] | None = None
    parsed: ParsedATSUrl | None = parse_ats_url(url)
    if parsed is None and platform == "teamtailor":
        resolved = await resolve_teamtailor_candidate(url, client, stats=stats)
        if resolved is not None:
            url, parsed, prefetched = resolved

    if parsed is None:
        root_cand = candidate_from_board_root_url(platform, url)
        if root_cand is not None:
            await record_board_candidate_async(root_cand, registry=company_board_registry)
        if platform in SUPPORTED_ATS_PATTERNS:
            logger.debug(f"[{platform}] Dropping non-job URL: {url}")
            record_drop(platform)
            record_outcome(platform, ExtractionOutcome.NOT_FOUND)
            return None
        cached_listing = (
            prefetched_cache.get(url)
            if prefetched_cache is not None
            else await call_storage_offload(cache_store, cache_store.get_url_cache, url)
        )
        if cached_listing is not None:
            record_outcome(platform, ExtractionOutcome.SUCCESS)
            return cached_listing
        if stats:
            stats.pages_fetched += 1
        listing, res = await enrich_ats_page_result(
            url=url,
            provider=platform,
            search_title=title,
            snippet=snippet,
            query_used=query_str,
            client=client,
        )
        record_outcome(platform, res.outcome)
        if prefetched_cache is None and listing and listing.data_source in ("api", "scrape"):
            await call_storage_offload(cache_store, cache_store.set_url_cache, url, listing)
        return listing

    cached_listing = (
        prefetched_cache.get(url)
        if prefetched_cache is not None
        else await call_storage_offload(cache_store, cache_store.get_url_cache, url)
    )
    if cached_listing is not None:
        record_outcome(parsed.ats, ExtractionOutcome.SUCCESS)
        return cached_listing

    if stats and prefetched is None:
        stats.pages_fetched += 1

    ats_client = ATS_CLIENTS.get(parsed.ats)
    try:
        if ats_client:
            listing, res = await ats_client.fetch_result(
                parsed=parsed,
                client=client,
                fallback_snippet=title or snippet,
                query_used=query_str,
            )
        else:
            listing, res = await enrich_ats_page_result(
                url=url,
                provider=parsed.ats,
                search_title=title,
                snippet=snippet,
                query_used=query_str,
                client=client,
                prefetched=prefetched,
                parsed_ats=parsed,
            )
        record_outcome(parsed.ats, res.outcome)
        if prefetched_cache is None and listing and listing.data_source in ("api", "scrape"):
            await call_storage_offload(cache_store, cache_store.set_url_cache, url, listing)
        return listing
    except (asyncio.CancelledError, SafetyError):
        raise
    except Exception as exc:
        logger.error(f"[{platform}] Error enriching job from {url}: {exc}")
        record_outcome(parsed.ats, ExtractionOutcome.PERMANENT_ERROR)
        return None


async def search_ats_serper(
    platform: str,
    query_str: str,
    params: SearchParams,
    client: httpx.AsyncClient,
    *,
    enrich_fn: Callable[..., object],
    filter_relevance_fn: Callable[..., list[JobListing]],
    record_outcome: Callable[[str, ExtractionOutcome], None],
    stats: SearchRunStats | None = None,
    is_halted: Callable[[], bool] | None = None,
    relevance_query: str | None = None,
    parsed_loc: ParsedQueryLocation | None = None,
    serper_batch: SerperRequestBatch | None = None,
) -> tuple[str, list[JobListing], bool]:
    """Execute Serper fallback search for one ATS platform and enrich discovered URLs."""
    listings: list[JobListing] = []
    serper_used = False
    local_serper_calls = 0

    for page in range(1, settings.serper_max_pages + 1):
        if is_halted and is_halted():
            break

        payload = build_serper_page_payload(query_str, page, params)
        cache_key = build_serper_cache_key(payload)

        if serper_batch is not None and serper_batch.was_page1_checked(platform, page):
            cached_data = serper_batch.get_page1_cached(platform, page)
        else:
            cached_data = await call_storage_offload(cache_store, cache_store.get_serper_cache, cache_key)

        if cached_data is not None:
            data = cached_data
            if stats:
                stats.serper_cache_hits += 1
        else:
            current_calls = stats.serper_calls if stats is not None else local_serper_calls
            if current_calls >= settings.max_serper_queries_per_search:
                break
            local_serper_calls += 1
            reserved_global = stats is not None
            if stats is not None:
                stats.serper_calls += 1

            if not settings.serper_api_key or settings.serper_mode == "cache_only":
                if reserved_global and stats is not None:
                    stats.serper_calls = max(0, stats.serper_calls - 1)
                break

            async def _reserve_single_fallback() -> tuple[bool, int]:
                return await call_storage_offload(
                    cache_store,
                    cache_store.check_and_increment_daily_budget,
                    settings.serper_daily_budget,
                )

            if serper_batch is not None:
                allowed, _ = await serper_batch.try_claim_slot(page, _reserve_single_fallback)
            else:
                allowed, _ = await _reserve_single_fallback()
            if not allowed:
                if reserved_global and stats is not None:
                    stats.serper_calls = max(0, stats.serper_calls - 1)
                if stats:
                    stats.budget_exhausted = True
                break

            serper_used = True
            try:
                resp = await client.post(
                    SERPER_ENDPOINT,
                    json=payload,
                    headers={
                        "X-API-KEY": settings.serper_api_key,
                        "Content-Type": "application/json",
                    },
                    timeout=settings.ats_request_timeout_seconds + 5.0,
                )
                resp.raise_for_status()
                data = resp.json()
                await call_storage_offload(cache_store, cache_store.set_serper_cache, cache_key, data)
            except (asyncio.CancelledError, SafetyError):
                raise
            except httpx.HTTPStatusError as exc:
                record_outcome(platform, map_status_or_exception_to_outcome(status_code=exc.response.status_code))
                if stats:
                    stats.had_failure = True
                    stats.unavailable_sources.add(platform)
                break
            except Exception as exc:
                record_outcome(platform, map_status_or_exception_to_outcome(exception=exc))
                if stats:
                    stats.had_failure = True
                    stats.unavailable_sources.add(platform)
                break

        items, malformed_payload = sanitize_serper_organic_items(data)
        if malformed_payload:
            record_outcome(platform, ExtractionOutcome.PERMANENT_ERROR)
            if stats:
                stats.had_failure = True
                stats.unavailable_sources.add(platform)
            if not items:
                break

        page_urls = [
            canonicalize_recognized_greenhouse_url(it.get("link", "")) or it.get("link", "")
            for it in items
            if isinstance(it.get("link"), str) and it.get("link", "").strip()
        ]
        prefetched_cache = (
            await call_storage_offload(cache_store, cache_store.get_url_cache_batch, page_urls)
            if page_urls
            else {}
        )
        supports_prefetched = "prefetched_cache" in inspect.signature(enrich_fn).parameters

        async def _throttled_enrich(item: dict) -> tuple[str, JobListing | None]:
            item_url = item.get("link", "")
            if not item_url:
                return "", None
            canon_url = canonicalize_recognized_greenhouse_url(item_url) or item_url
            try:
                async with resilience_manager.throttle(item_url):
                    extra = {"prefetched_cache": prefetched_cache} if supports_prefetched else {}
                    res_job = await enrich_fn(platform, item, query_str, client, stats, **extra)  # type: ignore[misc]
                    return canon_url, res_job
            except CircuitBreakerOpenError:
                record_outcome(platform, ExtractionOutcome.RETRYABLE_ERROR)
                return canon_url, None

        enriched, batch_timed_out = await gather_with_budget(
            (_throttled_enrich(item) for item in items),
            timeout=max(2.0, settings.provider_timeout_ats_seconds * 0.7),
        )
        if batch_timed_out:
            record_outcome(platform, ExtractionOutcome.RETRYABLE_ERROR)
            if stats:
                stats.had_failure = True
                stats.unavailable_sources.add(platform)

        to_batch_cache: list[tuple[str, JobListing]] = []
        for entry in enriched:
            if isinstance(entry, Exception):
                logger.error(f"[{platform}] Enrichment failed: {sanitize_error_text(str(entry))}")
                record_outcome(platform, ExtractionOutcome.PERMANENT_ERROR)
            elif isinstance(entry, tuple) and isinstance(entry[1], JobListing):
                canon_url, job = entry
                listings.append(job)
                if supports_prefetched and job.data_source in ("api", "scrape") and canon_url not in prefetched_cache:
                    to_batch_cache.append((canon_url, job))
        if to_batch_cache:
            await call_storage_offload(cache_store, cache_store.set_url_cache_batch, to_batch_cache)

        if is_halted and is_halted():
            break

        def _is_real_job_url(u: str) -> bool:
            u_canon = canonicalize_recognized_greenhouse_url(u)
            if not u_canon or not u_canon.startswith("https"):
                return False
            if platform in SUPPORTED_ATS_PATTERNS:
                return parse_ats_url(u_canon) is not None
            return True

        valid_job_count = sum(1 for it in items if _is_real_job_url(it.get("link", "")))
        if len(items) < 8 or (valid_job_count < len(items) / 2):
            break

    effective_rel_query = params.job_title if relevance_query is None else relevance_query
    listings = filter_relevance_fn(effective_rel_query, listings, parsed_loc=parsed_loc)
    for cand in candidates_from_enriched_listings(listings):
        await record_board_candidate_async(cand, registry=company_board_registry)
    return (platform, listings, serper_used)
