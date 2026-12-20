"""Server-rendered SEO/GEO/AEO leaf job pages, programmatic hubs, Markdown views, and sharded sitemaps.

Zero-cloaking architecture (ADR 0007 intact):
- Reads built Vite ``frontend/dist/index.html`` (with a clean fallback shell when unbuilt),
  injects route-specific ``<head>`` tags + JSON-LD, and pre-populates semantic HTML inside
  ``<div id="root">...</div>`` so humans get instant FCP + React hydration while Googlebot
  and AI crawlers read full HTML without running JavaScript.
- Strict Google for Jobs ``JobPosting`` JSON-LD on ACTIVE leaf ``/jobs/*`` pages ONLY
  (never on hub/search lists, never on expired/closed roles, and ``TELECOMMUTE`` ONLY on
  100% remote roles — never hybrid).
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import statistics
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from src.core.countries import (
    ISO2_TO_COUNTRY,
    country_name_for_code,
    normalize_country_code,
)
from src.core.exceptions import SafetyError
from src.core.models import JobListing, JobSalary
from src.extraction.eligibility_extractor import evaluate_eligibility_for_country
from src.extraction.llm_eligibility import annualize_salary_to_usd
from src.storage.db_conn import DB_ERRORS
from src.storage.registry_schema import deserialize_monitored_job

ROUTE_META_START = "<!-- bp:route-meta:start -->"
ROUTE_META_END = "<!-- bp:route-meta:end -->"
MIN_HUB_INDEXABLE_JOBS = 5
SITEMAP_JOBS_PER_SHARD = 1000
OG_IMAGE_PATH = "/og-image.png"

_EMPLOYMENT_SCHEMA_MAP: dict[str, str] = {
    "full_time": "FULL_TIME",
    "full-time": "FULL_TIME",
    "part_time": "PART_TIME",
    "part-time": "PART_TIME",
    "contract": "CONTRACTOR",
    "contractor": "CONTRACTOR",
    "internship": "INTERN",
    "intern": "INTERN",
    "temporary": "TEMPORARY",
    "temp": "TEMPORARY",
}

_UNIT_TEXT_MAP: dict[str, str] = {
    "year": "YEAR", "annual": "YEAR", "yr": "YEAR",
    "month": "MONTH", "monthly": "MONTH", "mo": "MONTH",
    "week": "WEEK", "weekly": "WEEK", "wk": "WEEK",
    "day": "DAY", "daily": "DAY",
    "hour": "HOUR", "hourly": "HOUR", "hr": "HOUR",
}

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

_SHORT_LINKS_SQL = (
    "CREATE TABLE IF NOT EXISTS job_short_links ("
    "short_id TEXT PRIMARY KEY, "
    "job_id TEXT NOT NULL UNIQUE, "
    "company_slug TEXT, "
    "title_slug TEXT, "
    "updated_at DOUBLE PRECISION NOT NULL)"
)


_DANGEROUS_HTML_BLOCK_RE = re.compile(
    r"<\s*(script|style|iframe|object|embed|svg|math)[^>]*>.*?</\s*\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_JS_SCHEME_RE = re.compile(r"\b(?:javascript|vbscript|data\s*:\s*text/html)\s*:", re.IGNORECASE)
_INLINE_EVENT_RE = re.compile(r"\bon[a-z]+\s*=", re.IGNORECASE)


def sanitize_untrusted_html(raw: str | None) -> str:
    """Strip executable HTML/XSS vectors from untrusted job descriptions before rendering."""
    if not raw:
        return ""
    cleaned = _DANGEROUS_HTML_BLOCK_RE.sub(" ", raw)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = _JS_SCHEME_RE.sub("", cleaned)
    cleaned = _INLINE_EVENT_RE.sub("", cleaned)
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()


def slugify(text: str | None, fallback: str = "role") -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return cleaned[:80] or fallback


def job_short_id(job_id: str) -> str:
    """Deterministic 10-char URL-safe short ID for canonical /jobs/{co}/{title}-{short_id} URLs."""
    return hashlib.sha256((job_id or "").encode("utf-8")).hexdigest()[:10]


def build_leaf_job_path(job: JobListing) -> str:
    co_slug = slugify(job.company_slug or job.company, fallback="company")
    title_slug = slugify(job.title, fallback="role")
    return f"/jobs/{co_slug}/{title_slug}-{job_short_id(job.id)}"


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
                "SELECT description, requirements, canonical_json, first_discovered_at, last_checked_at, status "
                "FROM monitored_jobs WHERE job_id = ?",
                (target_job_id,),
            ).fetchone()
            if not row or not row[2]:
                return None, "missing"
            desc, reqs, cj, first_ts, checked_ts, status = row
            job = deserialize_monitored_job(
                cj,
                description=desc,
                requirements=reqs,
                first_discovered_at=first_ts,
                last_checked_at=checked_ts,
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


def _structured_salary_tuple(job: JobListing) -> tuple[float | None, float | None, str | None, str | None]:
    sal = job.salary
    if isinstance(sal, JobSalary):
        return (
            float(sal.minimum) if sal.minimum is not None else None,
            float(sal.maximum) if sal.maximum is not None else None,
            sal.currency,
            sal.period,
        )
    return None, None, None, None


def _format_salary_display(job: JobListing) -> str:
    smin, smax, cur, per = _structured_salary_tuple(job)
    if cur and (smin is not None or smax is not None):
        def _fmt(v: float) -> str:
            return f"{int(round(v / 1000))}k" if v >= 10000 and v % 1000 == 0 else f"{int(round(v)):,}"
        if smin is not None and smax is not None and smin != smax:
            return f"{_fmt(smin)}-{_fmt(smax)} {cur}/{per or 'yr'}"
        val = smin if smin is not None else smax
        assert val is not None
        return f"{_fmt(val)} {cur}/{per or 'yr'}"
    if isinstance(job.salary, str) and job.salary.strip():
        return job.salary.strip()
    return "Not stated"


def _format_work_model_snapshot(job: JobListing) -> str:
    wm = (job.work_model or "unknown").lower()
    label = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site", "in_person": "On-site"}.get(
        wm, "Work model unstated"
    )
    elig = job.eligibility
    if elig and elig.allowed_country_codes:
        names = [country_name_for_code(c) or c for c in elig.allowed_country_codes[:5]]
        return f"{label} ({', '.join(names)})"
    if elig and elig.global_remote_explicit:
        return f"{label} (Worldwide)"
    if job.location:
        return f"{label} ({job.location})"
    return label


def _format_visa_snapshot(job: JobListing) -> str:
    status = job.eligibility.visa_sponsorship_status if job.eligibility else None
    if status == "available":
        return "Available"
    if status == "not_available":
        return "Not offered"
    if status == "conditional":
        return "Conditional"
    return "Unstated"


def _verified_date_label(job: JobListing) -> str:
    dt = job.last_verified_at or job.posted_at or job.scraped_at
    if dt is None:
        return datetime.now(timezone.utc).strftime("%b %d, %Y")
    return dt.strftime("%b %d, %Y")


def build_fact_snapshot_line(job: JobListing) -> str:
    """Answer-First Fact Snapshot line rendered at the top of every leaf job page."""
    source_label = "Official ATS" if job.data_source == "api" else "Verified board"
    return (
        f"Work Model: {_format_work_model_snapshot(job)} | "
        f"Visa Sponsorship: {_format_visa_snapshot(job)} | "
        f"Salary: {_format_salary_display(job)} | "
        f"Source: {source_label}, verified {_verified_date_label(job)}"
    )


def build_job_posting_jsonld(
    job: JobListing,
    *,
    canonical_url: str,
    is_expired: bool = False,
) -> dict[str, Any] | None:
    """Strict Google for Jobs JobPosting JSON-LD for ACTIVE leaf /jobs/* pages ONLY."""
    if is_expired:
        return None

    posted_dt = job.posted_at or job.first_seen_at or job.scraped_at or datetime.now(timezone.utc)
    if posted_dt.tzinfo is None:
        posted_dt = posted_dt.replace(tzinfo=timezone.utc)
    date_posted = posted_dt.date().isoformat()

    closing = getattr(job.eligibility, "closing_date", None) if job.eligibility else None
    if isinstance(closing, str) and re.match(r"^\d{4}-\d{2}-\d{2}$", closing.strip()):
        valid_through = f"{closing.strip()}T23:59:59Z"
    else:
        now_utc = datetime.now(timezone.utc)
        valid_dt = max(posted_dt + timedelta(days=45), now_utc + timedelta(days=30))
        valid_through = valid_dt.strftime("%Y-%m-%dT23:59:59Z")

    org: dict[str, Any] = {"@type": "Organization", "name": job.company}
    if job.company_domain:
        org["sameAs"] = f"https://{job.company_domain}"
    if job.company_logo_url and job.company_logo_url.startswith("https://"):
        org["logo"] = job.company_logo_url

    desc_text = sanitize_untrusted_html(job.description or "")
    desc_html = f"<p>{html.escape(desc_text)}</p>" if desc_text else f"<p>{html.escape(job.title)} at {html.escape(job.company)}.</p>"

    payload: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": job.title,
        "description": desc_html,
        "datePosted": date_posted,
        "validThrough": valid_through,
        "hiringOrganization": org,
        "directApply": job.data_source == "api",
        "url": canonical_url,
    }

    emp_key = (job.employment_type or "").strip().lower()
    if emp_key in _EMPLOYMENT_SCHEMA_MAP:
        payload["employmentType"] = _EMPLOYMENT_SCHEMA_MAP[emp_key]

    smin, smax, cur, per = _structured_salary_tuple(job)
    if cur and (smin is not None or smax is not None):
        val: dict[str, Any] = {
            "@type": "QuantitativeValue",
            "unitText": _UNIT_TEXT_MAP.get((per or "year").lower(), "YEAR"),
        }
        if smin is not None:
            val["minValue"] = smin
        if smax is not None:
            val["maxValue"] = smax
        payload["baseSalary"] = {"@type": "MonetaryAmount", "currency": cur.upper(), "value": val}

    wm = (job.work_model or "").strip().lower()
    phys_cc = job.eligibility.physical_location_country_code if job.eligibility else None
    if job.location or phys_cc:
        addr: dict[str, Any] = {"@type": "PostalAddress"}
        if job.location:
            addr["addressLocality"] = job.location
        if phys_cc:
            addr["addressCountry"] = phys_cc
        payload["jobLocation"] = {"@type": "Place", "address": addr}

    # Strict Google for Jobs rule: emit TELECOMMUTE + applicantLocationRequirements ONLY when
    # 100% remote AND concrete location requirements exist (never for hybrid or unknown-scope roles).
    if wm == "remote":
        req_entries: list[dict[str, str]] = []
        if job.eligibility and job.eligibility.allowed_country_codes:
            for code in job.eligibility.allowed_country_codes:
                req_entries.append({"@type": "Country", "name": country_name_for_code(code) or code})
        elif job.eligibility and job.eligibility.allowed_regions:
            for reg in job.eligibility.allowed_regions:
                req_entries.append({"@type": "AdministrativeArea", "name": reg})
        elif job.eligibility and job.eligibility.global_remote_explicit:
            req_entries.append({"@type": "Country", "name": "Worldwide"})
        elif phys_cc:
            req_entries.append({"@type": "Country", "name": country_name_for_code(phys_cc) or phys_cc})
        if req_entries:
            payload["jobLocationType"] = "TELECOMMUTE"
            payload["applicantLocationRequirements"] = req_entries if len(req_entries) > 1 else req_entries[0]

    return payload


def inject_into_vite_shell(
    template_html: str | None,
    *,
    title: str,
    description: str,
    robots: str,
    canonical_url: str,
    site_origin: str,
    body_html: str,
    jsonld_objects: list[dict[str, Any]] | None = None,
) -> str:
    """Inject head metadata, JSON-LD, and semantic body HTML into Vite's built dist/index.html."""
    og_image = f"{site_origin.rstrip('/')}{OG_IMAGE_PATH}"
    head_lines = [
        ROUTE_META_START,
        f'    <meta name="description" content="{html.escape(description, quote=True)}" />',
        f'    <meta name="robots" content="{html.escape(robots, quote=True)}" />',
        f'    <link rel="canonical" href="{html.escape(canonical_url, quote=True)}" />',
        '    <meta property="og:type" content="website" />',
        '    <meta property="og:site_name" content="Bottom Pot" />',
        f'    <meta property="og:title" content="{html.escape(title, quote=True)}" />',
        f'    <meta property="og:description" content="{html.escape(description, quote=True)}" />',
        f'    <meta property="og:url" content="{html.escape(canonical_url, quote=True)}" />',
        f'    <meta property="og:image" content="{html.escape(og_image, quote=True)}" />',
        '    <meta name="twitter:card" content="summary_large_image" />',
        f'    <meta name="twitter:title" content="{html.escape(title, quote=True)}" />',
        f'    <meta name="twitter:description" content="{html.escape(description, quote=True)}" />',
        f'    <meta name="twitter:image" content="{html.escape(og_image, quote=True)}" />',
        f"    <title>{html.escape(title)}</title>",
    ]
    for obj in jsonld_objects or []:
        encoded = (
            json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
            .replace("&", "\\u0026")
            .replace("<", "\\u003c")
            .replace(">", "\\u003e")
            .replace("\u2028", "\\u2028")
            .replace("\u2029", "\\u2029")
        )
        head_lines.append(f'    <script type="application/ld+json">{encoded}</script>')
    head_lines.append(f"    {ROUTE_META_END}")
    head_block = "\n".join(head_lines)

    shell = template_html or (
        "<!doctype html>\n<html lang=\"en\">\n  <head>\n    <meta charset=\"UTF-8\" />\n"
        f"    {ROUTE_META_START}\n    {ROUTE_META_END}\n  </head>\n"
        "  <body>\n    <div id=\"root\"></div>\n  </body>\n</html>\n"
    )
    if ROUTE_META_START in shell and ROUTE_META_END in shell:
        s_idx = shell.index(ROUTE_META_START)
        e_idx = shell.index(ROUTE_META_END) + len(ROUTE_META_END)
        shell = shell[:s_idx] + head_block + shell[e_idx:]
    elif "</head>" in shell:
        shell = shell.replace("</head>", f"{head_block}\n  </head>", 1)

    wrapped_body = (
        '<div data-ssr-seo-page="true" class="mx-auto max-w-3xl px-6 py-10 text-[var(--ink)]">'
        '<header class="mb-8 flex items-center justify-between border-b border-[var(--border-subtle)] pb-4">'
        '<a href="/" class="text-[15px] font-semibold tracking-tight">Bottom Pot</a>'
        '<a href="/app" class="text-[13.5px] font-medium underline underline-offset-4">Search live jobs</a>'
        "</header>"
        f"{body_html}"
        "</div>"
    )
    if '<div id="root"></div>' in shell:
        shell = shell.replace('<div id="root"></div>', f'<div id="root">{wrapped_body}</div>', 1)
    elif "</body>" in shell:
        shell = shell.replace("</body>", f'<div id="root">{wrapped_body}</div></body>', 1)
    return shell


def render_leaf_job_html(
    job: JobListing,
    *,
    template_html: str | None,
    site_origin: str,
    is_expired: bool = False,
    similar_jobs: list[JobListing] | None = None,
    ghost_signals: dict[str, Any] | None = None,
) -> str:
    origin = site_origin.rstrip("/")
    canonical_url = f"{origin}{build_leaf_job_path(job)}"
    snapshot = build_fact_snapshot_line(job)
    badges = list((ghost_signals or {}).get("badges") or [])
    if badges:
        snapshot = f"{snapshot} | Activity: {', '.join(badges)}"
    title = f"{job.title} at {job.company} · Bottom Pot"
    description = f"{job.title} at {job.company}. {snapshot}"
    robots = "noindex, follow" if is_expired else "index, follow"

    closed_html = ""
    if is_expired:
        sim_items = "".join(
            f'<li data-similar-role="true"><a href="{html.escape(origin + build_leaf_job_path(sim))}">'
            f"{html.escape(sim.title)} — {html.escape(sim.company)}</a></li>"
            for sim in (similar_jobs or [])[:5]
        )
        closed_html = (
            '<section data-position-closed="true" role="status">'
            "<h2>Position Closed</h2>"
            "<p>This role is no longer accepting applications. Here are similar live roles:</p>"
            f"<ul>{sim_items}</ul>"
            "</section>"
        )

    from src.safety.url_safety import safe_http_url

    safe_apply_url = safe_http_url(job.apply_url)
    apply_block = (
        ""
        if (is_expired or not safe_apply_url)
        else f'<p><a href="{html.escape(safe_apply_url, quote=True)}" rel="noopener noreferrer">Apply directly at {html.escape(job.company)}</a></p>'
    )
    clean_desc = sanitize_untrusted_html(job.description or "")
    desc_paras = "".join(
        f"<p>{html.escape(line.strip())}</p>"
        for line in clean_desc.splitlines()
        if line.strip()
    )
    body_html = (
        "<main>"
        f"{closed_html}"
        "<article>"
        f"<h1>{html.escape(job.title)}</h1>"
        f"<p><strong>{html.escape(job.company)}</strong></p>"
        f'<section data-geo-snapshot="true" aria-label="Fact Snapshot"><p>{html.escape(snapshot)}</p></section>'
        "<table><tbody>"
        f"<tr><th>Company</th><td>{html.escape(job.company)}</td></tr>"
        f"<tr><th>Work Model</th><td>{html.escape(_format_work_model_snapshot(job))}</td></tr>"
        f"<tr><th>Visa Sponsorship</th><td>{html.escape(_format_visa_snapshot(job))}</td></tr>"
        f"<tr><th>Salary</th><td>{html.escape(_format_salary_display(job))}</td></tr>"
        f"<tr><th>Verified</th><td>{html.escape(_verified_date_label(job))}</td></tr>"
        "</tbody></table>"
        f"{apply_block}"
        f"<section><h2>Job Description</h2>{desc_paras}</section>"
        "</article>"
        "</main>"
    )

    jsonld = build_job_posting_jsonld(job, canonical_url=canonical_url, is_expired=is_expired)
    return inject_into_vite_shell(
        template_html,
        title=title,
        description=description,
        robots=robots,
        canonical_url=canonical_url,
        site_origin=origin,
        body_html=body_html,
        jsonld_objects=[jsonld] if jsonld else [],
    )


def render_leaf_job_markdown(
    job: JobListing,
    *,
    site_origin: str,
    is_expired: bool = False,
    similar_jobs: list[JobListing] | None = None,
) -> str:
    from src.safety.url_safety import safe_http_url

    origin = site_origin.rstrip("/")
    canonical_url = f"{origin}{build_leaf_job_path(job)}"
    status_line = "**Status:** Position Closed\n\n" if is_expired else ""
    safe_apply = None if is_expired else safe_http_url(job.apply_url)
    apply_line = f"**Apply URL:** {safe_apply}\n\n" if safe_apply else "\n"
    similar_block = ""
    if is_expired and similar_jobs:
        sim_lines = "\n".join(
            f"- [{sim.title} — {sim.company}]({origin}{build_leaf_job_path(sim)})"
            for sim in similar_jobs[:5]
        )
        similar_block = f"\n## Similar Live Roles\n\n{sim_lines}\n"
    return (
        f"# {job.title}\n\n"
        f"**Company:** {job.company}\n"
        f"**Canonical URL:** {canonical_url}\n"
        f"{apply_line}"
        f"{status_line}"
        f"> {build_fact_snapshot_line(job)}\n\n"
        "## Job Description\n\n"
        f"{sanitize_untrusted_html(job.description or '').strip()}\n"
        f"{similar_block}"
    )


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


def compute_hub_market_stats(
    jobs: list[JobListing],
    *,
    target_country: str | None = None,
    as_of: datetime | None = None,
    cohort_jobs: list[JobListing] | None = None,
    fx_rates: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Compute real verifiable aggregated market statistics (GEO citation bait) from live rows.

    When ``cohort_jobs`` is supplied (e.g. all live roles matching the role/work-model before
    country filtering), ``country_eligible_pct`` is computed honestly against ``cohort_jobs``
    so country hub pages report real acceptance rates instead of a tautological 100%.
    """
    from src.extraction.fx_rates import normalize_salary_usd_annual

    total = len(jobs)
    ref_date = (as_of or datetime.now(timezone.utc)).strftime("%B %Y")
    if total == 0:
        return {
            "as_of": ref_date,
            "total_live_jobs": 0,
            "country_eligible_pct": 0,
            "salary_disclosed_pct": 0,
            "median_annualized_usd": None,
            "visa_sponsorship_pct": 0,
            "remote_pct": 0,
        }

    elig_cc = (target_country or "NG").upper()
    denom_jobs = cohort_jobs if (cohort_jobs and len(cohort_jobs) >= total) else jobs
    eligible_count = 0
    for job in denom_jobs:
        assess = evaluate_eligibility_for_country(
            job.eligibility,
            elig_cc,
            work_model=job.work_model,
            location=job.location,
            provider=job.provider,
        )
        if assess.status == "eligible":
            eligible_count += 1

    salary_values: list[float] = []
    salary_disclosed = 0
    visa_available = 0
    remote_count = 0

    for job in jobs:
        if (job.work_model or "").lower() == "remote":
            remote_count += 1
        smin, smax, cur, per = _structured_salary_tuple(job)
        if smin is not None or smax is not None or (isinstance(job.salary, str) and job.salary.strip()):
            salary_disclosed += 1
            if fx_rates:
                umin, umax = normalize_salary_usd_annual(job.salary, rates=fx_rates)
                ann = (umin + umax) / 2.0 if (umin is not None and umax is not None) else (umin or umax)
            else:
                ann = annualize_salary_to_usd(smin, smax, cur, per)
            if ann is not None:
                salary_values.append(float(ann))
        if job.eligibility and job.eligibility.visa_sponsorship_status == "available":
            visa_available += 1

    median_usd = int(round(statistics.median(salary_values))) if salary_values else None
    return {
        "as_of": ref_date,
        "total_live_jobs": total,
        "country_eligible_pct": int(round((eligible_count / len(denom_jobs)) * 100)),
        "salary_disclosed_pct": int(round((salary_disclosed / total) * 100)),
        "median_annualized_usd": median_usd,
        "visa_sponsorship_pct": int(round((visa_available / total) * 100)),
        "remote_pct": int(round((remote_count / total) * 100)),
    }


def _load_active_monitored_jobs(
    registry: Any, *, limit: int = 2000, include_description: bool = False
) -> list[JobListing]:
    from src.core.settings import settings
    from src.storage.companies_store import get_blocked_company_slugs

    out: list[JobListing] = []
    blocked_slugs: set[str] = set()
    gate_sql = (
        " AND description IS NOT NULL AND length(description) >= 120 "
        "AND EXISTS (SELECT 1 FROM enrichment_job_states e WHERE e.job_id = monitored_jobs.job_id AND e.state = 'published')"
        if settings.enforce_hard_publish_gate
        else ""
    )
    cols = (
        "description, canonical_json, first_discovered_at, last_checked_at"
        if include_description
        else "NULL, canonical_json, first_discovered_at, last_checked_at"
    )
    try:
        with registry._get_connection() as conn:
            blocked_slugs = get_blocked_company_slugs(conn)
            rows = conn.execute(
                f"SELECT {cols} FROM monitored_jobs "
                f"WHERE status = 'active' AND canonical_json IS NOT NULL{gate_sql} "
                "ORDER BY first_discovered_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
    except SafetyError:
        raise
    except DB_ERRORS:
        return []
    for desc, cj, first_ts, checked_ts in rows:
        try:
            job = deserialize_monitored_job(
                cj,
                description=desc,
                requirements=None,
                first_discovered_at=first_ts,
                last_checked_at=checked_ts,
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
    all_live = _load_active_monitored_jobs(registry, include_description=False)
    return _filter_role_hub_jobs(all_live, parsed)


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
            like_op = "ILIKE" if getattr(conn, "is_postgres", False) else "LIKE"
            rows = conn.execute(
                "SELECT canonical_json, first_discovered_at, last_checked_at "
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
    for cj, first_ts, checked_ts in rows:
        try:
            job = deserialize_monitored_job(
                cj,
                description=None,
                requirements=None,
                first_discovered_at=first_ts,
                last_checked_at=checked_ts,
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


def _format_stats_sentence(heading_subject: str, stats: dict[str, Any], target_country: str | None) -> str:
    med = f" (median ${int(round(stats['median_annualized_usd'] / 1000))}k/yr)" if stats["median_annualized_usd"] else ""
    if target_country:
        cc_name = country_name_for_code(target_country) or target_country
        geo_clause = f"{stats['country_eligible_pct']}% accept applicants residing in {cc_name}"
    else:
        geo_clause = f"{stats['remote_pct']}% are remote"
    return (
        f"As of {stats['as_of']}, Bottom Pot tracks {stats['total_live_jobs']} verified "
        f"{heading_subject}: {geo_clause}, {stats['salary_disclosed_pct']}% disclose salary{med}, and "
        f"{stats['visa_sponsorship_pct']}% explicitly sponsor visas."
    )


def render_hub_page_html(
    *,
    heading: str,
    subject: str,
    canonical_path: str,
    jobs: list[JobListing],
    target_country: str | None,
    template_html: str | None,
    site_origin: str,
    cohort_jobs: list[JobListing] | None = None,
    fx_rates: dict[str, float] | None = None,
) -> tuple[str, bool]:
    """Render programmatic hub HTML into Vite shell. NEVER emits JobPosting JSON-LD."""
    origin = site_origin.rstrip("/")
    canonical_url = f"{origin}{canonical_path}"
    is_thin = len(jobs) < MIN_HUB_INDEXABLE_JOBS
    robots = "noindex, follow" if is_thin else "index, follow"
    stats = compute_hub_market_stats(
        jobs, target_country=target_country, cohort_jobs=cohort_jobs, fx_rates=fx_rates
    )
    summary_sentence = _format_stats_sentence(subject, stats, target_country)

    rows_html = "".join(
        f'<li><a href="{html.escape(origin + build_leaf_job_path(j))}">'
        f"{html.escape(j.title)} — {html.escape(j.company)}</a> "
        f"({html.escape(_format_work_model_snapshot(j))} · {html.escape(_format_salary_display(j))})</li>"
        for j in jobs[:100]
    )
    body_html = (
        "<main>"
        f"<h1>{html.escape(heading)}</h1>"
        f'<section data-geo-market-stats="true" aria-label="Live Market Statistics"><p>{html.escape(summary_sentence)}</p></section>'
        f"<section><h2>Open Verified Roles ({len(jobs)})</h2><ul>{rows_html}</ul></section>"
        "</main>"
    )
    collection_ld = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": heading,
        "url": canonical_url,
        "description": summary_sentence,
    }
    rendered = inject_into_vite_shell(
        template_html,
        title=f"{heading} · Bottom Pot",
        description=summary_sentence,
        robots=robots,
        canonical_url=canonical_url,
        site_origin=origin,
        body_html=body_html,
        jsonld_objects=[collection_ld],
    )
    return rendered, is_thin


def render_hub_page_markdown(
    *,
    heading: str,
    subject: str,
    canonical_path: str,
    jobs: list[JobListing],
    target_country: str | None,
    site_origin: str,
    cohort_jobs: list[JobListing] | None = None,
    fx_rates: dict[str, float] | None = None,
) -> str:
    origin = site_origin.rstrip("/")
    stats = compute_hub_market_stats(
        jobs, target_country=target_country, cohort_jobs=cohort_jobs, fx_rates=fx_rates
    )
    summary = _format_stats_sentence(subject, stats, target_country)
    lines = [f"# {heading}", "", f"**URL:** {origin}{canonical_path}", "", f"> {summary}", "", "## Live Roles", ""]
    for job in jobs[:100]:
        lines.append(
            f"- [{job.title} — {job.company}]({origin}{build_leaf_job_path(job)}) "
            f"({build_fact_snapshot_line(job)})"
        )
    return "\n".join(lines) + "\n"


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
    origin = site_origin.rstrip("/")
    today = datetime.now(timezone.utc).date().isoformat()
    # Single slim scan (no description blobs) shared across company hubs and all curated role hubs.
    all_live = _load_active_monitored_jobs(registry, include_description=False)
    nodes: list[str] = []

    by_company: dict[str, int] = {}
    for job in all_live:
        cslug = slugify(job.company_slug or job.company, "")
        if cslug:
            by_company[cslug] = by_company.get(cslug, 0) + 1
    for cslug, count in sorted(by_company.items()):
        if count >= MIN_HUB_INDEXABLE_JOBS:
            nodes.append(
                f"  <url>\n    <loc>{html.escape(f'{origin}/companies/{cslug}')}</loc>\n    <lastmod>{today}</lastmod>\n  </url>"
            )

    for hub_slug in CURATED_HUB_SLUGS:
        parsed = parse_role_hub_slug(hub_slug)
        if not parsed:
            continue
        _, matched = _filter_role_hub_jobs(all_live, parsed)
        if len(matched) >= MIN_HUB_INDEXABLE_JOBS:
            nodes.append(
                f"  <url>\n    <loc>{html.escape(f'{origin}/roles/{hub_slug}')}</loc>\n    <lastmod>{today}</lastmod>\n  </url>"
            )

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
