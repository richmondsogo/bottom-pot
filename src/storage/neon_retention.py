"""Neon Free Tier storage pruning & TTL retention (PostgreSQL).

Keeps Neon comfortably inside free-tier storage (0.5-1 GB) and egress limits by:
- Pruning inactive/unseen monitored_jobs older than 7 days
- Pruning RSS/feed monitored_jobs older than 21 days (or past closing_date)
- Pruning expired eligibility_llm_cache entries (>90 days) and old terminal state rows (>30 days)
"""

from __future__ import annotations

import time
from datetime import date, datetime, timezone
from typing import Any

from src.core.exceptions import SafetyError
from src.storage.db_conn import DB_ERRORS

RSS_FEED_PROVIDERS: tuple[str, ...] = (
    "rss",
    "feed",
    "atom",
    "myjobmag",
    "hotnigerianjobs",
    "jobberman",
    "generic_rss",
    "generic_sitemap",
    "simplifyjobs",
    "stapply",
    "himalayas",
)


def _safe_delete_optional_table(conn: Any, savepoint: str, sql: str, params: tuple[Any, ...]) -> int:
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        cur = conn.execute(sql, params)
        deleted = max(0, int(cur.rowcount or 0))
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        return deleted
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
        return 0


def prune_neon_storage(
    conn: Any,
    *,
    now: float | None = None,
    unseen_days: int = 5,
    rss_ttl_days: int = 21,
    hollow_shell_hours: int = 48,
    stale_active_days: int = 90,
    cache_ttl_days: int = 90,
    state_ttl_days: int = 30,
) -> dict[str, int]:
    """Run bounded retention deletes across monitored_jobs and additive enrichment tables."""
    ts = time.time() if now is None else float(now)
    today = datetime.fromtimestamp(ts, tz=timezone.utc).date()

    unseen_cutoff = ts - max(1, int(unseen_days)) * 86400.0
    rss_cutoff = ts - max(1, int(rss_ttl_days)) * 86400.0
    hollow_cutoff = ts - max(1, int(hollow_shell_hours)) * 3600.0
    stale_active_iso = datetime.fromtimestamp(
        ts - max(1, int(stale_active_days)) * 86400.0, tz=timezone.utc
    ).isoformat()
    cache_cutoff = ts - max(1, int(cache_ttl_days)) * 86400.0
    state_cutoff = ts - max(1, int(state_ttl_days)) * 86400.0

    # Collect canonical URLs of expiring/deleted rows for Push Indexing URL_DELETED notifications
    from src.api.seo_pages import canonical_job_url_for_fields

    deleted_urls: list[str] = []
    unseen_preview = conn.execute(
        "SELECT job_id, COALESCE(company_slug, company_name), title FROM monitored_jobs "
        "WHERE status IN ('inactive', 'closed', 'expired') "
        "AND last_checked_at IS NOT NULL AND last_checked_at < ?",
        (unseen_cutoff,),
    ).fetchall()
    for jid, comp, ttl in unseen_preview:
        deleted_urls.append(canonical_job_url_for_fields(str(jid), comp, ttl))

    # 1. Prune inactive/closed/expired monitored_jobs > 7 days (never delete moderation blocks/flags/rejections)
    cur_unseen = conn.execute(
        "DELETE FROM monitored_jobs WHERE status IN ('inactive', 'closed', 'expired') "
        "AND last_checked_at IS NOT NULL AND last_checked_at < ?",
        (unseen_cutoff,),
    )
    pruned_unseen = max(0, int(cur_unseen.rowcount or 0))

    # 2. Prune RSS/feed & boardless external jobs (SimplifyJobs/Stapply/unmonitored) > 21-day TTL or past closing_date
    marks = ",".join("?" for _ in RSS_FEED_PROVIDERS)
    rss_ttl_preview = conn.execute(
        f"SELECT job_id, COALESCE(company_slug, company_name), title FROM monitored_jobs "
        f"WHERE (LOWER(ats_provider) IN ({marks}) OR board_id IS NULL) "
        "AND status = 'active' AND last_checked_at IS NOT NULL AND last_checked_at < ?",
        (*RSS_FEED_PROVIDERS, rss_cutoff),
    ).fetchall()
    for jid, comp, ttl in rss_ttl_preview:
        deleted_urls.append(canonical_job_url_for_fields(str(jid), comp, ttl))

    cur_rss_ttl = conn.execute(
        f"DELETE FROM monitored_jobs "
        f"WHERE (LOWER(ats_provider) IN ({marks}) OR board_id IS NULL) "
        "AND status = 'active' AND last_checked_at IS NOT NULL AND last_checked_at < ?",
        (*RSS_FEED_PROVIDERS, rss_cutoff),
    )
    pruned_rss = max(0, int(cur_rss_ttl.rowcount or 0))

    # Also check RSS/boardless active rows with explicit closing_date in canonical_json (SQL-side extract)
    rss_rows = conn.execute(
        f"SELECT job_id, COALESCE(company_slug, company_name), title, "
        "CASE WHEN pg_input_is_valid(canonical_json, 'jsonb') THEN "
        "COALESCE(canonical_json::jsonb ->> 'closing_date', canonical_json::jsonb -> 'eligibility' ->> 'closing_date') "
        "ELSE NULL END "
        f"FROM monitored_jobs "
        f"WHERE (LOWER(ats_provider) IN ({marks}) OR board_id IS NULL) "
        "AND status = 'active' AND canonical_json IS NOT NULL AND canonical_json LIKE '%closing_date%'",
        RSS_FEED_PROVIDERS,
    ).fetchall()
    expired_rss_ids: list[str] = []
    for jid, comp, ttl, closing in rss_rows:
        if isinstance(closing, str):
            try:
                if date.fromisoformat(closing.strip()) < today:
                    expired_rss_ids.append(str(jid))
                    deleted_urls.append(canonical_job_url_for_fields(str(jid), comp, ttl))
            except ValueError:
                continue
    for jid in expired_rss_ids:
        cur_exp = conn.execute("DELETE FROM monitored_jobs WHERE job_id = ?", (jid,))
        pruned_rss += max(0, int(cur_exp.rowcount or 0))

    # 2b. Prune hollow shells (empty / <120 chars / "Sponsorship metadata:"-only) older than hollow_shell_hours
    hollow_where = (
        "status = 'active' AND first_discovered_at IS NOT NULL AND first_discovered_at < ? "
        "AND ("
        "description IS NULL OR length(TRIM(description)) < 120 "
        "OR description LIKE 'Sponsorship metadata:%' "
        "OR detail_status != 'hydrated'"
        ")"
    )
    hollow_preview = conn.execute(
        f"SELECT job_id, COALESCE(company_slug, company_name), title FROM monitored_jobs WHERE {hollow_where}",
        (hollow_cutoff,),
    ).fetchall()
    for jid, comp, ttl in hollow_preview:
        deleted_urls.append(canonical_job_url_for_fields(str(jid), comp, ttl))
    cur_hollow = conn.execute(f"DELETE FROM monitored_jobs WHERE {hollow_where}", (hollow_cutoff,))
    pruned_hollow = max(0, int(cur_hollow.rowcount or 0))

    # 2c. Prune junk/generic titles and multi-job roundup digest posts
    junk_where = (
        "status = 'active' AND ("
        "length(TRIM(COALESCE(title, ''))) <= 5 "
        "OR LOWER(TRIM(COALESCE(title, ''))) IN ("
        "'jobs', 'job', 'vacancy', 'vacancies', 'careers', 'hiring', "
        "'job vacancies', 'latest jobs', 'job openings', 'current vacancies', "
        "'open vacancies', 'career opportunities', 'job opportunities', "
        "'job recruitment', 'multiple vacancies', 'various positions', "
        "'urgent vacancies', 'ongoing recruitment', 'graduate vacancies', 'recruitment') "
        "OR title ~* '(?:recruitment|vacancies|openings)\\s*\\(\\s*\\d+\\s*positions?\\s*\\)'"
        ")"
    )
    junk_preview = conn.execute(
        f"SELECT job_id, COALESCE(company_slug, company_name), title FROM monitored_jobs WHERE {junk_where}"
    ).fetchall()
    for jid, comp, ttl in junk_preview:
        deleted_urls.append(canonical_job_url_for_fields(str(jid), comp, ttl))
    cur_junk = conn.execute(f"DELETE FROM monitored_jobs WHERE {junk_where}")
    pruned_junk = max(0, int(cur_junk.rowcount or 0))

    # 2d. Prune stale non-evergreen active rows older than stale_active_days,
    # keeping live monitored-board roles confirmed active within the past 14 days.
    live_board_grace_cutoff = ts - 14 * 86400.0
    stale_where = (
        "status = 'active' AND posted_at IS NOT NULL AND TRIM(posted_at) != '' "
        "AND posted_at < ? "
        "AND COALESCE(canonical_json, '') NOT LIKE '%\"evergreen\"%' "
        "AND (board_id IS NULL OR last_checked_at IS NULL OR last_checked_at < ?)"
    )
    stale_preview = conn.execute(
        f"SELECT job_id, COALESCE(company_slug, company_name), title FROM monitored_jobs WHERE {stale_where}",
        (stale_active_iso, live_board_grace_cutoff),
    ).fetchall()
    for jid, comp, ttl in stale_preview:
        deleted_urls.append(canonical_job_url_for_fields(str(jid), comp, ttl))
    cur_stale = conn.execute(
        f"DELETE FROM monitored_jobs WHERE {stale_where}",
        (stale_active_iso, live_board_grace_cutoff),
    )
    pruned_stale = max(0, int(cur_stale.rowcount or 0))

    # 3. Prune expired enrichment cache & terminal state rows safely
    pruned_cache = _safe_delete_optional_table(
        conn,
        "prune_llm_cache",
        "DELETE FROM eligibility_llm_cache WHERE created_at < ?",
        (cache_cutoff,),
    )
    pruned_states = _safe_delete_optional_table(
        conn,
        "prune_enrichment_states",
        "DELETE FROM enrichment_job_states WHERE state IN ('published', 'dead_letter') AND updated_at < ? "
        "AND NOT EXISTS (SELECT 1 FROM monitored_jobs m WHERE m.job_id = enrichment_job_states.job_id AND m.status = 'active')",
        (state_cutoff,),
    )
    analytics_cutoff = datetime.fromtimestamp(ts - 365 * 86400.0, tz=timezone.utc).date()
    pruned_analytics = _safe_delete_optional_table(
        conn,
        "prune_analytics_daily",
        "DELETE FROM analytics_daily_events WHERE day < ?",
        (analytics_cutoff,),
    )

    conn.commit()
    return {
        "pruned_unseen_jobs": pruned_unseen,
        "pruned_rss_jobs": pruned_rss,
        "pruned_hollow_shells": pruned_hollow,
        "pruned_junk_titles": pruned_junk,
        "pruned_stale_active": pruned_stale,
        "pruned_cache_rows": pruned_cache,
        "pruned_state_rows": pruned_states,
        "pruned_analytics_rows": pruned_analytics,
        "deleted_urls": list(dict.fromkeys(deleted_urls)),
    }


async def prune_neon_and_notify_deleted(
    conn: Any,
    *,
    now: float | None = None,
    unseen_days: int = 7,
    rss_ttl_days: int = 21,
    transport: Any = None,
) -> dict[str, Any]:
    """Prune expired/unseen jobs and push ``URL_DELETED`` to Google Indexing API & IndexNow."""
    from src.api.push_indexing import notify_job_urls

    result = prune_neon_storage(
        conn,
        now=now,
        unseen_days=unseen_days,
        rss_ttl_days=rss_ttl_days,
    )
    deleted_urls = result.get("deleted_urls") or []
    if deleted_urls:
        result["push_indexing"] = await notify_job_urls(
            deleted_urls,
            action="URL_DELETED",
            transport=transport,
        )
    return result
