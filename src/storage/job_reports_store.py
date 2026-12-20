"""User-powered QA loop: ``job_reports`` table with 2-report auto-flag/hide and golden eval export."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any

from src.core.exceptions import SafetyError
from src.core.settings import settings
from src.storage.db_conn import DB_ERRORS

ALLOWED_REPORT_REASONS: frozenset[str] = frozenset({
    "broken_link",
    "closed_role",
    "wrong_eligibility",
    "wrong_salary",
    "wrong_work_model",
    "spam_or_scam",
    "other",
})

_CREATE_REPORTS_SQL = (
    "CREATE TABLE IF NOT EXISTS job_reports ("
    "report_id TEXT PRIMARY KEY, "
    "job_id TEXT NOT NULL, "
    "reason TEXT NOT NULL, "
    "details TEXT NOT NULL DEFAULT '', "
    "reporter_hash TEXT NOT NULL, "
    "status TEXT NOT NULL DEFAULT 'open', "
    "created_at DOUBLE PRECISION NOT NULL, "
    "resolved_at DOUBLE PRECISION, "
    "UNIQUE(job_id, reporter_hash))"
)


def hash_reporter_id(reporter_id: str) -> str:
    key = (settings.admin_session_secret or "bp-report-v1-fallback-key").encode("utf-8")
    msg = f"bp-report-v2:{reporter_id.strip()}".encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()[:32]


def ensure_job_reports_table(conn: Any) -> None:
    conn.execute(_CREATE_REPORTS_SQL)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_job_reports_job_status ON job_reports(job_id, status)")
    conn.commit()


def submit_job_report(
    conn: Any,
    *,
    job_id: str,
    reason: str,
    details: str = "",
    reporter_id: str,
    auto_hide_threshold: int = 2,
    now: float | None = None,
) -> dict[str, Any]:
    """Record a user report and auto-flag/hide the listing once >= 2 independent users report it."""
    ensure_job_reports_table(conn)
    clean_job = (job_id or "").strip()
    clean_reason = (reason or "other").strip().lower()
    if clean_reason not in ALLOWED_REPORT_REASONS:
        clean_reason = "other"
    clean_details = (details or "").strip()[:500]
    rhash = hash_reporter_id(reporter_id or "anonymous")
    ts = time.time() if now is None else float(now)

    existing = conn.execute(
        "SELECT report_id, status FROM job_reports WHERE job_id = ? AND reporter_hash = ?",
        (clean_job, rhash),
    ).fetchone()
    if existing:
        report_id = str(existing[0])
        existing_status = str(existing[1] or "open")
        # Never allow a reporter to re-open a report already dismissed or confirmed by an admin
        if existing_status == "open":
            conn.execute(
                "UPDATE job_reports SET reason = ?, details = ? WHERE report_id = ?",
                (clean_reason, clean_details, report_id),
            )
    else:
        report_id = f"rep-{secrets.token_hex(8)}"
        conn.execute(
            "INSERT INTO job_reports (report_id, job_id, reason, details, reporter_hash, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'open', ?)",
            (report_id, clean_job, clean_reason, clean_details, rhash, ts),
        )

    count_row = conn.execute(
        "SELECT COUNT(DISTINCT reporter_hash) FROM job_reports WHERE job_id = ? AND status = 'open'",
        (clean_job,),
    ).fetchone()
    distinct_count = int(count_row[0] or 0) if count_row else 0
    auto_hidden = False
    if distinct_count >= max(1, int(auto_hide_threshold)):
        cur = conn.execute(
            "UPDATE monitored_jobs SET status = 'flagged_review' WHERE job_id = ? AND status = 'active'",
            (clean_job,),
        )
        auto_hidden = (cur.rowcount or 0) > 0
        if auto_hidden:
            _bump_store_version_safe(conn)
        if not auto_hidden:
            st_row = conn.execute(
                "SELECT status FROM monitored_jobs WHERE job_id = ?",
                (clean_job,),
            ).fetchone()
            auto_hidden = bool(st_row and st_row[0] in ("flagged_review", "flagged_confirmed"))
    conn.commit()
    return {
        "report_id": report_id,
        "job_id": clean_job,
        "reason": clean_reason,
        "report_count": distinct_count,
        "auto_hidden": auto_hidden,
    }


def list_job_reports(conn: Any, *, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    try:
        conn.execute(_CREATE_REPORTS_SQL)
        where = "WHERE r.status = ?" if status else ""
        params: tuple[Any, ...] = (status, limit) if status else (limit,)
        rows = conn.execute(
            "SELECT r.job_id, MAX(r.status), COUNT(DISTINCT r.reporter_hash), "
            "MAX(r.reason), MAX(r.details), MAX(r.created_at), "
            "COALESCE(m.title, ''), COALESCE(m.company_name, ''), COALESCE(m.status, 'unknown') "
            "FROM job_reports r "
            "LEFT JOIN monitored_jobs m ON m.job_id = r.job_id "
            f"{where} "
            "GROUP BY r.job_id, m.title, m.company_name, m.status "
            "ORDER BY MAX(r.created_at) DESC LIMIT ?",
            params,
        ).fetchall()
    except SafetyError:
        raise
    except DB_ERRORS:
        return []
    return [
        {
            "job_id": r[0],
            "status": r[1],
            "report_count": int(r[2] or 0),
            "latest_reason": r[3],
            "latest_details": r[4],
            "last_reported_at": float(r[5] or 0.0),
            "title": r[6],
            "company": r[7],
            "job_status": r[8],
        }
        for r in rows
    ]


def resolve_job_report(
    conn: Any,
    *,
    job_id: str,
    action: str,
    now: float | None = None,
) -> dict[str, Any]:
    """Admin action: ``confirm`` hides/confirms for golden eval set; ``dismiss`` restores active status."""
    ensure_job_reports_table(conn)
    clean_job = (job_id or "").strip()
    clean_action = (action or "").strip().lower()
    if clean_action not in {"confirm", "dismiss"}:
        raise ValueError("action must be 'confirm' or 'dismiss'")
    ts = time.time() if now is None else float(now)

    new_report_status = "confirmed" if clean_action == "confirm" else "dismissed"
    conn.execute(
        "UPDATE job_reports SET status = ?, resolved_at = ? WHERE job_id = ? AND status = 'open'",
        (new_report_status, ts, clean_job),
    )
    if clean_action == "confirm":
        conn.execute(
            "UPDATE monitored_jobs SET status = 'flagged_confirmed' WHERE job_id = ?",
            (clean_job,),
        )
    else:
        conn.execute(
            "UPDATE monitored_jobs SET status = 'active' WHERE job_id = ? AND status IN ('flagged_review', 'flagged_confirmed')",
            (clean_job,),
        )
    _bump_store_version_safe(conn)
    conn.commit()
    return {"job_id": clean_job, "action": clean_action, "report_status": new_report_status}


def _bump_store_version_safe(conn: Any) -> None:
    try:
        conn.execute("SAVEPOINT reports_bump_ver")
        conn.execute("UPDATE registry_meta SET value = value + 1 WHERE key = 'store_version'")
        conn.execute("RELEASE SAVEPOINT reports_bump_ver")
    except SafetyError:
        raise
    except DB_ERRORS:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT reports_bump_ver")
            conn.execute("RELEASE SAVEPOINT reports_bump_ver")
        except SafetyError:
            raise
        except DB_ERRORS:
            pass


def export_confirmed_eval_cases(conn: Any, *, limit: int = 200) -> list[dict[str, Any]]:
    """Export confirmed user reports as structured golden-eval regression candidates."""
    try:
        conn.execute(_CREATE_REPORTS_SQL)
        rows = conn.execute(
            "SELECT r.job_id, r.reason, r.details, r.resolved_at, "
            "COALESCE(m.title, ''), COALESCE(m.company_name, ''), COALESCE(m.location, ''), "
            "COALESCE(m.work_model, ''), COALESCE(m.ats_provider, '') "
            "FROM job_reports r "
            "LEFT JOIN monitored_jobs m ON m.job_id = r.job_id "
            "WHERE r.status = 'confirmed' "
            "ORDER BY r.resolved_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    except SafetyError:
        raise
    except DB_ERRORS:
        return []
    return [
        {
            "job_id": r[0],
            "reported_reason": r[1],
            "details": r[2],
            "confirmed_at": float(r[3] or 0.0),
            "title": r[4],
            "company": r[5],
            "location": r[6],
            "work_model": r[7],
            "provider": r[8],
        }
        for r in rows
    ]
