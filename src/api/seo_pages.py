"""Short-link resolution, similar-job lookup, and public SEO/GEO/AEO facade."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from src.api.seo_renderers import (
    MIN_HUB_INDEXABLE_JOBS,
    OG_IMAGE_PATH,
    ROUTE_META_END,
    ROUTE_META_START,
    build_fact_snapshot_line,
    build_job_posting_jsonld,
    build_leaf_job_path,
    compute_hub_market_stats,
    inject_into_vite_shell,
    job_short_id,
    render_hub_page_html,
    render_hub_page_markdown,
    render_leaf_job_html,
    render_leaf_job_markdown,
    sanitize_untrusted_html,
    slugify,
)
from src.api.seo_sitemaps import (
    CURATED_HUB_SLUGS,
    SITEMAP_JOBS_PER_SHARD,
    ParsedRoleHub,
    build_hubs_sitemap_xml,
    build_jobs_sitemap_xml,
    build_pages_sitemap_xml,
    build_sitemap_index_xml,
    is_job_expired,
    parse_role_hub_slug,
    query_company_hub_jobs,
    query_role_hub_cohort_and_jobs,
    query_role_hub_jobs,
)
from src.core.exceptions import SafetyError
from src.core.models import JobListing
from src.storage.db_conn import DB_ERRORS
from src.storage.registry_schema import deserialize_monitored_job

_SHORT_LINKS_SQL = (
    "CREATE TABLE IF NOT EXISTS job_short_links ("
    "short_id TEXT PRIMARY KEY, "
    "job_id TEXT NOT NULL UNIQUE, "
    "company_slug TEXT, "
    "title_slug TEXT, "
    "updated_at DOUBLE PRECISION NOT NULL)"
)


def canonical_job_url_for_fields(
    job_id: str,
    company: str | None,
    title: str | None,
    *,
    origin: str | None = None,
) -> str:
    """Build an absolute canonical leaf job URL from lightweight DB fields (for push indexing)."""
    from src.api.crawler_seo import resolve_site_origin

    base = (origin or resolve_site_origin()).rstrip("/")
    co_slug = slugify(company, fallback="company")
    title_slug = slugify(title, fallback="role")
    return f"{base}/jobs/{co_slug}/{title_slug}-{job_short_id(job_id)}"


def ensure_short_link_table(conn: Any, *, commit: bool = True) -> None:
    conn.execute(_SHORT_LINKS_SQL)
    if commit:
        conn.commit()



def resolve_job_by_short_id(registry: Any, short_id: str) -> tuple[JobListing | None, str]:
    """Lookup a monitored job by 10-char short_id (or raw job_id) without scanning on 404 misses."""
    clean = (short_id or "").strip().lower()
    if not clean:
        return None, "missing"

    try:
        with registry._get_connection() as conn:
            target_job_id: str | None = None
            has_short_table = False
            try:
                conn.execute("SAVEPOINT sl_lookup")
                mapped = conn.execute(
                    "SELECT job_id FROM job_short_links WHERE short_id = ?", (clean,)
                ).fetchone()
                conn.execute("RELEASE SAVEPOINT sl_lookup")
                has_short_table = True
                if mapped:
                    target_job_id = str(mapped[0])
            except SafetyError:
                raise
            except DB_ERRORS:
                try:
                    conn.execute("ROLLBACK TO SAVEPOINT sl_lookup")
                    conn.execute("RELEASE SAVEPOINT sl_lookup")
                except SafetyError:
                    raise
                except DB_ERRORS:
                    pass

            if target_job_id is None:
                direct = conn.execute(
                    "SELECT job_id FROM monitored_jobs WHERE job_id = ?", (short_id,)
                ).fetchone()
                if direct:
                    target_job_id = str(direct[0])
                elif not has_short_table or int(
                    (conn.execute("SELECT COUNT(*) FROM job_short_links").fetchone() or (0,))[0] or 0
                ) == 0:
                    # One-time bounded backfill only for legacy DBs where job_short_links is empty
                    ensure_short_link_table(conn)
                    rows = conn.execute(
                        "SELECT job_id, company_slug, company_name, title FROM monitored_jobs LIMIT 5000"
                    ).fetchall()
                    now_ts = datetime.now(timezone.utc).timestamp()
                    for jid, cslug, cname, title in rows:
                        sid = job_short_id(str(jid))
                        conn.execute(
                            "INSERT INTO job_short_links (short_id, job_id, company_slug, title_slug, updated_at) "
                            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(short_id) DO NOTHING",
                            (sid, str(jid), slugify(cslug or cname, "company"), slugify(title, "role"), now_ts),
                        )
                        if sid == clean:
                            target_job_id = str(jid)
                    conn.commit()

            if not target_job_id:
                return None, "missing"

            row = conn.execute(
                "SELECT description, requirements, canonical_json, first_discovered_at, last_checked_at, status, "
                "job_id, ats_provider, company_slug, company_name, title, location, work_model, "
                "employment_type, salary, posted_at, source_url, apply_url, confidence_score, category, seniority "
                "FROM monitored_jobs WHERE job_id = ?",
                (target_job_id,),
            ).fetchone()
            if not row or not row[2]:
                return None, "missing"
            desc, reqs, cj, first_ts, checked_ts, status = row[:6]
            job = deserialize_monitored_job(
                cj,
                description=desc,
                requirements=reqs,
                first_discovered_at=first_ts,
                last_checked_at=checked_ts,
                job_id=row[6],
                ats_provider=row[7],
                company_slug=row[8],
                company_name=row[9],
                title=row[10],
                location=row[11],
                work_model=row[12],
                employment_type=row[13],
                salary=row[14],
                posted_at=row[15],
                source_url=row[16],
                apply_url=row[17],
                confidence_score=row[18],
                category=row[19],
                seniority=row[20],
            )
            return job, str(status or "active")
    except SafetyError:
        raise
    except DB_ERRORS:
        return None, "missing"


def find_similar_live_jobs(registry: Any, job: JobListing, *, limit: int = 5) -> list[JobListing]:
    """Return up to 5 active, non-expired similar roles for Position Closed banners."""
    words = [w for w in re.findall(r"[A-Za-z0-9]+", job.title or "") if len(w) >= 3]
    query = " ".join(words[:3]) or job.title or "engineer"
    candidates = registry.search_monitored_jobs(query, limit=limit * 3)
    out: list[JobListing] = []
    for cand in candidates:
        if cand.id == job.id or is_job_expired(cand):
            continue
        out.append(cand)
        if len(out) >= limit:
            break
    return out



__all__ = [
    "CURATED_HUB_SLUGS",
    "MIN_HUB_INDEXABLE_JOBS",
    "OG_IMAGE_PATH",
    "ParsedRoleHub",
    "ROUTE_META_END",
    "ROUTE_META_START",
    "SITEMAP_JOBS_PER_SHARD",
    "build_fact_snapshot_line",
    "build_hubs_sitemap_xml",
    "build_job_posting_jsonld",
    "build_jobs_sitemap_xml",
    "build_leaf_job_path",
    "build_pages_sitemap_xml",
    "build_sitemap_index_xml",
    "canonical_job_url_for_fields",
    "compute_hub_market_stats",
    "ensure_short_link_table",
    "find_similar_live_jobs",
    "inject_into_vite_shell",
    "is_job_expired",
    "job_short_id",
    "parse_role_hub_slug",
    "query_company_hub_jobs",
    "query_role_hub_cohort_and_jobs",
    "query_role_hub_jobs",
    "render_hub_page_html",
    "render_hub_page_markdown",
    "render_leaf_job_html",
    "render_leaf_job_markdown",
    "resolve_job_by_short_id",
    "sanitize_untrusted_html",
    "slugify",
]
