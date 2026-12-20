"""Background universal eligibility enricher isolated from board polling.

Implements:
- SHA-256 content-hash dedupe ($0 cache hit copy)
- Priority Queue (Tier 1 NG boards & remote tech -> Tier 2 global tech -> Tier 3 global non-tech)
- Fast Lane (<48h sync) vs Bulk Lane (>=48h, 50% off pricing)
- Single-job Gemini extraction (EEO stripped, thinkingBudget=0, thoughtsTokenCount==0)
- Quote + 60-char Negation Guard + Hard Publish Gate
- State machine (`raw -> hydrated -> in_batch -> published | retryable | dead_letter`) & 48h reaper
- 5-failure Fast Lane 503 circuit breaker
- Fail-closed $8.00/mo hard cap & ~$0.26/day throttle budget lock
- Neon Free Tier slim SELECT & bounded retention pruning
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
from loguru import logger

from src.api.push_indexing import notify_job_urls
from src.api.seo_pages import canonical_job_url_for_fields
from src.core.models import JobListing
from src.core.settings import settings
from src.extraction.llm_eligibility import (
    GeminiRateLimited,
    GeminiTransientError,
    ThinkingBudgetViolationError,
    apply_single_job_facts,
    classify_single,
    content_hash_for_job,
    fingerprint_for_job,
    is_candidate,
    passes_hard_publish_gate,
    strip_eeo_boilerplate,
    verify_single_job_extraction,
)
from src.storage import eligibility_llm_store as store
from src.storage.eligibility_budget import (
    BudgetExhaustedError,
    compute_usage_microusd,
    ensure_budget_tables,
    estimate_single_job_microusd,
    get_spend_summary,
    reap_expired_reservations,
    reconcile_budget,
    release_reservation,
    reserve_budget,
)
from src.storage.eligibility_state_machine import (
    FastLaneCircuitBreaker,
    classify_priority_tier,
    ensure_state_tables,
    reap_stale_batches,
    select_enrichment_lane,
    transition_job_state,
)
from src.storage.neon_retention import prune_neon_storage
from src.storage.registry_schema import deserialize_monitored_job, serialize_slim_canonical_json

# Slim SELECT: omits heavy `requirements` blob to minimize Neon Free Tier egress & memory.
# Priority-first SQL order ensures Free Tier / daily budget always enriches Nigerian boards
# and Remote roles before non-remote local listings.
_CANDIDATE_SQL = (
    "SELECT job_id, description, canonical_json, first_discovered_at, last_checked_at "
    "FROM monitored_jobs WHERE status = 'active' AND description IS NOT NULL AND length(description) >= 200 "
    "AND canonical_json IS NOT NULL AND canonical_json NOT LIKE '%llm_checked_fp%' "
    "AND ("
    "canonical_json NOT LIKE '%\"eligibility\"%' "
    "OR canonical_json LIKE '%\"classification\":\"unknown\"%' "
    "OR canonical_json NOT LIKE '%\"classification\":%'"
    ") "
    "AND NOT EXISTS ("
    "SELECT 1 FROM enrichment_job_states e WHERE e.job_id = monitored_jobs.job_id AND e.state = 'dead_letter'"
    ") "
    "ORDER BY "
    "CASE "
    "WHEN LOWER(COALESCE(ats_provider, '')) IN ('jobberman', 'myjobmag', 'hotnigerianjobs', 'ngcareers') THEN 0 "
    "WHEN LOWER(COALESCE(work_model, '')) = 'remote' OR LOWER(COALESCE(location, '')) LIKE '%remote%' THEN 1 "
    "WHEN LOWER(COALESCE(work_model, '')) = 'hybrid' THEN 2 "
    "ELSE 3 "
    "END ASC, "
    "first_discovered_at DESC LIMIT ?"
)


def _resolve_model_pool() -> list[str]:
    """Return ordered unique Gemini Flash-Lite models for primary + fallback rotation."""
    models: list[str] = []
    primary = (settings.gemini_model or "").strip()
    if primary:
        models.append(primary)
    for raw in (settings.gemini_fallback_models or "").split(","):
        clean = raw.strip()
        if clean and clean not in models:
            models.append(clean)
    return models or ["gemini-3.5-flash-lite"]


def _prepare_and_load_candidates(
    registry: Any, limit: int
) -> tuple[list[tuple[str, JobListing]], dict[str, int], dict[str, int], dict[str, Any]]:
    """Run startup maintenance (48h reaper, reservation reaper, Neon pruning) and load candidates."""
    out: list[tuple[str, JobListing]] = []
    with registry._get_connection() as conn:
        store.ensure_table(conn)
        ensure_budget_tables(conn)
        ensure_state_tables(conn)
        reap_expired_reservations(conn)
        reaped = reap_stale_batches(
            conn, stale_after_seconds=float(settings.gemini_batch_stale_hours) * 3600.0
        )
        pruned = prune_neon_storage(
            conn,
            unseen_days=settings.neon_unseen_job_retention_days,
            rss_ttl_days=settings.neon_rss_ttl_days,
        )
        spend = get_spend_summary(conn)
        rows = conn.execute(_CANDIDATE_SQL, (limit,)).fetchall()

    for jid, desc, cj, first_ts, checked_ts in rows:
        try:
            job = deserialize_monitored_job(
                cj,
                description=desc,
                requirements=None,
                first_discovered_at=first_ts,
                last_checked_at=checked_ts,
            )
        except (ValueError, TypeError):
            continue
        if is_candidate(job):
            out.append((str(jid), job))
    return out, reaped, pruned, spend


def _cached_lookup(registry: Any, keys: list[str]) -> dict[str, dict[str, Any]]:
    with registry._get_connection() as conn:
        return store.get_many(conn, keys)


def _reserve_call_budget(registry: Any, est_microusd: int) -> str:
    with registry._get_connection() as conn:
        return reserve_budget(conn, estimated_microusd=est_microusd)


def _reconcile_call_budget(
    registry: Any,
    reservation_id: str,
    actual_microusd: int,
    in_tok: int,
    out_tok: int,
    thoughts_tok: int = 0,
) -> None:
    with registry._get_connection() as conn:
        reconcile_budget(
            conn,
            reservation_id,
            actual_microusd=actual_microusd,
            input_tokens=in_tok,
            output_tokens=out_tok,
            thoughts_tokens=thoughts_tok,
        )


def _release_call_budget(registry: Any, reservation_id: str) -> None:
    with registry._get_connection() as conn:
        release_reservation(conn, reservation_id)


def _persist_results(
    registry: Any,
    updated: list[tuple[str, JobListing, str, str, int, str]],
    cache_rows: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Persist cache rows, updated monitored_jobs, and state transitions in one transaction."""
    with registry._get_connection() as conn:
        if cache_rows:
            store.put_many(conn, cache_rows)
        for jid, job, content_hash, lane, tier, target_state in updated:
            if target_state == "dead_letter":
                conn.execute(
                    "UPDATE monitored_jobs SET canonical_json = ?, status = 'rejected' WHERE job_id = ?",
                    (serialize_slim_canonical_json(job), jid),
                )
            else:
                conn.execute(
                    "UPDATE monitored_jobs SET canonical_json = ?, work_model = COALESCE(?, work_model), "
                    "employment_type = COALESCE(?, employment_type) WHERE job_id = ?",
                    (serialize_slim_canonical_json(job), job.work_model, job.employment_type, jid),
                )
            transition_job_state(
                conn,
                jid,
                "hydrated",
                content_hash=content_hash,
                lane=lane,
                priority_tier=tier,
            )
            transition_job_state(
                conn,
                jid,
                target_state,
                content_hash=content_hash,
                lane=lane,
                priority_tier=tier,
            )
        if updated:
            conn.execute("UPDATE registry_meta SET value = value + 1 WHERE key = 'store_version'")
        conn.commit()
        return get_spend_summary(conn)


