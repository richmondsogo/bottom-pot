"""Enrichment state machine, 48-hour Batch Reaper, 503 circuit breaker, and priority/lane routing.

State lifecycle:
    ``raw`` -> ``hydrated`` -> ``in_batch`` (``batch_id``, ``submitted_at``) -> ``published`` | ``retryable`` | ``dead_letter``
    (Fast Lane sync and $0 content-hash cache hits transition ``hydrated`` -> ``published`` directly.)
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from src.core.models import JobListing
from src.extraction.eligibility_extractor import NIGERIAN_BOARD_PROVIDERS

ALLOWED_STATES: frozenset[str] = frozenset({
    "raw",
    "hydrated",
    "in_batch",
    "published",
    "retryable",
    "dead_letter",
})

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "raw": frozenset({"raw", "hydrated", "dead_letter"}),
    "hydrated": frozenset({"hydrated", "in_batch", "published", "retryable", "dead_letter"}),
    "in_batch": frozenset({"in_batch", "hydrated", "published", "retryable", "dead_letter"}),
    "retryable": frozenset({"retryable", "hydrated", "in_batch", "dead_letter"}),
    "published": frozenset({"published", "hydrated"}),
    "dead_letter": frozenset({"dead_letter", "hydrated"}),
}

_TECH_TITLE_RE = re.compile(
    r"\b(?:software|backend|back-end|frontend|front-end|full[- ]?stack|engineer|developer|"
    r"devops|sre|site reliability|platform|data|machine learning|\bml\b|\bai\b|security|"
    r"cloud|infrastructure|mobile|ios|android|qa|automation|architect|product manager|"
    r"product designer|ui/ux|ux|cybersecurity|analytics)\b",
    re.IGNORECASE,
)

DEFAULT_STALE_BATCH_SECONDS = 48 * 3600
DEFAULT_BATCH_MIN_SIZE = 250
DEFAULT_BATCH_MAX_SIZE = 500
DEFAULT_FAST_LANE_AGE_SECONDS = 48 * 3600

_CREATE_JOB_STATE_SQL = (
    "CREATE TABLE IF NOT EXISTS enrichment_job_states ("
    "job_id TEXT PRIMARY KEY, "
    "content_hash TEXT, "
    "state TEXT NOT NULL, "
    "lane TEXT, "
    "priority_tier INTEGER, "
    "batch_id TEXT, "
    "submitted_at DOUBLE PRECISION, "
    "attempts INTEGER NOT NULL DEFAULT 0, "
    "last_error TEXT, "
    "updated_at DOUBLE PRECISION NOT NULL)"
)

_CREATE_BATCHES_SQL = (
    "CREATE TABLE IF NOT EXISTS enrichment_batches ("
    "batch_id TEXT PRIMARY KEY, "
    "status TEXT NOT NULL, "
    "job_count INTEGER NOT NULL, "
    "submitted_at DOUBLE PRECISION NOT NULL, "
    "completed_at DOUBLE PRECISION, "
    "reaped_at DOUBLE PRECISION, "
    "last_error TEXT)"
)


def ensure_state_tables(conn: Any, *, commit: bool = True) -> None:
    conn.execute(_CREATE_JOB_STATE_SQL)
    conn.execute(_CREATE_BATCHES_SQL)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_enrichment_states_batch ON enrichment_job_states(state, batch_id, submitted_at)"
    )
    if commit:
        conn.commit()


def get_job_state(conn: Any, job_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT job_id, content_hash, state, lane, priority_tier, batch_id, submitted_at, attempts, last_error, updated_at "
        "FROM enrichment_job_states WHERE job_id = ?",
        (job_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "job_id": row[0],
        "content_hash": row[1],
        "state": row[2],
        "lane": row[3],
        "priority_tier": row[4],
        "batch_id": row[5],
        "submitted_at": row[6],
        "attempts": int(row[7] or 0),
        "last_error": row[8],
        "updated_at": row[9],
    }


def transition_job_state(
    conn: Any,
    job_id: str,
    target_state: str,
    *,
    content_hash: str | None = None,
    lane: str | None = None,
    priority_tier: int | None = None,
    batch_id: str | None = None,
    submitted_at: float | None = None,
    increment_attempts: bool = False,
    last_error: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Validate and persist a state machine transition for one job."""
    if target_state not in ALLOWED_STATES:
        raise ValueError(f"Unknown enrichment state: {target_state!r}")
    ts = time.time() if now is None else float(now)
    existing = get_job_state(conn, job_id)
    if existing is not None:
        current = existing["state"]
        if target_state not in ALLOWED_TRANSITIONS[current]:
            raise ValueError(f"Invalid enrichment transition {current!r} -> {target_state!r} for {job_id}")
        attempts = existing["attempts"] + (1 if increment_attempts else 0)
        eff_hash = content_hash if content_hash is not None else existing["content_hash"]
        eff_lane = lane if lane is not None else existing["lane"]
        eff_tier = priority_tier if priority_tier is not None else existing["priority_tier"]
        eff_batch = batch_id if target_state == "in_batch" else None
        eff_submitted = submitted_at if target_state == "in_batch" else None
    else:
        attempts = 1 if increment_attempts else 0
        eff_hash = content_hash
        eff_lane = lane
        eff_tier = priority_tier
        eff_batch = batch_id if target_state == "in_batch" else None
        eff_submitted = submitted_at if target_state == "in_batch" else None

    conn.execute(
        "INSERT INTO enrichment_job_states "
        "(job_id, content_hash, state, lane, priority_tier, batch_id, submitted_at, attempts, last_error, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(job_id) DO UPDATE SET "
        "content_hash = excluded.content_hash, "
        "state = excluded.state, "
        "lane = excluded.lane, "
        "priority_tier = excluded.priority_tier, "
        "batch_id = excluded.batch_id, "
        "submitted_at = excluded.submitted_at, "
        "attempts = excluded.attempts, "
        "last_error = excluded.last_error, "
        "updated_at = excluded.updated_at",
        (job_id, eff_hash, target_state, eff_lane, eff_tier, eff_batch, eff_submitted, attempts, last_error, ts),
    )
    conn.commit()
    return get_job_state(conn, job_id) or {"job_id": job_id, "state": target_state}


