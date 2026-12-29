"""SimplifyJobs GitHub ``listings.json`` connector -> ATS hydration -> Fast Lane.

Reads active, visible entries from SimplifyJobs JSON feeds (Summer Internships / New Grad),
hydrates full descriptions via direct ATS endpoints or ``JobPosting`` JSON-LD, and emits
fresh ``JobListing`` objects tagged for Fast Lane enrichment.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx
from loguru import logger

from src.ats.ats_url_parser import is_valid_board_slug, parse_ats_url
from src.core.exceptions import ResponseTooLargeError
from src.core.models import JobListing
from src.core.settings import settings
from src.discovery.universal_connectors import build_job_eligibility, extract_job_posting_jsonld
from src.extraction.category_classifier import classify_job_category_and_seniority
from src.extraction.field_normalizer import extract_detail_content_markdown
from src.extraction.llm_eligibility import canonical_apply_url
from src.extraction.salary_parser import extract_salary
from src.extraction.work_model import resolve_work_model
from src.safety.url_safety import (
    UnsafeRedirectError,
    create_ssrf_safe_async_client,
    fetch_public_https_bytes,
    safe_http_url,
)
from src.storage.registry_schema import BoardCandidateInput, clean_description_for_storage

DEFAULT_SIMPLIFY_FEEDS: tuple[tuple[str, str], ...] = (
    (
        "simplify_internships",
        "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json",
    ),
    (
        "simplify_new_grad",
        "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json",
    ),
)

_ATS_HOST_MAP: tuple[tuple[str, str], ...] = (
    ("greenhouse.io", "greenhouse"),
    ("lever.co", "lever"),
    ("ashbyhq.com", "ashby"),
    ("workable.com", "workable"),
    ("smartrecruiters.com", "smartrecruiters"),
    ("myworkdayjobs.com", "workday"),
    ("teamtailor.com", "teamtailor"),
    ("recruitee.com", "recruitee"),
)


def detect_ats_provider_from_url(url: str | None) -> str:
    """Identify the underlying ATS provider from an apply URL (falls back to ``simplifyjobs``)."""
    if not url:
        return "simplifyjobs"
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    for suffix, provider in _ATS_HOST_MAP:
        if host == suffix or host.endswith(f".{suffix}"):
            return provider
    return "simplifyjobs"


def _parse_epoch_or_iso(raw: Any) -> datetime | None:
    if isinstance(raw, (int, float)) and raw > 0:
        return datetime.fromtimestamp(float(raw), tz=timezone.utc)
    if isinstance(raw, str) and raw.strip():
        try:
            dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


@dataclass(frozen=True)
class SimplifyJobsConfig:
    source_id: str
    listings_json_url: str
    max_items_per_run: int = 80
    max_age_days: int = 14
    hydrate_detail: bool = True
    enabled: bool = True


class SimplifyJobsConnector:
    """Fetches SimplifyJobs ``listings.json`` and hydrates active postings for Fast Lane."""

    def __init__(
        self,
        config: SimplifyJobsConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self._transport = transport
        self.discovered_board_candidates: list[BoardCandidateInput] = []

    async def fetch_jobs(
        self,
        *,
        known_urls: set[str] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> list[JobListing]:
        if not self.config.enabled:
            return []
        known = {canonical_apply_url(u) for u in (known_urls or set()) if u}
        cutoff_ts = datetime.now(timezone.utc).timestamp() - max(1, self.config.max_age_days) * 86400.0

        own_client = client is None
        if own_client:
            kwargs: dict[str, Any] = {
                "headers": {"User-Agent": "BottomPotBot/1.0", "Accept-Encoding": "gzip, deflate"},
                "timeout": 20.0,
            }
            if self._transport is not None:
                kwargs["transport"] = self._transport
            client = create_ssrf_safe_async_client(**kwargs)

        try:
            status = 0
            raw_bytes = b""
            for attempt in range(1, 4):
                try:
                    status, raw_bytes, _, _ = await fetch_public_https_bytes(
                        client,
                        self.config.listings_json_url,
                        timeout=20.0,
                        max_bytes=16 * 1024 * 1024,
                    )
                except (httpx.HTTPError, ResponseTooLargeError) as exc:
                    if isinstance(exc, ResponseTooLargeError) or attempt >= 3:
                        logger.warning(f"[simplify:{self.config.source_id}] fetch error: {type(exc).__name__}")
                        return []
                    await asyncio.sleep(1.5 * attempt)
                    continue
                if status in (502, 503, 504) and attempt < 3:
                    await asyncio.sleep(1.5 * attempt)
                    continue
                break
            if status >= 400 or not raw_bytes:
                logger.warning(f"[simplify:{self.config.source_id}] HTTP {status}")
                return []
            raw_items = json.loads(raw_bytes.decode("utf-8", errors="replace"))
            if not isinstance(raw_items, list):
                return []

            candidates: list[dict[str, Any]] = []
            for row in raw_items:
                if not isinstance(row, dict):
                    continue
                if row.get("active") is False or row.get("is_visible") is False:
                    continue
                url = safe_http_url(str(row.get("url") or ""))
                if not url:
                    continue
                canon = canonical_apply_url(url)
                if canon in known:
                    continue
                posted_dt = _parse_epoch_or_iso(row.get("date_posted") or row.get("date_updated"))
                if posted_dt and posted_dt.timestamp() < cutoff_ts:
                    continue
                candidates.append(row)
                if len(candidates) >= self.config.max_items_per_run:
                    break

            sem = asyncio.Semaphore(5)

            async def _hydrate_one(row: dict[str, Any]) -> JobListing | None:
                url = safe_http_url(str(row.get("url") or ""))
                title = str(row.get("title") or "").strip()
                company = str(row.get("company_name") or "").strip()
                if not url or not title or not company:
                    return None
                raw_locs = row.get("locations")
                location = (
                    "; ".join(str(x).strip() for x in raw_locs if str(x).strip())
                    if isinstance(raw_locs, list)
                    else str(raw_locs or "").strip() or None
                )
                posted_dt = _parse_epoch_or_iso(row.get("date_posted") or row.get("date_updated"))
                posted_iso = posted_dt.isoformat() if posted_dt else None
                provider = detect_ats_provider_from_url(url)
                desc: str | None = None
                work_model: str | None = "remote" if location and "remote" in location.lower() else None
                employment_type: str | None = (
                    "internship" if "intern" in self.config.source_id or "intern" in title.lower() else "full-time"
                )
                company_domain: str | None = None
                salary: str | None = None
                salary_obj = None

                if self.config.hydrate_detail:
                    parsed_ats = parse_ats_url(url)
                    if (
                        parsed_ats
                        and parsed_ats.ats in ("greenhouse", "ashby", "lever", "recruitee", "workable")
                        and parsed_ats.company_slug
                        and is_valid_board_slug(parsed_ats.ats, parsed_ats.company_slug)
                    ):
                        # Harvest free verified ATS board slugs for zero-credit ongoing monitoring.
                        self.discovered_board_candidates.append(
                            BoardCandidateInput(
                                ats_provider=parsed_ats.ats,
                                board_token=parsed_ats.company_slug,
                                company_name=company,
                                source_url=url,
                                discovery_source=f"simplify:{self.config.source_id}",
                            )
                        )
                    async with sem:
                        # 1) Prefer direct public ATS API clients for Greenhouse/Ashby/Lever/Recruitee/Workable/Workday.
                        if (
                            parsed_ats
                            and parsed_ats.job_id
                            and parsed_ats.ats in ("greenhouse", "ashby", "lever", "recruitee", "workable", "workday")
                        ):
                            try:
                                from src.ats.ats_api_client import ATS_CLIENTS

                                ats_client = ATS_CLIENTS.get(parsed_ats.ats)
                                api_listing = (
                                    await ats_client.fetch(parsed_ats, client)  # type: ignore[union-attr]
                                    if ats_client is not None
                                    else None
                                )
                                if api_listing is not None:
                                    desc = api_listing.description or desc
                                    company_domain = api_listing.company_domain or company_domain
                                    work_model = api_listing.work_model or work_model
                                    salary_obj = api_listing.salary or salary_obj
                                    if api_listing.employment_type:
                                        employment_type = api_listing.employment_type
                            except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, ValueError, TypeError, AttributeError):
                                pass

                        # 2) Fallback to JSON-LD or scoped HTML detail extraction when API returned nothing.
                        if not desc or len(desc.strip()) < 120:
                            try:
                                d_status, d_bytes, _, final_url = await fetch_public_https_bytes(
                                    client,
                                    url,
                                    timeout=20.0,
                                    max_bytes=settings.max_response_bytes,
                                )
                                if d_status < 400 and d_bytes:
                                    d_text = d_bytes.decode("utf-8", errors="replace")
                                    jld = extract_job_posting_jsonld(d_text, page_url=final_url)
                                    if jld:
                                        desc = jld.get("description") or desc
                                        company_domain = jld.get("company_domain") or company_domain
                                        work_model = jld.get("work_model") or work_model
                                        salary = jld.get("salary") or salary
                                        salary_obj = jld.get("salary_obj") or salary_obj
                                    if not desc or len(desc.strip()) < 120:
                                        scoped_md = extract_detail_content_markdown(d_text, provider=provider)
                                        if scoped_md and len(scoped_md) > len((desc or "").strip()):
                                            desc = scoped_md[:10000]
                            except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, ValueError):
                                pass

                # Hard quality gate (Bug #3): never emit hollow "Sponsorship metadata: Other" stubs!
                cleaned_desc = clean_description_for_storage(desc, provider=provider) or ""
                if len(cleaned_desc) < 120:
                    return None
                real_desc = cleaned_desc
                if not salary_obj and not salary:
                    parsed_sal = extract_salary(
                        provider=provider,
                        raw_fields={},
                        description=real_desc,
                        location_hint=location,
                    )
                    if parsed_sal is not None:
                        salary_obj = parsed_sal

                # Append sponsorship metadata ONLY when meaningful AND paired with a real description.
                sponsorship_note = str(row.get("sponsorship") or "").strip()
                if (
                    sponsorship_note
                    and sponsorship_note.lower() not in ("other", "n/a", "none", "unknown")
                    and sponsorship_note.lower() not in real_desc.lower()
                ):
                    desc = f"{real_desc}\n\nSponsorship metadata: {sponsorship_note}"
                else:
                    desc = real_desc

                wm_source: str | None = None
                wm_evidence: str | None = None
                if not work_model:
                    wm_res = resolve_work_model(title=title, location=location, description=desc)
                    if wm_res.value:
                        work_model = wm_res.value
                        wm_source = wm_res.source
                        wm_evidence = wm_res.evidence
                cat, sen = classify_job_category_and_seniority(title, employment_type=employment_type)

                jid_hash = hashlib.sha256(f"{self.config.source_id}:{canonical_apply_url(url)}".encode("utf-8")).hexdigest()[:16]
                job = JobListing(
                    id=f"simplify:{jid_hash}",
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
                    description=desc,
                    apply_url=url,
                    source_url=url,
                    query_used=self.config.source_id,
                    ats_source=provider,
                    posted_at=posted_iso,
                    provider=provider,
                    data_source="api",
                    scraped_at=datetime.now(timezone.utc),
                )
                job.eligibility = build_job_eligibility(job)
                return job

            built = await asyncio.gather(*(_hydrate_one(r) for r in candidates))
            return [j for j in built if j is not None]
        finally:
            if own_client:
                await client.aclose()
