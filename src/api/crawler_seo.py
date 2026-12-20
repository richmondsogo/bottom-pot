"""AI crawler HTML/JSON-LD renderer, /llms.txt generator, and .vercel.app host guard.

Keeps ADR 0007 intact (React 19 + Vite 8 SPA for browsers) while serving complete
semantic HTML5 + Schema.org JSON-LD directly from FastAPI when Vercel rewrites
non-JS AI search crawlers (OAI-SearchBot, GPTBot, ChatGPT-User, ClaudeBot,
PerplexityBot, etc.) to ``/api/index.py``.

Zero database queries are executed on crawler HTML renders so bots never wake
Neon compute or consume CU-hours.
"""

from __future__ import annotations

import html
import json
import os
import re
from typing import Any

from fastapi import Request

from src.core.settings import settings

DEFAULT_SITE_ORIGIN = "https://bottom-pot-puce.vercel.app"
DEFAULT_CONTACT_EMAIL = "richmondsogo@gmail.com"
OG_IMAGE_PATH = "/og-image.png"

AI_CRAWLER_TOKENS: tuple[str, ...] = (
    "OAI-SearchBot",
    "GPTBot",
    "ChatGPT-User",
    "ClaudeBot",
    "Claude-SearchBot",
    "Claude-User",
    "Claude-Web",
    "anthropic-ai",
    "PerplexityBot",
    "Perplexity-User",
    "Google-Extended",
    "Applebot-Extended",
    "Meta-ExternalAgent",
    "Cohere-ai",
)

AI_CRAWLER_UA_RE = re.compile(
    "|".join(re.escape(token) for token in AI_CRAWLER_TOKENS),
    re.IGNORECASE,
)

_VERCEL_APP_HOST_RE = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)*\.vercel\.app$", re.IGNORECASE)

_PUBLIC_ROUTE_META: dict[str, dict[str, str]] = {
    "": {
        "path": "/",
        "title": "Find Jobs You Can Actually Apply To · Bottom Pot",
        "description": (
            "Search company career pages and selected job boards. Check the work setup and "
            "country eligibility, then open the original listing."
        ),
    },
    "product": {
        "path": "/product",
        "title": "How Bottom Pot Works · Search and Apply at the Source",
        "description": (
            "See how to search for jobs, review work arrangements and applicant-country "
            "eligibility, and continue to the original employer listing."
        ),
    },
    "sources": {
        "path": "/sources",
        "title": "Job Search Sources · Bottom Pot",
        "description": (
            "Explore the hiring platforms and selected job boards Bottom Pot searches for "
            "job opportunities."
        ),
    },
    "about": {
        "path": "/about",
        "title": "About Bottom Pot · Search-First Job Discovery",
        "description": (
            "Bottom Pot helps people find relevant opportunities and reach the original "
            "employer listing."
        ),
    },
    "contact": {
        "path": "/contact",
        "title": "Contact Bottom Pot",
        "description": (
            "Contact Bottom Pot with feedback, broken links, incorrect job details or "
            "questions about the search experience."
        ),
    },
    "changelog": {
        "path": "/changelog",
        "title": "Changelog · Bottom Pot",
        "description": (
            "Follow product updates, search improvements, and fixes shipped to Bottom Pot."
        ),
    },
    "takedown": {
        "path": "/takedown",
        "title": "Listing Removal · Bottom Pot",
        "description": (
            "Request fast removal or correction of employer job listings on Bottom Pot."
        ),
    },
    "privacy": {
        "path": "/privacy",
        "title": "Privacy Policy · Bottom Pot",
        "description": (
            "Learn what information Bottom Pot receives, what stays in your browser and "
            "which services help run the site."
        ),
    },
    "terms": {
        "path": "/terms",
        "title": "Terms of Service · Bottom Pot",
        "description": (
            "Read the terms for using Bottom Pot, including important information about "
            "job listings, eligibility labels and external links."
        ),
    },
}