async def run_enrichment(
    registry: Any,
    *,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    stats: dict[str, Any] = {
        "candidates": 0,
        "cache_applied": 0,
        "llm_calls": 0,
        "resolved": 0,
        "unstated": 0,
        "publish_gate_rejected": 0,
        "rate_limited": False,
        "budget_exhausted": False,
        "circuit_open": False,
        "thinking_violation": False,
        "model": settings.gemini_model,
    }
    pool_limit = max(25, min(250, settings.gemini_max_calls_per_run * 4))
    candidates, reaped, pruned, initial_spend = await asyncio.to_thread(
        _prepare_and_load_candidates, registry, pool_limit
    )
    stats["candidates"] = len(candidates)
    stats["reaped"] = reaped
    stats["pruned"] = pruned
    stats["month_spent_usd"] = initial_spend["month_spent_usd"]
    stats["day_spent_usd"] = initial_spend["day_spent_usd"]
    stats["month_cap_usd"] = initial_spend["month_cap_usd"]

    # Always fire URL_DELETED for rows pruned at startup, even when candidate queue is empty.
    pruned_deleted_urls = list((pruned or {}).get("deleted_urls") or [])
    if pruned_deleted_urls:
        try:
            stats["push_indexing_deleted"] = await notify_job_urls(
                pruned_deleted_urls, action="URL_DELETED"
            )
        except httpx.HTTPError as exc:
            logger.warning(f"[llm-elig] push indexing delete notify failed: {type(exc).__name__}")

    if not candidates:
        stats["jobs_updated"] = 0
        stats["duration_ms"] = int((time.monotonic() - started) * 1000)
        return stats

    hashes = {jid: content_hash_for_job(job) for jid, job in candidates}
    legacy_fps = {jid: fingerprint_for_job(job) for jid, job in candidates}
    lookup_keys = sorted(set(hashes.values()) | set(legacy_fps.values()))
    cached = await asyncio.to_thread(_cached_lookup, registry, lookup_keys)

    updated: list[tuple[str, JobListing, str, str, int, str]] = []
    cache_rows: dict[str, dict[str, Any]] = {}
    todo: list[tuple[str, JobListing, str, str, int]] = []

    for jid, job in candidates:
        chash = hashes[jid]
        fp = legacy_fps[jid]
        lane = select_enrichment_lane(job)
        tier = classify_priority_tier(job)
        facts = cached.get(chash) or cached.get(fp)
        if facts is not None:
            gate_ok, _ = passes_hard_publish_gate(job, facts)
            job.eligibility = apply_single_job_facts(job, facts, chash)
            target_state = "published" if gate_ok else "dead_letter"
            if not gate_ok:
                stats["publish_gate_rejected"] += 1
            updated.append((jid, job, chash, lane, tier, target_state))
            stats["cache_applied"] += 1
        else:
            todo.append((jid, job, chash, lane, tier))

    # Priority Queue order: Tier 1 (NG + remote tech) -> Tier 2 (global tech) -> Tier 3 (non-tech), Fast Lane first.
    todo.sort(key=lambda item: (item[4], 0 if item[3] == "fast" else 1))

    # Deduplicate net-new jobs in-batch by SHA-256 content_hash ($0 on duplicates!)
    first_by_hash: dict[str, tuple[str, JobListing, str, str, int]] = {}
    for item in todo:
        first_by_hash.setdefault(item[2], item)
    unique = list(first_by_hash.values())

    free_mode = bool(settings.gemini_free_tier_mode)
    effective_max_calls = (
        settings.gemini_free_max_calls_per_run if free_mode else settings.gemini_max_calls_per_run
    )
    effective_interval = (
        settings.gemini_free_call_interval_seconds if free_mode else settings.gemini_call_interval_seconds
    )
    effective_run_budget = max(settings.gemini_run_budget_seconds, 360.0) if free_mode else settings.gemini_run_budget_seconds
    model_pool = _resolve_model_pool()
    model_idx = 0
    models_used: dict[str, int] = {}

    breaker = FastLaneCircuitBreaker(failure_threshold=settings.gemini_fast_lane_circuit_threshold)

    if settings.gemini_api_key and unique:
        client_kwargs: dict[str, Any] = {}
        if http_transport is not None:
            client_kwargs["transport"] = http_transport
        async with httpx.AsyncClient(**client_kwargs) as client:
            for call_no, (jid, job, chash, lane, _tier) in enumerate(unique):
                if call_no >= effective_max_calls:
                    break
                if time.monotonic() - started > effective_run_budget:
                    break
                if breaker.is_open:
                    stats["circuit_open"] = True
                    break
                if model_idx >= len(model_pool):
                    stats["rate_limited"] = True
                    break
                if call_no and http_transport is None:
                    await asyncio.sleep(effective_interval)

                clean_len = len(strip_eeo_boilerplate(job.description or ""))
                # Synchronous :generateContent calls always bill at Fast Lane (1.0x) rates, never 50% Batch discount.
                est_microusd = (
                    0
                    if free_mode
                    else estimate_single_job_microusd(
                        input_chars=clean_len, lane="fast", model=model_pool[model_idx]
                    )
                )
                res_id: str | None = None
                if not free_mode:
                    try:
                        res_id = await asyncio.to_thread(_reserve_call_budget, registry, est_microusd)
                    except BudgetExhaustedError as exc:
                        logger.info(f"[llm-elig] Budget lock halted enrichment: {exc}")
                        stats["budget_exhausted"] = True
                        break

                result = None
                exhausted_all_models = False
                used_model = model_pool[model_idx]
                thinking_usage: dict[str, int] | None = None
                while model_idx < len(model_pool):
                    used_model = model_pool[model_idx]
                    try:
                        result = await classify_single(client, job, model=used_model)
                        break
                    except GeminiRateLimited:
                        logger.info(f"[llm-elig] 429 on {used_model}; rotating fallback model")
                        model_idx += 1
                        if model_idx >= len(model_pool):
                            exhausted_all_models = True
                            break
                        continue
                    except GeminiTransientError as exc:
                        logger.warning(f"[llm-elig] {exc} on {used_model}")
                        if breaker.record_503_failure():
                            stats["circuit_open"] = True
                            break
                        if model_idx + 1 < len(model_pool):
                            model_idx += 1
                            continue
                        break
                    except ThinkingBudgetViolationError as exc:
                        logger.error(f"[llm-elig] Thinking budget invariant violated: {exc}")
                        thinking_usage = getattr(exc, "usage", None) or None
                        stats["thinking_violation"] = True
                        break
                    except httpx.HTTPError as exc:
                        logger.warning(f"[llm-elig] Gemini transport error: {type(exc).__name__}")
                        break

                if exhausted_all_models:
                    if res_id:
                        await asyncio.to_thread(_release_call_budget, registry, res_id)
                    stats["rate_limited"] = True
                    break

                if stats.get("thinking_violation"):
                    # Already-billed HTTP 200: reconcile actual spend & record non-zero thoughts tokens
                    if res_id:
                        in_t = int((thinking_usage or {}).get("promptTokenCount") or 0)
                        out_t = int((thinking_usage or {}).get("candidatesTokenCount") or 0)
                        th_t = int((thinking_usage or {}).get("thoughtsTokenCount") or 0)
                        actual_tv = compute_usage_microusd(
                            input_tokens=in_t,
                            output_tokens=out_t + th_t,
                            lane="fast",
                            model=used_model,
                        ) or est_microusd
                        await asyncio.to_thread(
                            _reconcile_call_budget,
                            registry,
                            res_id,
                            actual_tv,
                            in_t,
                            out_t,
                            th_t,
                        )
                    break

                if stats.get("circuit_open"):
                    if res_id:
                        await asyncio.to_thread(_release_call_budget, registry, res_id)
                    break

                if result is None:
                    if res_id:
                        await asyncio.to_thread(_release_call_budget, registry, res_id)
                    continue

                raw_answer, usage = result
                breaker.record_success()
                if res_id:
                    actual_microusd = compute_usage_microusd(
                        input_tokens=usage["promptTokenCount"],
                        output_tokens=usage["candidatesTokenCount"],
                        lane="fast",
                        model=used_model,
                    ) or est_microusd
                    await asyncio.to_thread(
                        _reconcile_call_budget,
                        registry,
                        res_id,
                        actual_microusd,
                        usage["promptTokenCount"],
                        usage["candidatesTokenCount"],
                        usage.get("thoughtsTokenCount", 0),
                    )
                stats["llm_calls"] += 1
                models_used[used_model] = models_used.get(used_model, 0) + 1
                verified = verify_single_job_extraction(raw_answer, job)
                cache_rows[chash] = verified
                cache_rows[legacy_fps[jid]] = verified

        for jid, job, chash, lane, tier in todo:
            facts = cache_rows.get(chash)
            if facts is None:
                continue
            gate_ok, _ = passes_hard_publish_gate(job, facts)
            job.eligibility = apply_single_job_facts(job, facts, chash)
            target_state = "published" if gate_ok else "dead_letter"
            if not gate_ok:
                stats["publish_gate_rejected"] += 1
            updated.append((jid, job, chash, lane, tier, target_state))

    stats["free_tier_mode"] = free_mode
    stats["models_used"] = models_used

    seen_unique_hashes = {chash for _, _, chash, _, _ in unique if chash in cache_rows}
    for chash in seen_unique_hashes:
        facts = cache_rows[chash]
        stats["resolved" if facts.get("scope") != "unstated" else "unstated"] += 1

    final_spend = await asyncio.to_thread(_persist_results, registry, updated, cache_rows)

    # Push Indexing trigger for newly published jobs (no-ops cleanly when credentials are unset)
    published_urls = [
        canonical_job_url_for_fields(jid, job.company_slug or job.company, job.title)
        for jid, job, _chash, _lane, _tier, target_state in updated
        if target_state == "published"
    ]
    if published_urls:
        try:
            idx_res = await notify_job_urls(published_urls, action="URL_UPDATED")
            stats["push_indexing"] = idx_res
        except httpx.HTTPError as exc:
            logger.warning(f"[llm-elig] push indexing notify failed: {type(exc).__name__}")

    stats["month_spent_usd"] = final_spend["month_spent_usd"]
    stats["day_spent_usd"] = final_spend["day_spent_usd"]
    stats["jobs_updated"] = len(updated)
    stats["duration_ms"] = int((time.monotonic() - started) * 1000)
    return stats


def main() -> None:
    """CLI entrypoint for GitHub Actions direct Neon execution (no Vercel 300s timeout)."""
    import argparse
    import json
    import os
    import secrets

    from src.safety.db_safety import cli_operational_runtime
    from src.storage.company_board_registry import CompanyBoardRegistry

    parser = argparse.ArgumentParser(description="Bottom Pot Universal Eligibility Enricher")
    parser.add_argument("--max-runs", type=int, default=6, help="Sequential enrichment batches per run")
    parser.add_argument(
        "--allow-operational-db",
        action="store_true",
        help="Explicitly authorize opening operational SQLite outside test contexts.",
    )
    args = parser.parse_args()

    with cli_operational_runtime(
        "src.monitoring.eligibility_enricher:main",
        allow_operational_db=args.allow_operational_db,
    ):
        registry = CompanyBoardRegistry()
        holder_id = f"gh-enrich-{os.getpid()}-{secrets.token_hex(4)}"
        if not registry.acquire_lease("eligibility_enricher", holder_id, ttl_seconds=600.0):
            print(json.dumps({"ok": True, "skipped": "lease_busy"}))
            return
        try:
            runs = []
            for _ in range(max(1, args.max_runs)):
                res = asyncio.run(run_enrichment(registry))
                runs.append(res)
                if (
                    res.get("skipped")
                    or res.get("rate_limited")
                    or res.get("budget_exhausted")
                    or res.get("circuit_open")
                    or res.get("thinking_violation")
                    or int(res.get("candidates") or 0) == 0
                    or int(res.get("llm_calls") or 0) == 0
                ):
                    break
            print(json.dumps({"ok": True, "runs": len(runs), "summary": runs[-1] if runs else {}}, default=str))
        finally:
            registry.release_lease("eligibility_enricher", holder_id)


if __name__ == "__main__":
    main()
