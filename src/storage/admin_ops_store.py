"""Backend storage queries and mutations for the Admin Command Center.

Supports both SQLite (dev/test) and Neon PostgreSQL (prod) with zero broad exception
handlers so ``SafetyError`` always propagates uncaught.
"""

from __future__ import annotations

import json
import time
from typing import Any

from src.core.exceptions import SafetyError
from src.storage.db_conn import DB_ERRORS
from src.storage.eligibility_state_machine import ensure_state_tables, transition_job_state

_CREATE_AUDIT_LOG_SQL = (
    "CREATE TABLE IF NOT EXISTS admin_audit_log ("
    "id TEXT PRIMARY KEY, "
    "created_at DOUBLE PRECISION NOT NULL, "
    "action TEXT NOT NULL, "
    "target TEXT NOT NULL, "
    "summary TEXT NOT NULL)"
)


def ensure_audit_log_table(conn: Any) -> None:
    conn.execute(_CREATE_AUDIT_LOG_SQL)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_admin_audit_created ON admin_audit_log(created_at DESC)"
    )
    conn.commit()


def record_admin_action(
    conn: Any,
    *,
    action: str,
    target: str,
    summary: str,
    now: float | None = None,
) -> dict[str, Any]:
    ensure_audit_log_table(conn)
    ts = time.time() if now is None else float(now)
    entry_id = f"aud-{int(ts * 1_000_000)}"
    clean_action = (action or "action").strip()[:64]
    clean_target = (target or "-").strip()[:160]
    clean_summary = (summary or "").strip()[:400]
    conn.execute(
        "INSERT INTO admin_audit_log (id, created_at, action, target, summary) VALUES (?, ?, ?, ?, ?)",
        (entry_id, ts, clean_action, clean_target, clean_summary),
    )
    conn.commit()
    return {
        "id": entry_id,
        "created_at": ts,
        "action": clean_action,
        "target": clean_target,
        "summary": clean_summary,
    }


def list_admin_audit_log(conn: Any, *, limit: int = 60) -> list[dict[str, Any]]:
    ensure_audit_log_table(conn)
    cap = max(1, min(200, int(limit)))
    rows = conn.execute(
        "SELECT id, created_at, action, target, summary "
        "FROM admin_audit_log ORDER BY created_at DESC LIMIT ?",
        (cap,),
    ).fetchall()
    return [
        {
            "id": str(r[0]),
            "created_at": float(r[1] or 0.0),
            "action": str(r[2] or ""),
            "target": str(r[3] or ""),
            "summary": str(r[4] or ""),
        }
        for r in rows
    ]


def list_admin_boards(
    conn: Any,
    *,
    q: str | None = None,
    status: str | None = None,
    provider: str | None = None,
    limit: int = 150,
) -> list[dict[str, Any]]:
    now = time.time()
    cap = max(1, min(300, int(limit)))
    rows = conn.execute(
        "SELECT id, company_name, company_slug, ats_provider, board_token, board_url, "
        "verification_status, monitoring_capability, last_successful_check, next_scheduled_check, "
        "failure_count, active_job_count "
        "FROM company_boards ORDER BY failure_count DESC, active_job_count DESC, id ASC LIMIT 500"
    ).fetchall()

    needle = (q or "").strip().lower()
    prov_filter = (provider or "").strip().lower()
    st_filter = (status or "").strip().lower()

    out: list[dict[str, Any]] = []
    for r in rows:
        b_id = int(r[0])
        comp = str(r[1] or "")
        slug = str(r[2] or "")
        prov = str(r[3] or "").lower()
        token = str(r[4] or "")
        b_url = str(r[5] or "")
        v_status = str(r[6] or "")
        cap_state = str(r[7] or "")
        last_ok = float(r[8]) if r[8] is not None else None
        next_chk = float(r[9]) if r[9] is not None else None
        failures = int(r[10] or 0)
        active_cnt = int(r[11] or 0)
        is_due = bool(next_chk is None or next_chk <= now)

        if needle and needle not in comp.lower() and needle not in slug.lower() and needle not in token.lower():
            continue
        if prov_filter and prov != prov_filter:
            continue
        if st_filter == "failing" and failures <= 0:
            continue
        if st_filter == "due" and not is_due:
            continue
        if st_filter == "paused" and v_status != "rejected":
            continue
        if st_filter == "active" and v_status == "rejected":
            continue

        out.append(
            {
                "id": b_id,
                "company_name": comp,
                "company_slug": slug,
                "ats_provider": prov,
                "board_token": token,
                "board_url": b_url,
                "verification_status": v_status,
                "monitoring_capability": cap_state,
                "last_successful_check": last_ok,
                "next_scheduled_check": next_chk,
                "failure_count": failures,
                "active_job_count": active_cnt,
                "is_due": is_due,
            }
        )
        if len(out) >= cap:
            break
    return out