_FAQ_ENTRIES: tuple[tuple[str, str], ...] = (
    (
        "Does remote mean I can work from anywhere?",
        "Not always. Plenty of remote roles only hire in a single country or timezone band, "
        "so check the eligibility label and confirm the final requirements with the employer.",
    ),
    (
        "What do Eligible, Restricted and Unverified mean?",
        "Eligible means the available listing information indicates your selected country may "
        "be accepted. Restricted means the listing indicates that country is excluded. "
        "Unverified means there is not enough reliable information to tell. These labels are "
        "guidance, not an employer decision.",
    ),
    (
        "Why do some roles leave pay blank?",
        "We only show salary details when the employer publishes them. If a listing does not "
        "include pay information, we leave it blank instead of guessing.",
    ),
    (
        "Do I need an account?",
        "No. You can search, bookmark roles, track application stages, and export your "
        "shortlist without signing up.",
    ),
    (
        "Where do the job listings come from?",
        "Bottom Pot searches 10 hiring platforms (Greenhouse, Lever, Ashby, Workable, "
        "Recruitee, SmartRecruiters, Teamtailor, Personio, Pinpoint, and Workday) and 3 "
        "selected Nigerian job boards (Jobberman, MyJobMag, and HotNigerianJobs).",
    ),
)

_MONITORED_PLATFORMS: tuple[str, ...] = (
    "Greenhouse",
    "Lever",
    "Ashby",
    "Workable",
    "Recruitee",
    "SmartRecruiters",
    "Teamtailor",
    "Personio",
    "Pinpoint",
)
_NIGERIAN_BOARDS: tuple[str, ...] = ("Jobberman", "MyJobMag", "HotNigerianJobs")


def is_ai_crawler(user_agent: str | None) -> bool:
    """Return True when User-Agent identifies a known non-JS AI crawler or search bot."""
    if not user_agent or not isinstance(user_agent, str):
        return False
    return bool(AI_CRAWLER_UA_RE.search(user_agent))


def is_vercel_app_host(host: str | None) -> bool:
    """Return True when the request Host targets any ``*.vercel.app`` deployment domain."""
    if not host or not isinstance(host, str):
        return False
    first = host.split(",", 1)[0].strip().lower()
    if not first:
        return False
    # Strip IPv6 brackets or :port suffix
    hostname = first.split(":", 1)[0].strip()
    return bool(_VERCEL_APP_HOST_RE.match(hostname))


_SAFE_HOST_RE = re.compile(r"^[a-zA-Z0-9.-]{1,253}(?::[0-9]{1,5})?$")


def _sanitize_host_header(raw_host: str | None) -> str:
    if not raw_host or not isinstance(raw_host, str):
        return ""
    first = raw_host.split(",", 1)[0].strip()
    if not first or ".." in first or not _SAFE_HOST_RE.match(first):
        return ""
    return first


def extract_request_host(request: Request) -> str:
    """Return the effective validated request host, honoring X-Forwarded-Host only behind trusted proxies."""
    if settings.trust_proxy_headers or os.environ.get("VERCEL") == "1":
        forwarded = _sanitize_host_header(request.headers.get("x-forwarded-host"))
        if forwarded:
            return forwarded
    return _sanitize_host_header(request.headers.get("host"))


def resolve_site_origin(request: Request | None = None) -> str:
    """Resolve canonical public origin without trailing slash."""
    for env_key in ("SITE_URL", "VITE_SITE_URL"):
        raw = os.environ.get(env_key, "").strip().rstrip("/")
        if raw.startswith(("https://", "http://")):
            return raw
    prod_host = _sanitize_host_header(
        os.environ.get("VERCEL_PROJECT_PRODUCTION_URL", "").removeprefix("https://").removeprefix("http://").split("/", 1)[0]
    )
    if prod_host:
        return f"https://{prod_host}"
    if request is not None:
        host = extract_request_host(request)
        hostname = host.split(":", 1)[0].strip().lower()
        if hostname and hostname not in {"testserver", "localhost", "127.0.0.1", "[::1]"}:
            raw_proto = (
                request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower()
                if (settings.trust_proxy_headers or os.environ.get("VERCEL") == "1")
                else ""
            ) or (request.url.scheme or "https").lower()
            proto = raw_proto if raw_proto in {"http", "https"} else "https"
            return f"{proto}://{host}".rstrip("/")
    return DEFAULT_SITE_ORIGIN


def _jsonld_script(payload: dict[str, Any]) -> str:
    encoded = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    return f'<script type="application/ld+json">{encoded}</script>'


