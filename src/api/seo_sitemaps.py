"""Programmatic role/company hub queries and sharded XML sitemap builders."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

from src.api.seo_renderers import MIN_HUB_INDEXABLE_JOBS, job_short_id, slugify
from src.core.countries import ISO2_TO_COUNTRY, normalize_country_code
from src.core.exceptions import SafetyError
from src.core.models import JobEligibility, JobListing
from src.extraction.eligibility_extractor import evaluate_eligibility_for_country
from src.storage.db_conn import DB_ERRORS
from src.storage.registry_schema import deserialize_monitored_job

SITEMAP_JOBS_PER_SHARD = 1000

_ROLE_KEYWORDS: dict[str, tuple[str, tuple[str, ...]]] = {
    "software": ("Software", ("software", "engineer", "developer", "backend", "frontend", "full stack", "fullstack")),
    "tech": ("Tech", ("software", "engineer", "developer", "backend", "frontend", "data", "devops", "sre", "cloud")),
    "frontend": ("Frontend", ("frontend", "front-end", "react", "typescript", "ui engineer")),
    "backend": ("Backend", ("backend", "back-end", "api", "distributed", "golang", "python")),
    "data-ai": ("Data & AI", ("data", "machine learning", "ai", "analytics", "ml")),
    "design": ("Design", ("design", "designer", "ux", "ui/ux", "product design")),
    "product": ("Product", ("product manager", "product lead", "product owner")),
    "healthcare": ("Healthcare", ("nurse", "nursing", "clinical", "medical", "doctor", "healthcare")),
    "nursing": ("Nursing", ("nurse", "nursing", "rn", "registered nurse")),
    "media-creative": ("Media & Creative", ("video", "editor", "creative", "content", "motion", "copywriter")),
    "video-editor": ("Video Editor", ("video editor", "video", "editing", "post-production")),
    "finance": ("Finance", ("finance", "accountant", "accounting", "controller", "fp&a", "audit")),
    "operations": ("Operations", ("operations", "ops", "logistics", "supply chain", "reconciliation")),
    "sales-marketing": ("Sales & Marketing", ("sales", "marketing", "growth", "account executive", "seo")),
}

_COUNTRY_SLUG_ALIASES: dict[str, str] = {
    "uk": "GB",
    "united-kingdom": "GB",
    "us": "US",
    "usa": "US",
    "united-states": "US",
    "nigeria": "NG",
    "kenya": "KE",
    "south-africa": "ZA",
    "ghana": "GH",
    "france": "FR",
    "canada": "CA",
    "germany": "DE",
    "spain": "ES",
    "netherlands": "NL",
    "ireland": "IE",
    "india": "IN",
    "brazil": "BR",
    "australia": "AU",
    "singapore": "SG",
    "uae": "AE",
}

CURATED_HUB_SLUGS: tuple[str, ...] = (
    "remote-software-jobs-nigeria",
    "remote-frontend-jobs-nigeria",
    "remote-backend-jobs-nigeria",
    "remote-data-ai-jobs-nigeria",
    "remote-software-jobs-worldwide",
    "visa-sponsorship-tech-jobs-uk",
    "visa-sponsorship-tech-jobs-germany",
    "nursing-jobs-france",
    "video-editor-jobs-canada",
)


def is_job_expired(job: JobListing, *, db_status: str = "active", today: date | None = None) -> bool:
    if (db_status or "active").lower() != "active":
        return True
    elig = job.eligibility
    closing = getattr(elig, "closing_date", None) if elig is not None else None
    if not closing and isinstance(elig, dict):
        closing = elig.get("closing_date")
    if isinstance(closing, str) and re.match(r"^\d{4}-\d{2}-\d{2}$", closing.strip()):
        try:
            ref = today or datetime.now(timezone.utc).date()
            if date.fromisoformat(closing.strip()) < ref:
                return True
        except ValueError:
            pass
    return False



@dataclass(frozen=True)
class ParsedRoleHub:
    slug: str
    category_slug: str
    category_label: str
    keywords: tuple[str, ...]
    remote_only: bool
    visa_only: bool
    country_code: str | None
    geo_label: str


_SAFE_HUB_SLUG_RE = re.compile(r"^[a-z0-9-]{3,80}$")


def parse_role_hub_slug(slug: str) -> ParsedRoleHub | None:
    """Parse programmatic hub slugs like ``remote-software-jobs-nigeria`` or ``visa-sponsorship-tech-jobs-uk``."""
    raw = (slug or "").strip().lower().strip("/")
    if not _SAFE_HUB_SLUG_RE.match(raw) or "-jobs-" not in raw:
        return None
    left, right = raw.split("-jobs-", 1)
    if not left or not right:
        return None

    remote_only = False
    visa_only = False
    if left.startswith("remote-"):
        remote_only = True
        left = left[len("remote-") :]
    if left.startswith("visa-sponsorship-"):
        visa_only = True
        left = left[len("visa-sponsorship-") :]

    cat_label, keywords = _ROLE_KEYWORDS.get(
        left, (left.replace("-", " ").title(), tuple(w for w in left.split("-") if len(w) >= 2))
    )
    if not keywords:
        return None

    country_code: str | None = None
    geo_label = "Worldwide"
    if right in {"remote", "worldwide", "global"}:
        remote_only = True
        geo_label = "Worldwide"
    else:
        cc = _COUNTRY_SLUG_ALIASES.get(right) or normalize_country_code(right) or normalize_country_code(right.replace("-", " "))
        if not cc:
            return None
        country_code = cc
        geo_label = ISO2_TO_COUNTRY.get(cc, cc)

    return ParsedRoleHub(
        slug=raw,
        category_slug=left,
        category_label=cat_label,
        keywords=keywords,
        remote_only=remote_only,
        visa_only=visa_only,
        country_code=country_code,
        geo_label=geo_label,
    )



def _build_publish_gate_sql() -> str:
    from src.core.settings import settings

    if not settings.enforce_hard_publish_gate:
        return ""
    return (
        " AND description IS NOT NULL AND length(description) >= 120 "
        "AND EXISTS (SELECT 1 FROM enrichment_job_states e WHERE e.job_id = monitored_jobs.job_id AND e.state = 'published')"
    )


def _load_role_hub_candidates(
    registry: Any,
    parsed: ParsedRoleHub,
    *,
    limit: int = 400,
) -> list[JobListing]:
    """Load only title/work-model-matching rows for one role hub via SQL WHERE filtering."""
    from src.storage.companies_store import get_blocked_company_slugs

    if not parsed.keywords:
        return []
    gate_sql = _build_publish_gate_sql()
    title_clauses = " OR ".join("title ILIKE ?" for _ in parsed.keywords)
    params: list[Any] = [f"%{kw}%" for kw in parsed.keywords]
    extra_clauses: list[str] = [f"({title_clauses})"]
    if parsed.remote_only:
        extra_clauses.append("LOWER(COALESCE(work_model, '')) = 'remote'")
    if parsed.visa_only:
        extra_clauses.append("canonical_json LIKE '%\"visa_sponsorship_status\"%'")
    params.append(max(1, int(limit)))

    out: list[JobListing] = []
    blocked_slugs: set[str] = set()
    try:
        with registry._get_connection() as conn:
            blocked_slugs = get_blocked_company_slugs(conn)
            rows = conn.execute(
                "SELECT canonical_json, first_discovered_at, last_checked_at, "
                "job_id, ats_provider, company_slug, company_name, title, location, work_model, "
                "employment_type, salary, posted_at, source_url, apply_url, confidence_score, category, seniority "
                "FROM monitored_jobs "
                f"WHERE status = 'active' AND canonical_json IS NOT NULL{gate_sql} "
                f"AND {' AND '.join(extra_clauses)} "
                "ORDER BY first_discovered_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
    except SafetyError:
        raise
    except DB_ERRORS:
        return []
    for row in rows:
        cj, first_ts, checked_ts = row[0], row[1], row[2]
        try:
            job = deserialize_monitored_job(
                cj,
                description=None,
                requirements=None,
                first_discovered_at=first_ts,
                last_checked_at=checked_ts,
                job_id=row[3],
                ats_provider=row[4],
                company_slug=row[5],
                company_name=row[6],
                title=row[7],
                location=row[8],
                work_model=row[9],
                employment_type=row[10],
                salary=row[11],
                posted_at=row[12],
                source_url=row[13],
                apply_url=row[14],
                confidence_score=row[15],
                category=row[16],
                seniority=row[17],
            )
        except (ValueError, TypeError):
            continue
        if (
            slugify(job.company_slug or job.company, "") in blocked_slugs
            or slugify(job.company, "") in blocked_slugs
        ):
            continue
        if not is_job_expired(job):
            out.append(job)
    return out


def _filter_role_hub_jobs(all_live: list[JobListing], parsed: ParsedRoleHub) -> tuple[list[JobListing], list[JobListing]]:
    cohort: list[JobListing] = []
    matched: list[JobListing] = []
    for job in all_live:
        title_l = (job.title or "").lower()
        if not any(kw in title_l for kw in parsed.keywords):
            continue
        if parsed.remote_only and (job.work_model or "").lower() != "remote":
            continue
        if parsed.visa_only and not (
            job.eligibility and job.eligibility.visa_sponsorship_status == "available"
        ):
            continue
        cohort.append(job)
        if parsed.country_code:
            assess = evaluate_eligibility_for_country(
                job.eligibility,
                parsed.country_code,
                work_model=job.work_model,
                location=job.location,
                provider=job.provider,
            )
            if assess.status != "eligible":
                continue
        matched.append(job)
    return cohort, matched


def query_role_hub_cohort_and_jobs(
    registry: Any, parsed: ParsedRoleHub
) -> tuple[list[JobListing], list[JobListing]]:
    candidates = _load_role_hub_candidates(registry, parsed)
    return _filter_role_hub_jobs(candidates, parsed)


def query_role_hub_jobs(registry: Any, parsed: ParsedRoleHub) -> list[JobListing]:
    _, matched = query_role_hub_cohort_and_jobs(registry, parsed)
    return matched


def query_company_hub_jobs(registry: Any, company_slug: str) -> list[JobListing]:
    """Load active jobs for one company via targeted SQL filter instead of scanning 2,000 rows."""
    from src.core.settings import settings
    from src.storage.companies_store import get_blocked_company_slugs

    target = slugify(company_slug, fallback="")
    if not target:
        return []
    name_like = f"%{target.replace('-', '%')}%"
    gate_sql = (
        " AND description IS NOT NULL AND length(description) >= 120 "
        "AND EXISTS (SELECT 1 FROM enrichment_job_states e WHERE e.job_id = monitored_jobs.job_id AND e.state = 'published')"
        if settings.enforce_hard_publish_gate
        else ""
    )
    out: list[JobListing] = []
    try:
        with registry._get_connection() as conn:
            blocked_slugs = get_blocked_company_slugs(conn)
            if target in blocked_slugs:
                return []
            like_op = "ILIKE"
            rows = conn.execute(
                "SELECT canonical_json, first_discovered_at, last_checked_at, "
                "job_id, ats_provider, company_slug, company_name, title, location, work_model, "
                "employment_type, salary, posted_at, source_url, apply_url, confidence_score, category, seniority "
                "FROM monitored_jobs "
                f"WHERE status = 'active' AND canonical_json IS NOT NULL{gate_sql} "
                f"AND (LOWER(COALESCE(company_slug, '')) = ? OR company_name {like_op} ?) "
                "ORDER BY first_discovered_at DESC LIMIT 250",
                (target, name_like),
            ).fetchall()
    except SafetyError:
        raise
    except DB_ERRORS:
        return []
    for row in rows:
        cj, first_ts, checked_ts = row[0], row[1], row[2]
        try:
            job = deserialize_monitored_job(
                cj,
                description=None,
                requirements=None,
                first_discovered_at=first_ts,
                last_checked_at=checked_ts,
                job_id=row[3],
                ats_provider=row[4],
                company_slug=row[5],
                company_name=row[6],
                title=row[7],
                location=row[8],
                work_model=row[9],
                employment_type=row[10],
                salary=row[11],
                posted_at=row[12],
                source_url=row[13],
                apply_url=row[14],
                confidence_score=row[15],
                category=row[16],
                seniority=row[17],
            )
        except (ValueError, TypeError):
            continue
        if (
            slugify(job.company_slug or job.company, "") != target
            and slugify(job.company, "") != target
        ):
            continue
        if not is_job_expired(job):
            out.append(job)
    return out



def build_pages_sitemap_xml(site_origin: str) -> str:
    origin = site_origin.rstrip("/")
    today = datetime.now(timezone.utc).date().isoformat()
    paths = ("/", "/product", "/about", "/sources", "/changelog", "/takedown", "/contact", "/privacy", "/terms")
    nodes = [
        f"  <url>\n    <loc>{html.escape(origin + p)}</loc>\n    <lastmod>{today}</lastmod>\n  </url>"
        for p in paths
    ]
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(nodes)
        + "\n</urlset>\n"
    )


def build_hubs_sitemap_xml(registry: Any, site_origin: str) -> str:
    """Build company + curated role hubs sitemap via SQL aggregates (no full canonical_json blobs)."""
    from src.storage.companies_store import get_blocked_company_slugs

    origin = site_origin.rstrip("/")
    today_date = datetime.now(timezone.utc).date()
    today = today_date.isoformat()
    gate_sql = _build_publish_gate_sql()
    nodes: list[str] = []

    parsed_hubs = [p for slug in CURATED_HUB_SLUGS if (p := parse_role_hub_slug(slug)) is not None]
    union_keywords = sorted({kw for hub in parsed_hubs for kw in hub.keywords})

    company_rows: list[Any] = []
    role_rows: list[Any] = []
    blocked_slugs: set[str] = set()
    try:
        with registry._get_connection() as conn:
            blocked_slugs = get_blocked_company_slugs(conn)
            company_rows = conn.execute(
                "SELECT LOWER(COALESCE(NULLIF(company_slug, ''), company_name)) AS cslug, COUNT(*) "
                "FROM monitored_jobs "
                f"WHERE status = 'active' AND canonical_json IS NOT NULL{gate_sql} "
                "GROUP BY 1 HAVING COUNT(*) >= ?",
                (MIN_HUB_INDEXABLE_JOBS,),
            ).fetchall()
            if union_keywords:
                kw_where = " OR ".join("title ILIKE ?" for _ in union_keywords)
                kw_params = tuple(f"%{kw}%" for kw in union_keywords)
                role_rows = conn.execute(
                    "SELECT title, work_model, location, ats_provider, company_slug, company_name, "
                    "CASE WHEN pg_input_is_valid(canonical_json, 'jsonb') "
                    "THEN canonical_json::jsonb -> 'eligibility' ELSE NULL END "
                    "FROM monitored_jobs "
                    f"WHERE status = 'active' AND canonical_json IS NOT NULL{gate_sql} "
                    f"AND ({kw_where}) "
                    "ORDER BY first_discovered_at DESC LIMIT 2000",
                    kw_params,
                ).fetchall()
    except SafetyError:
        raise
    except DB_ERRORS:
        company_rows = []
        role_rows = []

    by_company: dict[str, int] = {}
    for raw_cslug, cnt in company_rows:
        cslug = slugify(str(raw_cslug or ""), "")
        if not cslug or cslug in blocked_slugs:
            continue
        by_company[cslug] = by_company.get(cslug, 0) + int(cnt or 0)
    for cslug, count in sorted(by_company.items()):
        if count >= MIN_HUB_INDEXABLE_JOBS:
            nodes.append(
                f"  <url>\n    <loc>{html.escape(f'{origin}/companies/{cslug}')}</loc>\n    <lastmod>{today}</lastmod>\n  </url>"
            )

    slim_role_entries: list[tuple[str, str, str, str, JobEligibility | None]] = []
    for title, work_model, location, provider, cslug, cname, raw_elig in role_rows:
        if (
            slugify(str(cslug or cname or ""), "") in blocked_slugs
            or slugify(str(cname or ""), "") in blocked_slugs
        ):
            continue
        elig: JobEligibility | None = None
        if isinstance(raw_elig, dict):
            closing = raw_elig.get("closing_date")
            if isinstance(closing, str) and re.match(r"^\d{4}-\d{2}-\d{2}$", closing.strip()):
                try:
                    if date.fromisoformat(closing.strip()) < today_date:
                        continue
                except ValueError:
                    pass
            try:
                elig = JobEligibility.model_validate(raw_elig)
            except Exception:  # noqa: BLE001
                elig = None
        slim_role_entries.append(
            (
                str(title or "").lower(),
                str(work_model or "").lower(),
                str(location or ""),
                str(provider or ""),
                elig,
            )
        )

    for parsed in parsed_hubs:
        matched_count = 0
        for title_l, wm_l, loc, prov, elig in slim_role_entries:
            if not any(kw in title_l for kw in parsed.keywords):
                continue
            if parsed.remote_only and wm_l != "remote":
                continue
            if parsed.visa_only and not (
                elig and elig.visa_sponsorship_status == "available"
            ):
                continue
            if parsed.country_code:
                assess = evaluate_eligibility_for_country(
                    elig,
                    parsed.country_code,
                    work_model=wm_l or None,
                    location=loc or None,
                    provider=prov or None,
                )
                if assess.status != "eligible":
                    continue
            matched_count += 1
            if matched_count >= MIN_HUB_INDEXABLE_JOBS:
                nodes.append(
                    f"  <url>\n    <loc>{html.escape(f'{origin}/roles/{parsed.slug}')}</loc>\n    <lastmod>{today}</lastmod>\n  </url>"
                )
                break

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(nodes)
        + ("\n" if nodes else "")
        + "</urlset>\n"
    )


def build_jobs_sitemap_xml(registry: Any, site_origin: str, page: int = 1) -> str:
    """Build one sharded job sitemap using narrow SQL pagination (zero description/JSON egress)."""
    from src.core.settings import settings
    from src.storage.companies_store import get_blocked_company_slugs

    origin = site_origin.rstrip("/")
    idx = max(1, int(page))
    offset = (idx - 1) * SITEMAP_JOBS_PER_SHARD
    today_iso = datetime.now(timezone.utc).date().isoformat()
    gate_sql = (
        " AND description IS NOT NULL AND length(description) >= 120 "
        "AND EXISTS (SELECT 1 FROM enrichment_job_states e WHERE e.job_id = monitored_jobs.job_id AND e.state = 'published')"
        if settings.enforce_hard_publish_gate
        else ""
    )
    rows: list[Any] = []
    blocked_slugs: set[str] = set()
    try:
        with registry._get_connection() as conn:
            blocked_slugs = get_blocked_company_slugs(conn)
            rows = conn.execute(
                "SELECT job_id, company_slug, company_name, title, posted_at, last_checked_at "
                f"FROM monitored_jobs WHERE status = 'active'{gate_sql} "
                "ORDER BY first_discovered_at DESC LIMIT ? OFFSET ?",
                (SITEMAP_JOBS_PER_SHARD, offset),
            ).fetchall()
    except SafetyError:
        raise
    except DB_ERRORS:
        rows = []

    nodes: list[str] = []
    for jid, cslug, cname, title, posted_raw, checked_ts in rows:
        eff_cslug = slugify(cslug or cname, "company")
        if eff_cslug in blocked_slugs or slugify(cname, "") in blocked_slugs:
            continue
        lastmod = today_iso
        if isinstance(posted_raw, str) and len(posted_raw) >= 10:
            lastmod = posted_raw[:10]
        elif checked_ts:
            try:
                lastmod = datetime.fromtimestamp(float(checked_ts), tz=timezone.utc).date().isoformat()
            except (ValueError, TypeError, OSError):
                pass
        loc = f"{origin}/jobs/{eff_cslug}/{slugify(title, 'role')}-{job_short_id(str(jid))}"
        nodes.append(f"  <url>\n    <loc>{html.escape(loc)}</loc>\n    <lastmod>{lastmod}</lastmod>\n  </url>")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(nodes)
        + ("\n" if nodes else "")
        + "</urlset>\n"
    )


def build_sitemap_index_xml(registry: Any, site_origin: str) -> str:
    """Build sharded /sitemap.xml index using SQL COUNT(*) (zero description/JSON egress)."""
    from src.core.settings import settings

    origin = site_origin.rstrip("/")
    today = datetime.now(timezone.utc).date().isoformat()
    gate_sql = (
        " AND description IS NOT NULL AND length(description) >= 120 "
        "AND EXISTS (SELECT 1 FROM enrichment_job_states e WHERE e.job_id = monitored_jobs.job_id AND e.state = 'published')"
        if settings.enforce_hard_publish_gate
        else ""
    )
    all_live_count = 0
    try:
        with registry._get_connection() as conn:
            row = conn.execute(f"SELECT COUNT(*) FROM monitored_jobs WHERE status = 'active'{gate_sql}").fetchone()
            all_live_count = int(row[0] or 0) if row else 0
    except SafetyError:
        raise
    except DB_ERRORS:
        all_live_count = 0
    shard_count = max(1, (all_live_count + SITEMAP_JOBS_PER_SHARD - 1) // SITEMAP_JOBS_PER_SHARD)

    entries = [
        f"  <sitemap>\n    <loc>{html.escape(origin)}/sitemaps/pages.xml</loc>\n    <lastmod>{today}</lastmod>\n  </sitemap>",
        f"  <sitemap>\n    <loc>{html.escape(origin)}/sitemaps/hubs.xml</loc>\n    <lastmod>{today}</lastmod>\n  </sitemap>",
    ]
    for shard in range(1, shard_count + 1):
        entries.append(
            f"  <sitemap>\n    <loc>{html.escape(origin)}/sitemaps/jobs-{shard}.xml</loc>\n    <lastmod>{today}</lastmod>\n  </sitemap>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(entries)
        + "\n</sitemapindex>\n"
    )
