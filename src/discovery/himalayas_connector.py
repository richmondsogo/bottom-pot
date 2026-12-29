"""Guarded Himalayas public JSON API connector (worldwide + Nigeria remote tech roles).

Uses Himalayas' official zero-auth search endpoint (``https://himalayas.app/jobs/api/search``)
with strict anti-spam filtering (talent marketplaces blocked), per-company caps,
title-vs-locationRestrictions contradiction guards, and Markdown description cleanup.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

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
from src.storage.registry_schema import clean_description_for_storage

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


@dataclass(frozen=True)
class HimalayasFeedConfig:
    source_id: str = "himalayas_remote"
    max_pages_worldwide: int = 4
    max_pages_nigeria: int = 4
    max_items_per_run: int = 160
    max_per_company: int = 4
    enabled: bool = True


class HimalayasConnector:
    """Fetches guarded worldwide & Nigeria-eligible remote jobs from Himalayas JSON API."""

    def __init__(
        self,
        config: HimalayasFeedConfig | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config or HimalayasFeedConfig()
        self._transport = transport
        self.last_stats: dict[str, int] = {}

    async def fetch_jobs(self, *, known_urls: set[str] | None = None) -> list[JobListing]:
        if not self.config.enabled:
            return []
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
        per_company: dict[str, int] = {}
        accepted: list[JobListing] = []
        stats = {
            "raw_fetched": 0,
            "spam_dropped": 0,
            "company_capped": 0,
            "rejected_other": 0,
            "skipped_known": 0,
            "accepted": 0,
        }

        async with create_ssrf_safe_async_client(**client_kwargs) as client:
            for url in urls:
                if len(accepted) >= self.config.max_items_per_run:
                    break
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
                    if app_url in known or guid in known:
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
                    if per_company.get(co_key, 0) >= self.config.max_per_company:
                        stats["company_capped"] += 1
                        continue
                    per_company[co_key] = per_company.get(co_key, 0) + 1
                    accepted.append(job)
                    stats["accepted"] += 1
                    if len(accepted) >= self.config.max_items_per_run:
                        break

        self.last_stats = stats
        return accepted