def _build_jsonld(route_slug: str, site_origin: str, canonical_url: str) -> str:
    meta = _PUBLIC_ROUTE_META[route_slug]
    if route_slug == "":
        same_as = [
            u.strip()
            for u in (settings.site_same_as_urls or "").split(",")
            if u.strip().startswith("https://")
        ]
        org: dict[str, Any] = {
            "@type": "Organization",
            "name": "Bottom Pot",
            "url": f"{site_origin}/",
            "email": DEFAULT_CONTACT_EMAIL,
        }
        if same_as:
            org["sameAs"] = same_as
        graph = {
            "@context": "https://schema.org",
            "@graph": [
                {
                    "@type": "WebSite",
                    "name": "Bottom Pot",
                    "url": f"{site_origin}/",
                    "potentialAction": {
                        "@type": "SearchAction",
                        "target": f"{site_origin}/app?q={{search_term_string}}",
                        "query-input": "required name=search_term_string",
                    },
                },
                {
                    "@type": "WebApplication",
                    "name": "Bottom Pot",
                    "url": f"{site_origin}/",
                    "applicationCategory": "BusinessApplication",
                    "operatingSystem": "Web",
                    "description": meta["description"],
                    "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
                },
                org,
            ],
        }
        return _jsonld_script(graph)
    if route_slug == "about":
        faq = {
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": q,
                    "acceptedAnswer": {"@type": "Answer", "text": a},
                }
                for q, a in _FAQ_ENTRIES
            ],
        }
        return _jsonld_script(faq)
    page = {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "name": meta["title"],
        "url": canonical_url,
        "description": meta["description"],
        "isPartOf": {"@type": "WebSite", "name": "Bottom Pot", "url": f"{site_origin}/"},
    }
    return _jsonld_script(page)


