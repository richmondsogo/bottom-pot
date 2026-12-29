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
    GeminiAuthError,
    GeminiRateLimited,
    GeminiTransientError,
    ThinkingBudgetViolationError,
    apply_single_job_facts,
    classify_single,
    classify_universal_batch,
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

# Priority-first SQL order (Bug #13 fix):
# 0 = global single-GET / tech ATS boards missing eligibility, work_model, or disclosed salary
# 1 = other full-description non-Nigerian-RSS sources
# 2 = Nigerian RSS feeds ONLY when work_model or salary is missing (since NG eligibility is read-time default)
_CANDIDATE_SQL = (
    "SELECT job_id, description, canonical_json, first_discovered_at, last_checked_at, "
    "ats_provider, company_slug, company_name, title, location, work_model, employment_type, "
    "salary, posted_at, source_url, apply_url, confidence_score, category, seniority "
    "FROM monitored_jobs WHERE status = 'active' AND description IS NOT NULL AND length(description) >= 200 "
    "AND description NOT LIKE 'Sponsorship metadata:%' "
    "AND COALESCE(detail_status, 'hydrated') = 'hydrated' "
    "AND canonical_json IS NOT NULL AND canonical_json NOT LIKE '%llm_checked_fp%' "
    "AND ("
    "  (LOWER(COALESCE(ats_provider, '')) NOT IN ('jobberman', 'myjobmag', 'hotnigerianjobs', 'ngcareers') "
    "   AND (canonical_json NOT LIKE '%\"eligibility\"%' "
    "        OR canonical_json LIKE '%\"classification\":\"unknown\"%' "
    "        OR canonical_json NOT LIKE '%\"classification\":%' "
    "        OR work_model IS NULL OR LOWER(work_model) IN ('', 'unknown') "
    "        OR canonical_json LIKE '%\"work_model_source\":\"location_inferred\"%' "
    "        OR (salary IS NULL AND description ~* '(\\$|£|€|₦|\\bUSD\\b|\\bGBP\\b|\\bEUR\\b|\\bNGN\\b|salary|compensation)'))) "
    "  OR (LOWER(COALESCE(ats_provider, '')) IN ('jobberman', 'myjobmag', 'hotnigerianjobs', 'ngcareers') "
    "      AND (work_model IS NULL OR LOWER(work_model) IN ('', 'unknown') "
    "           OR (salary IS NULL AND description ~* '(₦|\\bNGN\\b|\\$|salary|remuneration|pay)'))) "
    ") "
    "AND NOT EXISTS ("
    "SELECT 1 FROM enrichment_job_states e WHERE e.job_id = monitored_jobs.job_id AND e.state = 'dead_letter'"
    ") "
    "ORDER BY "
    "CASE WHEN canonical_json NOT LIKE '%\"eligibility\"%' "
    "OR canonical_json LIKE '%\"classification\":\"unknown\"%' "
    "OR canonical_json NOT LIKE '%\"classification\":%' THEN 0 ELSE 1 END ASC, "
    "CASE "
    "WHEN LOWER(COALESCE(ats_provider, '')) IN ('ashby', 'greenhouse', 'lever', 'recruitee', 'pinpointhq', 'teamtailor', 'workable', 'simplifyjobs', 'stapply', 'himalayas') THEN 0 "
    "WHEN LOWER(COALESCE(ats_provider, '')) NOT IN ('jobberman', 'myjobmag', 'hotnigerianjobs', 'ngcareers') THEN 1 "
    "ELSE 2 "
    "END ASC, "
    "CASE WHEN LOWER(COALESCE(work_model, '')) = 'remote' OR LOWER(COALESCE(location, '')) LIKE '%remote%' THEN 0 ELSE 1 END ASC, "
    "first_discovered_at DESC LIMIT ?"
)

