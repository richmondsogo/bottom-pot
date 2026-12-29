"""Backend storage queries and mutations for the Admin Command Center.

Supports Neon PostgreSQL with zero broad exception
handlers so ``SafetyError`` always propagates uncaught.
"""

from __future__ import annotations

import json
import re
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

_TOKEN_RE = re.compile(r'(-?)"([^"]+)"|(\S+)')
_MAX_QUERY_TOKENS = 8


def _parse_search_tokens(raw_q: str | None) -> tuple[list[str], list[str]]:
    """Split a search string into ``(include_terms, exclude_terms)``.

    Supports multi-word AND queries, quoted phrases (``"product manager"``),
    and leading ``-`` exclusions (``-intern``, ``-"us only"``).
    """
    text = (raw_q or "").strip()
    if not text:
        return [], []
    includes: list[str] = []
    excludes: list[str] = []
    for match in _TOKEN_RE.finditer(text):
        if len(includes) + len(excludes) >= _MAX_QUERY_TOKENS:
            break
        neg_flag, quoted, bare = match.groups()
        if quoted is not None:
            term = quoted.strip().lower()
            if not term:
                continue
            if neg_flag == "-":
                excludes.append(term)
            else:
                includes.append(term)
        elif bare:
            if bare.startswith("-") and len(bare) > 1:
                term = bare[1:].strip().lower()
                if term:
                    excludes.append(term)
            else:
                term = bare.strip().lower()
                if term:
                    includes.append(term)
    return includes, excludes