def _render_body(route_slug: str, site_origin: str) -> str:
    if route_slug == "":
        return (
            "<section>"
            "<h1>Find jobs you can actually apply to.</h1>"
            "<p>Bottom Pot pulls live roles from company hiring pages and selected Nigerian job "
            "boards into one search, links straight to the employer application page, and checks "
            "whether your country qualifies before you spend twenty minutes on an application.</p>"
            f'<p><a href="{html.escape(site_origin)}/app">Start searching jobs</a></p>'
            "</section>"
            "<section>"
            "<h2>Work setup separated from country eligibility</h2>"
            "<p>Remote, Hybrid, and On-site describe how you work. Your country check flags "
            "whether a role looks Eligible, Restricted, or Unverified for where you live, backed "
            "by verbatim quotes from the listing text.</p>"
            "</section>"
            "<section>"
            "<h2>Direct employer links and honest blanks</h2>"
            "<p>Fresh roles appear first, older postings are labeled clearly, salaries stay blank "
            "when unpublished instead of guessed, and no account is required to search, save a "
            "shortlist, or export to CSV or JSON.</p>"
            "</section>"
        )
    if route_slug == "product":
        return (
            "<section>"
            "<h1>How Bottom Pot works</h1>"
            "<p>No profile to build and no CV to upload. Search company hiring pages and local "
            "boards together, check your country label, and apply on the employer's own page.</p>"
            "<ol>"
            "<li><strong>Search across direct sources:</strong> Enter a job title, company, or "
            "skill to search 10 hiring platforms and 3 selected job boards at once.</li>"
            "<li><strong>Check your country label:</strong> Select where you live to see "
            "Eligible, Restricted, or Unverified guidance grounded in the listing text.</li>"
            "<li><strong>Apply on the company's page:</strong> Open the original employer posting "
            "directly without middleman sign-up walls.</li>"
            "</ol>"
            "</section>"
            "<section>"
            "<h2>What the three labels mean</h2>"
            "<dl>"
            "<dt>Eligible</dt><dd>The available listing information indicates applicants in your "
            "selected country may apply. Always confirm with the employer.</dd>"
            "<dt>Restricted</dt><dd>The available listing information indicates your selected "
            "country is excluded.</dd>"
            "<dt>Unverified</dt><dd>There is not enough reliable information in the listing to "
            "determine whether your country is accepted.</dd>"
            "</dl>"
            "</section>"
        )
    if route_slug == "sources":
        monitored_items = "".join(f"<li>{html.escape(name)}</li>" for name in _MONITORED_PLATFORMS)
        ng_items = "".join(f"<li>{html.escape(name)}</li>" for name in _NIGERIAN_BOARDS)
        return (
            "<section>"
            "<h1>Where Bottom Pot searches</h1>"
            "<p>Bottom Pot searches 10 company hiring platforms and 3 selected job boards so you "
            "reach original employer postings from one workspace.</p>"
            f"<h2>Company hiring platforms (9)</h2><ul>{monitored_items}</ul>"
            "<h2>Enterprise hiring portal (1)</h2><ul><li>Workday</li></ul>"
            f"<h2>Selected Nigerian job boards (3)</h2><ul>{ng_items}</ul>"
            "</section>"
        )
    if route_slug == "about":
        faq_html = "".join(
            f"<article><h3>{html.escape(q)}</h3><p>{html.escape(a)}</p></article>"
            for q, a in _FAQ_ENTRIES
        )
        return (
            "<section>"
            "<h1>Why I built Bottom Pot</h1>"
            "<p>Job hunting from Nigeria or anywhere outside the US and EU wastes hours on remote "
            "listings that quietly require local work authorization, stale reposts, and sites "
            "demanding an account just to save a link.</p>"
            "<p>Bottom Pot lets you search company hiring pages and local boards in one place, "
            "inspect what a listing says about your country before clicking, and keep a private "
            "browser shortlist without signing up.</p>"
            "</section>"
            f"<section><h2>Common questions</h2>{faq_html}</section>"
        )
    if route_slug == "contact":
        return (
            "<section>"
            "<h1>Contact Bottom Pot</h1>"
            "<p>Send feedback, broken links, or incorrect listing details by email at "
            f'<a href="mailto:{DEFAULT_CONTACT_EMAIL}">{DEFAULT_CONTACT_EMAIL}</a>.</p>'
            "</section>"
        )
    if route_slug == "privacy":
        return (
            "<section>"
            "<h1>Privacy Policy</h1>"
            "<p>Bottom Pot does not require user accounts. Saved jobs, application stages, and "
            "theme preferences stay locally in your browser. Search queries are used to fetch "
            "matching public listings, and optional job-alert emails are stored only if you "
            "explicitly subscribe.</p>"
            "</section>"
        )
    if route_slug == "changelog":
        return (
            "<section>"
            "<h1>Changelog</h1>"
            "<p>Product updates, eligibility verification improvements, and search reliability fixes "
            "shipped to Bottom Pot.</p>"
            f'<p><a href="{html.escape(site_origin)}/app">Search live jobs</a></p>'
            "</section>"
        )
    if route_slug == "takedown":
        return (
            "<section>"
            "<h1>Employer Takedown &amp; Listing Removal</h1>"
            "<p>Bottom Pot indexes public job postings directly from employer career pages and "
            "approved public job boards. Employers can request immediate removal via email at "
            f'<a href="mailto:{DEFAULT_CONTACT_EMAIL}">{DEFAULT_CONTACT_EMAIL}</a>.</p>'
            "</section>"
        )
    return (
        "<section>"
        "<h1>Terms of Service</h1>"
        "<p>Bottom Pot is a search tool for public job listings and is not an employer or "
        "recruiter. Job details can change or close quickly, and eligibility labels are "
        "best-effort guidance based on listing text. Always confirm requirements on the "
        "official employer posting before applying.</p>"
        "</section>"
    )