_UNKNOWN_ONLY_CANDIDATE_SQL = _CANDIDATE_SQL.replace(
    "AND NOT EXISTS (",
    "AND (canonical_json NOT LIKE '%\"eligibility\"%' "
    "OR canonical_json LIKE '%\"classification\":\"unknown\"%' "
    "OR canonical_json NOT LIKE '%\"classification\":%' "
    "OR canonical_json ~* '\"classification\"\\s*:\\s*\"unknown\"') "
    "AND NOT EXISTS (",
    1,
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
    registry: Any, limit: int, *, only_unknown_eligibility: bool = False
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
        sql = _UNKNOWN_ONLY_CANDIDATE_SQL if only_unknown_eligibility else _CANDIDATE_SQL
        rows = conn.execute(sql, (limit,)).fetchall()

    for row in rows:
        jid, desc, cj, first_ts, checked_ts = row[:5]
        try:
            job = deserialize_monitored_job(
                cj,
                description=desc,
                requirements=None,
                first_discovered_at=first_ts,
                last_checked_at=checked_ts,
                job_id=jid,
                ats_provider=row[5],
                company_slug=row[6],
                company_name=row[7],
                title=row[8],
                location=row[9],
                work_model=row[10],
                employment_type=row[11],
                salary=row[12],
                posted_at=row[13],
                source_url=row[14],
                apply_url=row[15],
                confidence_score=row[16],
                category=row[17],
                seniority=row[18],
            )
        except (ValueError, TypeError):
            continue
        if only_unknown_eligibility:
            elig_cls = (job.eligibility.classification if job.eligibility else None) or "unknown"
            if elig_cls != "unknown":
                continue
        needs_field_fill = (
            not (job.work_model and job.work_model not in ("", "unknown"))
            or job.work_model_source == "location_inferred"
            or job.salary is None
        )
        if is_candidate(job) or (needs_field_fill and len((job.description or "").strip()) >= 200):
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
            salary_sql: str | None = None
            if job.salary is not None:
                salary_sql = (
                    job.salary.model_dump_json(exclude_none=True)
                    if hasattr(job.salary, "model_dump_json")
                    else str(job.salary)
                )
            if target_state == "dead_letter":
                conn.execute(
                    "UPDATE monitored_jobs SET canonical_json = ?, status = 'rejected' WHERE job_id = ?",
                    (serialize_slim_canonical_json(job), jid),
                )
            else:
                # Bug #13 fix: persist salary, work_model, employment_type, category, and seniority!
                conn.execute(
                    "UPDATE monitored_jobs SET canonical_json = ?, "
                    "work_model = COALESCE(?, work_model), "
                    "employment_type = COALESCE(?, employment_type), "
                    "salary = COALESCE(?, salary), "
                    "category = COALESCE(?, category), "
                    "seniority = COALESCE(?, seniority) "
                    "WHERE job_id = ?",
                    (
                        serialize_slim_canonical_json(job),
                        job.work_model,
                        job.employment_type,
                        salary_sql,
                        job.category,
                        job.seniority,
                        jid,
                    ),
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
    only_unknown_eligibility: bool = False,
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
        "auth_error": False,
        "budget_exhausted": False,
        "circuit_open": False,
        "thinking_violation": False,
        "model": settings.gemini_model,
    }
    pool_limit = max(25, min(250, settings.gemini_max_calls_per_run * 4))
    candidates, reaped, pruned, initial_spend = await asyncio.to_thread(
        _prepare_and_load_candidates,
        registry,
        pool_limit,
        only_unknown_eligibility=only_unknown_eligibility,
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
    effective_run_budget = max(settings.gemini_run_budget_seconds, 480.0) if free_mode else settings.gemini_run_budget_seconds
    model_pool = _resolve_model_pool()
    model_idx = 0
    models_used: dict[str, int] = {}

    breaker = FastLaneCircuitBreaker(failure_threshold=settings.gemini_fast_lane_circuit_threshold)

    if settings.gemini_api_key and unique:
        batch_size = max(1, min(8, int(settings.gemini_batch_size or 5)))
        client_kwargs: dict[str, Any] = {}
        if http_transport is not None:
            client_kwargs["transport"] = http_transport
        async with httpx.AsyncClient(**client_kwargs) as client:
            # Batch compact slices (default 5/call) so free-tier RPM/RPD covers 5x more jobs at $0.
            chunks = [unique[i : i + batch_size] for i in range(0, len(unique), batch_size)]
            for call_no, chunk in enumerate(chunks):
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

                if len(chunk) == 1:
                    jid, job, chash, lane, _tier = chunk[0]
                    clean_len = len(strip_eeo_boilerplate(job.description or ""))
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
                    transient_retried = False
                    while model_idx < len(model_pool):
                        used_model = model_pool[model_idx]
                        try:
                            result = await classify_single(client, job, model=used_model)
                            break
                        except GeminiAuthError as exc:
                            logger.error(f"[llm-elig] Halting enrichment on auth failure: {exc}")
                            stats["auth_error"] = True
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
                            if not transient_retried:
                                transient_retried = True
                                if http_transport is None:
                                    await asyncio.sleep(8.0)
                                if model_idx + 1 < len(model_pool):
                                    model_idx += 1
                                continue
                            break
                        except ThinkingBudgetViolationError as exc:
                            logger.error(f"[llm-elig] Thinking budget invariant violated: {exc}")
                            thinking_usage = getattr(exc, "usage", None) or None
                            stats["thinking_violation"] = True
                            break
                        except httpx.ReadTimeout:
                            logger.warning(f"[llm-elig] Gemini ReadTimeout on {used_model}")
                            if not transient_retried:
                                transient_retried = True
                                if http_transport is None:
                                    await asyncio.sleep(8.0)
                                continue
                            break
                        except httpx.HTTPError as exc:
                            logger.warning(f"[llm-elig] Gemini transport error: {type(exc).__name__}")
                            break

                    if stats.get("auth_error"):
                        if res_id:
                            await asyncio.to_thread(_release_call_budget, registry, res_id)
                        break
                    if exhausted_all_models:
                        if res_id:
                            await asyncio.to_thread(_release_call_budget, registry, res_id)
                        stats["rate_limited"] = True
                        break
                    if stats.get("thinking_violation"):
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
                                _reconcile_call_budget, registry, res_id, actual_tv, in_t, out_t, th_t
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
                    if raw_answer.get("likely_country_lock"):
                        verified["likely_country_lock"] = str(raw_answer["likely_country_lock"]).strip().upper()
                    cache_rows[chash] = verified
                    cache_rows[legacy_fps[jid]] = verified
                else:
                    total_chars = sum(len(strip_eeo_boilerplate(j.description or "")[:2200]) for _, j, _, _, _ in chunk)
                    est_microusd = (
                        0
                        if free_mode
                        else estimate_single_job_microusd(
                            input_chars=total_chars, lane="fast", model=model_pool[model_idx]
                        )
                    )
                    res_id = None
                    if not free_mode:
                        try:
                            res_id = await asyncio.to_thread(_reserve_call_budget, registry, est_microusd)
                        except BudgetExhaustedError as exc:
                            logger.info(f"[llm-elig] Budget lock halted enrichment: {exc}")
                            stats["budget_exhausted"] = True
                            break
                    batch_map: dict[str, dict[str, Any]] = {}
                    usage = {"promptTokenCount": 0, "candidatesTokenCount": 0, "thoughtsTokenCount": 0}
                    exhausted_all_models = False
                    used_model = model_pool[model_idx]
                    thinking_usage: dict[str, int] | None = None
                    transient_retried = False
                    while model_idx < len(model_pool):
                        used_model = model_pool[model_idx]
                        try:
                            batch_map, usage = await classify_universal_batch(
                                client, [(j_id, j_obj) for j_id, j_obj, _, _, _ in chunk], model=used_model
                            )
                            break
                        except GeminiAuthError as exc:
                            logger.error(f"[llm-elig] Halting enrichment on batch auth failure: {exc}")
                            stats["auth_error"] = True
                            break
                        except GeminiRateLimited:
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
                            if not transient_retried:
                                transient_retried = True
                                if http_transport is None:
                                    await asyncio.sleep(8.0)
                                if model_idx + 1 < len(model_pool):
                                    model_idx += 1
                                continue
                            break
                        except ThinkingBudgetViolationError as exc:
                            logger.error(f"[llm-elig] Thinking budget invariant violated in batch: {exc}")
                            thinking_usage = getattr(exc, "usage", None) or None
                            stats["thinking_violation"] = True
                            break
                        except httpx.ReadTimeout:
                            logger.warning(f"[llm-elig] Gemini batch ReadTimeout on {used_model}")
                            if not transient_retried:
                                transient_retried = True
                                if http_transport is None:
                                    await asyncio.sleep(8.0)
                                continue
                            break
                        except httpx.HTTPError as exc:
                            logger.warning(f"[llm-elig] Gemini batch transport error: {type(exc).__name__}")
                            break
                    if stats.get("auth_error"):
                        if res_id:
                            await asyncio.to_thread(_release_call_budget, registry, res_id)
                        break
                    if exhausted_all_models:
                        if res_id:
                            await asyncio.to_thread(_release_call_budget, registry, res_id)
                        stats["rate_limited"] = True
                        break
                    if stats.get("thinking_violation"):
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
                                _reconcile_call_budget, registry, res_id, actual_tv, in_t, out_t, th_t
                            )
                        break
                    if stats.get("circuit_open"):
                        if res_id:
                            await asyncio.to_thread(_release_call_budget, registry, res_id)
                        break
                    if not batch_map:
                        if res_id:
                            await asyncio.to_thread(_release_call_budget, registry, res_id)
                        continue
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
                    for j_id, j_obj, c_hash, _, _ in chunk:
                        raw_entry = batch_map.get(j_id)
                        if not raw_entry:
                            continue
                        verified = verify_single_job_extraction(raw_entry, j_obj)
                        if raw_entry.get("likely_country_lock"):
                            verified["likely_country_lock"] = str(raw_entry["likely_country_lock"]).strip().upper()
                        cache_rows[c_hash] = verified
                        cache_rows[legacy_fps[j_id]] = verified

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
        is_actionable = facts.get("scope") != "unstated" or bool(facts.get("likely_country_lock"))
        stats["resolved" if is_actionable else "unstated"] += 1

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

    from src.storage.company_board_registry import CompanyBoardRegistry

    parser = argparse.ArgumentParser(description="Bottom Pot Universal Eligibility Enricher")
    parser.add_argument("--max-runs", type=int, default=3, help="Sequential enrichment batches per run")
    parser.add_argument(
        "--max-wall-seconds",
        type=float,
        default=1680.0,
        help="Graceful wall-clock ceiling (seconds) before starting another enrichment batch",
    )
    parser.add_argument(
        "--only-unknown",
        action="store_true",
        help="Enrich strictly unknown ('Check listing') eligibility rows",
    )
    args = parser.parse_args()

    registry = CompanyBoardRegistry()
    holder_id = f"gh-enrich-{os.getpid()}-{secrets.token_hex(4)}"
    if not registry.acquire_lease("eligibility_enricher", holder_id, ttl_seconds=2700.0):
        print(json.dumps({"ok": True, "skipped": "lease_busy"}))
        return
    try:
        wall_started = time.monotonic()
        runs = []
        for run_idx in range(max(1, args.max_runs)):
            if run_idx > 0 and (time.monotonic() - wall_started) >= max(0.0, float(args.max_wall_seconds)):
                break
            res = asyncio.run(
                run_enrichment(registry, only_unknown_eligibility=bool(args.only_unknown))
            )
            runs.append(res)
            if (
                res.get("skipped")
                or res.get("auth_error")
                or res.get("rate_limited")
                or res.get("budget_exhausted")
                or res.get("circuit_open")
                or res.get("thinking_violation")
                or int(res.get("candidates") or 0) == 0
                or int(res.get("llm_calls") or 0) == 0
            ):
                break
        print(
            json.dumps(
                {
                    "ok": True,
                    "runs": len(runs),
                    "total_jobs_updated": sum(int(r.get("jobs_updated") or 0) for r in runs),
                    "total_resolved": sum(int(r.get("resolved") or 0) for r in runs),
                    "total_unstated": sum(int(r.get("unstated") or 0) for r in runs),
                    "total_llm_calls": sum(int(r.get("llm_calls") or 0) for r in runs),
                    "wall_ms": int((time.monotonic() - wall_started) * 1000),
                    "summary": runs[-1] if runs else {},
                },
                default=str,
            )
        )
    finally:
        registry.release_lease("eligibility_enricher", holder_id)


if __name__ == "__main__":
    main()