def _slugify_company(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")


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


def list_admin_audit_log(conn: Any, *, limit: int = 80) -> list[dict[str, Any]]:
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


_BOARD_SORT_SQL: dict[str, str] = {
    "failures": "failure_count DESC, active_job_count DESC, id ASC",
    "jobs": "active_job_count DESC, LOWER(company_name) ASC, id ASC",
    "name": "LOWER(company_name) ASC, id ASC",
    "stale": "COALESCE(last_successful_check, 0) ASC, active_job_count DESC, id ASC",
}


def query_admin_boards(
    conn: Any,
    *,
    q: str | None = None,
    status: str | None = None,
    provider: str | None = None,
    sort: str | None = "failures",
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    """SQL-native filtered, sorted, paginated query across all tracked ATS boards."""
    now = time.time()
    cap = max(1, min(300, int(limit)))
    off = max(0, int(offset))

    # Global tab counts (independent of active tab, still respecting provider + query)
    base_clauses: list[str] = []
    base_params: list[Any] = []

    prov_filter = (provider or "").strip().lower()
    if prov_filter and prov_filter != "all":
        base_clauses.append("LOWER(ats_provider) = ?")
        base_params.append(prov_filter)

    includes, excludes = _parse_search_tokens(q)
    board_search_expr = (
        "(LOWER(COALESCE(company_name, '')) LIKE ? "
        "OR LOWER(COALESCE(company_slug, '')) LIKE ? "
        "OR LOWER(COALESCE(board_token, '')) LIKE ? "
        "OR LOWER(COALESCE(ats_provider, '')) LIKE ? "
        "OR LOWER(COALESCE(board_url, '')) LIKE ?)"
    )
    for term in includes:
        like = f"%{term}%"
        base_clauses.append(board_search_expr)
        base_params.extend([like, like, like, like, like])
    for term in excludes:
        like = f"%{term}%"
        base_clauses.append(f"NOT {board_search_expr}")
        base_params.extend([like, like, like, like, like])

    base_where = f"WHERE {' AND '.join(base_clauses)}" if base_clauses else ""
    cnt_row = conn.execute(
        "SELECT "
        "COUNT(*), "
        "SUM(CASE WHEN next_scheduled_check IS NULL OR next_scheduled_check <= ? THEN 1 ELSE 0 END), "
        "SUM(CASE WHEN COALESCE(failure_count, 0) > 0 THEN 1 ELSE 0 END), "
        "SUM(CASE WHEN verification_status = 'rejected' THEN 1 ELSE 0 END) "
        f"FROM company_boards {base_where}",
        tuple([now] + base_params),
    ).fetchone()
    counts = {
        "all": int(cnt_row[0] or 0) if cnt_row else 0,
        "due": int(cnt_row[1] or 0) if cnt_row else 0,
        "failing": int(cnt_row[2] or 0) if cnt_row else 0,
        "paused": int(cnt_row[3] or 0) if cnt_row else 0,
    }

    clauses = list(base_clauses)
    params = list(base_params)
    st_filter = (status or "").strip().lower()
    if st_filter == "failing":
        clauses.append("COALESCE(failure_count, 0) > 0")
    elif st_filter == "due":
        clauses.append("(next_scheduled_check IS NULL OR next_scheduled_check <= ?)")
        params.append(now)
    elif st_filter == "paused":
        clauses.append("verification_status = 'rejected'")
    elif st_filter == "active":
        clauses.append("verification_status != 'rejected'")

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    total_row = conn.execute(f"SELECT COUNT(*) FROM company_boards {where}", tuple(params)).fetchone()
    total_count = int(total_row[0] or 0) if total_row else 0

    order_sql = _BOARD_SORT_SQL.get((sort or "failures").strip().lower(), _BOARD_SORT_SQL["failures"])
    rows = conn.execute(
        "SELECT id, company_name, company_slug, ats_provider, board_token, board_url, "
        "verification_status, monitoring_capability, last_successful_check, next_scheduled_check, "
        "failure_count, active_job_count "
        f"FROM company_boards {where} ORDER BY {order_sql} LIMIT ? OFFSET ?",
        tuple(params + [cap, off]),
    ).fetchall()

    out: list[dict[str, Any]] = []
    for r in rows:
        next_chk = float(r[9]) if r[9] is not None else None
        out.append(
            {
                "id": int(r[0]),
                "company_name": str(r[1] or ""),
                "company_slug": str(r[2] or ""),
                "ats_provider": str(r[3] or "").lower(),
                "board_token": str(r[4] or ""),
                "board_url": str(r[5] or ""),
                "verification_status": str(r[6] or ""),
                "monitoring_capability": str(r[7] or ""),
                "last_successful_check": float(r[8]) if r[8] is not None else None,
                "next_scheduled_check": next_chk,
                "failure_count": int(r[10] or 0),
                "active_job_count": int(r[11] or 0),
                "is_due": bool(next_chk is None or next_chk <= now),
            }
        )
    return {"boards": out, "total_count": total_count, "counts": counts}


def list_admin_boards(
    conn: Any,
    *,
    q: str | None = None,
    status: str | None = None,
    provider: str | None = None,
    sort: str | None = "failures",
    limit: int = 150,
    offset: int = 0,
) -> list[dict[str, Any]]:
    return query_admin_boards(
        conn, q=q, status=status, provider=provider, sort=sort, limit=limit, offset=offset
    )["boards"]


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


_JOB_SORT_SQL: dict[str, str] = {
    "checked": "m.last_checked_at DESC, m.job_id ASC",
    "posted": "COALESCE(m.posted_at, '') DESC, m.last_checked_at DESC",
    "company": "LOWER(COALESCE(m.company_name, '')) ASC, LOWER(COALESCE(m.title, '')) ASC",
    "title": "LOWER(COALESCE(m.title, '')) ASC, m.last_checked_at DESC",
}


def query_admin_jobs(
    conn: Any,
    *,
    q: str | None = None,
    company: str | None = None,
    status: str | None = None,
    provider: str | None = None,
    work_model: str | None = None,
    enrichment_state: str | None = None,
    category: str | None = None,
    eligibility_filter: str | None = None,
    sort: str | None = "checked",
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    """SQL-native multi-facet filtered, sorted, paginated query across all monitored jobs."""
    ensure_state_tables(conn)
    cap = max(1, min(200, int(limit)))
    off = max(0, int(offset))

    clauses: list[str] = []
    params: list[Any] = []

    st = (status or "").strip().lower()
    if st and st != "all":
        clauses.append("m.status = ?")
        params.append(st)

    prov = (provider or "").strip().lower()
    if prov and prov != "all":
        clauses.append("LOWER(m.ats_provider) = ?")
        params.append(prov)

    comp = (company or "").strip()
    if comp:
        comp_low = comp.lower()
        comp_slug = _slugify_company(comp)
        clauses.append(
            "(LOWER(TRIM(COALESCE(m.company_name, ''))) = ? "
            "OR LOWER(TRIM(COALESCE(m.company_slug, ''))) = ?)"
        )
        params.extend([comp_low, comp_slug or comp_low])

    wm = (work_model or "").strip().lower()
    if wm and wm != "all":
        if wm == "remote":
            clauses.append("LOWER(COALESCE(m.work_model, '')) = 'remote'")
        elif wm == "hybrid":
            clauses.append("LOWER(COALESCE(m.work_model, '')) = 'hybrid'")
        elif wm in ("onsite", "in_person", "in-person"):
            clauses.append("LOWER(COALESCE(m.work_model, '')) IN ('onsite', 'in_person', 'in-person')")
        elif wm in ("unstated", "unknown", "not_specified"):
            clauses.append("(m.work_model IS NULL OR TRIM(m.work_model) = '' OR LOWER(m.work_model) = 'unknown')")

    estate = (enrichment_state or "").strip().lower()
    if estate and estate != "all":
        if estate == "untracked":
            clauses.append("e.state IS NULL")
        else:
            clauses.append("LOWER(COALESCE(e.state, '')) = ?")
            params.append(estate)

    cat_val = (category or "").strip().lower()
    if cat_val and cat_val != "all":
        if cat_val == "uncategorized":
            clauses.append("(m.category IS NULL OR TRIM(m.category) = '')")
        else:
            clauses.append("LOWER(COALESCE(m.category, '')) = ?")
            params.append(cat_val)

    elig_val = (eligibility_filter or "").strip().lower()
    if elig_val and elig_val != "all":
        if elig_val == "hollow":
            clauses.append(
                "(m.description IS NULL OR length(TRIM(m.description)) < 120 "
                "OR m.description LIKE 'Sponsorship metadata:%' "
                "OR COALESCE(m.detail_status, 'hydrated') != 'hydrated')"
            )
        elif elig_val in ("leaked", "leaked_chrome"):
            clauses.append(
                "((m.description ILIKE '%Login%Signup%Abia%Abuja%') "
                "OR (m.description ILIKE '%Return to Homepage%Recruiter - Dashboard%') "
                "OR (m.description ILIKE '%Build your CV for free.%') "
                "OR (m.description ILIKE '%Send your application%Your Name%Abia%'))"
            )
        elif elig_val == "eligible":
            clauses.append(
                "(m.canonical_json IS NOT NULL AND pg_input_is_valid(m.canonical_json, 'jsonb') "
                "AND LOWER(COALESCE(m.canonical_json::jsonb -> 'eligibility' ->> 'classification', '')) "
                "IN ('worldwide', 'global_remote', 'likely_open', 'eligible'))"
            )
        elif elig_val == "restricted":
            clauses.append(
                "(m.canonical_json IS NOT NULL AND pg_input_is_valid(m.canonical_json, 'jsonb') "
                "AND LOWER(COALESCE(m.canonical_json::jsonb -> 'eligibility' ->> 'classification', '')) "
                "IN ('country_restricted', 'region_restricted', 'onsite_or_hybrid_local', 'onsite_local', 'likely_restricted', 'restricted'))"
            )
        elif elig_val == "unknown":
            clauses.append(
                "(m.canonical_json IS NULL OR NOT pg_input_is_valid(m.canonical_json, 'jsonb') "
                "OR COALESCE(m.canonical_json::jsonb -> 'eligibility' ->> 'classification', 'unknown') IN ('', 'unknown'))"
            )
        else:
            clauses.append(
                "(m.canonical_json IS NOT NULL AND pg_input_is_valid(m.canonical_json, 'jsonb') "
                "AND LOWER(COALESCE(m.canonical_json::jsonb -> 'eligibility' ->> 'classification', '')) = ?)"
            )
            params.append(elig_val)

    includes, excludes = _parse_search_tokens(q)
    job_search_expr = (
        "(LOWER(COALESCE(m.title, '')) LIKE ? "
        "OR LOWER(COALESCE(m.company_name, '')) LIKE ? "
        "OR LOWER(COALESCE(m.location, '')) LIKE ? "
        "OR LOWER(COALESCE(m.job_id, '')) LIKE ? "
        "OR LOWER(COALESCE(m.ats_provider, '')) LIKE ?)"
    )
    for term in includes:
        like = f"%{term}%"
        clauses.append(job_search_expr)
        params.extend([like, like, like, like, like])
    for term in excludes:
        like = f"%{term}%"
        clauses.append(f"NOT {job_search_expr}")
        params.extend([like, like, like, like, like])

    from_join = "FROM monitored_jobs m LEFT JOIN enrichment_job_states e ON e.job_id = m.job_id"
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    total_row = conn.execute(f"SELECT COUNT(*) {from_join} {where}", tuple(params)).fetchone()
    total_count = int(total_row[0] or 0) if total_row else 0

    order_sql = _JOB_SORT_SQL.get((sort or "checked").strip().lower(), _JOB_SORT_SQL["checked"])
    sql = (
        "SELECT m.job_id, m.ats_provider, m.company_name, m.title, m.location, m.work_model, "
        "m.salary, m.status, m.posted_at, m.first_discovered_at, m.last_checked_at, "
        "CASE WHEN m.canonical_json IS NOT NULL AND pg_input_is_valid(m.canonical_json, 'jsonb') "
        "THEN m.canonical_json::jsonb -> 'eligibility' ->> 'classification' ELSE NULL END, "
        "CASE WHEN m.canonical_json IS NOT NULL AND pg_input_is_valid(m.canonical_json, 'jsonb') "
        "THEN (m.canonical_json::jsonb -> 'eligibility' ->> 'llm_checked_fp') IS NOT NULL ELSE FALSE END, "
        "COALESCE(e.state, 'untracked'), "
        "COALESCE(m.category, ''), COALESCE(m.seniority, ''), COALESCE(length(m.description), 0) "
        f"{from_join} {where} ORDER BY {order_sql} LIMIT ? OFFSET ?"
    )
    rows = conn.execute(sql, tuple(params + [cap, off])).fetchall()

    out: list[dict[str, Any]] = []
    for r in rows:
        jid = str(r[0])
        elig_class = str(r[11] or "unknown")
        llm_checked = bool(r[12])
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
                "enrichment_state": str(r[13] or "untracked"),
                "category": str(r[14] or ""),
                "seniority": str(r[15] or ""),
                "desc_len": int(r[16] or 0),
            }
        )
    return {"jobs": out, "total_count": total_count}


def list_admin_jobs(
    conn: Any,
    *,
    q: str | None = None,
    company: str | None = None,
    status: str | None = None,
    provider: str | None = None,
    work_model: str | None = None,
    enrichment_state: str | None = None,
    category: str | None = None,
    eligibility_filter: str | None = None,
    sort: str | None = "checked",
    limit: int = 60,
    offset: int = 0,
) -> list[dict[str, Any]]:
    return query_admin_jobs(
        conn,
        q=q,
        company=company,
        status=status,
        provider=provider,
        work_model=work_model,
        enrichment_state=enrichment_state,
        sort=sort,
        limit=limit,
        offset=offset,
    )["jobs"]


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
    row = conn.execute("SELECT job_id FROM monitored_jobs WHERE job_id = ?", (job_id,)).fetchone()
    if row is None:
        return False
    conn.execute("UPDATE monitored_jobs SET status = ? WHERE job_id = ?", (status, job_id))
    _bump_store_version_safe(conn)
    conn.commit()
    return True


def _bump_store_version_safe(conn: Any) -> None:
    try:
        conn.execute("SAVEPOINT admin_bump_ver")
        conn.execute("UPDATE registry_meta SET value = value + 1 WHERE key = 'store_version'")
        conn.execute("RELEASE SAVEPOINT admin_bump_ver")
    except SafetyError:
        raise
    except DB_ERRORS:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT admin_bump_ver")
            conn.execute("RELEASE SAVEPOINT admin_bump_ver")
        except SafetyError:
            raise
        except DB_ERRORS:
            pass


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
            parsed = json.loads(raw_cj)
            if isinstance(parsed, dict) and isinstance(parsed.get("eligibility"), dict):
                parsed["eligibility"].pop("llm_checked_fp", None)
                raw_cj = json.dumps(parsed, separators=(",", ":"), sort_keys=True)
        except ValueError:
            pass
    conn.execute(
        "UPDATE monitored_jobs SET canonical_json = ?, status = 'active' WHERE job_id = ?",
        (raw_cj, job_id),
    )
    ensure_state_tables(conn)
    transition_job_state(conn, job_id, "hydrated")
    _bump_store_version_safe(conn)
    conn.commit()
    return True


def batch_update_admin_jobs(conn: Any, job_ids: list[str], *, action: str) -> int:
    """Apply ``hide``, ``restore``, or ``requeue`` across up to 100 job IDs."""
    clean_ids = [jid.strip() for jid in job_ids if isinstance(jid, str) and jid.strip()][:100]
    if not clean_ids:
        return 0
    updated = 0
    for jid in clean_ids:
        if action == "hide":
            if update_admin_job_status(conn, jid, status="closed"):
                updated += 1
        elif action == "restore":
            if update_admin_job_status(conn, jid, status="active"):
                updated += 1
        elif action == "requeue":
            if requeue_job_for_enrichment(conn, jid):
                updated += 1
    return updated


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