def build_bulk_lane_batches(
    items: list[tuple[str, str]],
    *,
    max_batch_size: int = DEFAULT_BATCH_MAX_SIZE,
) -> list[list[tuple[str, str]]]:
    """Deduplicate by content_hash and chunk Bulk Lane jobs into small batches (<= 500)."""
    cap = max(1, min(DEFAULT_BATCH_MAX_SIZE, int(max_batch_size)))
    seen_hashes: set[str] = set()
    unique: list[tuple[str, str]] = []
    for job_id, content_hash in items:
        if not content_hash or content_hash in seen_hashes:
            continue
        seen_hashes.add(content_hash)
        unique.append((job_id, content_hash))
    return [unique[i : i + cap] for i in range(0, len(unique), cap)]


def mark_batch_submitted(
    conn: Any,
    batch_id: str,
    job_ids: list[str],
    *,
    submitted_at: float | None = None,
) -> int:
    """Record a submitted Bulk Lane batch and transition its jobs into ``in_batch``."""
    ts = time.time() if submitted_at is None else float(submitted_at)
    ensure_state_tables(conn)
    conn.execute(
        "INSERT INTO enrichment_batches (batch_id, status, job_count, submitted_at) "
        "VALUES (?, 'submitted', ?, ?) "
        "ON CONFLICT(batch_id) DO UPDATE SET status = 'submitted', job_count = excluded.job_count, submitted_at = excluded.submitted_at",
        (batch_id, len(job_ids), ts),
    )
    for jid in job_ids:
        existing = get_job_state(conn, jid)
        if existing is None:
            transition_job_state(conn, jid, "hydrated", lane="bulk", now=ts)
        transition_job_state(conn, jid, "in_batch", lane="bulk", batch_id=batch_id, submitted_at=ts, now=ts)
    conn.commit()
    return len(job_ids)


