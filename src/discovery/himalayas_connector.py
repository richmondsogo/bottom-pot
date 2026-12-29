"""Guarded Himalayas public JSON API connector (worldwide + Nigeria remote tech roles).

Uses Himalayas' official zero-auth search endpoint (``https://himalayas.app/jobs/api/search``)
with strict anti-spam filtering (talent marketplaces blocked), per-company caps,
title-vs-locationRestrictions contradiction guards, and Markdown description cleanup.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from loguru import logger

from src.core.countries import country_name_for_code, normalize_country_code
from src.core.exceptions import ResponseTooLargeError
from src.core.models import JobEligibility, JobListing, JobSalary
from src.discovery.universal_connectors import build_job_eligibility
from src.extraction.category_classifier import classify_job_category_and_seniority
from src.extraction.eligibility_evaluator import evaluate_eligibility_for_country
from src.extraction.eligibility_labels import build_objective_scope_label
from src.extraction.field_normalizer import (
    is_junk_or_roundup_title,
)
from src.safety.url_safety import (
    UnsafeRedirectError,
    create_ssrf_safe_async_client,
    fetch_public_https_bytes,
    safe_http_url,
)
from src.storage.registry_schema import BoardCandidateInput, clean_description_for_storage

HIMALAYAS_SEARCH_URL = "https://himalayas.app/jobs/api/search"

TALENT_POOL_SPAM_SLUGS: frozenset[str] = frozenset({
    "micro1",
    "mercor",
    "deccan-ai",
    "deccan ai",
    "outlier",
    "turing",
    "dataannotation",
    "data-annotation",
    "scale-ai",
    "scale ai",
    "remotasks",
    "alignerr",
    "mindrift",
    "soul-ai",
    "soul ai",
    "braintrust",
    "bairesdev",
    "crossover",
    "invisible-technologies",
    "invisible technologies",
    "telus-international",
    "appen",
    "welocalize",
    "weekday-1",
    "weekday-ai",
})

_NON_AFRICA_TITLE_LOCK_RE = re.compile(
    r"\b(?:latam|latin\s+america|us\s+only|usa\s+only|u\.s\.?\s+only|united\s+states\s+only|"
    r"uk\s+only|u\.k\.?\s+only|canada\s+only|eu\s+only|europe\s+only|apac\s+only|"
    r"india\s+only|philippines\s+only|brazil\s+only|mexico\s+only|argentina\s+only|"
    r"colombia\s+only|australia\s+only|north\s+america\s+only|americas\s+only)\b",
    re.IGNORECASE,
)

_TITLE_PAREN_LOC_RE = re.compile(
    r"\(\s*(?:remote\s*[|\-–]\s*)?([A-Za-z][A-Za-z\s]{2,24})\s*\)"
)
_GENERIC_PAREN_WORDS: frozenset[str] = frozenset({
    "remote", "fully remote", "hybrid", "onsite", "on-site", "full time", "full-time",
    "part time", "part-time", "contract", "freelance", "worldwide", "global", "anywhere",
    "senior", "junior", "mid", "intern", "internship", "entry level", "lead", "staff",
    "english", "spanish", "french", "german", "portuguese", "bilingual", "async",
    "saas", "b2b", "b2c", "ai", "ml", "devops", "frontend", "backend", "fullstack",
    "laravel", "python", "react", "node", "aws", "gcp", "lean 4", "head office",
})

_EMP_TYPE_MAP: dict[str, str] = {
    "full time": "full_time",
    "full-time": "full_time",
    "part time": "part_time",
    "part-time": "part_time",
    "contract": "contract",
    "contractor": "contract",
    "freelance": "contract",
    "internship": "internship",
    "intern": "internship",
    "temporary": "temporary",
}

_SENIORITY_MAP: dict[str, str] = {
    "entry": "junior",
    "entry-level": "junior",
    "junior": "junior",
    "intern": "intern",
    "mid": "mid",
    "mid-level": "mid",
    "senior": "senior",
    "lead": "lead_staff",
    "staff": "lead_staff",
    "principal": "lead_staff",
    "manager": "manager_exec",
    "director": "manager_exec",
    "vp": "manager_exec",
    "executive": "manager_exec",
}

_PERIOD_MAP: dict[str, str] = {
    "annual": "year",
    "yearly": "year",
    "year": "year",
    "monthly": "month",
    "month": "month",
    "hourly": "hour",
    "hour": "hour",
    "weekly": "week",
    "week": "week",
    "daily": "day",
    "day": "day",
}


def _slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")


def _is_spam_company(company_name: str, company_slug: str) -> bool:
    slug_l = (company_slug or "").strip().lower()
    name_l = (company_name or "").strip().lower()
    norm_name = _slugify(name_l)
    return (
        slug_l in TALENT_POOL_SPAM_SLUGS
        or name_l in TALENT_POOL_SPAM_SLUGS
        or norm_name in TALENT_POOL_SPAM_SLUGS
    )


def _title_has_non_africa_lock(title: str) -> bool:
    return bool(_NON_AFRICA_TITLE_LOCK_RE.search(title or ""))


def _title_mentions_specific_country(title: str) -> str | None:
    """Detect trailing/parenthetical single-country locks like ``(Georgia)`` or ``(Poland)``."""
    for match in _TITLE_PAREN_LOC_RE.finditer(title or ""):
        token = match.group(1).strip()
        if token.lower() in _GENERIC_PAREN_WORDS:
            continue
        code = normalize_country_code(token)
        if code:
            return code
    return None


def _parse_unix_dt(raw: Any) -> datetime | None:
    if isinstance(raw, (int, float)) and raw > 0:
        try:
            return datetime.fromtimestamp(float(raw), tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    return None


def _parse_salary(raw: dict[str, Any]) -> JobSalary | None:
    s_min = raw.get("minSalary")
    s_max = raw.get("maxSalary")
    lo = int(round(float(s_min))) if isinstance(s_min, (int, float)) and not isinstance(s_min, bool) and s_min > 0 else None
    hi = int(round(float(s_max))) if isinstance(s_max, (int, float)) and not isinstance(s_max, bool) and s_max > 0 else None
    if lo is None and hi is None:
        return None
    if lo is not None and hi is not None and lo > hi:
        lo, hi = hi, lo
    currency = str(raw.get("currency") or "").strip().upper()[:3] or "USD"
    raw_period = str(raw.get("salaryPeriod") or "annual").strip().lower()
    period = _PERIOD_MAP.get(raw_period, "year")
    try:
        return JobSalary(minimum=lo, maximum=hi, currency=currency, period=period, source="api:himalayas")
    except ValueError:
        return None


def _normalize_emp_type(raw: Any) -> str | None:
    if not raw:
        return None
    return _EMP_TYPE_MAP.get(str(raw).strip().lower())


def _normalize_seniority(raw: Any, fallback: str | None) -> str | None:
    vals = raw if isinstance(raw, list) else ([raw] if raw else [])
    for item in vals:
        mapped = _SENIORITY_MAP.get(str(item).strip().lower())
        if mapped:
            return mapped
    return fallback


def parse_himalayas_job(
    raw: dict[str, Any],
    *,
    now: datetime | None = None,
) -> tuple[JobListing | None, str]:
    """Convert one raw Himalayas JSON object into ``(JobListing | None, reason)``."""
    title = str(raw.get("title") or "").strip()
    if not title or is_junk_or_roundup_title(title):
        return None, "junk_title"

    company = str(raw.get("companyName") or "").strip()
    company_slug = str(raw.get("companySlug") or "").strip().lower() or _slugify(company) or "unknown"
    if not company or _is_spam_company(company, company_slug):
        return None, "spam_company"

    guid = str(raw.get("guid") or raw.get("applicationLink") or "").strip()
    apply_url = safe_http_url(raw.get("applicationLink") or guid)
    if not guid or not apply_url:
        return None, "missing_url"

    raw_desc = str(raw.get("description") or "")
    clean_desc = clean_description_for_storage(raw_desc, provider="himalayas")
    if not clean_desc or len(clean_desc.strip()) < 120:
        return None, "short_description"

    loc_raw = raw.get("locationRestrictions")
    loc_list = [str(x).strip() for x in loc_raw if str(x).strip()] if isinstance(loc_raw, list) else []
    if not loc_list:
        loc_display = "Remote (Worldwide)"
    elif len(loc_list) == 1:
        loc_display = f"Remote - {loc_list[0]}"
    elif len(loc_list) <= 3:
        loc_display = f"Remote - {', '.join(loc_list)}"
    else:
        loc_display = f"Remote ({len(loc_list)} countries)"

    scraped_at = now or datetime.now(timezone.utc)
    posted_at = _parse_unix_dt(raw.get("pubDate"))
    expiry_dt = _parse_unix_dt(raw.get("expiryDate"))
    if expiry_dt and expiry_dt.date() < scraped_at.date():
        return None, "expired"

    raw_parent_cats = raw.get("parentCategories")
    dept_hint = str(raw_parent_cats[0]) if isinstance(raw_parent_cats, list) and raw_parent_cats else None
    emp_type = _normalize_emp_type(raw.get("employmentType"))
    cat, det_sen = classify_job_category_and_seniority(
        title, department=dept_hint, employment_type=emp_type
    )
    seniority = _normalize_seniority(raw.get("seniority"), det_sen)

    logo_url = safe_http_url(raw.get("companyLogo"))
    job_id = f"himalayas:{company_slug}:{hashlib.sha256(guid.encode('utf-8')).hexdigest()[:16]}"

    job = JobListing(
        id=job_id,
        provider="himalayas",
        ats_source="himalayas",
        data_source="api",
        scraped_at=scraped_at,
        posted_at=posted_at,
        query_used="himalayas_api",
        title=title,
        company=company,
        company_slug=company_slug,
        company_logo_url=logo_url,
        location=loc_display,
        is_remote=True,
        work_model="remote",
        work_model_source="api:himalayas",
        employment_type=emp_type,
        department=dept_hint,
        category=cat,
        seniority=seniority,
        salary=_parse_salary(raw),
        description=clean_desc,
        apply_url=apply_url,
        source_url=apply_url,
    )

    # Honest eligibility: run our own text extractor ONLY on real employer fields (never our
    # synthetic "Remote (Worldwide)" display string), then guard title-vs-API contradictions.
    probe_job = job.model_copy(update={"location": ", ".join(loc_list) if loc_list else None})
    elig = build_job_eligibility(probe_job)
    has_non_africa_lock = _title_has_non_africa_lock(title)
    title_cc = _title_mentions_specific_country(title)

    if has_non_africa_lock:
        # Contradictory API locationRestrictions (e.g. "LATAM Only" title with 50 African countries listed)
        # must NEVER falsely advertise as worldwide or Nigeria-eligible.
        elig = JobEligibility(
            classification="region_restricted",
            allowed_regions=["LATAM"] if re.search(r"\blatam|latin\s+america\b", title, re.I) else [],
            residence_restriction_confirmed=True,
            global_remote_explicit=False,
            nigeria_eligible=False,
            nigeria_eligibility_reason="Title specifies a non-Africa hiring restriction.",
        )
    elif title_cc and title_cc != "NG" and elig.classification in (None, "unknown"):
        cc_name = country_name_for_code(title_cc) or title_cc
        elig = JobEligibility(
            classification="country_restricted",
            likely_country_lock=title_cc,
            global_remote_explicit=False,
            nigeria_eligible=None,
            nigeria_eligibility_reason=f"Title mentions {cc_name} — check listing before applying.",
        )
    elif elig.classification in (None, "unknown") and not elig.allowed_country_codes and not elig.allowed_regions:
        if not loc_list:
            elig = JobEligibility(
                classification="worldwide",
                global_remote_explicit=True,
                objective_scope_label="Remote · Worldwide",
                nigeria_eligible=True,
                nigeria_eligibility_reason="Listed as worldwide remote with no country restriction.",
            )
        else:
            norm_codes = sorted({c for c in (normalize_country_code(x) for x in loc_list) if c})
            if norm_codes:
                names = [country_name_for_code(c) or c for c in norm_codes]
                is_regional = len(norm_codes) > 20
                elig = JobEligibility(
                    classification="region_restricted" if is_regional else "country_restricted",
                    allowed_country_codes=norm_codes,
                    allowed_residence_countries=names,
                    residence_restriction_confirmed=True,
                    global_remote_explicit=False,
                )

    elig.objective_scope_label = build_objective_scope_label(
        elig, work_model="remote", location=loc_display
    )
    if not has_non_africa_lock:
        ng = evaluate_eligibility_for_country(
            elig, "NG", work_model="remote", location=loc_display, provider="himalayas"
        )
        elig.nigeria_eligible = (
            True if ng.status == "eligible" else (False if ng.status == "restricted" else None)
        )
        elig.nigeria_eligibility_reason = ng.reason

    if expiry_dt:
        elig = elig.model_copy(update={"closing_date": expiry_dt.date().isoformat()})

    job.eligibility = elig
    return job, "ok"


_LEGAL_SUFFIX_RE = re.compile(
    r"\b(?:inc|ltd|llc|co|corp|corporation|group|labs|ventures|limited|plc|gmbh)\b\.?$",
    re.IGNORECASE,
)
_TITLE_STOP_WORDS: frozenset[str] = frozenset({
    "a", "an", "the", "of", "at", "and", "or", "in", "for", "to", "with", "on", "remote",
})
_ATS_PROBE_ENDPOINTS: tuple[tuple[str, Any], ...] = (
    ("greenhouse", lambda t: f"https://boards-api.greenhouse.io/v1/boards/{t}/jobs"),
    ("ashby", lambda t: f"https://api.ashbyhq.com/posting-api/job-board/{t}"),
    ("lever", lambda t: f"https://api.lever.co/v0/postings/{t}?mode=json"),
    ("workable", lambda t: f"https://apply.workable.com/api/v1/widget/accounts/{t}"),
    ("pinpointhq", lambda t: f"https://{t}.pinpointhq.com/postings.json"),
    ("recruitee", lambda t: f"https://{t}.recruitee.com/api/offers/"),
    ("smartrecruiters", lambda t: f"https://api.smartrecruiters.com/v1/companies/{t}/postings?limit=25"),
)


def is_himalayas_proxy_url(raw_url: str | None) -> bool:
    if not raw_url:
        return True
    try:
        host = (urlsplit(raw_url).hostname or "").lower().rstrip(".")
    except ValueError:
        return True
    return not host or host == "himalayas.app" or host.endswith(".himalayas.app")


def slug_variants(company_slug: str) -> list[str]:
    """Generate up to 3 normalized ATS slug variants for a Himalayas company slug."""
    s = re.sub(r"[^a-z0-9-]+", "-", (company_slug or "").lower().strip()).strip("-")
    if not s:
        return []
    stripped_legal = re.sub(
        r"-(?:inc|ltd|llc|io|ai|co|corp|group|labs|ventures)$", "", s
    ).strip("-")
    stripped_jobs = re.sub(r"^jobs-", "", s).strip("-")
    out: list[str] = []
    for cand in (s, stripped_legal, stripped_jobs, s.replace("-", ""), stripped_legal.replace("-", "")):
        c = cand.strip("-")
        if c and c not in out:
            out.append(c)
    return out[:3]


def _norm_company_name(value: str | None) -> str:
    clean = re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()
    while True:
        trimmed = _LEGAL_SUFFIX_RE.sub("", clean).strip()
        if trimmed == clean:
            break
        clean = trimmed
    return re.sub(r"\s+", " ", clean).strip()


def _title_tokens(title: str | None) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9]+", (title or "").lower())
        if tok not in _TITLE_STOP_WORDS and len(tok) > 1
    }


def _titles_match(a: str | None, b: str | None) -> bool:
    na = re.sub(r"[^a-z0-9]+", " ", (a or "").lower()).strip()
    nb = re.sub(r"[^a-z0-9]+", " ", (b or "").lower()).strip()
    if not na or not nb:
        return False
    if len(na) >= 6 and len(nb) >= 6 and (na == nb or na in nb or nb in na):
        return True
    ta, tb = _title_tokens(na), _title_tokens(nb)
    if not ta or not tb:
        return False
    overlap = len(ta & tb)
    union = len(ta | tb)
    return union > 0 and (overlap / union) >= 0.55


def _extract_ats_probe_items(
    provider: str, token: str, payload: Any
) -> tuple[str | None, list[dict[str, str]]]:
    """Return ``(board_org_name, [{id, title, apply_url}])`` for a probed ATS JSON response."""
    items: list[dict[str, str]] = []
    org_name: str | None = None
    if provider == "greenhouse" and isinstance(payload, dict):
        org_name = str(payload.get("name") or "").strip() or None
        for row in payload.get("jobs") or []:
            if not isinstance(row, dict):
                continue
            if org_name is None:
                org_name = str(row.get("company_name") or "").strip() or None
            url = safe_http_url(str(row.get("absolute_url") or ""))
            title = str(row.get("title") or "").strip()
            if title and url:
                items.append({"id": str(row.get("id") or ""), "title": title, "apply_url": url})
    elif provider == "ashby" and isinstance(payload, dict):
        org_name = str(payload.get("organizationName") or payload.get("name") or "").strip() or None
        for row in payload.get("jobs") or []:
            if not isinstance(row, dict):
                continue
            url = safe_http_url(str(row.get("jobUrl") or row.get("applyUrl") or ""))
            title = str(row.get("title") or "").strip()
            if title and url:
                items.append({"id": str(row.get("id") or ""), "title": title, "apply_url": url})
    elif provider == "lever" and isinstance(payload, list):
        for row in payload:
            if not isinstance(row, dict):
                continue
            url = safe_http_url(str(row.get("hostedUrl") or row.get("applyUrl") or ""))
            title = str(row.get("text") or "").strip()
            if title and url:
                items.append({"id": str(row.get("id") or ""), "title": title, "apply_url": url})
    elif provider == "workable" and isinstance(payload, dict):
        org_name = str(payload.get("name") or "").strip() or None
        for row in payload.get("jobs") or []:
            if not isinstance(row, dict):
                continue
            url = safe_http_url(str(row.get("url") or row.get("application_url") or ""))
            title = str(row.get("title") or "").strip()
            if title and url:
                items.append({"id": str(row.get("shortcode") or row.get("id") or ""), "title": title, "apply_url": url})
    elif provider == "pinpointhq" and isinstance(payload, dict):
        for row in payload.get("data") or []:
            if not isinstance(row, dict):
                continue
            if org_name is None:
                org_name = str(row.get("company_name") or "").strip() or None
            url = safe_http_url(str(row.get("url") or ""))
            title = str(row.get("title") or "").strip()
            if title and url:
                items.append({"id": str(row.get("id") or ""), "title": title, "apply_url": url})
    elif provider == "recruitee" and isinstance(payload, dict):
        for row in payload.get("offers") or []:
            if not isinstance(row, dict):
                continue
            if org_name is None:
                org_name = str(row.get("company_name") or "").strip() or None
            url = safe_http_url(str(row.get("careers_url") or row.get("careers_apply_url") or ""))
            title = str(row.get("title") or "").strip()
            if title and url:
                items.append({"id": str(row.get("id") or ""), "title": title, "apply_url": url})
    elif provider == "smartrecruiters" and isinstance(payload, dict):
        for row in payload.get("content") or []:
            if not isinstance(row, dict):
                continue
            if org_name is None and isinstance(row.get("company"), dict):
                org_name = str(row["company"].get("name") or "").strip() or None
            pid = str(row.get("id") or "").strip()
            url = safe_http_url(
                str(row.get("applyUrl") or (f"https://jobs.smartrecruiters.com/{token}/{pid}" if pid else ""))
            )
            title = str(row.get("name") or "").strip()
            if title and url:
                items.append({"id": pid, "title": title, "apply_url": url})
    return org_name, items


_BOARD_TITLE_PREFIX_RE = re.compile(
    r"^(?:jobs|careers|open\s+roles|work|hiring)\s+at\s+", re.IGNORECASE
)
_BOARD_TITLE_SUFFIX_RE = re.compile(
    r"\s+(?:jobs|careers|open\s+roles|job\s+board|hiring)$", re.IGNORECASE
)
_BOARD_TITLE_GENERIC: frozenset[str] = frozenset({
    "jobs", "careers", "open roles", "job board", "hiring", "home",
})


def _clean_board_page_title(raw_title: str | None) -> str | None:
    """Strip common ATS boilerplate from a board page ``<title>`` or ``og:title``."""
    if not raw_title:
        return None
    text = re.sub(r"\s+", " ", html.unescape(raw_title)).strip()
    if not text:
        return None
    for part in re.split(r"\s+[|\-–—]\s+", text):
        cand = part.strip()
        cand = _BOARD_TITLE_PREFIX_RE.sub("", cand).strip()
        cand = _BOARD_TITLE_SUFFIX_RE.sub("", cand).strip()
        if cand and cand.lower() not in _BOARD_TITLE_GENERIC:
            return cand
    return None


async def _fetch_board_org_name(
    client: httpx.AsyncClient, provider: str, token: str
) -> str | None:
    """Fetch board metadata org name ONLY after an HTTP 200 slug hit with non-empty postings."""
    try:
        if provider == "greenhouse":
            status, body, _, _ = await fetch_public_https_bytes(
                client,
                f"https://boards-api.greenhouse.io/v1/boards/{token}",
                timeout=6.0,
                max_bytes=256 * 1024,
            )
            if status != 200 or not body:
                return None
            payload = json.loads(body.decode("utf-8", errors="replace"))
            if isinstance(payload, dict):
                return str(payload.get("name") or "").strip() or None
            return None
        if provider == "ashby":
            page_url = f"https://jobs.ashbyhq.com/{token}"
        elif provider == "pinpointhq":
            page_url = f"https://{token}.pinpointhq.com/"
        else:
            return None
        status, body, _, _ = await fetch_public_https_bytes(
            client, page_url, timeout=6.0, max_bytes=512 * 1024
        )
        if status != 200 or not body:
            return None
        text = body.decode("utf-8", errors="replace")
        og = re.search(
            r'property=["\']og:title["\'][^>]*content=["\']([^"\']+)["\']',
            text,
            re.IGNORECASE,
        ) or re.search(
            r'content=["\']([^"\']+)["\'][^>]*property=["\']og:title["\']',
            text,
            re.IGNORECASE,
        )
        if og:
            cleaned = _clean_board_page_title(og.group(1))
            if cleaned:
                return cleaned
        tm = re.search(r"<title[^>]*>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
        if tm:
            return _clean_board_page_title(tm.group(1))
    except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, ValueError, OSError):
        return None
    return None


@dataclass(frozen=True)
class ResolvedAtsBoard:
    provider: str
    token: str
    org_name: str | None
    postings: list[dict[str, str]]
    matched_by: str


_MATCH_PRIORITY: dict[str, int] = {
    "title": 0,
    "known_board": 1,
    "org_name": 1,
    "compound_slug": 2,
}


async def resolve_company_direct_ats(
    client: httpx.AsyncClient,
    company_name: str,
    company_slug: str,
    himalayas_titles: list[str],
    *,
    known_board: tuple[str, str] | None = None,
    concurrency: int = 12,
) -> ResolvedAtsBoard | None:
    """Probe verified known board first, then 7 zero-auth ATS APIs with strict anti-collision guards."""
    endpoint_map = dict(_ATS_PROBE_ENDPOINTS)
    if known_board:
        kb_prov, kb_tok = known_board
        builder = endpoint_map.get(kb_prov)
        if builder is not None and kb_tok:
            try:
                status, body, _, _ = await fetch_public_https_bytes(
                    client, builder(kb_tok), timeout=8.0, max_bytes=4 * 1024 * 1024
                )
                if status == 200 and body:
                    payload = json.loads(body.decode("utf-8", errors="replace"))
                    org_name, postings = _extract_ats_probe_items(kb_prov, kb_tok, payload)
                    if postings:
                        has_title = any(
                            _titles_match(ht, p["title"])
                            for ht in himalayas_titles
                            for p in postings
                        )
                        return ResolvedAtsBoard(
                            kb_prov,
                            kb_tok,
                            org_name or company_name,
                            postings,
                            "title" if has_title else "known_board",
                        )
            except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, ValueError, OSError):
                pass

    variants = slug_variants(company_slug)
    if not variants:
        return None
    target_norm = _norm_company_name(company_name)
    sem = asyncio.Semaphore(max(1, concurrency))
    hits: list[ResolvedAtsBoard] = []

    async def _probe(prov: str, url: str, token: str) -> None:
        async with sem:
            try:
                status, body, _, _ = await fetch_public_https_bytes(
                    client, url, timeout=8.0, max_bytes=4 * 1024 * 1024
                )
                if status != 200 or not body:
                    return
                payload = json.loads(body.decode("utf-8", errors="replace"))
            except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, ValueError, OSError):
                return
            org_name, postings = _extract_ats_probe_items(prov, token, payload)
            if not postings:
                return
            # 1) Primary verification: live ATS posting title matches a Himalayas title.
            if any(_titles_match(ht, p["title"]) for ht in himalayas_titles for p in postings):
                hits.append(ResolvedAtsBoard(prov, token, org_name, postings, "title"))
                return
            # 2) Enrich missing org name on HTTP 200 slug hit (Greenhouse /v1/boards, Ashby/Pinpoint HTML title).
            if org_name is None and prov in ("greenhouse", "ashby", "pinpointhq"):
                org_name = await _fetch_board_org_name(client, prov, token)
            # 3) Secondary verification: strict word-boundary org name match (e.g. "mini o" != "minio").
            if target_norm and org_name and _norm_company_name(org_name) == target_norm:
                hits.append(ResolvedAtsBoard(prov, token, org_name, postings, "org_name"))
                return
            # 4) Lever omits org name from JSON and `/` may 404; require exact multi-word compound slug (>=10 chars).
            if (
                prov == "lever"
                and org_name is None
                and len(target_norm.split()) >= 2
                and len(token) >= 10
                and token == target_norm.replace(" ", "")
            ):
                hits.append(ResolvedAtsBoard(prov, token, None, postings, "compound_slug"))

    await asyncio.gather(
        *(
            _probe(prov, builder(tok), tok)
            for tok in variants
            for prov, builder in _ATS_PROBE_ENDPOINTS
        )
    )
    if not hits:
        return None
    hits.sort(key=lambda h: (_MATCH_PRIORITY.get(h.matched_by, 9), -len(h.postings)))
    return hits[0]


@dataclass(frozen=True)
class HimalayasFeedConfig:
    source_id: str = "himalayas_remote"
    max_pages_worldwide: int = 4
    max_pages_nigeria: int = 4
    max_items_per_run: int = 160
    max_per_company: int = 4
    enabled: bool = True


class HimalayasConnector:
    """Zero-proxy Himalayas connector: resolves direct employer ATS boards & form URLs only."""

    def __init__(
        self,
        config: HimalayasFeedConfig | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config or HimalayasFeedConfig()
        self._transport = transport
        self.last_stats: dict[str, int] = {}
        self.discovered_board_candidates: list[BoardCandidateInput] = []

    async def fetch_jobs(
        self,
        *,
        known_urls: set[str] | None = None,
        known_boards: dict[str, tuple[str, str]] | None = None,
    ) -> list[JobListing]:
        if not self.config.enabled:
            return []
        self.discovered_board_candidates = []
        known = known_urls or set()
        urls: list[str] = []
        for page in range(1, max(0, self.config.max_pages_worldwide) + 1):
            urls.append(f"{HIMALAYAS_SEARCH_URL}?worldwide=true&page={page}")
        for page in range(1, max(0, self.config.max_pages_nigeria) + 1):
            urls.append(f"{HIMALAYAS_SEARCH_URL}?country={quote('Nigeria')}&page={page}")

        client_kwargs: dict[str, Any] = {"timeout": 20.0}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        seen_guids: set[str] = set()
        by_company: dict[str, list[tuple[dict[str, Any], JobListing]]] = {}
        accepted: list[JobListing] = []
        stats = {
            "raw_fetched": 0,
            "spam_dropped": 0,
            "company_capped": 0,
            "rejected_other": 0,
            "skipped_known": 0,
            "direct_ats_boards_discovered": 0,
            "direct_jobs_resolved": 0,
            "proxy_skipped": 0,
            "accepted": 0,
        }

        async with create_ssrf_safe_async_client(**client_kwargs) as client:
            for url in urls:
                try:
                    status, body, _, _ = await fetch_public_https_bytes(
                        client, url, timeout=20.0, max_bytes=4 * 1024 * 1024
                    )
                    if status >= 400 or not body:
                        logger.warning(f"[himalayas] HTTP {status} on {url}")
                        continue
                    payload = json.loads(body.decode("utf-8", errors="replace"))
                except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, ValueError, OSError) as exc:
                    logger.warning(f"[himalayas] fetch failed ({type(exc).__name__}) on {url}")
                    continue

                rows = payload.get("jobs") if isinstance(payload, dict) else None
                if not isinstance(rows, list):
                    continue
                for raw in rows:
                    if not isinstance(raw, dict):
                        continue
                    stats["raw_fetched"] += 1
                    guid = str(raw.get("guid") or raw.get("applicationLink") or "").strip()
                    if not guid or guid in seen_guids:
                        continue
                    seen_guids.add(guid)
                    app_url = str(raw.get("applicationLink") or guid).strip()
                    if not is_himalayas_proxy_url(app_url) and (app_url in known or guid in known):
                        stats["skipped_known"] += 1
                        continue
                    job, reason = parse_himalayas_job(raw)
                    if job is None:
                        if reason == "spam_company":
                            stats["spam_dropped"] += 1
                        else:
                            stats["rejected_other"] += 1
                        continue
                    co_key = job.company_slug or _slugify(job.company) or job.company.lower()
                    bucket = by_company.setdefault(co_key, [])
                    if len(bucket) >= self.config.max_per_company:
                        stats["company_capped"] += 1
                        continue
                    bucket.append((raw, job))

            # Resolve each non-spam company against 7 direct public ATS APIs (strict zero-proxy).
            seen_boards: set[tuple[str, str]] = set()
            for co_key, entries in by_company.items():
                if len(accepted) >= self.config.max_items_per_run:
                    break
                sample_job = entries[0][1]
                # Emit immediately if Himalayas itself ever returns a genuine external apply URL.
                remaining_entries: list[JobListing] = []
                for _raw, job in entries:
                    if not is_himalayas_proxy_url(job.apply_url):
                        accepted.append(job)
                        stats["direct_jobs_resolved"] += 1
                        stats["accepted"] += 1
                    else:
                        remaining_entries.append(job)
                if not remaining_entries:
                    continue

                board = await resolve_company_direct_ats(
                    client,
                    sample_job.company,
                    co_key,
                    [j.title for j in remaining_entries],
                    known_board=(known_boards or {}).get(_norm_company_name(sample_job.company)),
                )
                if board is None:
                    stats["proxy_skipped"] += len(remaining_entries)
                    continue

                board_key = (board.provider, board.token)
                if board_key not in seen_boards:
                    seen_boards.add(board_key)
                    self.discovered_board_candidates.append(
                        BoardCandidateInput(
                            ats_provider=board.provider,
                            board_token=board.token,
                            company_name=sample_job.company,
                            source_url=board.postings[0]["apply_url"] if board.postings else None,
                            discovery_source="himalayas_ats_resolver",
                        )
                    )
                    stats["direct_ats_boards_discovered"] += 1

                for job in remaining_entries:
                    if len(accepted) >= self.config.max_items_per_run:
                        break
                    matched_post = next(
                        (p for p in board.postings if _titles_match(job.title, p["title"])),
                        None,
                    )
                    if not matched_post or is_himalayas_proxy_url(matched_post["apply_url"]):
                        stats["proxy_skipped"] += 1
                        continue
                    ext_url = matched_post["apply_url"]
                    if ext_url in known:
                        stats["skipped_known"] += 1
                        continue
                    ats_jid = matched_post["id"] or hashlib.sha256(ext_url.encode("utf-8")).hexdigest()[:16]
                    resolved_job = job.model_copy(
                        update={
                            "id": f"{board.provider}:{board.token}:{ats_jid}",
                            "provider": board.provider,
                            "ats_source": board.provider,
                            "company_slug": board.token,
                            "apply_url": ext_url,
                            "source_url": ext_url,
                        }
                    )
                    accepted.append(resolved_job)
                    stats["direct_jobs_resolved"] += 1
                    stats["accepted"] += 1

        self.last_stats = stats
        return accepted
