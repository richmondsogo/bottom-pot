"""Privacy-safe, zero-cookie first-party daily-rollup analytics & growth queries."""

from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from src.core.countries import normalize_country_code
from src.core.exceptions import SafetyError
from src.storage.db_conn import DB_ERRORS

ALLOWED_ANALYTICS_EVENTS: frozenset[str] = frozenset(
    {
        "page_view",
        "search_submitted",
        "search_zero_results",
        "job_opened",
        "apply_clicked",
        "country_selected",
        "job_saved",
        "listing_shared",
    }
)

ALLOWED_DIMENSION_KEYS: frozenset[str] = frozenset(
    {
        "route",
        "referrer",
        "visitor_country",
        "device",
        "has_query",
        "work_model",
        "country",
        "provider",
        "category",
        "eligibility_status",
        "apply_kind",
        "surface",
    }
)

_SAFE_TOKEN_RE = re.compile(r"^[a-z0-9_./-]{1,64}$")
_SAFE_HOST_RE = re.compile(r"^[a-z0-9.-]{1,64}$")
_DYNAMIC_ROUTE_PREFIXES = (
    ("/jobs/", "/jobs"),
    ("/companies/", "/companies"),
    ("/roles/", "/roles"),
)

_CREATE_ANALYTICS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS analytics_daily_events (
    day DATE NOT NULL,
    event_name TEXT NOT NULL,
    dim_key TEXT NOT NULL DEFAULT '',
    dim_value TEXT NOT NULL DEFAULT '',
    count INTEGER NOT NULL DEFAULT 0,
    updated_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (day, event_name, dim_key, dim_value)
)
"""

_EVENT_TIMESERIES_MAP = {
    "page_view": "page_views",
    "search_submitted": "searches",
    "job_opened": "job_opens",
    "apply_clicked": "apply_clicks",
}


def ensure_analytics_table(conn: Any) -> None:
    """Create the compact daily rollup table used by /admin Growth & Analytics."""
    conn.execute(_CREATE_ANALYTICS_TABLE_SQL)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_analytics_daily_day_event "
        "ON analytics_daily_events(day DESC, event_name)"
    )
    conn.commit()


def sanitize_dimension_value(key: str, raw: str | None) -> str | None:
    """Normalize and allowlist an analytics dimension; never retain raw queries, emails, or IPs."""
    if key not in ALLOWED_DIMENSION_KEYS or raw is None:
        return None
    val = str(raw).strip()
    if not val:
        return "direct" if key == "referrer" else None

    if key in ("country", "visitor_country"):
        norm = normalize_country_code(val)
        return norm.upper() if norm and len(norm) == 2 else None

    if key == "route":
        path = val.split("?", 1)[0].split("#", 1)[0].strip().lower()
        if not path.startswith("/"):
            path = f"/{path}"
        path = path.rstrip("/") or "/"
        for prefix, collapsed in _DYNAMIC_ROUTE_PREFIXES:
            if path.startswith(prefix):
                return collapsed
        if _SAFE_TOKEN_RE.match(path):
            return path
        return "/other"

    if key == "referrer":
        candidate = val.lower()
        if candidate in ("direct", "none", "(direct)"):
            return "direct"
        parsed = urlsplit(candidate if "://" in candidate else f"https://{candidate}")
        host = (parsed.hostname or "").strip().lower().removeprefix("www.")
        if not host or host in ("localhost", "127.0.0.1", "0.0.0.0") or host.endswith(".local"):
            return "direct"
        if _SAFE_HOST_RE.match(host) and "." in host:
            return host
        return "direct"

    lowered = val.lower()
    if key == "has_query":
        return "1" if lowered in ("1", "true", "yes") else "0"
    if key == "device":
        if lowered in ("mobile", "desktop", "tablet"):
            return lowered
        return "unknown"
    if key == "apply_kind":
        return lowered if lowered in ("direct", "email", "fallback") else "other"

    return lowered if _SAFE_TOKEN_RE.match(lowered) else None


def record_analytics_event(
    conn: Any,
    event_name: str,
    dimensions: dict[str, str | None] | None = None,
    *,
    now: float | None = None,
) -> bool:
    """Increment the daily counter and up to 4 sanitized dimension rollups."""
    clean_event = (event_name or "").strip().lower()
    if clean_event not in ALLOWED_ANALYTICS_EVENTS:
        return False

    ts = time.time() if now is None else float(now)
    day_utc = datetime.fromtimestamp(ts, tz=timezone.utc).date()

    rows: list[tuple[date, str, str, str, float]] = [(day_utc, clean_event, "", "", ts)]
    if dimensions:
        added = 0
        for dim_key, dim_raw in dimensions.items():
            if added >= 4:
                break
            clean_key = str(dim_key or "").strip().lower()
            clean_val = sanitize_dimension_value(clean_key, dim_raw)
            if clean_val is None:
                continue
            rows.append((day_utc, clean_event, clean_key, clean_val, ts))
            added += 1

    ensure_analytics_table(conn)
    for row_day, row_event, row_dk, row_dv, row_ts in rows:
        conn.execute(
            """
            INSERT INTO analytics_daily_events (day, event_name, dim_key, dim_value, count, updated_at)
            VALUES (?, ?, ?, ?, 1, ?)
            ON CONFLICT (day, event_name, dim_key, dim_value)
            DO UPDATE SET count = analytics_daily_events.count + 1, updated_at = EXCLUDED.updated_at
            """,
            (row_day, row_event, row_dk, row_dv, row_ts),
        )
    conn.commit()
    return True


def compute_delta_pct(current: float, previous: float) -> float | None:
    """Return rounded percentage delta vs prior period, or None when prior baseline is 0."""
    if previous <= 0:
        return None
    return round(((current - previous) / previous) * 100.0, 1)


def _safe_query(
    conn: Any,
    savepoint: str,
    sql: str,
    params: tuple[Any, ...] = (),
) -> list[tuple[Any, ...]]:
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        rows = conn.execute(sql, params).fetchall()
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        return list(rows)
    except SafetyError:
        raise
    except DB_ERRORS:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        except SafetyError:
            raise
        except DB_ERRORS:
            pass
        return []


def _build_kpi(current: int, previous: int) -> dict[str, Any]:
    return {
        "current": int(current),
        "previous": int(previous),
        "delta_pct": compute_delta_pct(float(current), float(previous)),
    }


def _to_breakdown_rows(rows: list[tuple[Any, ...]]) -> list[dict[str, Any]]:
    total = sum(int(r[1] or 0) for r in rows)
    out: list[dict[str, Any]] = []
    for label, cnt in rows[:8]:
        n = int(cnt or 0)
        if n <= 0:
            continue
        share = round((n / total) * 100.0, 1) if total > 0 else 0.0
        out.append({"label": str(label or "unknown"), "count": n, "share_pct": share})
    return out


def query_growth_dashboard(
    conn: Any,
    *,
    days: int = 30,
    now: float | None = None,
) -> dict[str, Any]:
    """Assemble Vercel-style traffic, funnel, supply, and growth tool metrics from PostgreSQL."""
    eff_days = days if days in (7, 30, 90) else 30
    ts = time.time() if now is None else float(now)
    end_date = datetime.fromtimestamp(ts, tz=timezone.utc).date()
    start_date = end_date - timedelta(days=eff_days - 1)
    prev_end_date = start_date - timedelta(days=1)
    prev_start_date = prev_end_date - timedelta(days=eff_days - 1)

    start_ts = datetime(start_date.year, start_date.month, start_date.day, tzinfo=timezone.utc).timestamp()
    end_ts = datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, tzinfo=timezone.utc).timestamp() + 0.999
    prev_start_ts = datetime(
        prev_start_date.year, prev_start_date.month, prev_start_date.day, tzinfo=timezone.utc
    ).timestamp()
    prev_end_ts = start_ts - 0.001

    prev_start_dt = datetime.fromtimestamp(prev_start_ts, tz=timezone.utc)
    prev_end_dt = datetime.fromtimestamp(prev_end_ts, tz=timezone.utc)
    start_dt = datetime.fromtimestamp(start_ts, tz=timezone.utc)
    end_dt = datetime.fromtimestamp(end_ts, tz=timezone.utc)

    # 1. Rollup totals for current & previous window
    cur_totals: dict[str, int] = {}
    prev_totals: dict[str, int] = {}
    for ev_name, cnt in _safe_query(
        conn,
        "gr_cur_totals",
        "SELECT event_name, COALESCE(SUM(count), 0) FROM analytics_daily_events "
        "WHERE dim_key = '' AND day >= ? AND day <= ? GROUP BY event_name",
        (start_date, end_date),
    ):
        cur_totals[str(ev_name)] = int(cnt or 0)
    for ev_name, cnt in _safe_query(
        conn,
        "gr_prev_totals",
        "SELECT event_name, COALESCE(SUM(count), 0) FROM analytics_daily_events "
        "WHERE dim_key = '' AND day >= ? AND day <= ? GROUP BY event_name",
        (prev_start_date, prev_end_date),
    ):
        prev_totals[str(ev_name)] = int(cnt or 0)

    # 2. Timeseries buckets
    series_map: dict[str, dict[str, Any]] = {}
    for offset in range(eff_days):
        d_str = (start_date + timedelta(days=offset)).isoformat()
        series_map[d_str] = {
            "date": d_str,
            "page_views": 0,
            "searches": 0,
            "job_opens": 0,
            "apply_clicks": 0,
            "new_jobs": 0,
            "new_subscribers": 0,
        }

    for day_val, ev_name, cnt in _safe_query(
        conn,
        "gr_ev_series",
        "SELECT day, event_name, COALESCE(SUM(count), 0) FROM analytics_daily_events "
        "WHERE dim_key = '' AND day >= ? AND day <= ? "
        "AND event_name IN ('page_view', 'search_submitted', 'job_opened', 'apply_clicked') "
        "GROUP BY day, event_name",
        (start_date, end_date),
    ):
        key = day_val.isoformat() if isinstance(day_val, (date, datetime)) else str(day_val)[:10]
        field = _EVENT_TIMESERIES_MAP.get(str(ev_name))
        if key in series_map and field:
            series_map[key][field] += int(cnt or 0)

    # 3. Supply & board discovery metrics from existing monitored_jobs / company_boards
    new_jobs_cur = 0
    new_jobs_prev = 0
    nj_rows = _safe_query(
        conn,
        "gr_new_jobs",
        "SELECT "
        "COUNT(*) FILTER (WHERE first_discovered_at >= ? AND first_discovered_at <= ?), "
        "COUNT(*) FILTER (WHERE first_discovered_at >= ? AND first_discovered_at <= ?) "
        "FROM monitored_jobs",
        (start_ts, end_ts, prev_start_ts, prev_end_ts),
    )
    if nj_rows:
        new_jobs_cur = int(nj_rows[0][0] or 0)
        new_jobs_prev = int(nj_rows[0][1] or 0)

    for day_val, cnt in _safe_query(
        conn,
        "gr_new_jobs_series",
        "SELECT to_timestamp(first_discovered_at)::date, COUNT(*) FROM monitored_jobs "
        "WHERE first_discovered_at >= ? AND first_discovered_at <= ? GROUP BY 1",
        (start_ts, end_ts),
    ):
        key = day_val.isoformat() if isinstance(day_val, (date, datetime)) else str(day_val)[:10]
        if key in series_map:
            series_map[key]["new_jobs"] += int(cnt or 0)

    new_boards_cur = 0
    new_boards_prev = 0
    nb_rows = _safe_query(
        conn,
        "gr_new_boards",
        "SELECT "
        "COUNT(*) FILTER (WHERE first_discovered_at >= ? AND first_discovered_at <= ?), "
        "COUNT(*) FILTER (WHERE first_discovered_at >= ? AND first_discovered_at <= ?) "
        "FROM company_boards",
        (start_ts, end_ts, prev_start_ts, prev_end_ts),
    )
    if nb_rows:
        new_boards_cur = int(nb_rows[0][0] or 0)
        new_boards_prev = int(nb_rows[0][1] or 0)

    # 4. Subscribers growth
    new_subs_cur = 0
    new_subs_prev = 0
    total_subscribers = 0
    sub_rows = _safe_query(
        conn,
        "gr_subs_totals",
        "SELECT "
        "COUNT(*), "
        "COUNT(*) FILTER (WHERE subscribed_at >= ? AND subscribed_at <= ?), "
        "COUNT(*) FILTER (WHERE subscribed_at >= ? AND subscribed_at <= ?) "
        "FROM subscriptions",
        (start_dt, end_dt, prev_start_dt, prev_end_dt),
    )
    if sub_rows:
        total_subscribers = int(sub_rows[0][0] or 0)
        new_subs_cur = int(sub_rows[0][1] or 0)
        new_subs_prev = int(sub_rows[0][2] or 0)

    for day_val, cnt in _safe_query(
        conn,
        "gr_subs_series",
        "SELECT subscribed_at::date, COUNT(*) FROM subscriptions "
        "WHERE subscribed_at >= ? AND subscribed_at <= ? GROUP BY 1",
        (start_dt, end_dt),
    ):
        key = day_val.isoformat() if isinstance(day_val, (date, datetime)) else str(day_val)[:10]
        if key in series_map:
            series_map[key]["new_subscribers"] += int(cnt or 0)

    # 5. Breakdowns (top 8 each)
    def _dim_breakdown(sp: str, event_name: str, dim_key: str) -> list[dict[str, Any]]:
        rows = _safe_query(
            conn,
            sp,
            "SELECT dim_value, COALESCE(SUM(count), 0) AS total_cnt "
            "FROM analytics_daily_events "
            "WHERE event_name = ? AND dim_key = ? AND day >= ? AND day <= ? "
            "GROUP BY dim_value ORDER BY total_cnt DESC LIMIT 8",
            (event_name, dim_key, start_date, end_date),
        )
        return _to_breakdown_rows(rows)

    top_routes = _dim_breakdown("gr_dim_routes", "page_view", "route")
    top_referrers = _dim_breakdown("gr_dim_refs", "page_view", "referrer")
    top_visitor_countries = _dim_breakdown("gr_dim_vcc", "page_view", "visitor_country")
    top_applicant_countries = _dim_breakdown("gr_dim_acc", "country_selected", "country")
    top_apply_categories = _dim_breakdown("gr_dim_acat", "apply_clicked", "category")
    top_apply_providers = _dim_breakdown("gr_dim_aprov", "apply_clicked", "provider")

    # 6. Supply vs Apply Clicks by Category
    supply_counts: dict[str, int] = {}
    for cat, cnt in _safe_query(
        conn,
        "gr_cat_supply",
        "SELECT COALESCE(LOWER(category), 'other'), COUNT(*) FROM monitored_jobs "
        "WHERE status = 'active' GROUP BY 1",
    ):
        supply_counts[str(cat or "other")] = int(cnt or 0)

    apply_cat_counts = {row["label"]: int(row["count"]) for row in top_apply_categories}
    all_cats = sorted(
        set(supply_counts.keys()) | set(apply_cat_counts.keys()),
        key=lambda c: supply_counts.get(c, 0),
        reverse=True,
    )
    supply_by_category = [
        {
            "category": cat,
            "active_jobs": supply_counts.get(cat, 0),
            "apply_clicks": apply_cat_counts.get(cat, 0),
        }
        for cat in all_cats[:8]
    ]

    # 7. SEO indexable footprint (SQL-only aggregates, zero canonical_json streaming)
    active_leaf_jobs = 0
    salary_disclosed_pct = 0.0
    eligibility_verified_pct = 0.0
    seo_rows = _safe_query(
        conn,
        "gr_seo_jobs",
        "SELECT "
        "COUNT(*), "
        "COUNT(*) FILTER (WHERE salary IS NOT NULL AND TRIM(salary) != ''), "
        "COUNT(*) FILTER ("
        "  WHERE canonical_json IS NOT NULL "
        "  AND pg_input_is_valid(canonical_json, 'jsonb') "
        "  AND LOWER(COALESCE(canonical_json::jsonb -> 'eligibility' ->> 'classification', 'unknown')) "
        "      NOT IN ('', 'unknown')"
        ") "
        "FROM monitored_jobs WHERE status = 'active'",
    )
    if seo_rows and int(seo_rows[0][0] or 0) > 0:
        active_leaf_jobs = int(seo_rows[0][0])
        salary_disclosed_pct = round((int(seo_rows[0][1] or 0) / active_leaf_jobs) * 100.0, 1)
        eligibility_verified_pct = round((int(seo_rows[0][2] or 0) / active_leaf_jobs) * 100.0, 1)

    comp_rows = _safe_query(
        conn,
        "gr_seo_comp",
        "SELECT COUNT(*) FROM companies WHERE is_blocked = 0 AND active_job_count > 0",
    )
    indexable_companies = int(comp_rows[0][0] or 0) if comp_rows else 0

    board_rows = _safe_query(
        conn,
        "gr_seo_boards",
        "SELECT COUNT(*) FROM company_boards "
        "WHERE monitoring_capability = 'supported' AND verification_status != 'rejected'",
    )
    active_boards = int(board_rows[0][0] or 0) if board_rows else 0

    rollup_rows_res = _safe_query(conn, "gr_rollup_cnt", "SELECT COUNT(*) FROM analytics_daily_events")
    rollup_rows = int(rollup_rows_res[0][0] or 0) if rollup_rows_res else 0

    # 8. Top alert topics (aggregated only, zero raw emails in JSON)
    top_alert_topics = [
        {"topic": str(topic), "count": int(cnt or 0)}
        for topic, cnt in _safe_query(
            conn,
            "gr_alert_topics",
            "SELECT LOWER(TRIM(search_query)), COUNT(*) FROM subscriptions "
            "WHERE TRIM(COALESCE(search_query, '')) != '' "
            "GROUP BY 1 ORDER BY 2 DESC LIMIT 10",
        )
    ]

    page_views_cur = cur_totals.get("page_view", 0)
    searches_cur = cur_totals.get("search_submitted", 0)
    zero_res_cur = cur_totals.get("search_zero_results", 0)
    opens_cur = cur_totals.get("job_opened", 0)
    applies_cur = cur_totals.get("apply_clicked", 0)

    apply_ctr_pct = round((applies_cur / opens_cur) * 100.0, 1) if opens_cur > 0 else 0.0
    zero_result_rate_pct = round((zero_res_cur / searches_cur) * 100.0, 1) if searches_cur > 0 else 0.0

    def _conv(num: int, den: int) -> float:
        return round((num / den) * 100.0, 1) if den > 0 else 0.0

    funnel = [
        {"id": "page_views", "label": "Page views", "count": page_views_cur, "conversion_pct": 100.0 if page_views_cur > 0 else 0.0},
        {"id": "searches", "label": "Searches", "count": searches_cur, "conversion_pct": _conv(searches_cur, page_views_cur)},
        {"id": "job_opens", "label": "Jobs opened", "count": opens_cur, "conversion_pct": _conv(opens_cur, searches_cur)},
        {"id": "apply_clicks", "label": "Apply clicks", "count": applies_cur, "conversion_pct": _conv(applies_cur, opens_cur)},
        {"id": "subscribers", "label": "Alert subscribers", "count": new_subs_cur, "conversion_pct": _conv(new_subs_cur, page_views_cur)},
    ]

    return {
        "window_days": eff_days,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "kpis": {
            "page_views": _build_kpi(page_views_cur, prev_totals.get("page_view", 0)),
            "searches": _build_kpi(searches_cur, prev_totals.get("search_submitted", 0)),
            "job_opens": _build_kpi(opens_cur, prev_totals.get("job_opened", 0)),
            "apply_clicks": _build_kpi(applies_cur, prev_totals.get("apply_clicked", 0)),
            "new_jobs_indexed": _build_kpi(new_jobs_cur, new_jobs_prev),
            "new_boards_discovered": _build_kpi(new_boards_cur, new_boards_prev),
            "new_subscribers": _build_kpi(new_subs_cur, new_subs_prev),
            "apply_ctr_pct": apply_ctr_pct,
            "zero_result_rate_pct": zero_result_rate_pct,
            "total_subscribers": total_subscribers,
        },
        "timeseries": list(series_map.values()),
        "funnel": funnel,
        "breakdowns": {
            "top_routes": top_routes,
            "top_referrers": top_referrers,
            "top_visitor_countries": top_visitor_countries,
            "top_applicant_countries": top_applicant_countries,
            "top_apply_categories": top_apply_categories,
            "top_apply_providers": top_apply_providers,
        },
        "growth_tools": {
            "seo_footprint": {
                "active_leaf_jobs": active_leaf_jobs,
                "indexable_companies": indexable_companies,
                "active_boards": active_boards,
                "salary_disclosed_pct": salary_disclosed_pct,
                "eligibility_verified_pct": eligibility_verified_pct,
            },
            "supply_by_category": supply_by_category,
            "top_alert_topics": top_alert_topics,
            "telemetry_status": {
                "first_party_active": True,
                "vercel_analytics_enabled": True,
                "retention_days": 365,
                "rollup_rows": rollup_rows,
            },
        },
    }


def list_subscribers_for_export(conn: Any) -> list[tuple[str, str, str]]:
    """Return (email, search_query, subscribed_at_iso) rows for admin CSV export."""
    rows = _safe_query(
        conn,
        "gr_sub_export",
        "SELECT email, COALESCE(search_query, ''), subscribed_at FROM subscriptions "
        "ORDER BY subscribed_at DESC",
    )
    out: list[tuple[str, str, str]] = []
    for email, query, sub_at in rows:
        sub_iso = sub_at.isoformat() if isinstance(sub_at, (date, datetime)) else str(sub_at or "")
        out.append((str(email or ""), str(query or ""), sub_iso))
    return out


def prune_analytics_events(conn: Any, *, keep_days: int = 365, now: float | None = None) -> int:
    """Prune daily analytics rollups older than ``keep_days``."""
    ts = time.time() if now is None else float(now)
    cutoff = datetime.fromtimestamp(ts, tz=timezone.utc).date() - timedelta(days=max(1, int(keep_days)))
    cur = conn.execute("DELETE FROM analytics_daily_events WHERE day < ?", (cutoff,))
    return max(0, int(cur.rowcount or 0))
