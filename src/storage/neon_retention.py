"""Neon Free Tier storage pruning & TTL retention (SQLite & PostgreSQL compatible).

Keeps Neon comfortably inside free-tier storage (0.5-1 GB) and egress limits by:
- Pruning inactive/unseen monitored_jobs older than 7 days
- Pruning RSS/feed monitored_jobs older than 21 days (or past closing_date)
- Pruning expired eligibility_llm_cache entries (>90 days) and old terminal state rows (>30 days)
"""

from __future__ import annotations

import json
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
    unseen_days: int = 7,
    rss_ttl_days: int = 21,
    cache_ttl_days: int = 90,
    state_ttl_days: int = 30,
) -> dict[str, int]:
    """Run bounded retention deletes across monitored_jobs and additive enrichment tables."""
    ts = time.time() if now is None else float(now)
    today = datetime.fromtimestamp(ts, tz=timezone.utc).date()

    unseen_cutoff = ts - max(1, int(unseen_days)) * 86400.0
    rss_cutoff = ts - max(1, int(rss_ttl_days)) * 86400.0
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

    # Also check RSS/boardless active rows with explicit closing_date in canonical_json
    rss_rows = conn.execute(
        f"SELECT job_id, COALESCE(company_slug, company_name), title, canonical_json FROM monitored_jobs "
        f"WHERE (LOWER(ats_provider) IN ({marks}) OR board_id IS NULL) "
        "AND status = 'active' AND canonical_json IS NOT NULL AND canonical_json LIKE '%closing_date%'",
        RSS_FEED_PROVIDERS,
    ).fetchall()
    expired_rss_ids: list[str] = []
    for jid, comp, ttl, raw_json in rss_rows:
        try:
            payload = json.loads(raw_json)
        except ValueError:
            continue
        closing = (payload.get("closing_date") or (payload.get("eligibility") or {}).get("closing_date"))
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

    conn.commit()
    return {
        "pruned_unseen_jobs": pruned_unseen,
        "pruned_rss_jobs": pruned_rss,
        "pruned_cache_rows": pruned_cache,
        "pruned_state_rows": pruned_states,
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