def update_admin_board_status(
    conn: Any,
    board_id: int,
    *,
    action: str,
    now: float | None = None,
) -> dict[str, Any] | None:
    ts = time.time() if now is None else float(now)
    row = conn.execute(
        "SELECT id, company_name, ats_provider, board_token FROM company_boards WHERE id = ?",
        (int(board_id),),
    ).fetchone()
    if row is None:
        return None
    if action == "reset_failures":
        conn.execute(
            "UPDATE company_boards SET failure_count = 0, verification_status = 'verified', "
            "next_scheduled_check = ? WHERE id = ?",
            (ts, int(board_id)),
        )
    elif action == "force_due":
        conn.execute(
            "UPDATE company_boards SET next_scheduled_check = ? WHERE id = ?",
            (ts - 60.0, int(board_id)),
        )
    elif action == "pause":
        conn.execute(
            "UPDATE company_boards SET verification_status = 'rejected' WHERE id = ?",
            (int(board_id),),
        )
    elif action == "resume":
        conn.execute(
            "UPDATE company_boards SET verification_status = 'verified', failure_count = 0, "
            "next_scheduled_check = ? WHERE id = ?",
            (ts, int(board_id)),
        )
    else:
        return None
    conn.commit()
    return {
        "id": int(row[0]),
        "company_name": str(row[1] or ""),
        "ats_provider": str(row[2] or ""),
        "board_token": str(row[3] or ""),
        "action": action,
    }


def list_admin_jobs(
    conn: Any,
    *,
    q: str | None = None,
    status: str | None = None,
    provider: str | None = None,
    limit: int = 60,
) -> list[dict[str, Any]]:
    cap = max(1, min(150, int(limit)))
    clauses: list[str] = []
    params: list[Any] = []
    if status and status.strip() and status.strip().lower() != "all":
        clauses.append("status = ?")
        params.append(status.strip().lower())
    if provider and provider.strip():
        clauses.append("LOWER(ats_provider) = ?")
        params.append(provider.strip().lower())
    if q and q.strip():
        like = f"%{q.strip().lower()}%"
        clauses.append("(LOWER(title) LIKE ? OR LOWER(company_name) LIKE ? OR LOWER(job_id) LIKE ?)")
        params.extend([like, like, like])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = (
        "SELECT job_id, ats_provider, company_name, title, location, work_model, salary, "
        "status, posted_at, first_discovered_at, last_checked_at, canonical_json "
        f"FROM monitored_jobs {where} ORDER BY last_checked_at DESC LIMIT ?"
    )
    rows = conn.execute(sql, tuple(params + [cap])).fetchall()

    # Optional enrichment state lookup
    states: dict[str, str] = {}
    try:
        for jid, st in conn.execute("SELECT job_id, state FROM enrichment_job_states").fetchall():
            states[str(jid)] = str(st or "")
    except SafetyError:
        raise
    except DB_ERRORS:
        pass

    out: list[dict[str, Any]] = []
    for r in rows:
        jid = str(r[0])
        elig_class = "unknown"
        llm_checked = False
        if r[11]:
            try:
                cj = json.loads(r[11])
                elig = cj.get("eligibility") if isinstance(cj, dict) else None
                if isinstance(elig, dict):
                    elig_class = str(elig.get("classification") or "unknown")
                    llm_checked = bool(elig.get("llm_checked_fp"))
            except ValueError:
                pass
        out.append(
            {
                "job_id": jid,
                "provider": str(r[1] or ""),
                "company": str(r[2] or ""),
                "title": str(r[3] or ""),
                "location": str(r[4] or ""),
                "work_model": str(r[5] or ""),
                "salary": str(r[6] or ""),
                "status": str(r[7] or ""),
                "posted_at": str(r[8] or ""),
                "first_discovered_at": float(r[9] or 0.0),
                "last_checked_at": float(r[10] or 0.0),
                "eligibility": elig_class,
                "llm_checked": llm_checked,
                "enrichment_state": states.get(jid, "untracked"),
            }
        )
    return out


