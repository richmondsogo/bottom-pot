"""Reusable config-driven Universal Connectors (Generic RSS + Generic Sitemap/JSON-LD).

Powers:
- Stage 2: Background RSS discovery + single detail-page hydration for MyJobMag & HotNigerianJobs
  (with 21-day TTL or explicit closing_date expiration via ``neon_retention.py``) and
  Jobberman ``@graph`` ``JobPosting`` JSON-LD resolution.
- Stage 4: Config-driven onboarding of French healthcare boards, Canadian creative/media
  boards, and regional job aggregators without writing custom per-site scrapers.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from bs4 import BeautifulSoup
from loguru import logger

from src.core.exceptions import ResponseTooLargeError
from src.core.models import JobEligibility, JobListing, JobSalary
from src.core.settings import settings
from src.extraction.eligibility_extractor import extract_eligibility
from src.extraction.field_normalizer import (
    extract_detail_content_markdown,
    extract_myjobmag_apply_redirect_url,
    is_junk_or_roundup_title,
    parse_datetime,
    strip_leaked_board_chrome,
    to_markdown,
)
from src.safety.url_safety import (
    UnsafeRedirectError,
    create_ssrf_safe_async_client,
    fetch_public_https_bytes,
    safe_http_url,
)

_AGGREGATOR_HOSTS: tuple[str, ...] = ("myjobmag.com", "hotnigerianjobs.com")
_UTM_PARAMS: frozenset[str] = frozenset(
    {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content"}
)


def _is_aggregator_host(hostname: str | None) -> bool:
    host = (hostname or "").strip().lower().rstrip(".")
    return any(host == d or host.endswith(f".{d}") for d in _AGGREGATOR_HOSTS)


def _strip_utm_params(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    kept = [(k, v) for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True) if k.lower() not in _UTM_PARAMS]
    return urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(kept), parsed.fragment)
    )


async def resolve_direct_apply_url(client: httpx.AsyncClient, redirect_url: str) -> str | None:
    """Resolve an aggregator /apply-now/... 302 redirect to a clean direct employer URL."""
    safe_redir = safe_http_url(redirect_url)
    if not safe_redir:
        return None
    try:
        resp = await client.head(safe_redir, follow_redirects=False, timeout=8.0)
        if resp.status_code == 405:
            async with client.stream("GET", safe_redir, follow_redirects=False, timeout=8.0) as get_resp:
                location = get_resp.headers.get("location")
                status_code = get_resp.status_code
        else:
            location = resp.headers.get("location")
            status_code = resp.status_code
    except (httpx.HTTPError, UnsafeRedirectError, ValueError, OSError):
        return None
    if status_code not in (301, 302, 303, 307, 308) or not location:
        return None
    candidate = safe_http_url(urllib.parse.urljoin(safe_redir, location.strip()))
    if not candidate:
        return None
    host = urllib.parse.urlsplit(candidate).hostname
    if not host or _is_aggregator_host(host):
        return None
    return _strip_utm_params(candidate)


def build_job_eligibility(job: JobListing) -> JobEligibility:
    """Compute conservative deterministic eligibility for a newly ingested JobListing."""
    elig = extract_eligibility(
        provider=job.provider or "unknown",
        work_model=job.work_model,
        location=job.location,
        description=job.description,
    )
    return elig if elig is not None else JobEligibility()

_CLOSING_DATE_RE = re.compile(
    r"(?:application\s+closing\s+date|closing\s+date|application\s+deadline|deadline|valid\s*through)"
    r"\s*[:\-]?\s*([A-Za-z0-9,/\-\s]{6,32})",
    re.IGNORECASE,
)
_ISO_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
_DMY_MONTH_RE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+"
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"[,]?\s+(20\d{2})\b",
    re.IGNORECASE,
)
_MDY_MONTH_RE = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+(\d{1,2})(?:st|nd|rd|th)?[,]?\s+(20\d{2})\b",
    re.IGNORECASE,
)
_MONTH_MAP: dict[str, int] = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_SAFE_USER_AGENT = "Mozilla/5.0 (compatible; BottomPotBot/1.0; +https://bottom-pot-puce.vercel.app)"


def _parse_human_date(raw: str | None) -> str | None:
    if not raw:
        return None
    text = raw.strip()
    m_iso = _ISO_DATE_RE.search(text)
    if m_iso:
        try:
            return date.fromisoformat(m_iso.group(1)).isoformat()
        except ValueError:
            pass
    m_dmy = _DMY_MONTH_RE.search(text)
    if m_dmy:
        day, mon, yr = int(m_dmy.group(1)), _MONTH_MAP.get(m_dmy.group(2)[:3].lower(), 0), int(m_dmy.group(3))
        if mon:
            try:
                return date(yr, mon, day).isoformat()
            except ValueError:
                pass
    m_mdy = _MDY_MONTH_RE.search(text)
    if m_mdy:
        mon, day, yr = _MONTH_MAP.get(m_mdy.group(1)[:3].lower(), 0), int(m_mdy.group(2)), int(m_mdy.group(3))
        if mon:
            try:
                return date(yr, mon, day).isoformat()
            except ValueError:
                pass
    return None


def extract_closing_date(text: str | None) -> str | None:
    """Extract an ISO YYYY-MM-DD closing/deadline date from posting prose."""
    if not text:
        return None
    for m in _CLOSING_DATE_RE.finditer(text):
        parsed = _parse_human_date(m.group(1))
        if parsed:
            return parsed
    return None


def _clean_html_to_text(raw_html: str | None) -> str:
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    for tag in soup(
        [
            "script", "style", "noscript", "iframe", "nav", "footer",
            "header", "aside", "form", "select", "option", "button", "svg", "menu",
        ]
    ):
        tag.decompose()
    lines = [ln.strip() for ln in soup.get_text("\n").splitlines() if ln.strip()]
    return "\n".join(lines)


def _iter_jsonld_nodes(obj: Any) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    if isinstance(obj, dict):
        nodes.append(obj)
        graph = obj.get("@graph")
        if isinstance(graph, list):
            for item in graph:
                nodes.extend(_iter_jsonld_nodes(item))
    elif isinstance(obj, list):
        for item in obj:
            nodes.extend(_iter_jsonld_nodes(item))
    return nodes


def _resolve_ref(val: Any, id_index: dict[str, dict[str, Any]]) -> Any:
    if isinstance(val, dict) and "@id" in val and len(val) <= 2:
        ref = id_index.get(str(val["@id"]))
        if ref:
            return ref
    return val


def _extract_domain(url: str | None) -> str | None:
    if not url:
        return None
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower().strip()
        if host.startswith("www."):
            host = host[4:]
        return host or None
    except ValueError:
        return None


def _extract_salary_from_jsonld(raw_sal: Any) -> tuple[str | None, JobSalary | None]:
    if not isinstance(raw_sal, dict):
        return None, None
    currency = str(raw_sal.get("currency") or "").strip().upper() or None
    val = raw_sal.get("value")
    min_v: float | None = None
    max_v: float | None = None
    period: str | None = None
    if isinstance(val, dict):
        for k, target in (("minValue", "min"), ("maxValue", "max"), ("value", "single")):
            raw_num = val.get(k)
            if raw_num is not None:
                try:
                    num = float(raw_num)
                except (ValueError, TypeError):
                    continue
                if target == "min":
                    min_v = num
                elif target == "max":
                    max_v = num
                elif min_v is None:
                    min_v = num
                    max_v = num
        unit = str(val.get("unitText") or "").strip().lower()
        unit_map = {"year": "year", "month": "month", "week": "week", "day": "day", "hour": "hour"}
        period = unit_map.get(unit)
    if min_v is None and max_v is None:
        return None, None
    lo = min_v if min_v is not None else max_v
    hi = max_v if max_v is not None else min_v
    raw_txt = f"{currency or ''} {int(lo):,}" + (f" - {int(hi):,}" if hi and hi != lo else "")
    if period:
        raw_txt = f"{raw_txt}/{period}"
    raw_txt = raw_txt.strip()
    return raw_txt, JobSalary(
        minimum=int(round(lo)) if lo is not None else None,
        maximum=int(round(hi)) if hi is not None else None,
        currency=currency,
        period=period,
        raw_text=raw_txt,
        source="json_ld",
    )


def extract_job_posting_jsonld(html_text: str, page_url: str = "") -> dict[str, Any] | None:
    """Extract normalized ground-truth fields from schema.org ``JobPosting`` JSON-LD.

    Handles both standalone ``JobPosting`` blocks and ``@graph`` documents with
    ``@id`` references (such as Jobberman's ``hiringOrganization: {"@id": ...}``).
    """
    if not html_text:
        return None
    soup = BeautifulSoup(html_text, "html.parser")
    all_nodes: list[dict[str, Any]] = []
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.IGNORECASE)}):
        raw_body = (script.string or script.get_text() or "").strip()
        if not raw_body:
            continue
        try:
            parsed = json.loads(raw_body)
        except ValueError:
            continue
        all_nodes.extend(_iter_jsonld_nodes(parsed))

    id_index: dict[str, dict[str, Any]] = {
        str(n["@id"]): n for n in all_nodes if isinstance(n, dict) and n.get("@id")
    }
    job_node: dict[str, Any] | None = None
    for n in all_nodes:
        t = n.get("@type")
        if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
            job_node = n
            break
    if job_node is None:
        return None

    org = _resolve_ref(job_node.get("hiringOrganization"), id_index)
    company = None
    company_domain = None
    if isinstance(org, dict):
        company = str(org.get("name") or "").strip() or None
        company_domain = _extract_domain(str(org.get("sameAs") or org.get("url") or ""))
    elif isinstance(org, str):
        company = org.strip() or None

    # Location extraction
    loc_parts: list[str] = []
    raw_locs = job_node.get("jobLocation")
    if isinstance(raw_locs, dict):
        raw_locs = [raw_locs]
    if isinstance(raw_locs, list):
        for loc_item in raw_locs:
            loc_obj = _resolve_ref(loc_item, id_index)
            if not isinstance(loc_obj, dict):
                continue
            addr = _resolve_ref(loc_obj.get("address"), id_index)
            if isinstance(addr, dict):
                parts = [
                    str(addr.get(k) or "").strip()
                    for k in ("addressLocality", "addressRegion", "addressCountry")
                    if addr.get(k)
                ]
                if parts:
                    loc_parts.append(", ".join(parts))
            elif isinstance(addr, str) and addr.strip():
                loc_parts.append(addr.strip())

    # Remote / applicantLocationRequirements
    job_loc_type = str(job_node.get("jobLocationType") or "").strip().upper()
    work_model: str | None = "remote" if job_loc_type == "TELECOMMUTE" else None
    alr = job_node.get("applicantLocationRequirements")
    alr_names: list[str] = []
    if isinstance(alr, dict):
        alr = [alr]
    if isinstance(alr, list):
        for item in alr:
            resolved = _resolve_ref(item, id_index)
            if isinstance(resolved, dict) and resolved.get("name"):
                alr_names.append(str(resolved["name"]).strip())
            elif isinstance(resolved, str) and resolved.strip():
                alr_names.append(resolved.strip())
    if work_model == "remote" and not loc_parts:
        loc_parts = [f"Remote ({', '.join(alr_names)})"] if alr_names else ["Remote"]

    emp_raw = job_node.get("employmentType")
    if isinstance(emp_raw, list) and emp_raw:
        emp_raw = emp_raw[0]
    emp_str = str(emp_raw or "").strip().lower().replace("_", "-") or None

    raw_jld_desc = html.unescape(str(job_node.get("description") or ""))
    desc_clean = (to_markdown(raw_jld_desc) if raw_jld_desc else None) or ""
    sal_text, sal_obj = _extract_salary_from_jsonld(job_node.get("baseSalary"))
    closing_iso = _parse_human_date(str(job_node.get("validThrough") or "")) or extract_closing_date(desc_clean)

    return {
        "title": str(job_node.get("title") or "").strip() or None,
        "company": company,
        "company_domain": company_domain,
        "location": "; ".join(dict.fromkeys(loc_parts)) if loc_parts else None,
        "work_model": work_model,
        "employment_type": emp_str,
        "description": desc_clean or None,
        "posted_at": str(job_node.get("datePosted") or "").strip() or None,
        "closing_date": closing_iso,
        "salary": sal_text,
        "salary_obj": sal_obj,
        "apply_url": safe_http_url(str(job_node.get("url") or "")) or safe_http_url(page_url),
        "applicant_locations": alr_names,
    }


def _parse_feed_datetime(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip()
    try:
        return parsedate_to_datetime(s).astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        pass
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
    except ValueError:
        return _parse_human_date(s)


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _deterministic_job_id(source_id: str, url: str) -> str:
    digest = hashlib.sha256(f"{source_id}:{url}".encode("utf-8")).hexdigest()[:16]
    return f"{source_id}:{digest}"


@dataclass(frozen=True)
class RssFeedConfig:
    """Configuration for one RSS 2.0 / Atom job feed."""

    source_id: str
    feed_url: str
    provider_name: str = "generic_rss"
    default_country: str | None = None
    category_hint: str | None = None
    language_hint: str | None = None
    hydrate_detail: bool = True
    max_items_per_run: int = 40
    ttl_days: int = 21
    enabled: bool = True


@dataclass(frozen=True)
class SitemapJsonLdConfig:
    """Configuration for one XML Sitemap + schema.org JobPosting JSON-LD board."""

    source_id: str
    sitemap_url: str
    provider_name: str = "generic_sitemap"
    url_include_regex: str = r"/(?:jobs?|careers?|listings?|offres?|emplois?)/"
    url_exclude_regex: str = r"(?:/tag/|/category/|/page/\d+)"
    default_country: str | None = None
    category_hint: str | None = None
    max_urls_per_run: int = 40
    max_age_days: int = 14
    enabled: bool = False


def parse_rss_or_atom_xml(xml_bytes: bytes | str) -> list[dict[str, str]]:
    """Parse RSS 2.0 or Atom XML into lightweight ``{title, link, summary, published}`` items."""
    raw_bytes = xml_bytes.encode("utf-8", errors="replace") if isinstance(xml_bytes, str) else xml_bytes
    root = ET.fromstring(raw_bytes)
    items: list[dict[str, str]] = []

    for elem in root.iter():
        tag = _strip_ns(elem.tag).lower()
        if tag not in ("item", "entry"):
            continue
        title = ""
        link = ""
        summary = ""
        published = ""
        company = ""
        for child in elem:
            ctag = _strip_ns(child.tag).lower()
            text = (child.text or "").strip()
            if ctag == "title" and not title:
                title = text
            elif ctag == "link":
                href = (child.attrib.get("href") or text).strip()
                if href and not link:
                    link = href
            elif ctag in ("description", "summary", "content") and not summary:
                summary = text
            elif ctag in ("pubdate", "published", "updated", "date") and not published:
                published = text
            elif ctag in ("author", "creator", "company") and not company:
                company = text
        if title and link:
            items.append(
                {
                    "title": title,
                    "link": link,
                    "summary": summary,
                    "published": published,
                    "company": company,
                }
            )
    return items


_PLACEHOLDER_COMPANIES: frozenset[str] = frozenset(
    {"unknown", "unknown company", "hotnigerianjobs", "myjobmag", "jobberman", "n/a", "none"}
)
_GENERIC_DESCRIPTOR_RE = re.compile(
    r"^(?:a|an|the|one\s+of)\b|"
    r"\b(?:company|firm|organization|organisation|agency|group|bank|hospital|school|startup|institution)$",
    re.IGNORECASE,
)
_RECRUITMENT_ROUNDUP_RE = re.compile(
    r"^(.+?)\s+(?:latest\s+|ongoing\s+|massive\s+)?(?:job\s+|career\s+|graduate\s+)?"
    r"(?:recruitment|vacancies|careers|hiring)(?:\s*\([^)]*\))?(?:\s*[\-\u2013\u2014]\s*.*)?$",
    re.IGNORECASE,
)
_GENERIC_ROUNDUP_PREFIXES: frozenset[str] = frozenset(
    {"latest", "ongoing", "massive", "graduate", "nigeria", "nigerian", "fresh", "current", "new"}
)


def _split_title_company(raw_title: str, fallback_company: str | None = None) -> tuple[str, str]:
    clean = re.sub(r"\s+", " ", (raw_title or "").strip())
    if fallback_company and fallback_company.strip():
        fb = fallback_company.strip()
        if fb.lower() not in _PLACEHOLDER_COMPANIES:
            return clean, fb

    # 1) "Role at Employer" (preserves internal hyphens like "Federal University Oye-Ekiti",
    #    and resolves "Role at a Generic Company - Real Employer Name").
    m_at = re.match(r"^(.+?)\s+at\s+(.+)$", clean, re.IGNORECASE)
    if m_at:
        role_part = m_at.group(1).strip()
        rhs = m_at.group(2).split("|", 1)[0].strip()
        spaced_dash_parts = [p.strip() for p in re.split(r"\s+[\-\u2013\u2014]\s+", rhs) if p.strip()]
        if len(spaced_dash_parts) >= 2 and _GENERIC_DESCRIPTOR_RE.search(spaced_dash_parts[0]):
            employer = spaced_dash_parts[-1]
        else:
            employer = rhs
        if employer and employer.lower() not in _PLACEHOLDER_COMPANIES:
            return role_part, employer

    # 2) Multi-position employer roundup titles ("<Company> Job Recruitment (N Positions)")
    m_roundup = _RECRUITMENT_ROUNDUP_RE.match(clean)
    if m_roundup:
        employer = m_roundup.group(1).strip(" -–—:|")
        if (
            len(employer) >= 2
            and employer.lower() not in _PLACEHOLDER_COMPANIES
            and employer.lower() not in _GENERIC_ROUNDUP_PREFIXES
        ):
            return clean, employer

    return clean, "Unknown Company"


class GenericRssConnector:
    """Reusable RSS 2.0 / Atom connector with optional single detail-page hydration."""

    def __init__(self, config: RssFeedConfig, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.config = config
        self._transport = transport

    async def fetch_jobs(
        self,
        *,
        known_urls: set[str] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> list[JobListing]:
        if not self.config.enabled:
            return []
        known = known_urls or set()
        headers = {"User-Agent": _SAFE_USER_AGENT, "Accept-Encoding": "gzip, deflate"}
        own_client = client is None
        if own_client:
            kwargs: dict[str, Any] = {"headers": headers, "timeout": 20.0}
            if self._transport is not None:
                kwargs["transport"] = self._transport
            client = create_ssrf_safe_async_client(**kwargs)

        try:
            try:
                status, feed_bytes, _, _ = await fetch_public_https_bytes(
                    client,
                    self.config.feed_url,
                    headers=headers,
                    timeout=20.0,
                    max_bytes=settings.max_response_bytes,
                )
            except (httpx.HTTPError, ResponseTooLargeError) as exc:
                logger.warning(f"[rss:{self.config.source_id}] feed error: {type(exc).__name__}")
                return []
            if status >= 400:
                logger.warning(f"[rss:{self.config.source_id}] feed HTTP {status}")
                return []
            feed_items = parse_rss_or_atom_xml(feed_bytes)
            candidates = [
                it for it in feed_items if safe_http_url(it["link"]) and it["link"] not in known
            ][: self.config.max_items_per_run]

            sem = asyncio.Semaphore(4)

            async def _build_one(item: dict[str, str]) -> JobListing | None:
                url = safe_http_url(item["link"])
                if not url:
                    return None
                title, company = _split_title_company(item["title"], item.get("company"))
                # Skip multi-job roundup digest posts and junk generic titles at ingest.
                if is_junk_or_roundup_title(title):
                    return None
                desc = strip_leaked_board_chrome(
                    _clean_html_to_text(item.get("summary")),
                    provider=self.config.provider_name,
                )
                posted_at = _parse_feed_datetime(item.get("published"))
                location = self.config.default_country
                work_model: str | None = None
                employment_type: str | None = None
                salary: str | None = None
                salary_obj: JobSalary | None = None
                company_domain: str | None = None
                closing_date = extract_closing_date(desc)
                apply_url = url

                if self.config.hydrate_detail:
                    async with sem:
                        try:
                            d_status, d_bytes, _, final_url = await fetch_public_https_bytes(
                                client,
                                url,
                                headers=headers,
                                timeout=20.0,
                                max_bytes=settings.max_response_bytes,
                            )
                            d_text = d_bytes.decode("utf-8", errors="replace") if d_bytes else ""
                            if d_status < 400 and d_text:
                                jld = extract_job_posting_jsonld(d_text, page_url=final_url)
                                if jld:
                                    title = jld.get("title") or title
                                    company = jld.get("company") or company
                                    company_domain = jld.get("company_domain") or company_domain
                                    jld_desc = strip_leaked_board_chrome(
                                        jld.get("description"),
                                        provider=self.config.provider_name,
                                    )
                                    if jld_desc:
                                        desc = jld_desc
                                    location = jld.get("location") or location
                                    work_model = jld.get("work_model") or work_model
                                    employment_type = jld.get("employment_type") or employment_type
                                    posted_at = parse_datetime(jld.get("posted_at")) or posted_at
                                    closing_date = jld.get("closing_date") or closing_date
                                    salary = jld.get("salary") or salary
                                    salary_obj = jld.get("salary_obj") or salary_obj
                                    jld_apply = safe_http_url(jld.get("apply_url"))
                                    if jld_apply:
                                        apply_url = jld_apply
                                is_mjm = self.config.provider_name == "myjobmag"
                                desc_low = (desc or "").lower()
                                missing_moa = (
                                    "method of application" not in desc_low
                                    and "how to apply" not in desc_low
                                )
                                if not jld or not desc or len(desc) < 160 or (is_mjm and missing_moa):
                                    scoped_md = extract_detail_content_markdown(
                                        d_text,
                                        provider=self.config.provider_name,
                                    )
                                    scoped_low = (scoped_md or "").lower()
                                    scoped_has_moa = (
                                        "method of application" in scoped_low
                                        or "how to apply" in scoped_low
                                    )
                                    if scoped_md and (
                                        (is_mjm and missing_moa and scoped_has_moa and len(scoped_md) >= 120)
                                        or len(scoped_md) > len(desc)
                                    ):
                                        desc = scoped_md[:10000]
                                    closing_date = closing_date or extract_closing_date(scoped_md)
                                if is_mjm and _is_aggregator_host(urllib.parse.urlsplit(apply_url).hostname):
                                    redir_url = extract_myjobmag_apply_redirect_url(d_text)
                                    if redir_url:
                                        resolved_apply = await resolve_direct_apply_url(client, redir_url)
                                        if resolved_apply:
                                            apply_url = resolved_apply
                        except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, ValueError) as exc:
                            logger.debug(f"[rss:{self.config.source_id}] detail hydrate skipped {url}: {exc}")

                # Hard ingest gate: never persist empty or chrome-only RSS pages.
                if not desc or len(desc.strip()) < 120:
                    return None

                # Deterministic field fill for work_model, salary, category, and seniority on RSS jobs.
                from src.extraction.category_classifier import classify_job_category_and_seniority
                from src.extraction.salary_parser import extract_salary
                from src.extraction.work_model import resolve_work_model

                wm_source: str | None = "jsonld" if work_model else None
                wm_evidence: str | None = None
                if not work_model:
                    wm_res = resolve_work_model(
                        title=title,
                        location=location,
                        description=desc,
                    )
                    if wm_res.value:
                        work_model = wm_res.value
                        wm_source = wm_res.source
                        wm_evidence = wm_res.evidence
                if not salary_obj and not salary and desc:
                    parsed_sal = extract_salary(
                        provider=self.config.provider_name,
                        raw_fields={},
                        description=desc,
                        location_hint=location,
                        bare_n_is_ngn=(
                            self.config.provider_name in {"myjobmag", "hotnigerianjobs", "jobberman"}
                        ),
                    )
                    if parsed_sal is not None:
                        salary_obj = parsed_sal
                cat, sen = classify_job_category_and_seniority(
                    title, employment_type=employment_type
                )

                job = JobListing(
                    id=_deterministic_job_id(self.config.source_id, url),
                    title=title,
                    company=company,
                    company_domain=company_domain,
                    location=location,
                    work_model=work_model,
                    work_model_source=wm_source,
                    work_model_evidence=wm_evidence,
                    work_model_inferred=(wm_source == "location_inferred"),
                    employment_type=employment_type,
                    category=cat,
                    seniority=sen,
                    salary=salary_obj or salary,
                    description=desc or None,
                    apply_url=apply_url,
                    source_url=url,
                    query_used=self.config.source_id,
                    ats_source=self.config.provider_name,
                    posted_at=posted_at,
                    provider=self.config.provider_name,
                    data_source="scrape",
                    scraped_at=datetime.now(timezone.utc),
                )
                elig = build_job_eligibility(job)
                if closing_date:
                    elig.closing_date = closing_date
                if self.config.category_hint:
                    elig.category = self.config.category_hint
                job.eligibility = elig
                return job

            built = await asyncio.gather(*(_build_one(it) for it in candidates))
            return [j for j in built if j is not None]
        finally:
            if own_client:
                await client.aclose()


def parse_sitemap_xml(xml_bytes: bytes | str) -> tuple[list[tuple[str, str | None]], list[str]]:
    """Parse a sitemap ``<urlset>`` or ``<sitemapindex>`` returning ``(urls_with_lastmod, child_sitemaps)``."""
    raw_bytes = xml_bytes.encode("utf-8", errors="replace") if isinstance(xml_bytes, str) else xml_bytes
    root = ET.fromstring(raw_bytes)
    root_tag = _strip_ns(root.tag).lower()
    urls: list[tuple[str, str | None]] = []
    children: list[str] = []

    if root_tag == "sitemapindex":
        for elem in root:
            if _strip_ns(elem.tag).lower() != "sitemap":
                continue
            for child in elem:
                if _strip_ns(child.tag).lower() == "loc" and (child.text or "").strip():
                    children.append(child.text.strip())
        return urls, children

    for elem in root:
        if _strip_ns(elem.tag).lower() != "url":
            continue
        loc = ""
        lastmod: str | None = None
        for child in elem:
            ctag = _strip_ns(child.tag).lower()
            text = (child.text or "").strip()
            if ctag == "loc":
                loc = text
            elif ctag == "lastmod" and text:
                lastmod = text
        if loc:
            urls.append((loc, lastmod))
    return urls, children


@dataclass
class SitemapCrawlStats:
    urls_scanned: int = 0
    jobs_extracted: int = 0
    errors: list[str] = field(default_factory=list)


class GenericSitemapJsonLdConnector:
    """Reusable XML Sitemap + ``schema.org/JobPosting`` JSON-LD connector."""

    def __init__(
        self,
        config: SitemapJsonLdConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self._transport = transport

    async def fetch_jobs(
        self,
        *,
        known_urls: set[str] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> list[JobListing]:
        if not self.config.enabled:
            return []
        known = known_urls or set()
        inc_re = re.compile(self.config.url_include_regex, re.IGNORECASE)
        exc_re = re.compile(self.config.url_exclude_regex, re.IGNORECASE) if self.config.url_exclude_regex else None
        cutoff = datetime.now(timezone.utc).timestamp() - max(1, self.config.max_age_days) * 86400.0

        headers = {"User-Agent": _SAFE_USER_AGENT, "Accept-Encoding": "gzip, deflate"}
        own_client = client is None
        if own_client:
            kwargs: dict[str, Any] = {"headers": headers, "timeout": 20.0}
            if self._transport is not None:
                kwargs["transport"] = self._transport
            client = create_ssrf_safe_async_client(**kwargs)

        try:
            url_entries: list[tuple[str, str | None]] = []
            queue = [self.config.sitemap_url]
            visited: set[str] = set()
            while queue and len(visited) < 5:
                sm_url = queue.pop(0)
                if sm_url in visited:
                    continue
                visited.add(sm_url)
                try:
                    sm_status, sm_bytes, _, _ = await fetch_public_https_bytes(
                        client,
                        sm_url,
                        headers=headers,
                        timeout=20.0,
                        max_bytes=settings.max_response_bytes,
                    )
                except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, ValueError):
                    continue
                if sm_status >= 400 or not sm_bytes:
                    continue
                entries, sub_sitemaps = parse_sitemap_xml(sm_bytes)
                url_entries.extend(entries)
                queue.extend(sub_sitemaps[:4])

            selected: list[str] = []
            for loc, lastmod in url_entries:
                safe_loc = safe_http_url(loc)
                if not safe_loc or safe_loc in known:
                    continue
                if not inc_re.search(safe_loc):
                    continue
                if exc_re and exc_re.search(safe_loc):
                    continue
                if lastmod:
                    parsed_iso = _parse_feed_datetime(lastmod)
                    if parsed_iso:
                        try:
                            dt = datetime.fromisoformat(parsed_iso.replace("Z", "+00:00"))
                            if dt.tzinfo is None:
                                dt = dt.replace(tzinfo=timezone.utc)
                            if dt.timestamp() < cutoff:
                                continue
                        except ValueError:
                            pass
                selected.append(safe_loc)
                if len(selected) >= self.config.max_urls_per_run:
                    break

            sem = asyncio.Semaphore(4)

            async def _fetch_one(url: str) -> JobListing | None:
                async with sem:
                    try:
                        d_status, d_bytes, _, final_url = await fetch_public_https_bytes(
                            client,
                            url,
                            headers=headers,
                            timeout=20.0,
                            max_bytes=settings.max_response_bytes,
                        )
                        d_text = d_bytes.decode("utf-8", errors="replace") if d_bytes else ""
                        if d_status >= 400 or not d_text:
                            return None
                    except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, ValueError):
                        return None
                jld = extract_job_posting_jsonld(d_text, page_url=final_url)
                if not jld or not jld.get("title") or not jld.get("description"):
                    return None
                if is_junk_or_roundup_title(jld["title"]):
                    return None
                clean_jld_desc = strip_leaked_board_chrome(
                    jld["description"], provider=self.config.provider_name
                )
                if not clean_jld_desc or len(clean_jld_desc.strip()) < 120:
                    return None
                safe_apply = safe_http_url(jld.get("apply_url")) or url
                resolved_salary = jld.get("salary_obj") or jld.get("salary")
                if not resolved_salary:
                    from src.extraction.salary_parser import extract_salary

                    resolved_salary = extract_salary(
                        provider=self.config.provider_name,
                        raw_fields={},
                        description=clean_jld_desc,
                        location_hint=jld.get("location") or self.config.default_country,
                        bare_n_is_ngn=(
                            self.config.provider_name in {"myjobmag", "hotnigerianjobs", "jobberman"}
                        ),
                    )
                job = JobListing(
                    id=_deterministic_job_id(self.config.source_id, url),
                    title=jld["title"],
                    company=jld.get("company") or "Unknown Company",
                    company_domain=jld.get("company_domain"),
                    location=jld.get("location") or self.config.default_country,
                    work_model=jld.get("work_model"),
                    employment_type=jld.get("employment_type"),
                    salary=resolved_salary,
                    description=clean_jld_desc,
                    apply_url=safe_apply,
                    source_url=url,
                    query_used=self.config.source_id,
                    ats_source=self.config.provider_name,
                    posted_at=parse_datetime(jld.get("posted_at")),
                    provider=self.config.provider_name,
                    data_source="scrape",
                    scraped_at=datetime.now(timezone.utc),
                )
                elig = build_job_eligibility(job)
                if jld.get("closing_date"):
                    elig.closing_date = jld["closing_date"]
                if self.config.category_hint:
                    elig.category = self.config.category_hint
                job.eligibility = elig
                return job

            built = await asyncio.gather(*(_fetch_one(u) for u in selected))
            return [j for j in built if j is not None]
        finally:
            if own_client:
                await client.aclose()


def apply_jsonld_to_listing(listing: JobListing, raw: Any, jld: dict[str, Any]) -> None:
    """Safely merge verified JobPosting JSON-LD fields onto an existing JobListing (preserving types)."""
    if jld.get("company") and (not listing.company or listing.company == "Unknown Company"):
        listing.company = jld["company"]
    if jld.get("company_domain") and not listing.company_domain:
        listing.company_domain = jld["company_domain"]
    if jld.get("posted_at") and not listing.posted_at:
        parsed_dt = parse_datetime(jld["posted_at"])
        if parsed_dt is not None:
            listing.posted_at = parsed_dt
    if jld.get("salary_obj") and not listing.salary:
        listing.salary = jld["salary_obj"]
    if jld.get("work_model") and not listing.work_model:
        listing.work_model = jld["work_model"]
    if jld.get("employment_type") and not listing.employment_type:
        listing.employment_type = jld["employment_type"]
    if jld.get("description") and not getattr(raw, "raw_description", None):
        raw.raw_description = jld["description"]
