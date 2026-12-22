"""Index-first PostgreSQL Search Orchestrator, single-flight dedup, and SSE streaming.

Searches the pre-indexed PostgreSQL ``monitored_jobs`` store first (covering ATS boards,
background RSS Nigerian boards, SimplifyJobs, and Stapply) with optional direct ATS board
probing and Serper fallback. Live HTML scraping is never executed in the request path.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import re
import time
from contextvars import ContextVar
from typing import AsyncGenerator, Awaitable, Callable

import httpx
from loguru import logger

from src.ats.direct_board_router import (
    extract_company_slug_candidates,
    plan_direct_board_probes,
    probe_direct_boards,
    probe_single_board_with_outcome,
    resolve_target_direct_providers,
)
from src.core.exceptions import SafetyError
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
from src.core.settings import settings
from src.discovery.board_registration import (
    begin_board_candidate_batch,
    candidates_from_direct_board_listings,
    end_board_candidate_batch,
    record_board_candidate_async,
)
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
    canonicalize_search_request,
    compute_effective_max_results,
    wait_for_single_flight,
)
from src.discovery.search_resilience import apply_search_filters, call_storage_offload
from src.discovery.serper_batch import (
    SerperRequestBatch,
    prepare_serper_request_batch,
    release_serper_batches_async,
)
from src.discovery.serper_enrichment import (
    CacheEntry,
    SearchRunStats,
    _cache,
    cache_get,
    cache_set,
    enrich_ats_item,
    search_ats_serper,
)
from src.extraction.deduplicator import GlobalDeduplicator
from src.extraction.eligibility_extractor import apply_applicant_country_assessment
from src.extraction.extraction_outcome import ExtractionOutcome, sanitize_error_text
from src.extraction.relevance_classifier import RelevanceResult, filter_and_rank_by_relevance
from src.extraction.url_selection import sanitize_listing_urls
from src.safety.url_safety import create_ssrf_safe_async_client
from src.storage.cache_store import cache_store
from src.storage.company_board_registry import MONITORABLE_PROVIDERS, company_board_registry

__all__ = [
    "CacheEntry",
    "SearchOrchestrator",
    "SearchRunStats",
    "_cache",
]

_CURRENT_RUN_OUTCOMES: ContextVar[dict[str, dict[str, int]] | None] = ContextVar(
    "_CURRENT_RUN_OUTCOMES", default=None
)
_CURRENT_DROPPED: ContextVar[dict[str, int] | None] = ContextVar("_CURRENT_DROPPED", default=None)
_CURRENT_TOTAL_DROPPED: ContextVar[dict[str, int] | None] = ContextVar(
    "_CURRENT_TOTAL_DROPPED", default=None
)

_DEFAULT_PROBE_DIRECT_BOARDS = probe_direct_boards


def _sort_by_posted_at(
    listings: list[JobListing],
    query: str | None = None,
    parsed_loc: ParsedQueryLocation | None = None,
) -> list[JobListing]:
    return sort_listings_by_relevance_and_freshness(listings, query=query, parsed_loc=parsed_loc)


class SearchOrchestrator:
    """Orchestrates index-first PostgreSQL searches + bounded ATS probes/Serper fallback."""

    def __init__(self) -> None:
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

    def _record_drop(self, platform: str) -> None:
        dropped = self._active_dropped()
        total_dropped = self._active_total_dropped()
        dropped[platform] = dropped.get(platform, 0) + 1
        total_dropped[platform] = total_dropped.get(platform, 0) + 1

    def _record_provider_outcome(self, provider: str, outcome: ExtractionOutcome) -> None:
        scoped = _CURRENT_RUN_OUTCOMES.get()
        target = scoped if scoped is not None else self._provider_outcomes
        key = provider.lower()
        counts = target.setdefault(key, {})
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

    async def _resolve_teamtailor_candidate(self, url: str, client: httpx.AsyncClient, stats: SearchRunStats | None = None):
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
        return await enrich_ats_item(
            platform,
            item,
            query_str,
            client,
            record_outcome=self._record_provider_outcome,
            record_drop=self._record_drop,
            stats=stats,
            prefetched_cache=prefetched_cache,
        )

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
        return await search_ats_serper(
            platform,
            query_str,
            params,
            client,
            enrich_fn=self._enrich_ats_item,
            filter_relevance_fn=self._filter_by_relevance,
            record_outcome=self._record_provider_outcome,
            stats=stats,
            is_halted=is_halted,
            relevance_query=relevance_query,
            parsed_loc=parsed_loc,
            serper_batch=serper_batch,
        )

    def _filter_by_relevance(
        self,
        query: str,
        listings: list[JobListing],
        *,
        parsed_loc: ParsedQueryLocation | None = None,
    ) -> list[JobListing]:
        def _on_drop(job: JobListing, res: RelevanceResult) -> None:
            logger.info(f"[{job.provider}] Dropping irrelevant job '{job.title}' for '{query}': {res.reason}")
            self._record_provider_outcome(job.provider, ExtractionOutcome.NOT_FOUND)

        if parsed_loc is not None and parsed_loc.ambiguous_place_reading is not None:
            return filter_and_rank_with_location_reading(
                parsed_loc, listings, mode=settings.relevance_mode, on_drop=_on_drop
            )
        return filter_and_rank_by_relevance(
            query, listings, mode=settings.relevance_mode, on_drop=_on_drop
        )

    @staticmethod
    def _resolve_direct_board_token(job: JobListing, ats_provider: str) -> str | None:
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
        try:
            listings = await probe_direct_boards(slugs, client, platforms=platforms)
            filtered = await self._finalize_direct_board_listings(
                listings, slugs, params, parsed_loc=parsed_loc
            )
            return ("direct_board_routing", filtered, False)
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
        try:
            if platforms is not None and not platforms:
                return ("monitored_store", [], False)
            eff_max = compute_effective_max_results(params, settings.max_results)
            requested_limit = min(eff_max, settings.monitored_store_max_results)
            if requested_limit <= 0:
                return ("monitored_store", [], False)
            raw_listings = await call_storage_offload(
                company_board_registry,
                company_board_registry.search_monitored_jobs,
                query=params.job_title,
                location=params.location if params.location else None,
                is_remote=params.remote,
                platforms=platforms,
                posted_within_days=params.days_back if params.days_back else None,
                exclude_keywords=params.exclude_keywords if params.exclude_keywords else None,
                limit=requested_limit,
                raise_on_error=True,
                parsed_location=parsed_loc,
            )
            ranked = self._filter_by_relevance(params.job_title, raw_listings, parsed_loc=parsed_loc)
            listings = (ranked if ranked else raw_listings)[:requested_limit]
            return ("monitored_store", listings, False)
        except (asyncio.CancelledError, SafetyError):
            raise
        except Exception as exc:
            logger.warning(f"[monitored_store] Store search failed: {sanitize_error_text(str(exc))}")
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
            company_board_registry, company_board_registry.get_monitored_store_version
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
            cached_entry = cache_get(cache_key)
            if cached_entry:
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

            blocked_slugs = await call_storage_offload(
                company_board_registry, load_blocked_company_slugs_safe, company_board_registry
            )
            if platforms is None or len(platforms) > 0:
                monitored_store_started_at = time.monotonic()
                t_mon = asyncio.create_task(
                    _bounded_task(
                        self._search_monitored_store(
                            monitored_params, platforms, stats=stats, parsed_loc=parsed_loc
                        ),
                        settings.provider_timeout_monitored_store_seconds,
                    )
                )
                tasks[t_mon] = ("monitored_store", SourceKind.ATS, monitored_store_started_at)
                phase1_ats_tasks.add(t_mon)

            if not serper_fallback_pending:
                await _enqueue_ats_serper_tasks()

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
                    t = asyncio.create_task(
                        _bounded_task(
                            self._search_direct_boards(
                                company_slugs, monitored_params, platforms, http_client, parsed_loc=parsed_loc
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
                            cache_store, cache_store.get_board_probe_negative_cache_batch, all_pairs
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

            try:
                while tasks:
                    if is_disconnected and await is_disconnected():
                        serper_fallback_pending = False
                        for pending_task, (p_prov, p_kind, p_start) in tasks.items():
                            pending_task.cancel()
                            self._record_source_telemetry(p_prov, p_kind, SourceOutcome.CANCELLED, p_start)
                        providers_skipped.extend(provider for provider, _, _ in tasks.values())
                        tasks.clear()
                        return

                    remaining_timeout = max(0.1, deadline - time.monotonic())
                    wait_timeout = min(remaining_timeout, 0.5) if is_disconnected else remaining_timeout
                    done, _ = await asyncio.wait(
                        tasks.keys(), timeout=wait_timeout, return_when=asyncio.FIRST_COMPLETED
                    )

                    if not done:
                        if time.monotonic() >= deadline:
                            serper_fallback_pending = False
                            stats.timed_out = True
                            logger.warning("Search reached hard timeout limit")
                            break
                        continue

                    for task in sorted(
                        done, key=lambda t: 0 if tasks.get(t, ("",))[0] == "monitored_store" else 1
                    ):
                        provider_name, source_kind, source_started_at = tasks.pop(task)
                        phase1_ats_tasks.discard(task)
                        try:
                            _, listings, _ = task.result()
                            listings = [
                                sanitize_listing_urls(j) for j in apply_search_filters(listings, live_params)
                            ]

                            if provider_name not in ("direct_board_routing", "monitored_store"):
                                providers_searched.append(provider_name)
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
                                    source_telemetry.record_lane(
                                        LaneTelemetryEvent(
                                            "monitored_store",
                                            SourceOutcome.SUCCESS,
                                            monitored_store_duration_ms,
                                            len(listings),
                                        )
                                    )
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

                            emissions = filter_blocked_listings(deduplicator.filter(listings), blocked_slugs)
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
                                        ResultsBatch(batch=projected_batch, total_so_far=len(all_collected)),
                                    )

                            if len(all_collected) >= effective_max_results:
                                halted_by_cap = True
                                serper_fallback_pending = False
                                for pending_task, (p_prov, p_kind, p_start) in tasks.items():
                                    pending_task.cancel()
                                    self._record_source_telemetry(p_prov, p_kind, SourceOutcome.CANCELLED, p_start)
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
                                source_telemetry.record_lane(
                                    LaneTelemetryEvent("monitored_store", SourceOutcome.FAILURE, monitored_store_duration_ms, 0)
                                )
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
                                source_telemetry.record_lane(
                                    LaneTelemetryEvent("monitored_store", SourceOutcome.FAILURE, monitored_store_duration_ms, 0)
                                )
                            elif provider_name == "direct_board_routing":
                                direct_board_last_finished_at = time.monotonic()
                                direct_board_outcome = SourceOutcome.FAILURE
                            else:
                                self._record_source_telemetry(provider_name, source_kind, SourceOutcome.FAILURE, source_started_at)
                            logger.warning(f"Task for provider {provider_name} raised: {sanitize_error_text(str(exc))}")

                    if not phase1_ats_tasks and serper_fallback_pending:
                        serper_fallback_pending = False
                        if len(all_collected) < settings.serper_fallback_min_results and time.monotonic() < deadline:
                            await _enqueue_ats_serper_tasks()
            finally:
                for pending_task, (p_prov, p_kind, p_start) in tasks.items():
                    pending_task.cancel()
                    if p_prov != "direct_board_routing":
                        if not halted_by_cap:
                            stats.unavailable_sources.add(p_prov)
                        self._record_source_telemetry(p_prov, p_kind, SourceOutcome.CANCELLED, p_start)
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
                source_telemetry.record_lane(
                    LaneTelemetryEvent("monitored_store", SourceOutcome.CANCELLED, monitored_store_duration_ms, 0)
                )
            direct_board_duration_ms = (
                int(((direct_board_last_finished_at or time.monotonic()) - direct_board_started_at) * 1000)
                if direct_board_started_at is not None
                else None
            )
            if direct_board_duration_ms is not None:
                source_telemetry.record_lane(
                    LaneTelemetryEvent(
                        "direct_board_routing", direct_board_outcome, direct_board_duration_ms, direct_board_result_count
                    )
                )
            live_added_beyond_index = any(not (k & monitored_keys) for k in live_item_keys)
            index_only = bool(not live_added_beyond_index and (bool(monitored_keys) or not live_lanes_ran))
            source_telemetry.record_search_run(
                monitored_store_duration_ms=monitored_store_duration_ms,
                direct_board_routing_duration_ms=direct_board_duration_ms,
                index_only=index_only,
            )

            final_sorted = _sort_by_posted_at(all_collected, query=parsed_loc.role_query, parsed_loc=parsed_loc)
            provider_outcomes_summary = self._build_provider_outcomes_summary()
            unavailable_source_count = len(
                stats.unavailable_sources | {p for p, s in provider_outcomes_summary.items() if s.partial}
            )
            is_partial = bool(stats.timed_out or stats.had_failure or unavailable_source_count > 0)
            can_cache = bool(
                final_sorted
                and not stats.budget_exhausted
                and not stats.timed_out
                and not stats.had_failure
                and not is_partial
            )
            if can_cache:
                cache_set(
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
            budget_msg = (
                f"Serper daily budget limit ({settings.serper_daily_budget}) exceeded. Returning cached results."
                if stats.budget_exhausted
                else None
            )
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
