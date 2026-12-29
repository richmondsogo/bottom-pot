"""HTML, Markdown, and JobPosting JSON-LD renderers for leaf job and hub pages."""

from __future__ import annotations

import hashlib
import html
import json
import re
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any

from src.core.countries import country_name_for_code
from src.core.models import JobListing, JobSalary
from src.extraction.eligibility_extractor import evaluate_eligibility_for_country
from src.extraction.field_normalizer import extract_application_email
from src.extraction.llm_eligibility import annualize_salary_to_usd

ROUTE_META_START = "<!-- bp:route-meta:start -->"
ROUTE_META_END = "<!-- bp:route-meta:end -->"
MIN_HUB_INDEXABLE_JOBS = 5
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
    og_image_url: str | None = None,
    og_image_alt: str | None = None,
    ssr_page_attr: str = 'data-ssr-seo-page="true"',
    embedded_json_script: str = "",
) -> str:
    """Inject head metadata, JSON-LD, and semantic body HTML into Vite's built dist/index.html."""
    og_image = og_image_url or f"{site_origin.rstrip('/')}{OG_IMAGE_PATH}"
    img_alt = og_image_alt or title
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
        '    <meta property="og:image:width" content="1200" />',
        '    <meta property="og:image:height" content="630" />',
        '    <meta property="og:image:type" content="image/png" />',
        f'    <meta property="og:image:alt" content="{html.escape(img_alt, quote=True)}" />',
        '    <meta name="twitter:card" content="summary_large_image" />',
        f'    <meta name="twitter:title" content="{html.escape(title, quote=True)}" />',
        f'    <meta name="twitter:description" content="{html.escape(description, quote=True)}" />',
        f'    <meta name="twitter:image" content="{html.escape(og_image, quote=True)}" />',
        f'    <meta name="twitter:image:alt" content="{html.escape(img_alt, quote=True)}" />',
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
        f'<div {ssr_page_attr} class="mx-auto max-w-[740px] px-6 py-10 text-[var(--ink)]">'
        '<header class="mb-8 flex items-center justify-between border-b border-[var(--border-subtle)] pb-4">'
        '<a href="/" class="text-[15.5px] font-semibold tracking-[-0.024em]">Bottom Pot</a>'
        '<a href="/app" class="inline-flex h-9 items-center rounded-md bg-[var(--ink)] px-4 text-[13.5px] font-medium text-[var(--bg)]">Search jobs</a>'
        "</header>"
        f"{body_html}"
        "</div>"
    )
    if '<div id="root"></div>' in shell:
        shell = shell.replace('<div id="root"></div>', f'<div id="root">{wrapped_body}</div>', 1)
    elif "</body>" in shell:
        shell = shell.replace("</body>", f'<div id="root">{wrapped_body}</div></body>', 1)
    if embedded_json_script and "</body>" in shell:
        shell = shell.replace("</body>", f"    {embedded_json_script}\n  </body>", 1)
    return shell


_MD_INLINE_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
_MD_INLINE_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+|mailto:[^\s)]+)\)")


def _format_inline_md_html(raw_text: str) -> str:
    """HTML-escape first, then safely apply **bold** and https/mailto links."""
    escaped = html.escape(raw_text, quote=True)

    def _link_repl(m: re.Match[str]) -> str:
        label = m.group(1)
        href = html.unescape(m.group(2))
        if not href.lower().startswith(("https://", "http://", "mailto:")):
            return label
        safe_href = html.escape(href, quote=True)
        return (
            f'<a href="{safe_href}" target="_blank" rel="noopener noreferrer" '
            'class="underline underline-offset-2 text-[var(--ink)]">'
            f"{label}</a>"
        )

    escaped = _MD_INLINE_LINK_RE.sub(_link_repl, escaped)
    return _MD_INLINE_BOLD_RE.sub(r'<strong class="font-semibold text-[var(--ink)]">\1</strong>', escaped)


