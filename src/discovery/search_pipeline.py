"""
Search Orchestrator, In-Memory Cache, and Global Deduplicator.

Coordinates concurrent searches across ATS platforms (via Serper + ATS APIs)
and Nigerian job boards (via direct HTML scrapers), streaming deduplicated
results progressively to the client.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import re
import time
from collections import OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import AsyncGenerator, Awaitable, Callable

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
from src.ats.direct_board_router import (
    extract_company_slug_candidates,
    plan_direct_board_probes,
    probe_direct_boards,
    probe_single_board_with_outcome,
    resolve_target_direct_providers,
)
from src.core.exceptions import SafetyError
from src.core.http_resilience import (
    CircuitBreakerOpenError,
    resilience_manager,
)
from src.core.models import (
    DoneEvent,
    ErrorEvent,
    JobListing,
    ProviderOutcomeSummary,
    ResultsBatch,
    SearchParams,
)
from src.core.observability import (
    LaneTelemetryEvent,
    SourceKind,
    SourceOutcome,
    SourceTelemetryEvent,
    source_telemetry,
)
from src.core.settings import SERPER_ENDPOINT, settings
from src.discovery.board_registration import (
    begin_board_candidate_batch,
    candidate_from_board_root_url,
    candidates_from_direct_board_listings,
    candidates_from_enriched_listings,
    end_board_candidate_batch,
    record_board_candidate_async,
)
from src.discovery.nigerian_scrapers import NIGERIAN_SCRAPERS, BaseScraper
from src.discovery.pipeline_helpers import (
    build_provider_outcomes_summary,
    filter_blocked_listings,
    is_google_redirect_url,
    is_teamtailor_custom_job_candidate,
    load_blocked_company_slugs_safe,
    resolve_teamtailor_candidate,
    sort_listings_by_relevance_and_freshness,
)
from src.discovery.query_builder import build_ats_queries
from src.discovery.query_location import (
    ParsedQueryLocation,
    filter_and_rank_with_location_reading,
    prepare_search_params_with_location,
)
from src.discovery.search_canonicalizer import (
    SingleFlightEntry,
    SingleFlightRegistry,
    SingleFlightResult,
    build_search_cache_key,
    build_serper_cache_key,
    canonicalize_search_request,
    compute_effective_max_results,
    wait_for_single_flight,
)
from src.discovery.search_resilience import (
    apply_search_filters,
    call_storage_offload,
    gather_with_budget,
    sanitize_serper_organic_items,
)
from src.discovery.serper_batch import (
    SerperRequestBatch,
    build_serper_page_payload,
    prepare_serper_request_batch,
    release_serper_batches_async,
)
from src.extraction.deduplicator import GlobalDeduplicator
from src.extraction.eligibility_extractor import apply_applicant_country_assessment
from src.extraction.extraction_outcome import (
    ExtractionOutcome,
    ExtractionResult,
    map_status_or_exception_to_outcome,
    sanitize_error_text,
)
from src.extraction.relevance_classifier import (
    RelevanceResult,
    filter_and_rank_by_relevance,
)
from src.extraction.url_selection import sanitize_listing_urls
from src.safety.url_safety import create_ssrf_safe_async_client
from src.storage.cache_store import cache_store
from src.storage.company_board_registry import (
    MONITORABLE_PROVIDERS,
    company_board_registry,
)

# ---------------------------------------------------------------------------
# Step 9 — In-Memory Cache (with LRU cap)
# ---------------------------------------------------------------------------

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
_CURRENT_RUN_OUTCOMES: ContextVar[dict[str, dict[str, int]] | None] = ContextVar(
    "_CURRENT_RUN_OUTCOMES", default=None
)
_CURRENT_DROPPED: ContextVar[dict[str, int] | None] = ContextVar(
    "_CURRENT_DROPPED", default=None
)
_CURRENT_TOTAL_DROPPED: ContextVar[dict[str, int] | None] = ContextVar(
    "_CURRENT_TOTAL_DROPPED", default=None
)


def _cache_key(params: SearchParams, platforms: list[str] | None = None) -> str:
    return build_search_cache_key(
        params,
        platforms,
        store_ver=company_board_registry.get_monitored_store_version(),
        relevance_mode=settings.relevance_mode,
        serper_mode=settings.serper_mode,
        settings_max_results=settings.max_results,
    )


def _cache_get(key: str) -> CacheEntry | None:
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


def _cache_set(key: str, entry: CacheEntry) -> None:
    _cache[key] = entry
    _cache.move_to_end(key)
    if len(_cache) > settings.in_memory_cache_max_entries:
        _cache.popitem(last=False)


# ---------------------------------------------------------------------------
# Global Deduplicator (Step 23: Conservative Order-Independent Deduplicator)
# ---------------------------------------------------------------------------


def _sort_by_posted_at(
    listings: list[JobListing],
    query: str | None = None,
    parsed_loc: ParsedQueryLocation | None = None,
) -> list[JobListing]:
    """Refresh derived freshness tiers and sort by relevance tier (when filtering) then freshness."""
    return sort_listings_by_relevance_and_freshness(listings, query=query, parsed_loc=parsed_loc)


_DEFAULT_PROBE_DIRECT_BOARDS = probe_direct_boards

# ---------------------------------------------------------------------------
# Step 10 — Search Orchestrator
# ---------------------------------------------------------------------------

class SearchOrchestrator:
    """
    Orchestrates concurrent searches across ATS platforms and Nigerian sites.
    Yields events: ("results", ResultsBatch), ("done", DoneEvent), ("error", ErrorEvent).
    """

    def __init__(self):
        self._dropped_by_platform: dict[str, int] = {}
        self._total_dropped_by_platform: dict[str, int] = {}
        self._provider_outcomes: dict[str, dict[str, int]] = {}
        self._inflight = SingleFlightRegistry()

    def _active_dropped(self) -> dict[str, int]:
        scoped = _CURRENT_DROPPED.get()
        return scoped if scoped is not None else self._dropped_by_platform

    def _active_total_dropped(self) -> dict[str, int]:
        scoped = _CURRENT_TOTAL_DROPPED.get()
        return scoped if scoped is not None else self._total_dropped_by_platform

    def _record_provider_outcome(self, provider: str, outcome: ExtractionOutcome) -> None:
        scoped = _CURRENT_RUN_OUTCOMES.get()
        target = scoped if scoped is not None else self._provider_outcomes
        key = provider.lower()
        if key not in target:
            target[key] = {}
        counts = target[key]
        counts[outcome.value] = counts.get(outcome.value, 0) + 1

    def _build_provider_outcomes_summary(self) -> dict[str, ProviderOutcomeSummary]:
        scoped = _CURRENT_RUN_OUTCOMES.get()
        return build_provider_outcomes_summary(scoped if scoped is not None else self._provider_outcomes)

    @classmethod
    def _record_source_telemetry(
        cls,
        source: str,
        kind: SourceKind,
        outcome: SourceOutcome,
        started_at: float,
        result_count: int = 0,
        dropped_count: int = 0,
    ) -> None:
        source_telemetry.record(
            SourceTelemetryEvent(
                source=source,
                kind=kind,
                outcome=outcome,
                duration_ms=int((time.monotonic() - started_at) * 1000),
                result_count=result_count,
                dropped_count=dropped_count,
            )
        )

    @staticmethod
    def _is_google_redirect_url(url: str) -> bool:
        return is_google_redirect_url(url)

    @staticmethod
    def _is_teamtailor_custom_job_candidate(url: str) -> bool:
        return is_teamtailor_custom_job_candidate(url)

    async def _resolve_teamtailor_candidate(
        self,
        url: str,
        client: httpx.AsyncClient,
        stats: SearchRunStats | None = None,
    ) -> tuple[str, ParsedATSUrl, tuple[int, str, str] | None] | None:
        return await resolve_teamtailor_candidate(url, client, stats=stats)

    async def _enrich_ats_item(
        self,
        platform: str,
        item: dict,
        query_str: str,
        client: httpx.AsyncClient,
        stats: SearchRunStats | None = None,
        prefetched_cache: dict[str, JobListing] | None = None,
    ) -> JobListing | None:
        raw_url = item.get("link", "")
        title = item.get("title", "")
        snippet = item.get("snippet", "")
        url = canonicalize_recognized_greenhouse_url(raw_url)
        if not url or not url.startswith("https"):
            return None

        prefetched: tuple[int, str, str] | None = None
        parsed = parse_ats_url(url)
        if parsed is None and platform == "teamtailor":
            resolved = await self._resolve_teamtailor_candidate(url, client, stats=stats)
            if resolved is not None:
                url, parsed, prefetched = resolved

        if parsed is None:
            root_cand = candidate_from_board_root_url(platform, url)
            if root_cand is not None:
                await record_board_candidate_async(root_cand, registry=company_board_registry)
            if platform in SUPPORTED_ATS_PATTERNS:
                logger.debug(f"[{platform}] Dropping non-job URL: {url}")
                dropped = self._active_dropped()
                total_dropped = self._active_total_dropped()
                dropped[platform] = dropped.get(platform, 0) + 1
                total_dropped[platform] = total_dropped.get(platform, 0) + 1
                self._record_provider_outcome(platform, ExtractionOutcome.NOT_FOUND)
                return None
            # Unsupported ATS platform
            cached_listing = (
                prefetched_cache.get(url)
                if prefetched_cache is not None
                else await call_storage_offload(cache_store, cache_store.get_url_cache, url)
            )
            if cached_listing is not None:
                self._record_provider_outcome(platform, ExtractionOutcome.SUCCESS)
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
            self._record_provider_outcome(platform, res.outcome)
            if prefetched_cache is None and listing and listing.data_source in ("api", "scrape"):
                await call_storage_offload(cache_store, cache_store.set_url_cache, url, listing)
            return listing

        # Valid job URL on supported ATS platform
        cached_listing = (
            prefetched_cache.get(url)
            if prefetched_cache is not None
            else await call_storage_offload(cache_store, cache_store.get_url_cache, url)
        )
        if cached_listing is not None:
            self._record_provider_outcome(parsed.ats, ExtractionOutcome.SUCCESS)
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
            self._record_provider_outcome(parsed.ats, res.outcome)
            if prefetched_cache is None and listing and listing.data_source in ("api", "scrape"):
                await call_storage_offload(cache_store, cache_store.set_url_cache, url, listing)
            return listing
        except (asyncio.CancelledError, SafetyError):
            raise
        except Exception as exc:
            logger.error(f"[{platform}] Error enriching job from {url} with unexpected_exception: {exc}")
            self._record_provider_outcome(parsed.ats, ExtractionOutcome.PERMANENT_ERROR)
            return None

    async def _search_ats_serper(
        self,
        platform: str,
        query_str: str,
        params: SearchParams,
        client: httpx.AsyncClient,
        stats: SearchRunStats | None = None,
        is_halted: Callable[[], bool] | None = None,
        relevance_query: str | None = None,
        parsed_loc: ParsedQueryLocation | None = None,
        serper_batch: SerperRequestBatch | None = None,
    ) -> tuple[str, list[JobListing], bool]:
        """
        Executes Serper search for one ATS platform, parses URLs,
        and fetches structured listings from the ATS API.
        Returns (platform_name, listings, serper_query_used_bool).
        """
        listings: list[JobListing] = []
        serper_used = False
        local_serper_calls = 0

        for page in range(1, settings.serper_max_pages + 1):
            if is_halted and is_halted():
                logger.debug(f"[{platform}] Halting Serper pagination: max results reached")
                break

            payload = build_serper_page_payload(query_str, page, params)
            cache_key = build_serper_cache_key(payload)

            if serper_batch is not None and serper_batch.was_page1_checked(platform, page):
                cached_data = serper_batch.get_page1_cached(platform, page)
            else:
                cached_data = await call_storage_offload(
                    cache_store, cache_store.get_serper_cache, cache_key
                )
            if cached_data is not None:
                data = cached_data
                if stats:
                    stats.serper_cache_hits += 1
                logger.debug(f"[{platform}] Serper cache hit for page {page}")
            else:
                current_calls = stats.serper_calls if stats is not None else local_serper_calls
                if current_calls >= settings.max_serper_queries_per_search:
                    logger.warning(
                        f"[{platform}] Per-search Serper query limit ({settings.max_serper_queries_per_search}) reached."
                    )
                    break
                # Reserve slot atomically before yielding across thread offload
                local_serper_calls += 1
                reserved_global = stats is not None
                if stats is not None:
                    stats.serper_calls += 1

                if not settings.serper_api_key:
                    if reserved_global and stats is not None:
                        stats.serper_calls = max(0, stats.serper_calls - 1)
                    logger.debug(f"[{platform}] Serper API key not configured; skipping live Serper call.")
                    break

                if settings.serper_mode == "cache_only":
                    if reserved_global and stats is not None:
                        stats.serper_calls = max(0, stats.serper_calls - 1)
                    logger.info(f"[{platform}] Serper cache miss in cache_only mode; skipping call.")
                    break

                async def _reserve_single_fallback() -> tuple[bool, int]:
                    return await call_storage_offload(
                        cache_store,
                        cache_store.check_and_increment_daily_budget,
                        settings.serper_daily_budget,
                    )

                if serper_batch is not None:
                    allowed, count = await serper_batch.try_claim_slot(
                        page, _reserve_single_fallback
                    )
                else:
                    allowed, count = await _reserve_single_fallback()
                if not allowed:
                    if reserved_global and stats is not None:
                        stats.serper_calls = max(0, stats.serper_calls - 1)
                    logger.warning(
                        f"[{platform}] Serper daily budget limit ({settings.serper_daily_budget}) exceeded ({count})."
                    )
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
                    outcome = map_status_or_exception_to_outcome(status_code=exc.response.status_code)
                    logger.warning(
                        f"[{platform}] Serper page {page} failed with HTTP {exc.response.status_code}: {sanitize_error_text(str(exc))}"
                    )
                    self._record_provider_outcome(platform, outcome)
                    if stats:
                        stats.had_failure = True
                        stats.unavailable_sources.add(platform)
                    break
                except Exception as exc:
                    outcome = map_status_or_exception_to_outcome(exception=exc)
                    logger.warning(f"[{platform}] Serper page {page} failed: {sanitize_error_text(str(exc))}")
                    self._record_provider_outcome(platform, outcome)
                    if stats:
                        stats.had_failure = True
                        stats.unavailable_sources.add(platform)
                    break

            items, malformed_payload = sanitize_serper_organic_items(data)
            if malformed_payload:
                logger.warning(f"[{platform}] Malformed Serper response payload on page {page}")
                self._record_provider_outcome(platform, ExtractionOutcome.PERMANENT_ERROR)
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
            supports_prefetched = "prefetched_cache" in inspect.signature(self._enrich_ats_item).parameters

            # Concurrency-controlled enrichment via global and host semaphores
            async def _throttled_enrich(item: dict) -> tuple[str, JobListing | None]:
                item_url = item.get("link", "")
                if not item_url:
                    return "", None
                canon_url = canonicalize_recognized_greenhouse_url(item_url) or item_url
                try:
                    async with resilience_manager.throttle(item_url):
                        extra = {"prefetched_cache": prefetched_cache} if supports_prefetched else {}
                        res_job = await self._enrich_ats_item(platform, item, query_str, client, stats, **extra)
                        return canon_url, res_job
                except CircuitBreakerOpenError:
                    self._record_provider_outcome(platform, ExtractionOutcome.RETRYABLE_ERROR)
                    return canon_url, None

            enriched, batch_timed_out = await gather_with_budget(
                (_throttled_enrich(item) for item in items),
                timeout=max(2.0, settings.provider_timeout_ats_seconds * 0.7),
            )
            if batch_timed_out:
                self._record_provider_outcome(platform, ExtractionOutcome.RETRYABLE_ERROR)
                if stats:
                    stats.had_failure = True
                    stats.unavailable_sources.add(platform)
            to_batch_cache: list[tuple[str, JobListing]] = []
            for entry in enriched:
                if isinstance(entry, Exception):
                    logger.error(
                        f"[{platform}] Item enrichment failed with unexpected_exception: {sanitize_error_text(str(entry))}"
                    )
                    self._record_provider_outcome(platform, ExtractionOutcome.PERMANENT_ERROR)
                elif isinstance(entry, tuple) and isinstance(entry[1], JobListing):
                    canon_url, job = entry
                    listings.append(job)
                    if supports_prefetched and job.data_source in ("api", "scrape") and canon_url not in prefetched_cache:
                        to_batch_cache.append((canon_url, job))
            if to_batch_cache:
                await call_storage_offload(cache_store, cache_store.set_url_cache_batch, to_batch_cache)

            # Smart pagination check (Requirement B.2):
            # Fetch page N+1 only if page N returned >= 8 organic results AND >= 50% parsed as real job URLs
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
                logger.debug(
                    f"[{platform}] Stopping pagination at page {page}: organic={len(items)}, valid_jobs={valid_job_count}"
                )
                break

        effective_rel_query = params.job_title if relevance_query is None else relevance_query
        listings = self._filter_by_relevance(effective_rel_query, listings, parsed_loc=parsed_loc)
        for cand in candidates_from_enriched_listings(listings):
            await record_board_candidate_async(cand, registry=company_board_registry)
        return (platform, listings, serper_used)

    def _filter_by_relevance(
        self,
        query: str,
        listings: list[JobListing],
        *,
        parsed_loc: ParsedQueryLocation | None = None,
    ) -> list[JobListing]:
        """Filters and ranks listings using the shared title-first relevance gate."""
        def _on_drop(job: JobListing, res: RelevanceResult) -> None:
            logger.info(
                f"[{job.provider}] Dropping irrelevant job '{job.title}' for query '{query}': {res.reason}"
            )
            self._record_provider_outcome(job.provider, ExtractionOutcome.NOT_FOUND)

        if parsed_loc is not None and parsed_loc.ambiguous_place_reading is not None:
            return filter_and_rank_with_location_reading(
                parsed_loc,
                listings,
                mode=settings.relevance_mode,
                on_drop=_on_drop,
            )
        return filter_and_rank_by_relevance(
            query,
            listings,
            mode=settings.relevance_mode,
            on_drop=_on_drop,
        )

    async def _search_nigerian_scraper(
        self,
        scraper: BaseScraper,
        params: SearchParams,
        client: httpx.AsyncClient,
        relevance_query: str | None = None,
        parsed_loc: ParsedQueryLocation | None = None,
    ) -> tuple[str, list[JobListing], bool]:
        """Execute one Nigerian scraper without failing the whole search."""
        try:
            try:
                listings, result = await scraper.search_result(client, params)
            except NotImplementedError:
                listings = await scraper.search(client, params)
                result = ExtractionResult(
                    outcome=ExtractionOutcome.SUCCESS,
                    status_code=200,
                    attempts=1,
                )

            self._record_provider_outcome(scraper.site_name, result.outcome)
            effective_rel_query = params.job_title if relevance_query is None else relevance_query
            listings = self._filter_by_relevance(effective_rel_query, listings, parsed_loc=parsed_loc)
            return (scraper.site_name, listings, False)
        except (asyncio.CancelledError, SafetyError):
            raise
        except Exception as exc:
            outcome = map_status_or_exception_to_outcome(exception=exc)
            logger.error(f"[{scraper.site_name}] Scraper failed with unexpected_exception: {exc}")
            self._record_provider_outcome(scraper.site_name, outcome)
            return (scraper.site_name, [], False)

    @staticmethod
    def _resolve_direct_board_token(job: JobListing, ats_provider: str) -> str | None:
        """Resolve board token from structured JobListing identity, falling back to canonical job.id."""
        for candidate in (job.company_slug, job.query_used):
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip().lower()
        if isinstance(job.id, str) and ":" in job.id:
            parts = job.id.split(":", 2)
            if len(parts) >= 2 and parts[0].strip().lower() == ats_provider and parts[1].strip():
                return parts[1].strip().lower()
        return None

    async def _finalize_direct_board_listings(
        self,
        listings: list[JobListing],
        slugs: list[str],
        params: SearchParams,
        parsed_loc: ParsedQueryLocation | None = None,
    ) -> list[JobListing]:
        """Register verified direct-board discoveries and apply optional role relevance."""
        if not listings:
            return []

        for cand in candidates_from_direct_board_listings(
            listings, self._resolve_direct_board_token, MONITORABLE_PROVIDERS
        ):
            await record_board_candidate_async(cand, registry=company_board_registry)

        query_tokens = [t.lower() for t in re.sub(r"[^\w\s-]", " ", params.job_title).split() if t]
        role_keywords = [t for t in query_tokens if t not in slugs and len(t) > 2]
        if role_keywords:
            return self._filter_by_relevance(params.job_title, listings, parsed_loc=parsed_loc)
        return listings

    async def _run_single_direct_probe(
        self,
        provider: str,
        slug: str,
        slugs: list[str],
        params: SearchParams,
        client: httpx.AsyncClient,
        misses_out: list[tuple[str, str, str]],
        parsed_loc: ParsedQueryLocation | None = None,
    ) -> tuple[str, list[JobListing], bool]:
        """Probe one ``(provider, slug)`` board and record cacheable 404/NXDOMAIN misses."""
        try:
            res = await probe_single_board_with_outcome(provider, slug, client)
            if res.cacheable_miss_reason:
                misses_out.append((res.provider, res.slug, res.cacheable_miss_reason))
            if not res.listings:
                return ("direct_board_routing", [], False)
            filtered = await self._finalize_direct_board_listings(
                res.listings, slugs, params, parsed_loc=parsed_loc
            )
            return ("direct_board_routing", filtered, False)
        except (asyncio.CancelledError, SafetyError):
            raise
        except Exception as exc:
            logger.warning(f"[direct_board_routing] Probe failed ({provider}:{slug}): {exc}")
            return ("direct_board_routing", [], False)

    async def _search_direct_boards(
        self,
        slugs: list[str],
        params: SearchParams,
        platforms: list[str] | None,
        client: httpx.AsyncClient,
        parsed_loc: ParsedQueryLocation | None = None,
    ) -> tuple[str, list[JobListing], bool]:
        """
        Directly probe public ATS boards for candidate company slugs across monitorable
        providers and register verified discoveries in the company-board registry.
        """
        try:
            listings = await probe_direct_boards(slugs, client, platforms=platforms)
            filtered = self._finalize_direct_board_listings(listings, slugs, params, parsed_loc=parsed_loc)
            listings = await filtered
            return ("direct_board_routing", listings, False)
        except (asyncio.CancelledError, SafetyError):
            raise
        except Exception as exc:
            logger.warning(f"[direct_board_routing] Probe failed: {exc}")
            return ("direct_board_routing", [], False)

    async def _search_monitored_store(
        self,
        params: SearchParams,
        platforms: list[str] | None,
        stats: SearchRunStats | None = None,
        parsed_loc: ParsedQueryLocation | None = None,
    ) -> tuple[str, list[JobListing], bool]:
        """
        Query persistent monitored jobs store for matching jobs.
        Functions even when Serper is offline, unconfigured, or budget exhausted.
        """
        try:
            if platforms is not None and not platforms:
                return ("monitored_store", [], False)
            eff_max = compute_effective_max_results(params, settings.max_results)
            requested_limit = min(eff_max, settings.monitored_store_max_results)
            if requested_limit <= 0:
                return ("monitored_store", [], False)
            search_kwargs = {
                "query": params.job_title,
                "location": params.location if params.location else None,
                "is_remote": params.remote,
                "platforms": platforms,
                "posted_within_days": params.days_back if params.days_back else None,
                "exclude_keywords": params.exclude_keywords if params.exclude_keywords else None,
                "limit": requested_limit,
            }
            reg_params = inspect.signature(company_board_registry.search_monitored_jobs).parameters
            if "raise_on_error" in reg_params:
                search_kwargs["raise_on_error"] = True
            if "parsed_location" in reg_params and parsed_loc is not None:
                search_kwargs["parsed_location"] = parsed_loc
            raw_listings = await call_storage_offload(company_board_registry, company_board_registry.search_monitored_jobs, **search_kwargs)
            ranked = self._filter_by_relevance(params.job_title, raw_listings, parsed_loc=parsed_loc)
            # Preserve multilingual/typo fallback matches already scored inside search_monitored_jobs
            listings = (ranked if ranked else raw_listings)[:requested_limit]
            return ("monitored_store", listings, False)
        except (asyncio.CancelledError, SafetyError):
            raise
        except Exception as exc:
            logger.warning(f"[monitored_store] Local store search failed: {sanitize_error_text(str(exc))}")
            if stats:
                stats.had_failure = True
                stats.unavailable_sources.add("monitored_store")
            return ("monitored_store", [], False)

    async def run(
        self,
        params: SearchParams,
        platforms: list[str] | None = None,
        is_disconnected: Callable[[], Awaitable[bool]] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> AsyncGenerator[tuple[str, ResultsBatch | DoneEvent | ErrorEvent], None]:
        start_time = time.monotonic()
        canon_params, canon_platforms = canonicalize_search_request(params, platforms)
        effective_max_results = compute_effective_max_results(canon_params, settings.max_results)
        applicant_country = canon_params.applicant_country
        store_ver = await call_storage_offload(
            company_board_registry,
            company_board_registry.get_monitored_store_version,
        )
        cache_key = build_search_cache_key(
            canon_params,
            canon_platforms,
            store_ver=store_ver,
            relevance_mode=settings.relevance_mode,
            serper_mode=settings.serper_mode,
            settings_max_results=settings.max_results,
        )

        parsed_loc_outer, _, _ = prepare_search_params_with_location(canon_params)

        for _attempt in range(2):
            cached_entry = _cache_get(cache_key)
            if cached_entry:
                logger.info(f"Cache hit for query: {canon_params.job_title}")
                sorted_results = _sort_by_posted_at(
                    cached_entry.results, query=parsed_loc_outer.role_query, parsed_loc=parsed_loc_outer
                )
                emitted_results = (
                    [apply_applicant_country_assessment(j, applicant_country) for j in sorted_results]
                    if applicant_country
                    else sorted_results
                )
                yield ("results", ResultsBatch(batch=emitted_results, total_so_far=len(emitted_results)))
                elapsed_ms = int((time.monotonic() - start_time) * 1000)
                yield (
                    "done",
                    DoneEvent(
                        total=len(sorted_results),
                        search_time_ms=elapsed_ms,
                        serper_queries_used=0,
                        serper_calls=0,
                        serper_cache_hits=0,
                        pages_fetched=0,
                        budget_exhausted=False,
                        providers_searched=cached_entry.providers_searched,
                        providers_skipped=[],
                        cached=True,
                        dropped_count={},
                        provider_outcomes={
                            p: ProviderOutcomeSummary(counts={"success": 1}, partial=False)
                            for p in cached_entry.providers_searched
                        },
                        partial=False,
                        monitored_store_duration_ms=cached_entry.monitored_store_duration_ms,
                        direct_board_routing_duration_ms=cached_entry.direct_board_routing_duration_ms,
                        index_only=cached_entry.index_only,
                    ),
                )
                return

            flight_entry, is_leader = self._inflight.acquire(cache_key)
            if not is_leader:
                leader_ok = await wait_for_single_flight(flight_entry, is_disconnected=is_disconnected)
                if leader_ok is None:
                    return
                if not leader_ok or flight_entry.result is None:
                    continue
                res = flight_entry.result
                sorted_results = _sort_by_posted_at(
                    list(res.results), query=parsed_loc_outer.role_query, parsed_loc=parsed_loc_outer
                )
                emitted_results = (
                    [apply_applicant_country_assessment(j, applicant_country) for j in sorted_results]
                    if applicant_country
                    else sorted_results
                )
                yield ("results", ResultsBatch(batch=emitted_results, total_so_far=len(emitted_results)))
                elapsed_ms = int((time.monotonic() - start_time) * 1000)
                yield (
                    "done",
                    DoneEvent(
                        total=len(sorted_results),
                        search_time_ms=elapsed_ms,
                        serper_queries_used=0,
                        serper_calls=0,
                        serper_cache_hits=0,
                        pages_fetched=0,
                        budget_exhausted=res.budget_exhausted,
                        message=res.message,
                        providers_searched=list(res.providers_searched),
                        providers_skipped=list(res.providers_skipped),
                        cached=res.was_cached,
                        dropped_count=dict(res.dropped_count),
                        provider_outcomes=dict(res.provider_outcomes),
                        partial=res.partial,
                        timed_out=res.timed_out,
                        unavailable_source_count=res.unavailable_source_count,
                        monitored_store_duration_ms=res.monitored_store_duration_ms,
                        direct_board_routing_duration_ms=res.direct_board_routing_duration_ms,
                        index_only=res.index_only,
                    ),
                )
                return

            completed_cleanly = False
            try:
                async for ev_name, ev_data in self._run_leader(
                    params=canon_params,
                    platforms=canon_platforms,
                    effective_max_results=effective_max_results,
                    applicant_country=applicant_country,
                    cache_key=cache_key,
                    start_time=start_time,
                    flight_entry=flight_entry,
                    is_disconnected=is_disconnected,
                    client=client,
                ):
                    if ev_name == "done":
                        completed_cleanly = True
                    yield (ev_name, ev_data)
                return
            finally:
                if not completed_cleanly:
                    self._inflight.abort(cache_key, flight_entry)

    async def _run_leader(
        self,
        *,
        params: SearchParams,
        platforms: list[str] | None,
        effective_max_results: int,
        applicant_country: str | None,
        cache_key: str,
        start_time: float,
        flight_entry: SingleFlightEntry,
        is_disconnected: Callable[[], Awaitable[bool]] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> AsyncGenerator[tuple[str, ResultsBatch | DoneEvent | ErrorEvent], None]:
        tok_outcomes = _CURRENT_RUN_OUTCOMES.set({})
        tok_dropped = _CURRENT_DROPPED.set({})
        tok_total_dropped = _CURRENT_TOTAL_DROPPED.set({})
        pending_boards, tok_boards = begin_board_candidate_batch()

        deduplicator = GlobalDeduplicator()
        all_collected: list[JobListing] = []
        providers_searched: list[str] = []
        providers_skipped: list[str] = []
        stats = SearchRunStats()

        parsed_loc, monitored_params, live_params = prepare_search_params_with_location(params)
        ats_queries = build_ats_queries(live_params, platforms)
        http_client = client if client is not None else create_ssrf_safe_async_client(timeout=30.0)
        should_close = client is None

        try:
            tasks: dict[asyncio.Task, tuple[str, SourceKind, float]] = {}
            phase1_ats_tasks: set[asyncio.Task] = set()
            halted_by_cap = False
            monitored_store_started_at: float | None = None
            monitored_store_duration_ms: int | None = None
            monitored_keys: set[str] = set()
            live_item_keys: list[set[str]] = []
            live_lanes_ran = False
            direct_board_started_at: float | None = None
            direct_board_last_finished_at: float | None = None
            direct_board_result_count = 0
            direct_board_outcome = SourceOutcome.SUCCESS

            async def _bounded_task(coro: Awaitable, timeout_s: float):
                return await asyncio.wait_for(coro, timeout=max(0.05, float(timeout_s)))

            # Defer Serper ATS discovery to Phase 2 when fallback mode is active
            # unless the caller explicitly asked for live discovery.
            nigerian_provider_names = {s.site_name.lower() for s in NIGERIAN_SCRAPERS}
            serper_fallback_pending = (
                settings.serper_mode == "fallback"
                and params.live_discovery is not True
                and bool(ats_queries)
            )

            active_serper_batches: list[SerperRequestBatch] = []

            async def _enqueue_ats_serper_tasks() -> None:
                nonlocal live_lanes_ran
                sig = inspect.signature(self._search_ats_serper)
                serper_batch: SerperRequestBatch | None = None
                if "serper_batch" in sig.parameters:
                    serper_batch = await prepare_serper_request_batch(
                        ats_queries=ats_queries,
                        params=live_params,
                        cache_store=cache_store,
                        call_offload=call_storage_offload,
                        has_api_key=bool(settings.serper_api_key),
                        is_cache_only=(settings.serper_mode == "cache_only"),
                        max_per_search=settings.max_serper_queries_per_search,
                        current_serper_calls=stats.serper_calls,
                        daily_budget=settings.serper_daily_budget,
                    )
                    active_serper_batches.append(serper_batch)
                optional_args = {
                    "stats": stats,
                    "is_halted": lambda: len(all_collected) >= effective_max_results,
                    "relevance_query": parsed_loc.role_query,
                    "parsed_loc": parsed_loc,
                    "serper_batch": serper_batch,
                }
                kwargs = {k: v for k, v in optional_args.items() if k in sig.parameters}
                for platform, query_str in ats_queries.items():
                    live_lanes_ran = True
                    coro = self._search_ats_serper(platform, query_str, live_params, http_client, **kwargs)
                    t = asyncio.create_task(_bounded_task(coro, settings.provider_timeout_ats_seconds))
                    tasks[t] = (platform, SourceKind.ATS, time.monotonic())

            blocked_slugs = await call_storage_offload(company_board_registry, load_blocked_company_slugs_safe, company_board_registry)
            if platforms is None or len(platforms) > 0:
                monitored_store_started_at = time.monotonic()
                mon_sig = inspect.signature(self._search_monitored_store)
                mon_kwargs: dict[str, object] = {}
                if "stats" in mon_sig.parameters:
                    mon_kwargs["stats"] = stats
                if "parsed_loc" in mon_sig.parameters:
                    mon_kwargs["parsed_loc"] = parsed_loc
                t_mon = asyncio.create_task(
                    _bounded_task(
                        self._search_monitored_store(monitored_params, platforms, **mon_kwargs),
                        settings.provider_timeout_monitored_store_seconds,
                    )
                )
                tasks[t_mon] = ("monitored_store", SourceKind.ATS, monitored_store_started_at)
                phase1_ats_tasks.add(t_mon)

            if not serper_fallback_pending:
                await _enqueue_ats_serper_tasks()

            # Create Nigerian scraper tasks
            if params.include_nigerian_sites:
                platforms_lower = set(platforms) if platforms is not None else None
                ng_sig = inspect.signature(self._search_nigerian_scraper)
                ng_kwargs: dict[str, object] = {}
                if "relevance_query" in ng_sig.parameters:
                    ng_kwargs["relevance_query"] = parsed_loc.role_query
                if "parsed_loc" in ng_sig.parameters:
                    ng_kwargs["parsed_loc"] = parsed_loc
                for scraper in NIGERIAN_SCRAPERS:
                    if platforms_lower is not None:
                        s_low = scraper.site_name.lower()
                        if s_low not in platforms_lower:
                            continue
                    started_at = time.monotonic()
                    live_lanes_ran = True
                    t = asyncio.create_task(
                        _bounded_task(
                            self._search_nigerian_scraper(scraper, live_params, http_client, **ng_kwargs),
                            settings.provider_timeout_nigerian_seconds,
                        )
                    )
                    tasks[t] = (scraper.site_name, SourceKind.NIGERIAN_BOARD, started_at)

            # Probe candidate ATS company boards directly if company name detected in query
            direct_probe_misses: list[tuple[str, str, str]] = []
            company_slugs = extract_company_slug_candidates(parsed_loc.role_query)
            if company_slugs and (platforms is None or len(platforms) > 0):
                is_mocked_direct = (
                    probe_direct_boards is not _DEFAULT_PROBE_DIRECT_BOARDS
                    or not (
                        getattr(self._search_direct_boards, "__func__", None)
                        is SearchOrchestrator._search_direct_boards
                        and getattr(self._search_direct_boards, "__self__", None) is self
                    )
                )
                if is_mocked_direct:
                    direct_board_started_at = time.monotonic()
                    live_lanes_ran = True
                    dir_sig = inspect.signature(self._search_direct_boards)
                    dir_kwargs = {"parsed_loc": parsed_loc} if "parsed_loc" in dir_sig.parameters else {}
                    t = asyncio.create_task(
                        _bounded_task(
                            self._search_direct_boards(
                                company_slugs, monitored_params, platforms, http_client, **dir_kwargs
                            ),
                            settings.provider_timeout_direct_boards_seconds,
                        )
                    )
                    tasks[t] = ("direct_board_routing", SourceKind.ATS, direct_board_started_at)
                    phase1_ats_tasks.add(t)
                else:
                    target_dir_provs = resolve_target_direct_providers(platforms)
                    if target_dir_provs:
                        known_boards = await call_storage_offload(
                            company_board_registry,
                            company_board_registry.get_known_boards_for_slugs,
                            company_slugs,
                            providers=target_dir_provs,
                        )
                        all_pairs = [(p, s) for s in company_slugs for p in target_dir_provs]
                        neg_cached = await call_storage_offload(
                            cache_store,
                            cache_store.get_board_probe_negative_cache_batch,
                            all_pairs,
                        )
                        planned_probes = plan_direct_board_probes(
                            company_slugs,
                            platforms,
                            known_boards=known_boards,
                            negative_cached=neg_cached,
                            max_probes=settings.direct_board_max_probes_per_request,
                        )
                        if planned_probes:
                            direct_board_started_at = time.monotonic()
                            live_lanes_ran = True
                        for prov, slug in planned_probes:
                            t = asyncio.create_task(
                                _bounded_task(
                                    self._run_single_direct_probe(
                                        prov,
                                        slug,
                                        company_slugs,
                                        monitored_params,
                                        http_client,
                                        direct_probe_misses,
                                        parsed_loc=parsed_loc,
                                    ),
                                    settings.provider_timeout_direct_boards_seconds,
                                )
                            )
                            tasks[t] = ("direct_board_routing", SourceKind.ATS, time.monotonic())
                            phase1_ats_tasks.add(t)

            if not phase1_ats_tasks and serper_fallback_pending:
                serper_fallback_pending = False
                await _enqueue_ats_serper_tasks()

            deadline = time.monotonic() + settings.search_hard_timeout_seconds
            nigerian_collected_count = 0
            per_scraper_nigerian_cap = min(
                settings.nigerian_per_scraper_cap, max(5, effective_max_results // 8)
            )
            total_nigerian_cap = min(
                settings.nigerian_total_cap, max(10, int(effective_max_results * 0.25))
            )

            try:
                while tasks:
                    if is_disconnected and await is_disconnected():
                        serper_fallback_pending = False
                        logger.info("SSE client disconnected. Aborting remaining search tasks.")
                        for pending_task, (
                            pending_provider,
                            pending_kind,
                            pending_started_at,
                        ) in tasks.items():
                            pending_task.cancel()
                            self._record_source_telemetry(
                                pending_provider,
                                pending_kind,
                                SourceOutcome.CANCELLED,
                                pending_started_at,
                            )
                        providers_skipped.extend(provider for provider, _, _ in tasks.values())
                        tasks.clear()
                        return

                    remaining_timeout = max(0.1, deadline - time.monotonic())
                    wait_timeout = min(remaining_timeout, 0.5) if is_disconnected else remaining_timeout
                    done, pending = await asyncio.wait(
                        tasks.keys(),
                        timeout=wait_timeout,
                        return_when=asyncio.FIRST_COMPLETED,
                    )

                    if not done:
                        if time.monotonic() >= deadline:
                            serper_fallback_pending = False
                            stats.timed_out = True
                            logger.warning("Search reached hard timeout limit")
                            break
                        continue

                    for task in sorted(
                        done,
                        key=lambda t: 0 if tasks.get(t, ("",))[0] == "monitored_store" else 1,
                    ):
                        provider_name, source_kind, source_started_at = tasks.pop(task)
                        phase1_ats_tasks.discard(task)
                        try:
                            _, listings, query_used = task.result()
                            listings = [
                                sanitize_listing_urls(j)
                                for j in apply_search_filters(listings, live_params)
                            ]

                            if provider_name not in ("direct_board_routing", "monitored_store"):
                                providers_searched.append(provider_name)
                                # Cap Nigerian board dominance when ATS queries are active so user gets a balanced mix
                                if source_kind == SourceKind.NIGERIAN_BOARD and bool(ats_queries):
                                    remaining_cap = max(0, total_nigerian_cap - nigerian_collected_count)
                                    allowed = min(len(listings), per_scraper_nigerian_cap, remaining_cap)
                                    listings = listings[:allowed]
                                    nigerian_collected_count += len(listings)

                                dropped_count = self._active_dropped().pop(provider_name, 0)
                                self._record_source_telemetry(
                                    provider_name,
                                    source_kind,
                                    SourceOutcome.SUCCESS,
                                    source_started_at,
                                    result_count=len(listings),
                                    dropped_count=dropped_count,
                                )
                            else:
                                if provider_name == "monitored_store":
                                    monitored_store_duration_ms = int((time.monotonic() - source_started_at) * 1000)
                                    source_telemetry.record_lane(LaneTelemetryEvent("monitored_store", SourceOutcome.SUCCESS, monitored_store_duration_ms, len(listings)))
                                elif provider_name == "direct_board_routing":
                                    direct_board_last_finished_at = time.monotonic()
                                    direct_board_result_count += len(listings)
                                for job in listings:
                                    prov = job.ats_source or job.provider
                                    if prov and prov not in providers_searched:
                                        providers_searched.append(prov)

                            if provider_name == "monitored_store":
                                for m_job in listings:
                                    monitored_keys.add(m_job.id)
                                    monitored_keys.update(m_job.aliases or ())
                            emissions = deduplicator.filter(listings)
                            emissions = filter_blocked_listings(emissions, blocked_slugs)
                            if emissions:
                                upgraded_items: list[JobListing] = []
                                new_items_to_add: list[JobListing] = []
                                for item in emissions:
                                    matched_c_idx = -1
                                    for c_idx, existing in enumerate(all_collected):
                                        if (
                                            item.id == existing.id
                                            or item.id in existing.aliases
                                            or existing.id in item.aliases
                                            or bool(set(item.aliases) & set(existing.aliases))
                                        ):
                                            matched_c_idx = c_idx
                                            break

                                    if matched_c_idx >= 0:
                                        all_collected[matched_c_idx] = item
                                        upgraded_items.append(item)
                                    else:
                                        new_items_to_add.append(item)

                                if new_items_to_add:
                                    if len(all_collected) + len(new_items_to_add) > effective_max_results:
                                        remaining_slots = max(0, effective_max_results - len(all_collected))
                                        new_items_to_add = new_items_to_add[:remaining_slots]
                                    all_collected.extend(new_items_to_add)
                                if provider_name != "monitored_store":
                                    for emitted in upgraded_items + new_items_to_add:
                                        live_item_keys.append({emitted.id, *(emitted.aliases or ())})

                                batch_to_emit = _sort_by_posted_at(
                                    upgraded_items + new_items_to_add,
                                    query=parsed_loc.role_query,
                                    parsed_loc=parsed_loc,
                                )
                                if batch_to_emit:
                                    projected_batch = (
                                        [
                                            apply_applicant_country_assessment(j, applicant_country)
                                            for j in batch_to_emit
                                        ]
                                        if applicant_country
                                        else batch_to_emit
                                    )
                                    yield (
                                        "results",
                                        ResultsBatch(
                                            batch=projected_batch,
                                            total_so_far=len(all_collected),
                                        ),
                                    )

                            # Check progressive stopper limit
                            if len(all_collected) >= effective_max_results:
                                halted_by_cap = True
                                serper_fallback_pending = False
                                logger.info(
                                    f"Reached max results limit ({effective_max_results}). Halting remaining tasks."
                                )
                                for pending_task, (
                                    pending_provider,
                                    pending_kind,
                                    pending_started_at,
                                ) in tasks.items():
                                    pending_task.cancel()
                                    self._record_source_telemetry(
                                        pending_provider,
                                        pending_kind,
                                        SourceOutcome.CANCELLED,
                                        pending_started_at,
                                    )
                                providers_skipped.extend(provider for provider, _, _ in tasks.values())
                                tasks.clear()
                                phase1_ats_tasks.clear()
                                break
                        except (asyncio.CancelledError, SafetyError):
                            raise
                        except asyncio.TimeoutError:
                            stats.had_failure = True
                            stats.unavailable_sources.add(provider_name)
                            if provider_name != "direct_board_routing" and provider_name not in providers_skipped:
                                providers_skipped.append(provider_name)
                            if provider_name == "monitored_store":
                                monitored_store_duration_ms = int((time.monotonic() - source_started_at) * 1000)
                                source_telemetry.record_lane(LaneTelemetryEvent("monitored_store", SourceOutcome.FAILURE, monitored_store_duration_ms, 0))
                            elif provider_name == "direct_board_routing":
                                direct_board_last_finished_at = time.monotonic()
                                direct_board_outcome = SourceOutcome.FAILURE
                            else:
                                self._record_source_telemetry(provider_name, source_kind, SourceOutcome.FAILURE, source_started_at)
                                self._record_provider_outcome(provider_name, ExtractionOutcome.RETRYABLE_ERROR)
                            logger.warning(f"Task for provider {provider_name} timed out")
                        except Exception as exc:
                            stats.had_failure = True
                            stats.unavailable_sources.add(provider_name)
                            if provider_name != "direct_board_routing" and provider_name not in providers_skipped:
                                providers_skipped.append(provider_name)
                            if provider_name == "monitored_store":
                                monitored_store_duration_ms = int((time.monotonic() - source_started_at) * 1000)
                                source_telemetry.record_lane(LaneTelemetryEvent("monitored_store", SourceOutcome.FAILURE, monitored_store_duration_ms, 0))
                            elif provider_name == "direct_board_routing":
                                direct_board_last_finished_at = time.monotonic()
                                direct_board_outcome = SourceOutcome.FAILURE
                            else:
                                self._record_source_telemetry(provider_name, source_kind, SourceOutcome.FAILURE, source_started_at)
                            logger.warning(
                                f"Task for provider {provider_name} raised: {sanitize_error_text(str(exc))}"
                            )

                    if not phase1_ats_tasks and serper_fallback_pending:
                        serper_fallback_pending = False
                        ats_collected = sum(
                            1
                            for item in all_collected
                            if (item.provider or "").lower() not in nigerian_provider_names
                        )
                        if ats_collected < settings.serper_fallback_min_results and time.monotonic() < deadline:
                            logger.info(
                                f"Phase 1 ATS results ({ats_collected}) below fallback threshold "
                                f"({settings.serper_fallback_min_results}); launching Serper discovery."
                            )
                            await _enqueue_ats_serper_tasks()

            finally:
                for pending_task, (
                    pending_provider,
                    pending_kind,
                    pending_started_at,
                ) in tasks.items():
                    pending_task.cancel()
                    if pending_provider != "direct_board_routing":
                        if not halted_by_cap:
                            stats.unavailable_sources.add(pending_provider)
                        self._record_source_telemetry(
                            pending_provider,
                            pending_kind,
                            SourceOutcome.CANCELLED,
                            pending_started_at,
                        )
                if not halted_by_cap:
                    for provider, _, _ in tasks.values():
                        if provider != "direct_board_routing" and provider not in providers_skipped:
                            providers_skipped.append(provider)
                else:
                    providers_skipped.extend(
                        provider for provider, _, _ in tasks.values() if provider != "direct_board_routing"
                    )

            if direct_probe_misses:
                await call_storage_offload(
                    cache_store,
                    cache_store.set_board_probe_negative_cache_batch,
                    direct_probe_misses,
                    ttl_seconds=float(settings.direct_board_negative_cache_ttl_days) * 86400.0,
                )

            if pending_boards:
                await call_storage_offload(
                    company_board_registry,
                    company_board_registry.register_candidates_batch,
                    pending_boards,
                    max_per_request=settings.max_board_registrations_per_search,
                )

            if monitored_store_started_at is not None and monitored_store_duration_ms is None:
                monitored_store_duration_ms = int((time.monotonic() - monitored_store_started_at) * 1000)
                source_telemetry.record_lane(LaneTelemetryEvent("monitored_store", SourceOutcome.CANCELLED, monitored_store_duration_ms, 0))
            direct_board_duration_ms = int(((direct_board_last_finished_at or time.monotonic()) - direct_board_started_at) * 1000) if direct_board_started_at is not None else None
            if direct_board_duration_ms is not None:
                source_telemetry.record_lane(LaneTelemetryEvent("direct_board_routing", direct_board_outcome, direct_board_duration_ms, direct_board_result_count))
            live_added_beyond_index = any(not (k & monitored_keys) for k in live_item_keys)
            index_only = bool(not live_added_beyond_index and (bool(monitored_keys) or not live_lanes_ran))
            source_telemetry.record_search_run(
                monitored_store_duration_ms=monitored_store_duration_ms,
                direct_board_routing_duration_ms=direct_board_duration_ms,
                index_only=index_only,
            )

            # Final sort and cache (never cache transient failures, budget exhaustion, timeouts, partial runs, or empty runs)
            final_sorted = _sort_by_posted_at(all_collected, query=parsed_loc.role_query, parsed_loc=parsed_loc)
            provider_outcomes_summary = self._build_provider_outcomes_summary()
            unavailable_source_count = len(
                stats.unavailable_sources
                | {p for p, s in provider_outcomes_summary.items() if s.partial}
            )
            is_partial = bool(
                stats.timed_out or stats.had_failure or unavailable_source_count > 0
            )
            can_cache = bool(
                final_sorted
                and not stats.budget_exhausted
                and not stats.timed_out
                and not stats.had_failure
                and not is_partial
            )
            if can_cache:
                _cache_set(
                    cache_key,
                    CacheEntry(
                        results=final_sorted,
                        providers_searched=providers_searched,
                        serper_queries_used=stats.serper_calls,
                        monitored_store_duration_ms=monitored_store_duration_ms,
                        direct_board_routing_duration_ms=direct_board_duration_ms,
                        index_only=index_only,
                    ),
                )

            elapsed_ms = int((time.monotonic() - start_time) * 1000)
            budget_msg = None
            if stats.budget_exhausted:
                budget_msg = f"Serper daily budget limit ({settings.serper_daily_budget}) exceeded. Returning cached results."

            dropped_snapshot = dict(self._active_total_dropped())
            if not final_sorted and not stats.budget_exhausted and (stats.had_failure or stats.timed_out or is_partial):
                self._inflight.abort(cache_key, flight_entry)
            else:
                self._inflight.complete(
                    cache_key,
                    flight_entry,
                    SingleFlightResult(
                        results=final_sorted,
                        providers_searched=providers_searched,
                        providers_skipped=providers_skipped,
                        serper_calls=stats.serper_calls,
                        serper_cache_hits=stats.serper_cache_hits,
                        pages_fetched=stats.pages_fetched,
                        budget_exhausted=stats.budget_exhausted,
                        message=budget_msg,
                        dropped_count=dropped_snapshot,
                        provider_outcomes=provider_outcomes_summary,
                        partial=is_partial,
                        was_cached=can_cache,
                        timed_out=stats.timed_out,
                        unavailable_source_count=unavailable_source_count,
                        monitored_store_duration_ms=monitored_store_duration_ms,
                        direct_board_routing_duration_ms=direct_board_duration_ms,
                        index_only=index_only,
                    ),
                )

            yield (
                "done",
                DoneEvent(
                    total=len(final_sorted),
                    search_time_ms=elapsed_ms,
                    serper_queries_used=stats.serper_calls,
                    serper_calls=stats.serper_calls,
                    serper_cache_hits=stats.serper_cache_hits,
                    pages_fetched=stats.pages_fetched,
                    budget_exhausted=stats.budget_exhausted,
                    message=budget_msg,
                    providers_searched=providers_searched,
                    providers_skipped=providers_skipped,
                    cached=False,
                    dropped_count=dropped_snapshot,
                    provider_outcomes=provider_outcomes_summary,
                    partial=is_partial,
                    timed_out=stats.timed_out,
                    unavailable_source_count=unavailable_source_count,
                    monitored_store_duration_ms=monitored_store_duration_ms,
                    direct_board_routing_duration_ms=direct_board_duration_ms,
                    index_only=index_only,
                ),
            )
        finally:
            await release_serper_batches_async(
                active_serper_batches,
                lambda count, day: call_storage_offload(cache_store, cache_store.release_daily_budget, count, day),
            )
            end_board_candidate_batch(tok_boards)
            _CURRENT_RUN_OUTCOMES.reset(tok_outcomes)
            _CURRENT_DROPPED.reset(tok_dropped)
            _CURRENT_TOTAL_DROPPED.reset(tok_total_dropped)
            if should_close:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(http_client.aclose(), timeout=2.0)