def get_admin_job_detail(conn: Any, job_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT job_id, ats_provider, company_name, title, location, work_model, salary, "
        "status, source_url, posted_at, first_discovered_at, last_checked_at, description, canonical_json "
        "FROM monitored_jobs WHERE job_id = ?",
        (job_id,),
    ).fetchone()
    if row is None:
        return None
    canonical_obj: dict[str, Any] = {}
    if row[13]:
        try:
            parsed = json.loads(row[13])
            if isinstance(parsed, dict):
                canonical_obj = parsed
        except ValueError:
            pass
    return {
        "job_id": str(row[0]),
        "provider": str(row[1] or ""),
        "company": str(row[2] or ""),
        "title": str(row[3] or ""),
        "location": str(row[4] or ""),
        "work_model": str(row[5] or ""),
        "salary": str(row[6] or ""),
        "status": str(row[7] or ""),
        "source_url": str(row[8] or ""),
        "posted_at": str(row[9] or ""),
        "first_discovered_at": float(row[10] or 0.0),
        "last_checked_at": float(row[11] or 0.0),
        "description_preview": str(row[12] or "")[:1600],
        "canonical": canonical_obj,
    }


def update_admin_job_status(conn: Any, job_id: str, *, status: str) -> bool:
    if status not in ("active", "closed", "flagged_review"):
        return False
    cur = conn.execute(
        "UPDATE monitored_jobs SET status = ? WHERE job_id = ?",
        (status, job_id),
    )
    conn.commit()
    return int(cur.rowcount or 0) > 0


def requeue_job_for_enrichment(conn: Any, job_id: str) -> bool:
    row = conn.execute(
        "SELECT canonical_json FROM monitored_jobs WHERE job_id = ?",
        (job_id,),
    ).fetchone()
    if row is None:
        return False
    raw_cj = row[0]
    if raw_cj:
        try:
            data = json.loads(raw_cj)
            if isinstance(data, dict) and isinstance(data.get("eligibility"), dict):
                data["eligibility"].pop("llm_checked_fp", None)
                data["eligibility"]["classification"] = "unknown"
                raw_cj = json.dumps(data, ensure_ascii=False)
        except ValueError:
            pass
    conn.execute(
        "UPDATE monitored_jobs SET canonical_json = ?, status = 'active' WHERE job_id = ?",
        (raw_cj, job_id),
    )
    ensure_state_tables(conn)
    transition_job_state(conn, job_id, "hydrated")
    conn.commit()
    return True


def get_admin_fx_rates(conn: Any) -> list[dict[str, Any]]:
    try:
        rows = conn.execute(
            "SELECT currency, usd_per_unit, source, fetched_at FROM fx_rates ORDER BY currency ASC"
        ).fetchall()
    except SafetyError:
        raise
    except DB_ERRORS:
        return []
    return [
        {
            "currency": str(r[0]),
            "usd_per_unit": float(r[1] or 0.0),
            "source": str(r[2] or ""),
            "updated_at": float(r[3] or 0.0),
        }
        for r in rows
    ]


def backfill_companies_from_monitored_jobs(conn: Any, *, now: float | None = None) -> int:
    """Populate/refresh the ``companies`` directory from all active ``monitored_jobs``."""
    from src.storage.companies_store import ensure_companies_table, normalize_company_slug

    ensure_companies_table(conn)
    ts = time.time() if now is None else float(now)
    rows = conn.execute(
        "SELECT company_name, ats_provider, work_model FROM monitored_jobs "
        "WHERE status = 'active' AND company_name IS NOT NULL AND TRIM(company_name) != ''"
    ).fetchall()
    grouped: dict[str, dict[str, Any]] = {}
    for comp_name, prov, wm in rows:
        name = str(comp_name or "").strip()
        if not name or name.lower() in ("unknown", "unknown company"):
            continue
        slug = normalize_company_slug(name)
        if not slug:
            continue
        entry = grouped.setdefault(
            slug,
            {"name": name, "provider": str(prov or ""), "total": 0, "remote": 0},
        )
        entry["total"] += 1
        if str(wm or "").strip().lower() == "remote":
            entry["remote"] += 1

    for slug, info in grouped.items():
        remote_rate = round(info["remote"] / max(1, info["total"]), 4)
        conn.execute(
            "INSERT INTO companies "
            "(slug, canonical_name, ats_provider, remote_rate, sponsor_rate, ghost_rate, "
            "active_job_count, is_blocked, updated_at) "
            "VALUES (?, ?, ?, ?, 0.0, 0.0, ?, 0, ?) "
            "ON CONFLICT(slug) DO UPDATE SET "
            "canonical_name = excluded.canonical_name, "
            "ats_provider = COALESCE(NULLIF(excluded.ats_provider, ''), companies.ats_provider), "
            "remote_rate = excluded.remote_rate, "
            "active_job_count = excluded.active_job_count, "
            "updated_at = excluded.updated_at",
            (slug, info["name"], info["provider"], remote_rate, info["total"], ts),
        )
    conn.commit()
    return len(grouped)
