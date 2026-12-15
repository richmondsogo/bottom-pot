"""SimplifyJobs GitHub ``listings.json`` connector -> ATS hydration -> Fast Lane.

Reads active, visible entries from SimplifyJobs JSON feeds (Summer Internships / New Grad),
hydrates full descriptions via direct ATS endpoints or ``JobPosting`` JSON-LD, and emits
fresh ``JobListing`` objects tagged for Fast Lane enrichment.
"""

from __future__ import annotations

import asyncio
import hashlib
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx
from loguru import logger

from src.core.models import JobListing
from src.discovery.universal_connectors import build_job_eligibility, extract_job_posting_jsonld
from src.extraction.llm_eligibility import canonical_apply_url
from src.safety.url_safety import is_safe_public_https_url_async

DEFAULT_SIMPLIFY_FEEDS: tuple[tuple[str, str], ...] = (
    (
        "simplify_internships",
        "https://raw.githubusercontent.com/SimplifyJobs/Summer2026-Internships/dev/.github/scripts/listings.json",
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
                "follow_redirects": True,
                "timeout": 20.0,
            }
            if self._transport is not None:
                kwargs["transport"] = self._transport
            client = httpx.AsyncClient(**kwargs)

        try:
            if self._transport is None and not await is_safe_public_https_url_async(self.config.listings_json_url):
                raise ValueError(f"Unsafe listings URL: {self.config.listings_json_url}")
            resp = await client.get(self.config.listings_json_url)
            if resp.status_code >= 400:
                logger.warning(f"[simplify:{self.config.source_id}] HTTP {resp.status_code}")
                return []
            raw_items = resp.json()
            if not isinstance(raw_items, list):
                return []

            candidates: list[dict[str, Any]] = []
            for row in raw_items:
                if not isinstance(row, dict):
                    continue
                if row.get("active") is False or row.get("is_visible") is False:
                    continue
                url = str(row.get("url") or "").strip()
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
                url = str(row.get("url") or "").strip()
                title = str(row.get("title") or "").strip()
                company = str(row.get("company_name") or "").strip()
                if not title or not company:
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
                    async with sem:
                        try:
                            if self._transport is None and not await is_safe_public_https_url_async(url):
                                raise ValueError(f"Unsafe ATS URL: {url}")
                            dr = await client.get(url)
                            if dr.status_code < 400 and dr.text:
                                jld = extract_job_posting_jsonld(dr.text, page_url=url)
                                if jld:
                                    desc = jld.get("description") or desc
                                    company_domain = jld.get("company_domain") or company_domain
                                    work_model = jld.get("work_model") or work_model
                                    salary = jld.get("salary") or salary
                                    salary_obj = jld.get("salary_obj") or salary_obj
                        except (httpx.HTTPError, ValueError):
                            pass

                # Ensure sponsors/sponsorship notes from Simplify metadata are preserved if present
                sponsorship_note = str(row.get("sponsorship") or "").strip()
                if sponsorship_note and (not desc or sponsorship_note.lower() not in desc.lower()):
                    note_line = f"Sponsorship metadata: {sponsorship_note}"
                    desc = f"{desc}\n\n{note_line}" if desc else note_line

                jid_hash = hashlib.sha256(f"{self.config.source_id}:{canonical_apply_url(url)}".encode("utf-8")).hexdigest()[:16]
                job = JobListing(
                    id=f"simplify:{jid_hash}",
                    title=title,
                    company=company,
                    company_domain=company_domain,
                    location=location,
                    work_model=work_model,
                    employment_type=employment_type,
                    salary=salary,
                    salary_obj=salary_obj,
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