def reap_stale_batches(
    conn: Any,
    *,
    now: float | None = None,
    stale_after_seconds: float = DEFAULT_STALE_BATCH_SECONDS,
    max_attempts: int = 3,
) -> dict[str, int]:
    """Reset any unfinished batch past 48 hours back to ``hydrated`` (or ``dead_letter`` past max_attempts)."""
    ts = time.time() if now is None else float(now)
    cutoff = ts - max(60.0, float(stale_after_seconds))
    ensure_state_tables(conn)

    stale_batches = conn.execute(
        "SELECT batch_id FROM enrichment_batches WHERE status IN ('submitted', 'running') AND submitted_at <= ?",
        (cutoff,),
    ).fetchall()
    stale_batch_ids = [str(r[0]) for r in stale_batches]

    stale_jobs = conn.execute(
        "SELECT job_id, attempts FROM enrichment_job_states "
        "WHERE state = 'in_batch' AND submitted_at IS NOT NULL AND submitted_at <= ?",
        (cutoff,),
    ).fetchall()

    reset_hydrated = 0
    dead_lettered = 0
    for jid, attempts_raw in stale_jobs:
        next_attempts = int(attempts_raw or 0) + 1
        target = "dead_letter" if next_attempts >= max(1, int(max_attempts)) else "hydrated"
        conn.execute(
            "UPDATE enrichment_job_states "
            "SET state = ?, batch_id = NULL, submitted_at = NULL, attempts = ?, "
            "last_error = 'batch_timeout_48h', updated_at = ? WHERE job_id = ?",
            (target, next_attempts, ts, jid),
        )
        if target == "dead_letter":
            dead_lettered += 1
        else:
            reset_hydrated += 1

    for bid in stale_batch_ids:
        conn.execute(
            "UPDATE enrichment_batches SET status = 'reaped', reaped_at = ?, last_error = 'timeout_48h' "
            "WHERE batch_id = ?",
            (ts, bid),
        )
    conn.commit()
    return {
        "reaped_batches": len(stale_batch_ids),
        "reset_to_hydrated": reset_hydrated,
        "dead_lettered": dead_lettered,
    }


def classify_priority_tier(job: JobListing) -> int:
    """Return Priority Queue tier: 1 (NG boards / remote tech), 2 (global tech), 3 (global non-tech)."""
    provider = (job.provider or "").strip().lower()
    if provider in NIGERIAN_BOARD_PROVIDERS:
        return 1
    is_tech = bool(_TECH_TITLE_RE.search(job.title or ""))
    is_remote = (job.work_model or "").strip().lower() == "remote" or bool(job.is_remote)
    if is_tech and is_remote:
        return 1
    if is_tech:
        return 2
    return 3


def select_enrichment_lane(
    job: JobListing,
    *,
    now: datetime | None = None,
    fast_lane_max_age_seconds: float = DEFAULT_FAST_LANE_AGE_SECONDS,
) -> str:
    """Route fresh (<48h) listings to Fast Lane (sync) and older backfills to Bulk Lane (50% off)."""
    ref_now = now or datetime.now(timezone.utc)
    ref_dt = job.posted_at or job.first_seen_at
    if ref_dt is None:
        return "fast"
    if ref_dt.tzinfo is None:
        ref_dt = ref_dt.replace(tzinfo=timezone.utc)
    age_seconds = max(0.0, (ref_now - ref_dt).total_seconds())
    return "fast" if age_seconds < fast_lane_max_age_seconds else "bulk"


@dataclass
class FastLaneCircuitBreaker:
    """5-failure circuit breaker halting Fast Lane sync calls on upstream 503/5xx storms."""

    failure_threshold: int = 5
    consecutive_failures: int = 0
    is_open: bool = False

    def record_503_failure(self) -> bool:
        self.consecutive_failures += 1
        if self.consecutive_failures >= max(1, self.failure_threshold):
            self.is_open = True
        return self.is_open

    def record_success(self) -> None:
        self.consecutive_failures = 0
        self.is_open = False

    def reset(self) -> None:
        self.consecutive_failures = 0
        self.is_open = False