def _render_safe_markdown_html(raw: str | None) -> str:
    """Render sanitized Markdown descriptions into clean Tailwind semantic HTML."""
    cleaned = sanitize_untrusted_html(raw)
    if not cleaned:
        return ""
    blocks: list[str] = []
    list_kind: str | None = None
    list_items: list[str] = []

    def _flush_list() -> None:
        nonlocal list_kind, list_items
        if not list_kind or not list_items:
            return
        tag = list_kind
        cls = "list-disc" if tag == "ul" else "list-decimal"
        blocks.append(
            f'<{tag} class="{cls} pl-5 mb-4 space-y-1.5 text-[15px] text-[var(--ink-muted)] leading-[1.68]">'
            + "".join(f"<li>{item}</li>" for item in list_items)
            + f"</{tag}>"
        )
        list_kind = None
        list_items = []

    for raw_ln in cleaned.splitlines():
        ln = raw_ln.strip()
        if not ln:
            _flush_list()
            continue
        if re.match(r"^#{1,4}\s+", ln):
            _flush_list()
            heading_text = re.sub(r"^#{1,4}\s+", "", ln)
            blocks.append(
                f'<h3 class="mt-6 mb-2 text-[15.5px] font-semibold tracking-[-0.015em] text-[var(--ink)]">'
                f"{_format_inline_md_html(heading_text)}</h3>"
            )
            continue
        ul_m = re.match(r"^[-*]\s+(.+)$", ln)
        if ul_m:
            if list_kind != "ul":
                _flush_list()
                list_kind = "ul"
            list_items.append(_format_inline_md_html(ul_m.group(1)))
            continue
        ol_m = re.match(r"^\d+\.\s+(.+)$", ln)
        if ol_m:
            if list_kind != "ol":
                _flush_list()
                list_kind = "ol"
            list_items.append(_format_inline_md_html(ol_m.group(1)))
            continue
        _flush_list()
        blocks.append(
            f'<p class="mb-3.5 text-[15px] text-[var(--ink-muted)] leading-[1.72]">'
            f"{_format_inline_md_html(ln)}</p>"
        )

    _flush_list()
    return "".join(blocks)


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
    short_id = job_short_id(job.id)
    canonical_url = f"{origin}{build_leaf_job_path(job)}"
    snapshot = build_fact_snapshot_line(job)
    wm_snapshot = _format_work_model_snapshot(job)
    sal_display = _format_salary_display(job)
    visa_display = _format_visa_snapshot(job)
    verified_label = _verified_date_label(job)
    badges = list((ghost_signals or {}).get("badges") or [])
    if badges:
        snapshot = f"{snapshot} | Activity: {', '.join(badges)}"

    title = f"{job.title} at {job.company} · Bottom Pot"
    desc_parts = [f"{job.title} at {job.company}", wm_snapshot]
    if sal_display != "Not stated":
        desc_parts.append(sal_display)
    desc_parts.append("Verified direct employer listing on Bottom Pot.")
    description = " · ".join(desc_parts)
    robots = "noindex, follow" if is_expired else "index, follow"
    og_image_url = f"{origin}{OG_IMAGE_PATH}" if is_expired else f"{origin}/api/og/job/{short_id}.png"
    og_image_alt = f"{job.title} at {job.company} ({wm_snapshot})"

    closed_html = ""
    if is_expired:
        sim_items = "".join(
            f'<li data-similar-role="true"><a class="underline underline-offset-2" href="{html.escape(origin + build_leaf_job_path(sim))}">'
            f"{html.escape(sim.title)} at {html.escape(sim.company)}</a></li>"
            for sim in (similar_jobs or [])[:5]
        )
        closed_html = (
            '<section data-position-closed="true" role="status" '
            'class="mb-6 rounded-[6px] border border-[var(--border)] bg-[var(--surface-hover)] p-4">'
            '<h2 class="text-[15px] font-semibold text-[var(--ink)]">Position Closed</h2>'
            '<p class="mt-1 text-[14px] text-[var(--ink-muted)]">This role is no longer accepting applications. Here are similar live roles:</p>'
            f'<ul class="mt-2 list-disc pl-5 text-[14px] space-y-1">{sim_items}</ul>'
            "</section>"
        )

    from urllib.parse import quote, urlsplit

    from src.safety.url_safety import safe_http_url

    safe_apply_url = safe_http_url(job.apply_url)
    apply_host = (urlsplit(safe_apply_url).hostname or "").lower() if safe_apply_url else ""
    is_agg_apply = any(
        apply_host == d or apply_host.endswith(f".{d}")
        for d in ("myjobmag.com", "hotnigerianjobs.com")
    )
    app_email = extract_application_email(job.description) if is_agg_apply else None
    if is_expired or (not safe_apply_url and not app_email):
        apply_block = ""
    elif app_email:
        mailto_href = f"mailto:{app_email}?subject={quote(f'Application for {job.title}')}"
        apply_block = (
            '<div class="mt-6 mb-8 flex flex-wrap items-center gap-2.5">'
            f'<a href="{html.escape(mailto_href, quote=True)}" '
            'class="inline-flex h-10 items-center justify-center rounded-md bg-[var(--accent)] px-5 text-[14px] font-semibold text-[var(--accent-foreground)] hover:opacity-95">'
            "Apply by email</a>"
            '<a href="/app" class="inline-flex h-10 items-center justify-center rounded-md border border-[var(--border)] px-4 text-[13.5px] font-medium text-[var(--ink)] hover:bg-[var(--surface-hover)]">'
            "All live jobs</a>"
            "</div>"
        )
    else:
        cta_label = "Open listing" if is_agg_apply else "Open employer listing"
        apply_block = (
            '<div class="mt-6 mb-8 flex flex-wrap items-center gap-2.5">'
            f'<a href="{html.escape(safe_apply_url, quote=True)}" rel="noopener noreferrer" '
            'class="inline-flex h-10 items-center justify-center rounded-md bg-[var(--accent)] px-5 text-[14px] font-semibold text-[var(--accent-foreground)] hover:opacity-95">'
            f"{cta_label}</a>"
            '<a href="/app" class="inline-flex h-10 items-center justify-center rounded-md border border-[var(--border)] px-4 text-[13.5px] font-medium text-[var(--ink)] hover:bg-[var(--surface-hover)]">'
            "All live jobs</a>"
            "</div>"
        )

    fact_tiles: list[tuple[str, str]] = [("Setup", wm_snapshot)]
    if sal_display != "Not stated":
        fact_tiles.append(("Pay", sal_display))
    if visa_display != "Unstated":
        fact_tiles.append(("Visa", visa_display))
    fact_tiles.append(("Verified", verified_label))
    facts_html = "".join(
        '<div class="min-w-0">'
        f'<div class="text-[12px] text-[var(--ink-subtle)]">{html.escape(lbl)}</div>'
        f'<div class="mt-1 text-[14.5px] font-semibold tracking-[-0.01em] text-[var(--ink)]">{html.escape(val)}</div>'
        "</div>"
        for lbl, val in fact_tiles
    )
    desc_html = _render_safe_markdown_html(job.description)
    body_html = (
        "<main>"
        f"{closed_html}"
        "<article>"
        f'<p class="text-[14px] font-semibold text-[var(--ink)]">{html.escape(job.company)}</p>'
        f'<h1 class="mt-2 text-[28px] sm:text-[36px] font-semibold tracking-[-0.034em] leading-[1.1] text-[var(--ink)]">{html.escape(job.title)}</h1>'
        f'<div data-geo-snapshot="true" aria-label="Fact Snapshot" class="mt-6 grid grid-cols-2 sm:flex sm:flex-wrap gap-x-9 gap-y-3.5 rounded-lg bg-[var(--surface-subtle)] px-5 py-4">{facts_html}</div>'
        f"{apply_block}"
        f'<section class="pt-2"><h2 class="text-[18px] font-semibold tracking-[-0.022em] text-[var(--ink)] mb-3">Job overview</h2>{desc_html}</section>'
        "</article>"
        "</main>"
    )

    ssr_payload = {
        "job": {**job.model_dump(mode="json", exclude_none=True), "canonical_path": build_leaf_job_path(job)},
        "is_expired": bool(is_expired),
        "similar_jobs": [
            {
                "id": s.id,
                "title": s.title,
                "company": s.company,
                "location": s.location,
                "work_model": s.work_model,
                "canonical_path": build_leaf_job_path(s),
            }
            for s in (similar_jobs or [])[:5]
        ],
        "ghost_signals": ghost_signals or {},
    }
    encoded_ssr = (
        json.dumps(ssr_payload, ensure_ascii=False, separators=(",", ":"))
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    embedded_script = f'<script id="bp-ssr-job-data" type="application/json">{encoded_ssr}</script>'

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
        og_image_url=og_image_url,
        og_image_alt=og_image_alt,
        ssr_page_attr='data-ssr-job-page="true"',
        embedded_json_script=embedded_script,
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


