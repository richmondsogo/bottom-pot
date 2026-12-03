"""Background eligibility enricher: resolves ``unknown`` listings with Gemini, fully isolated from board polling."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
from loguru import logger

from src.core.models import JobListing
from src.core.settings import settings
from src.extraction.llm_eligibility import (
    GeminiRateLimited,
    apply_facts,
    classify_batch,
    fingerprint_for_job,
    is_candidate,
    verify_answer,
)
from src.storage import eligibility_llm_store as store
from src.storage.registry_schema import deserialize_monitored_job, serialize_slim_canonical_json

_CANDIDATE_SQL = (
    "SELECT job_id, description, requirements, canonical_json, first_discovered_at, last_checked_at "
    "FROM monitored_jobs WHERE status = 'active' AND description IS NOT NULL AND length(description) >= 200 "
    "AND canonical_json IS NOT NULL AND canonical_json NOT LIKE '%llm_checked_fp%' "
    "AND (canonical_json NOT LIKE '%\"eligibility\"%' OR canonical_json LIKE '%\"classification\":\"unknown\"%') "
    "ORDER BY first_discovered_at DESC LIMIT ?"
)


def _load_candidates(registry: Any, limit: int) -> list[tuple[str, JobListing]]:
    out: list[tuple[str, JobListing]] = []
    with registry._get_connection() as conn:
        store.ensure_table(conn)
        rows = conn.execute(_CANDIDATE_SQL, (limit,)).fetchall()
    for jid, desc, reqs, cj, first_ts, checked_ts in rows:
        try:
            job = deserialize_monitored_job(
                cj, description=desc, requirements=reqs, first_discovered_at=first_ts, last_checked_at=checked_ts
            )
        except (ValueError, TypeError):  # skip rows that no longer validate (pydantic errors are ValueErrors)
            continue
        if is_candidate(job):
            out.append((str(jid), job))
    return out


def _cached_lookup(registry: Any, fps: list[str]) -> dict[str, dict[str, Any]]:
    with registry._get_connection() as conn:
        return store.get_many(conn, fps)


def _write(registry: Any, updated: list[tuple[str, JobListing]], cache_rows: dict[str, dict[str, Any]]) -> None:
    with registry._get_connection() as conn:
        if cache_rows:
            store.put_many(conn, cache_rows)
        for jid, job in updated:
            conn.execute(
                "UPDATE monitored_jobs SET canonical_json = ? WHERE job_id = ?",
                (serialize_slim_canonical_json(job), jid),
            )
        if updated:
            conn.execute("UPDATE registry_meta SET value = value + 1 WHERE key = 'store_version'")
        conn.commit()


async def run_enrichment(registry: Any) -> dict[str, Any]:
    started = time.monotonic()
    stats: dict[str, Any] = {
        "candidates": 0, "cache_applied": 0, "llm_calls": 0, "resolved": 0,
        "unstated": 0, "rate_limited": False, "model": settings.gemini_model,
    }
    pool_limit = settings.gemini_batch_size * settings.gemini_max_calls_per_run + 200
    candidates = await asyncio.to_thread(_load_candidates, registry, pool_limit)
    stats["candidates"] = len(candidates)
    if not candidates:
        return stats

    fps = {jid: fingerprint_for_job(job) for jid, job in candidates}
    cached = await asyncio.to_thread(_cached_lookup, registry, sorted(set(fps.values())))
    updated: list[tuple[str, JobListing]] = []
    cache_rows: dict[str, dict[str, Any]] = {}
    todo: list[tuple[str, JobListing]] = []
    for jid, job in candidates:
        facts = cached.get(fps[jid])
        if facts is not None:
            job.eligibility = apply_facts(job, facts, fps[jid])
            updated.append((jid, job))
            stats["cache_applied"] += 1
        else:
            todo.append((jid, job))

    # Identical descriptions (reposts, same boilerplate) are classified once per fingerprint.
    first_by_fp: dict[str, tuple[str, JobListing]] = {}
    for jid, job in todo:
        first_by_fp.setdefault(fps[jid], (jid, job))
    unique = list(first_by_fp.values())

    if settings.gemini_api_key and unique:
        bs = max(1, settings.gemini_batch_size)
        async with httpx.AsyncClient() as client:
            for call_no, start in enumerate(range(0, len(unique), bs)):
                if call_no >= settings.gemini_max_calls_per_run:
                    break
                if time.monotonic() - started > settings.gemini_run_budget_seconds:
                    break
                if call_no:
                    await asyncio.sleep(settings.gemini_call_interval_seconds)
                batch = unique[start : start + bs]
                try:
                    answers = await classify_batch(client, batch)
                except GeminiRateLimited:
                    stats["rate_limited"] = True
                    break
                except httpx.HTTPError as exc:
                    logger.warning(f"[llm-elig] Gemini transport error: {type(exc).__name__}")
                    break
                stats["llm_calls"] += 1
                for jid, job in batch:
                    raw = answers.get(jid)
                    if raw is None:
                        continue  # no answer: retry next run, cache nothing
                    cache_rows[fps[jid]] = verify_answer(raw, job)
        for jid, job in todo:
            facts = cache_rows.get(fps[jid])
            if facts is None:
                continue
            job.eligibility = apply_facts(job, facts, fps[jid])
            updated.append((jid, job))
    for facts in cache_rows.values():
        stats["resolved" if facts.get("scope") != "unstated" else "unstated"] += 1

    await asyncio.to_thread(_write, registry, updated, cache_rows)
    stats["jobs_updated"] = len(updated)
    stats["duration_ms"] = int((time.monotonic() - started) * 1000)
    return stats