def render_crawler_page(route_slug: str, site_origin: str) -> str:
    """Render a complete, semantic HTML5 + JSON-LD document for non-JS AI crawlers."""
    normalized = route_slug.strip("/").lower()
    if normalized not in _PUBLIC_ROUTE_META:
        normalized = ""
    meta = _PUBLIC_ROUTE_META[normalized]
    clean_origin = site_origin.rstrip("/")
    canonical_url = f"{clean_origin}/" if meta["path"] == "/" else f"{clean_origin}{meta['path']}"
    og_image = f"{clean_origin}{OG_IMAGE_PATH}"
    jsonld = _build_jsonld(normalized, clean_origin, canonical_url)
    body = _render_body(normalized, clean_origin)

    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "  <head>\n"
        '    <meta charset="UTF-8" />\n'
        '    <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
        f"    <title>{html.escape(meta['title'])}</title>\n"
        f'    <meta name="description" content="{html.escape(meta["description"])}" />\n'
        '    <meta name="robots" content="index,follow" />\n'
        f'    <link rel="canonical" href="{html.escape(canonical_url)}" />\n'
        '    <meta property="og:type" content="website" />\n'
        '    <meta property="og:site_name" content="Bottom Pot" />\n'
        f'    <meta property="og:title" content="{html.escape(meta["title"])}" />\n'
        f'    <meta property="og:description" content="{html.escape(meta["description"])}" />\n'
        f'    <meta property="og:url" content="{html.escape(canonical_url)}" />\n'
        f'    <meta property="og:image" content="{html.escape(og_image)}" />\n'
        '    <meta name="twitter:card" content="summary_large_image" />\n'
        f'    <meta name="twitter:title" content="{html.escape(meta["title"])}" />\n'
        f'    <meta name="twitter:description" content="{html.escape(meta["description"])}" />\n'
        f'    <meta name="twitter:image" content="{html.escape(og_image)}" />\n'
        f"    {jsonld}\n"
        "  </head>\n"
        "  <body>\n"
        "    <header>\n"
        '      <nav aria-label="Primary">\n'
        f'        <a href="{html.escape(clean_origin)}/">Bottom Pot</a>\n'
        f'        <a href="{html.escape(clean_origin)}/app">Search</a>\n'
        f'        <a href="{html.escape(clean_origin)}/product">How it works</a>\n'
        f'        <a href="{html.escape(clean_origin)}/sources">Sources</a>\n'
        f'        <a href="{html.escape(clean_origin)}/about">About</a>\n'
        f'        <a href="{html.escape(clean_origin)}/contact">Contact</a>\n'
        "      </nav>\n"
        "    </header>\n"
        f"    <main>{body}</main>\n"
        "    <footer>\n"
        f'      <p>Bottom Pot · <a href="{html.escape(clean_origin)}/privacy">Privacy</a> · '
        f'<a href="{html.escape(clean_origin)}/terms">Terms</a> · '
        f'<a href="mailto:{DEFAULT_CONTACT_EMAIL}">{DEFAULT_CONTACT_EMAIL}</a></p>\n'
        "    </footer>\n"
        "  </body>\n"
        "</html>\n"
    )


def build_ai_robots_txt(
    site_origin: str,
    *,
    block_training_crawlers: bool | None = None,
) -> str:
    """Build robots.txt explicitly welcoming search & AI discovery crawlers."""
    origin = site_origin.rstrip("/")
    block_training = (
        settings.block_ai_training_crawlers
        if block_training_crawlers is None
        else bool(block_training_crawlers)
    )
    lines = [
        "# Search & AI Discovery Crawlers (Explicitly Allowed)",
        "User-agent: Googlebot",
        "Allow: /",
        "Disallow: /admin",
        "Disallow: /api/",
        "",
        "User-agent: Bingbot",
        "Allow: /",
        "Disallow: /admin",
        "Disallow: /api/",
        "",
        "User-agent: OAI-SearchBot",
        "Allow: /",
        "Disallow: /admin",
        "Disallow: /api/",
        "",
        "User-agent: ChatGPT-User",
        "Allow: /",
        "Disallow: /admin",
        "Disallow: /api/",
        "",
        "User-agent: PerplexityBot",
        "Allow: /",
        "Disallow: /admin",
        "Disallow: /api/",
        "",
        "User-agent: Claude-SearchBot",
        "Allow: /",
        "Disallow: /admin",
        "Disallow: /api/",
        "",
        "User-agent: Claude-User",
        "Allow: /",
        "Disallow: /admin",
        "Disallow: /api/",
        "",
        "# Training-Only Crawlers (Explicit Policy)",
        "User-agent: GPTBot",
        *(["Disallow: /"] if block_training else ["Allow: /", "Disallow: /admin", "Disallow: /api/"]),
        "",
        "User-agent: CCBot",
        *(["Disallow: /"] if block_training else ["Allow: /", "Disallow: /admin", "Disallow: /api/"]),
        "",
        "# Default Rule",
        "User-agent: *",
        "Allow: /",
        "Disallow: /admin",
        "Disallow: /api/",
        "",
        f"Sitemap: {origin}/sitemap.xml",
        "",
    ]
    return "\n".join(lines)


