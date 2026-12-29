"""
Independent ATS Company-Board Monitor & Scheduler.

Regularly monitors registered employer boards without repeated user searches:
- Queries company boards due for polling.
- Calls provider-specific adapters (Greenhouse, Lever, Ashby) with bounded concurrency.
- Detects new and modified jobs using ETags, Last-Modified, and SHA256 content fingerprints.
- Pipes newly discovered jobs into the canonical cache store.
- Supports both background daemon execution and CLI one-shot execution.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from dataclasses import dataclass, field

import httpx
from loguru import logger

from src.core.clock import Clock, use_clock
from src.core.exceptions import SafetyError
from src.core.models import JobListing
from src.core.settings import settings
from src.discovery.search_resilience import call_storage_offload
from src.providers.board_adapters import BOARD_ADAPTERS, BoardCheckResult
from src.providers.contract import (
    FailureKind,
    ReconciliationPolicy,
    detect_id_drift,
    get_reconciliation_policy,
)
from src.safety.url_safety import create_ssrf_safe_async_client
from src.storage.cache_store import CacheStore
from src.storage.cache_store import cache_store as _default_cache_store
from src.storage.company_board_registry import (
    CompanyBoard,
    CompanyBoardRegistry,
    company_board_registry,
)


@dataclass
class BoardMonitorRunSummary:
    """Observable execution summary for one ``BoardMonitor.poll_due_boards`` pass."""

    boards_attempted: int = 0
    boards_succeeded: int = 0
    boards_failed: int = 0
    boards_timed_out: int = 0
    boards_deferred: int = 0
    budget_exhausted: bool = False
    duration_ms: int = 0
    failed_boards: list[str] = field(default_factory=list)


class BoardMonitor:
    """Orchestrates independent checking of registered company ATS boards."""

    def __init__(
        self,
        registry: CompanyBoardRegistry | None = None,
        cache: CacheStore | None = None,
        *,
        reconciliation_policy: ReconciliationPolicy | None = None,
        clock: Clock | None = None,
    ):
        self.registry = registry or company_board_registry
        self._cache_store = cache or _default_cache_store
        self.reconciliation_policy = reconciliation_policy
        self.clock = clock
        self.last_run_summary: BoardMonitorRunSummary | None = None

    def seed_curated_boards(self) -> list[CompanyBoard]:
        """Idempotently seed the verified direct employer board catalog."""
        from src.monitoring.employer_board_catalog import seed_verified_employer_boards

        return seed_verified_employer_boards(self.registry)

    async def check_single_board(
        self,
        board: CompanyBoard,
        client: httpx.AsyncClient,
        cache_store: CacheStore | None = None,
    ) -> BoardCheckResult:
        """Execute a check against one registered board and record the outcome."""
        adapter = BOARD_ADAPTERS.get(board.ats_provider)
        if not adapter:
            return BoardCheckResult(
                success=False,
                failure_kind=FailureKind.UNSUPPORTED_PROVIDER,
                error=f"No monitor adapter for ATS provider '{board.ats_provider}'",
            )

        try:
            known_dates = (
                await call_storage_offload(
                    self.registry, self.registry.get_known_publication_dates, board.id
                )
                if board.ats_provider == "greenhouse"
                else {}
            )
            needs_upfront_summaries = board.ats_provider in (
                "greenhouse",
                "smartrecruiters",
                "workable",
            )
            known_job_summaries = (
                await call_storage_offload(
                    self.registry, self.registry.get_monitored_job_summaries_for_board, board.id
                )
                if needs_upfront_summaries
                else None
            )
            known_detail_states = (
                await call_storage_offload(
                    self.registry, self.registry.get_monitored_job_detail_states, board.id
                )
                if board.ats_provider in ("smartrecruiters", "workable")
                else {}
            )
            with use_clock(self.clock):
                result = await adapter.check_board(
                    board,
                    client,
                    fetch_publication_dates=True,
                    known_publication_dates=known_dates,
                    known_job_summaries=known_job_summaries,
                    load_known_jobs_by_ids=self.registry.get_monitored_jobs_by_ids,
                    known_detail_states=known_detail_states,
                    registry=self.registry,
                    clock=self.clock,
                )
            if result.not_modified:
                # Board has not changed: update check timestamp and schedule next without reparsing
                await call_storage_offload(
                    self.registry,
                    self.registry.record_check_success,
                    board.id,
                    active_job_count=board.active_job_count,
                    content_fingerprint=result.content_fingerprint or board.content_fingerprint,
                    etag=result.etag,
                    last_modified=result.last_modified,
                    interval_seconds=settings.monitoring_board_interval_seconds,
                )
                logger.debug(f"[monitor] Board {board.ats_provider}:{board.board_token} unchanged (304/fingerprint)")
                return result

            target_cache = cache_store or self._cache_store
            if result.success:
                # Board updated with jobs: merge any richer pre-existing url_cache entries
                # without mirroring monitored ATS jobs back into url_cache.
                from src.extraction.url_normalizer import normalize_job_url

                existing_cached_map = await call_storage_offload(
                    target_cache,
                    target_cache.get_url_cache_batch,
                    [job.source_url for job in result.listings if job.source_url],
                )
                persisted_listings: list[JobListing] = []
                for job in result.listings:
                    norm_url = (
                        normalize_job_url(job.source_url, getattr(job, "provider", None))
                        or job.source_url
                    )
                    existing_cached = (
                        existing_cached_map.get(job.source_url)
                        or existing_cached_map.get(norm_url)
                    )
                    if existing_cached is not None:
                        job = CacheStore._merge_preserving_completeness(
                            job,
                            existing_cached,
                            preserve_omitted_optional_fields=True,
                        )
                    persisted_listings.append(job)

                if known_job_summaries is None and result.listings:
                    known_job_summaries = await call_storage_offload(
                        self.registry,
                        self.registry.get_monitored_job_summaries_for_board,
                        board.id,
                    )

                # Enforce per-board active job cap so mega non-tech boards never monopolize storage.
                max_per_board = max(0, int(settings.per_board_max_active_jobs))
                if max_per_board > 0 and len(persisted_listings) > max_per_board:
                    from src.extraction.category_classifier import is_tech_or_remote_signal

                    def _cap_rank(j: JobListing) -> tuple[int, float]:
                        sig = 1 if is_tech_or_remote_signal(j.title, location=j.location, work_model=j.work_model, department=j.department) else 0
                        ts = j.posted_at.timestamp() if j.posted_at else 0.0
                        return (sig, ts)

                    persisted_listings.sort(key=_cap_rank, reverse=True)
                    persisted_listings = persisted_listings[:max_per_board]

                if persisted_listings:
                    await call_storage_offload(
                        self.registry,
                        self.registry.upsert_monitored_jobs_batch,
                        persisted_listings,
                        board_id=board.id,
                        content_fingerprint=result.content_fingerprint,
                        refreshed_job_ids=result.refreshed_job_ids,
                        detail_states=result.detail_states,
                    )
                result.listings = persisted_listings

                drift_events = detect_id_drift(
                    known_job_summaries or {},
                    result.listings,
                    provider=board.ats_provider,
                    board_token=board.board_token,
                )
                if drift_events:
                    result.id_drift_events = drift_events
                    for ev in drift_events:
                        logger.warning(
                            f"[monitor] ID drift detected on {ev.provider}:{ev.board_token} "
                            f"({ev.canonical_url}): {ev.previous_job_id} -> {ev.current_job_id}"
                        )

                # Lifecycle policy: reconcile missing jobs via one central ReconciliationPolicy object.
                effective_policy = (
                    self.reconciliation_policy
                    or result.reconciliation_policy
                    or get_reconciliation_policy(board.ats_provider)
                )
                await call_storage_offload(
                    self.registry,
                    effective_policy.reconcile,
                    self.registry,
                    board.id,
                    result,
                    provider=board.ats_provider,
                    board_token=board.board_token,
                )

                active_job_ids = {j.id for j in result.listings}
                if result.present_job_ids:
                    active_job_ids |= set(result.present_job_ids)

                await call_storage_offload(
                    self.registry,
                    self.registry.record_check_success,
                    board.id,
                    active_job_count=len(active_job_ids),
                    content_fingerprint=result.content_fingerprint,
                    etag=result.etag,
                    last_modified=result.last_modified,
                    interval_seconds=settings.monitoring_board_interval_seconds,
                )
                logger.info(
                    f"[monitor] Board {board.ats_provider}:{board.board_token} checked: {len(active_job_ids)} active jobs ({len(result.listings)} upserted)"
                )
                return result

            # Check failed (e.g. 404, 500, network error)
            await call_storage_offload(
                self.registry,
                self.registry.record_check_failure,
                board.id,
                error=result.error or "Unknown failure",
                failure_kind=result.failure_kind.value if result.failure_kind else None,
            )
            return result
        except asyncio.CancelledError:
            raise
        except SafetyError:
            raise
        except Exception as exc:  # broad-except-ok: board-check boundary isolates per-board failure  # noqa: BLE001
            err_msg = str(exc)
            await call_storage_offload(
                self.registry,
                self.registry.record_check_failure,
                board.id,
                error=err_msg,
            )
            return BoardCheckResult(success=False, snapshot_complete=False, error=err_msg)

    async def poll_due_boards(
        self,
        max_boards: int | None = None,
        client: httpx.AsyncClient | None = None,
        cache_store: CacheStore | None = None,
        *,
        run_budget_seconds: float | None = None,
    ) -> list[JobListing]:
        """Fetch and check due boards concurrently with bounded semaphore and timeout limits."""
        started = time.monotonic()
        deadline = (started + float(run_budget_seconds)) if run_budget_seconds is not None else None
        summary = BoardMonitorRunSummary()
        self.last_run_summary = summary

        effective_limit = max_boards if max_boards is not None else settings.monitoring_batch_size
        target_cache = cache_store or self._cache_store
        due_boards = await call_storage_offload(
            self.registry, self.registry.get_due_monitoring_boards, limit=effective_limit
        )
        if not due_boards:
            if target_cache is not None and hasattr(target_cache, "prune_expired_url_cache"):
                await call_storage_offload(target_cache, target_cache.prune_expired_url_cache)
            summary.duration_ms = int((time.monotonic() - started) * 1000)
            return []

        logger.debug(f"[monitor] Found {len(due_boards)} boards due for check")
        http_client = client if client is not None else create_ssrf_safe_async_client(timeout=15.0)
        should_close = client is None

        sem = asyncio.Semaphore(settings.monitoring_concurrency_limit)
        per_board_timeout = max(0.05, float(settings.board_poll_timeout_seconds))
        collected_jobs: list[JobListing] = []

        def _record_failed_label(board: CompanyBoard) -> None:
            if len(summary.failed_boards) < 10:
                summary.failed_boards.append(f"{board.ats_provider}:{board.board_token}")

        async def _bounded_check(board: CompanyBoard):
            async with sem:
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining < min(10.0, per_board_timeout * 0.5):
                        summary.boards_deferred += 1
                        summary.budget_exhausted = True
                        return
                    eff_timeout = min(per_board_timeout, max(0.05, remaining))
                else:
                    eff_timeout = per_board_timeout

                summary.boards_attempted += 1
                try:
                    res = await asyncio.wait_for(
                        self.check_single_board(board, http_client, cache_store=cache_store),
                        timeout=eff_timeout,
                    )
                except asyncio.TimeoutError:
                    summary.boards_timed_out += 1
                    _record_failed_label(board)
                    timeout_msg = f"Board poll timed out after {eff_timeout:.2f}s"
                    logger.warning(
                        f"[monitor] {board.ats_provider}:{board.board_token} {timeout_msg}"
                    )
                    await call_storage_offload(
                        self.registry,
                        self.registry.record_check_failure,
                        board.id,
                        error=timeout_msg,
                        failure_kind=FailureKind.TIMEOUT.value,
                    )
                    return

                if res.success:
                    summary.boards_succeeded += 1
                    if not res.not_modified:
                        collected_jobs.extend(res.listings)
                else:
                    summary.boards_failed += 1
                    _record_failed_label(board)

        try:
            outcomes = await asyncio.gather(
                *(_bounded_check(board) for board in due_boards),
                return_exceptions=True,
            )
            for board, outcome in zip(due_boards, outcomes):
                if isinstance(outcome, (asyncio.CancelledError, SafetyError)):
                    raise outcome
                if isinstance(outcome, BaseException):
                    summary.boards_failed += 1
                    _record_failed_label(board)
                    logger.warning(
                        f"[monitor] Unexpected error polling {board.ats_provider}:{board.board_token}: {outcome}"
                    )
            if target_cache is not None and hasattr(target_cache, "prune_expired_url_cache"):
                await call_storage_offload(target_cache, target_cache.prune_expired_url_cache)
            return collected_jobs
        finally:
            summary.duration_ms = int((time.monotonic() - started) * 1000)
            if should_close:
                await http_client.aclose()

    async def run_loop(
        self,
        interval_seconds: int | None = None,
        interval: int | None = None,
        stop_event: asyncio.Event | None = None,
        holder_id: str | None = None,
    ) -> None:
        """Continuous polling daemon with graceful shutdown and PostgreSQL lease heartbeats."""
        poll_interval = interval_seconds or interval or settings.monitoring_interval_seconds
        actual_holder_id = holder_id or f"proc-{os.getpid()}-{int(time.time())}"
        logger.info(f"[monitor] Starting continuous monitoring loop (interval={poll_interval}s, holder={actual_holder_id})")

        # Try to acquire lease if not already acquired
        has_lease = self.registry.acquire_lease("board_monitor", actual_holder_id, ttl_seconds=max(60.0, poll_interval * 1.5))
        if not has_lease:
            logger.warning("[monitor] Could not acquire board_monitor lease. Another instance is active.")
            return

        async with create_ssrf_safe_async_client(timeout=20.0) as client:
            try:
                while True:
                    if stop_event and stop_event.is_set():
                        logger.info("[monitor] Stop event set. Exiting monitoring loop.")
                        break

                    # Renew lease heartbeat
                    self.registry.renew_lease("board_monitor", actual_holder_id, ttl_seconds=max(60.0, poll_interval * 1.5))

                    try:
                        jobs = await self.poll_due_boards(max_boards=settings.monitoring_batch_size, client=client)
                        if jobs:
                            logger.info(f"[monitor] Polling round completed with {len(jobs)} total jobs updated.")
                    except (asyncio.CancelledError, SafetyError):
                        raise
                    except Exception as exc:  # broad-except-ok: daemon polling loop isolates transient round errors  # noqa: BLE001
                        logger.error(f"[monitor] Error during polling round: {exc}")

                    # Sleep until next round with stop_event responsiveness and heartbeat
                    for sec in range(max(1, poll_interval)):
                        if stop_event and stop_event.is_set():
                            break
                        if sec > 0 and sec % 20 == 0:
                            self.registry.renew_lease("board_monitor", actual_holder_id, ttl_seconds=max(60.0, poll_interval * 1.5))
                        await asyncio.sleep(1.0)
            finally:
                self.registry.release_lease("board_monitor", actual_holder_id)
                logger.info(f"[monitor] Released board_monitor lease for {actual_holder_id}")


# ---------------------------------------------------------------------------
# CLI Command Runner
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Bottom Pot Independent ATS Board Monitor")
    parser.add_argument("--run-once", action="store_true", help="Run a single polling round and exit")
    parser.add_argument("--daemon", action="store_true", help="Run continuously in the background")
    parser.add_argument(
        "--seed-catalog",
        action="store_true",
        help="Idempotently register the verified direct employer board catalog",
    )
    parser.add_argument(
        "--preview-catalog",
        action="store_true",
        help="Read-only preview of catalogued direct employer boards",
    )
    parser.add_argument("--interval", type=int, default=300, help="Interval in seconds between polling rounds")
    parser.add_argument("--limit", type=int, default=25, help="Maximum boards to check per round")
    parser.add_argument(
        "--budget",
        type=float,
        default=900.0,
        help="Hard time budget in seconds for --run-once (default 900s)",
    )
    args = parser.parse_args()

    if args.preview_catalog:
        import json as _json

        from src.monitoring.employer_board_catalog import (
            CATALOG_ACTIVATION_COMMAND,
            preview_catalog_activation,
        )

        entries = preview_catalog_activation()
        print(
            _json.dumps(
                {
                    "catalogued_boards": len(entries),
                    "activation_command": CATALOG_ACTIVATION_COMMAND,
                    "boards": entries,
                },
                indent=2,
            )
        )
        return

    monitor = BoardMonitor()
    holder_id = f"cli-{os.getpid()}-{int(time.time())}"
    lease_ttl = max(120.0, float(args.budget) + 60.0) if args.run_once else max(60.0, args.interval * 1.5)
    if not monitor.registry.acquire_lease("board_monitor", holder_id, ttl_seconds=lease_ttl):
        logger.error("Another monitor instance is currently running with active lease. Exiting.")
        sys.exit(0)

    try:
        if args.seed_catalog:
            seeded = monitor.seed_curated_boards()
            logger.info(f"Seeded {len(seeded)} verified direct employer boards into registry.")
            if not args.run_once and not args.daemon:
                return
        if args.run_once:
            logger.info("Executing single monitoring check round...")
            jobs = asyncio.run(
                monitor.poll_due_boards(
                    max_boards=args.limit,
                    run_budget_seconds=args.budget,
                )
            )
            logger.info(
                f"Single check complete. Discovered/updated {len(jobs)} listings "
                f"(summary={monitor.last_run_summary})."
            )
        else:
            logger.info(f"Starting monitoring daemon (holder={holder_id})...")
            asyncio.run(monitor.run_loop(interval_seconds=args.interval, holder_id=holder_id))
    finally:
        monitor.registry.release_lease("board_monitor", holder_id)


if __name__ == "__main__":
    main()
