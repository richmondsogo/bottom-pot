"""Fingerprint-keyed cache of verified LLM eligibility answers (additive table, no existing DDL touched)."""

from __future__ import annotations

import json
import time
from typing import Any

from loguru import logger

from src.core.exceptions import SafetyError
from src.core.models import JobListing
from src.extraction.llm_eligibility import (
    apply_single_job_facts,
    content_hash_for_job,
    fingerprint_for_job,
    is_candidate,
)
from src.storage.db_conn import DB_ERRORS

CREATE_SQL = (
    "CREATE TABLE IF NOT EXISTS eligibility_llm_cache ("
    "fingerprint TEXT PRIMARY KEY, result_json TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL)"
)
_UPSERT_SQL = (
    "INSERT INTO eligibility_llm_cache (fingerprint, result_json, created_at) VALUES (?, ?, ?) "
    "ON CONFLICT(fingerprint) DO UPDATE SET result_json = excluded.result_json, created_at = excluded.created_at"
)


def ensure_table(conn: Any) -> None:
    conn.execute(CREATE_SQL)
    conn.commit()


def get_many(conn: Any, fingerprints: list[str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for start in range(0, len(fingerprints), 200):
        chunk = fingerprints[start : start + 200]
        marks = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"SELECT fingerprint, result_json FROM eligibility_llm_cache WHERE fingerprint IN ({marks})",
            tuple(chunk),
        ).fetchall()
        for fp, raw in rows:
            try:
                out[str(fp)] = json.loads(raw)
            except ValueError:
                continue
    return out


def put_many(conn: Any, rows: dict[str, dict[str, Any]]) -> None:
    now = time.time()
    for fp, facts in rows.items():
        conn.execute(_UPSERT_SQL, (fp, json.dumps(facts, separators=(",", ":")), now))
    conn.commit()


def merge_cached_into_jobs(conn: Any, jobs: dict[str, JobListing]) -> int:
    """Re-apply cached answers to freshly extracted jobs so board re-polls never undo enrichment.

    Failure-safe: uses a savepoint so a missing table can never abort the surrounding monitor upsert.
    """
    pending = {
        jid: (job, content_hash_for_job(job), fingerprint_for_job(job))
        for jid, job in jobs.items()
        if is_candidate(job)
    }
    if not pending:
        return 0
    lookup_keys = sorted({k for _, ch, fp in pending.values() for k in (ch, fp)})
    try:
        conn.execute("SAVEPOINT eligibility_llm_merge")
        cached = get_many(conn, lookup_keys)
        conn.execute("RELEASE SAVEPOINT eligibility_llm_merge")
    except SafetyError:
        raise
    except DB_ERRORS as exc:  # table absent before first enrichment run, or transient DB error
        try:
            conn.execute("ROLLBACK TO SAVEPOINT eligibility_llm_merge")
            conn.execute("RELEASE SAVEPOINT eligibility_llm_merge")
        except SafetyError:
            raise
        except DB_ERRORS:
            pass
        logger.debug(f"[llm-elig] cache merge skipped: {exc}")
        return 0
    applied = 0
    for jid, (job, ch, fp) in pending.items():
        facts = cached.get(ch) or cached.get(fp)
        if facts is not None:
            job.eligibility = apply_single_job_facts(job, facts, ch)
            applied += 1
    return applied