def render_crawler_markdown(route_slug: str, site_origin: str) -> str:
    """Render concise Markdown for public pages when agents request ``Accept: text/markdown``."""
    slug = (route_slug or "").strip().strip("/").lower()
    if slug not in _PUBLIC_ROUTE_META:
        slug = ""
    meta = _PUBLIC_ROUTE_META[slug]
    clean_origin = site_origin.rstrip("/")
    canonical_url = f"{clean_origin}/" if slug == "" else f"{clean_origin}{meta['path']}"
    plain_body = re.sub(r"<[^>]+>", " ", _render_body(slug, clean_origin))
    plain_body = re.sub(r"\s+", " ", html.unescape(plain_body)).strip()
    return f"# {meta['title']}\n\n**Canonical URL:** {canonical_url}\n\n> {meta['description']}\n\n{plain_body}\n"


def render_llms_txt(site_origin: str) -> str:
    """Render an llmstxt.org Markdown index for AI assistants and search crawlers."""
    origin = site_origin.rstrip("/")
    return "\n".join(
        [
            "# Bottom Pot",
            "",
            "> Search company hiring pages and selected Nigerian job boards in one place, "
            "check whether your country qualifies before applying, and apply directly on the "
            "employer's own application page with no account required.",
            "",
            "## Verification Methodology",
            "- Searches 10 company hiring platforms (Greenhouse, Lever, Ashby, Workable, "
            "Recruitee, SmartRecruiters, Teamtailor, Personio, Pinpoint, Workday) and 3 "
            "Nigerian job boards (Jobberman, MyJobMag, HotNigerianJobs).",
            "- Separates work setup (Remote, Hybrid, On-site) from applicant-country "
            "eligibility (Eligible, Restricted, Unverified). Deterministic structured fields "
            "take precedence over text extraction, and every positive claim is verified against "
            "verbatim listing quotes with a 60-character preceding-negation guard.",
            "- Never guesses unpublished salaries and never requires sign-up to search, "
            "bookmark, or export shortlists.",
            "",
            "## Public Pages",
            f"- [Home]({origin}/): Product overview and live search entry.",
            f"- [How Bottom Pot Works]({origin}/product): Workflow and eligibility label guide.",
            f"- [Sources]({origin}/sources): All 13 supported hiring platforms and job boards.",
            f"- [About & FAQ]({origin}/about): Background, verification standards, and common questions.",
            f"- [Changelog]({origin}/changelog): Product updates, search improvements, and fixes.",
            f"- [Employer Takedown]({origin}/takedown): Fast removal and opt-out requests for employers.",
            f"- [Contact]({origin}/contact): Email feedback and listing corrections "
            f"({DEFAULT_CONTACT_EMAIL}).",
            f"- [Privacy Policy]({origin}/privacy): What stays in your browser vs. server.",
            f"- [Terms of Service]({origin}/terms): Guidance disclaimers and fair-use terms.",
            "",
            "## Programmatic Hubs & Canonical Job Pages",
            f"- [Remote Software Jobs in Nigeria]({origin}/roles/remote-software-jobs-nigeria)",
            f"- [Remote Frontend Jobs in Nigeria]({origin}/roles/remote-frontend-jobs-nigeria)",
            f"- [Remote Software Jobs Worldwide]({origin}/roles/remote-software-jobs-worldwide)",
            f"- [Visa Sponsorship Tech Jobs in the UK]({origin}/roles/visa-sponsorship-tech-jobs-uk)",
            f"- [Company Hubs]({origin}/companies/{{company-slug}}): Live open roles and market stats per company.",
            f"- [Leaf Job Pages]({origin}/jobs/{{company-slug}}/{{title-slug}}-{{short_id}}): Canonical verified job listings with Answer-First Fact Snapshots.",
            "",
            "## Native Markdown & Machine-Readable Endpoints",
            f"- Append `.md` to any job short ID (`{origin}/jobs/{{short_id}}.md`) or send `Accept: text/markdown` on `/jobs/*`, `/roles/*`, or `/companies/*`.",
            f"- Slim search cards JSON (`s-maxage=300`): `{origin}/api/search/cards?q={{query}}&applicant_country={{ISO2}}`",
            f"- Full job detail JSON (`s-maxage=3600`): `{origin}/api/jobs/{{job_id}}?applicant_country={{ISO2}}`",
            f"- Dynamic sharded sitemap index: `{origin}/sitemap.xml`",
            "",
        ]
    )
