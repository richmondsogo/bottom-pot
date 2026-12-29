"""Ghost Job & Repost Detector.

Tracks ``first_seen_at``, ``active_days``, and ``repost_count`` across changing
ATS job IDs by matching normalized ``(company, title, location)``. Emits honest
candidate-facing badges (e.g., ``"Open 75+ days"``, ``"Reposted 3x"``) and feeds
ghost-job statistics into GEO hub pages.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timezone
from typing import Any, Iterable

from src.core.exceptions import SafetyError
from src.core.models import JobListing
from src.storage.db_conn import DB_ERRORS

MAX_TRACKED_JOB_IDS = 25

_CREATE_REPOST_SQL = (
    "CREATE TABLE IF NOT EXISTS job_repost_fingerprints ("
    "fingerprint TEXT PRIMARY KEY, "
    "company_norm TEXT NOT NULL, "
    "title_norm TEXT NOT NULL, "
    "location_norm TEXT NOT NULL, "
    "first_seen_at DOUBLE PRECISION NOT NULL, "
    "last_seen_at DOUBLE PRECISION NOT NULL, "
    "last_job_id TEXT NOT NULL, "
    "seen_job_ids_json TEXT NOT NULL, "
    "repost_count INTEGER NOT NULL DEFAULT 0)"
)


def _norm_token(value: str | None) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()
    return re.sub(r"\s+", " ", cleaned)


def repost_fingerprint(company: str | None, title: str | None, location: str | None) -> str:
    """Deterministic SHA-256 fingerprint matching the same role across recycled ATS IDs."""
    c = _norm_token(company)
    t = _norm_token(title)
    loc = _norm_token(location)
    raw = f"{c}|{t}|{loc}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def ensure_repost_table(conn: Any) -> None:
    conn.execute(_CREATE_REPOST_SQL)
    conn.commit()


def compute_ghost_signals(
    *,
    first_seen_at: float | None,
    repost_count: int = 0,
    now: float | None = None,
) -> dict[str, Any]:
    """Compute honest ghost/repost metadata and candidate-facing badges."""
    ts = time.time() if now is None else float(now)
    first_ts = float(first_seen_at) if first_seen_at and float(first_seen_at) > 0 else ts
    active_days = max(0, int((ts - first_ts) // 86400))
    reposts = max(0, int(repost_count or 0))

    badges: list[str] = []
    if active_days >= 90:
        badges.append("Open 90+ days")
    elif active_days >= 75:
        badges.append("Open 75+ days")
    elif active_days >= 60:
        badges.append("Open 60+ days")

    if reposts >= 2:
        badges.append(f"Reposted {reposts}x")
    elif reposts == 1:
        badges.append("Reposted")

    is_ghost_risk = active_days >= 60 or reposts >= 2
    return {
        "first_seen_at": datetime.fromtimestamp(first_ts, tz=timezone.utc).isoformat(),
        "active_days": active_days,
        "repost_count": reposts,
        "is_ghost_risk": is_ghost_risk,
        "badges": badges,
    }


def record_job_repost_fingerprints(
    conn: Any,
    jobs: Iterable[JobListing],
    *,
    now: float | None = None,
    use_savepoint: bool = False,
) -> int:
    """Record or update repost fingerprints for a batch of listings."""
    job_list = [j for j in jobs if j and j.id and j.company and j.title]
    if not job_list:
        return 0
    ts = time.time() if now is None else float(now)

    def _run() -> int:
        conn.execute(_CREATE_REPOST_SQL)
        keyed: list[tuple[str, JobListing, str, str, str]] = []
        unique_fps: list[str] = []
        seen_fp_set: set[str] = set()
        for job in job_list:
            fp = repost_fingerprint(job.company, job.title, job.location)
            keyed.append((fp, job, _norm_token(job.company), _norm_token(job.title), _norm_token(job.location)))
            if fp not in seen_fp_set:
                seen_fp_set.add(fp)
                unique_fps.append(fp)

        existing_by_fp: dict[str, tuple[float, list[str], int]] = {}
        for i in range(0, len(unique_fps), 500):
            chunk = unique_fps[i : i + 500]
            rows = conn.execute(
                "SELECT fingerprint, first_seen_at, seen_job_ids_json, repost_count "
                "FROM job_repost_fingerprints WHERE fingerprint = ANY(?)",
                (chunk,),
            ).fetchall()
            for r in rows:
                r_fp = str(r[0])
                r_first = float(r[1] or ts)
                try:
                    r_seen = list(json.loads(r[2] or "[]"))
                except ValueError:
                    r_seen = []
                existing_by_fp[r_fp] = (r_first, r_seen, int(r[3] or 0))

        merged: dict[str, tuple[Any, ...]] = {}
        for fp, job, c_norm, t_norm, l_norm in keyed:
            prev = existing_by_fp.get(fp)
            if prev is None:
                job_first = ts
                if job.first_seen_at is not None:
                    job_first = min(ts, job.first_seen_at.timestamp())
                seen_ids = [job.id]
                repost_count = 0
                first_ts = job_first
            else:
                first_ts, seen_ids, repost_count = prev
                first_ts = min(first_ts, ts)
                if job.id not in seen_ids:
                    seen_ids = [*seen_ids, job.id]
                    if len(seen_ids) > MAX_TRACKED_JOB_IDS:
                        seen_ids = seen_ids[-MAX_TRACKED_JOB_IDS:]
                    repost_count += 1
            existing_by_fp[fp] = (first_ts, seen_ids, repost_count)
            merged[fp] = (
                fp,
                c_norm,
                t_norm,
                l_norm,
                first_ts,
                ts,
                job.id,
                json.dumps(seen_ids),
                repost_count,
            )

        upsert_rows = list(merged.values())
        if upsert_rows:
            conn.execute_values(
                "INSERT INTO job_repost_fingerprints "
                "(fingerprint, company_norm, title_norm, location_norm, first_seen_at, last_seen_at, "
                "last_job_id, seen_job_ids_json, repost_count) VALUES %s "
                "ON CONFLICT(fingerprint) DO UPDATE SET "
                "first_seen_at = LEAST(job_repost_fingerprints.first_seen_at, excluded.first_seen_at), "
                "last_seen_at = GREATEST(job_repost_fingerprints.last_seen_at, excluded.last_seen_at), "
                "last_job_id = excluded.last_job_id, "
                "seen_job_ids_json = excluded.seen_job_ids_json, "
                "repost_count = excluded.repost_count",
                upsert_rows,
            )
        return len(upsert_rows)

    if not use_savepoint:
        count = _run()
        conn.commit()
        return count

    try:
        conn.execute("SAVEPOINT ghost_repost_track")
        count = _run()
        conn.execute("RELEASE SAVEPOINT ghost_repost_track")
        return count
    except SafetyError:
        raise
    except DB_ERRORS:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT ghost_repost_track")
            conn.execute("RELEASE SAVEPOINT ghost_repost_track")
        except SafetyError:
            raise
        except DB_ERRORS:
            pass
        return 0


def get_ghost_signals_batch(
    conn: Any,
    jobs: Iterable[JobListing],
    *,
    now: float | None = None,
) -> dict[str, dict[str, Any]]:
    """Fetch ghost/repost signals keyed by ``job.id`` without failing if table is absent."""
    job_list = [j for j in jobs if j and j.id]
    if not job_list:
        return {}
    ts = time.time() if now is None else float(now)
    fp_by_job = {j.id: repost_fingerprint(j.company, j.title, j.location) for j in job_list}
    unique_fps = sorted(set(fp_by_job.values()))
    rows_by_fp: dict[str, tuple[float, int]] = {}
    try:
        conn.execute("SAVEPOINT ghost_repost_read")
        for i in range(0, len(unique_fps), 200):
            chunk = unique_fps[i : i + 200]
            marks = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"SELECT fingerprint, first_seen_at, repost_count FROM job_repost_fingerprints "
                f"WHERE fingerprint IN ({marks})",
                tuple(chunk),
            ).fetchall()
            for fp, first_ts, reposts in rows:
                rows_by_fp[str(fp)] = (float(first_ts or ts), int(reposts or 0))
        conn.execute("RELEASE SAVEPOINT ghost_repost_read")
    except SafetyError:
        raise
    except DB_ERRORS:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT ghost_repost_read")
            conn.execute("RELEASE SAVEPOINT ghost_repost_read")
        except SafetyError:
            raise
        except DB_ERRORS:
            pass

    out: dict[str, dict[str, Any]] = {}
    for job in job_list:
        fp = fp_by_job[job.id]
        if fp in rows_by_fp:
            first_ts, reposts = rows_by_fp[fp]
        else:
            dt = job.first_seen_at or job.posted_at or job.scraped_at
            first_ts = dt.timestamp() if dt is not None else ts
            reposts = 0
        out[job.id] = compute_ghost_signals(first_seen_at=first_ts, repost_count=reposts, now=ts)
    return out


def get_ghost_signals_for_job(
    conn: Any,
    job: JobListing,
    *,
    now: float | None = None,
) -> dict[str, Any]:
    return get_ghost_signals_batch(conn, [job], now=now).get(
        job.id, compute_ghost_signals(first_seen_at=None, repost_count=0, now=now)
    )
