"""Greenhouse ATS API client and board identity enrichment."""

from __future__ import annotations

import asyncio
import re
import time

import httpx
from bs4 import BeautifulSoup
from loguru import logger

from src.ats.ats_url_parser import (
    ParsedATSUrl,
    canonicalize_recognized_greenhouse_url,
)
from src.ats.clients.common import (
    _TIMEOUT,
    _fallback,
    _first_name,
    _unexpected_fetch_error_result,
)
from src.core.exceptions import SafetyError
from src.core.http_headers import browser_headers
from src.core.models import ExtractionMethod, JobListing
from src.core.retry import get_current_attempts, with_retry
from src.core.settings import settings
from src.extraction.canonical_job_adapter import CanonicalJobAdapter
from src.extraction.extraction_outcome import (
    ExtractionOutcome,
    ExtractionResult,
    map_status_or_exception_to_outcome,
    sanitize_error_text,
)
from src.extraction.field_normalizer import (
    humanize_slug,
)
from src.extraction.job_extraction_service import JobExtractionService, RawJobPosting
from src.extraction.logo_extractor import (
    LogoResult,
    extract_company_logo_for_provider,
)
from src.extraction.url_normalizer import normalize_job_url
from src.storage.company_board_registry import (
    CompanyBoardRegistry,
    company_board_registry,
    is_valid_board_slug,
)


def greenhouse_payload_to_raw(
    item: dict,
    *,
    company_slug: str,
    source_url: str | None = None,
    query_used: str = "",
    default_job_id: str | None = None,
    default_company_name: str | None = None,
    is_board_monitor: bool = False,
    company_logo_url: str | None = None,
    company_logo_source: str | None = None,
    company_logo_verified: bool = False,
) -> RawJobPosting | None:
    """
    Build a unified RawJobPosting from Greenhouse single-posting or board-list JSON.
    Guarantees parity across search pipeline, company board monitor, and direct router.
    """
    if not isinstance(item, dict):
        return None
    raw_id = item.get("id")
    provider_job_id = str(raw_id).strip() if raw_id not in (None, "") else (default_job_id or "").strip()
    if ":" in provider_job_id:
        provider_job_id = provider_job_id.split(":")[-1]
    if not provider_job_id:
        return None
    title = str(item.get("title") or "").strip()
    if not title:
        return None

    slug_lower = company_slug.strip().lower()
    raw_abs = canonicalize_recognized_greenhouse_url(str(item.get("absolute_url") or ""))
    raw_source = canonicalize_recognized_greenhouse_url(
        str(source_url or raw_abs or f"https://job-boards.greenhouse.io/{slug_lower}/jobs/{provider_job_id}")
    )
    apply_url = normalize_job_url(raw_abs or raw_source, "greenhouse") or raw_abs or raw_source
    norm_source_url = normalize_job_url(raw_source, "greenhouse") or raw_source

    company_val = item.get("company_name")
    if isinstance(company_val, str) and company_val.strip():
        company = company_val.strip()
    elif default_company_name and default_company_name.strip() and not (
        default_company_name.strip().lower() == slug_lower and default_company_name.islower()
    ):
        company = default_company_name.strip()
    else:
        company = humanize_slug(slug_lower)

    loc_obj = item.get("location")
    if isinstance(loc_obj, dict):
        location = loc_obj.get("name")
    elif isinstance(loc_obj, str) and loc_obj.strip():
        location = loc_obj.strip()
    else:
        location = None

    raw_content = item.get("content") or item.get("description")
    has_authentic_content = isinstance(raw_content, str) and bool(raw_content.strip())
    desc_to_use = raw_content if has_authentic_content else None

    raw_emp = (
        item.get("employment_type")
        or item.get("employmentType")
        or item.get("employment")
    )
    raw_date = item.get("first_published") or item.get("created_at")
    dept = _first_name(item.get("departments") or item.get("department"))

    raw_fields = dict(item)
    if is_board_monitor:
        raw_fields["is_board_monitor"] = True
    if company_logo_url:
        raw_fields["company_logo_url"] = company_logo_url
        raw_fields["company_logo_source"] = company_logo_source
        raw_fields["company_logo_verified"] = company_logo_verified

    return RawJobPosting(
        provider="greenhouse",
        source_url=norm_source_url,
        provider_job_id=provider_job_id,
        company_slug=slug_lower,
        apply_url=apply_url,
        raw_title=title,
        raw_company=company,
        raw_location=location,
        raw_department=dept,
        raw_employment_type=raw_emp,
        raw_date=raw_date,
        raw_fields=raw_fields,
        raw_description=desc_to_use,
        description_is_authentic=has_authentic_content,
        extraction_method=ExtractionMethod.ATS_API,
        query_used=query_used,
    )


class GreenhouseClient:
    """
    GET https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job_id}
    Fields: title, location.name, updated_at, absolute_url, company_name
    """

    @with_retry(max_attempts=3, base_delay=0.5)
    async def _do_fetch(self, url: str, client: httpx.AsyncClient) -> dict:
        resp = await client.get(url, headers=browser_headers(url, "application/json,text/plain;q=0.9,*/*;q=0.8"), timeout=_TIMEOUT)
        resp.raise_for_status()
        return resp.json()

    async def fetch_raw_result(
        self,
        parsed: ParsedATSUrl,
        client: httpx.AsyncClient,
        fallback_snippet: str | None = None,
        query_used: str = "",
    ) -> ExtractionResult:
        url = (
            f"https://boards-api.greenhouse.io/v1/boards/"
            f"{parsed.company_slug}/jobs/{parsed.job_id}?pay_transparency=true"
        )
        try:
            data = await self._do_fetch(url, client)
        except httpx.HTTPStatusError as exc:
            outcome = map_status_or_exception_to_outcome(exception=exc)
            safe_err = sanitize_error_text(f"[greenhouse] HTTP error {exc.response.status_code} for {url}")
            return ExtractionResult(
                outcome=outcome,
                raw=None,
                status_code=exc.response.status_code,
                error_summary=safe_err,
                attempts=get_current_attempts(),
            )
        except (asyncio.CancelledError, SafetyError):
            raise
        except Exception as exc:
            return _unexpected_fetch_error_result("greenhouse", url, exc)

        raw = greenhouse_payload_to_raw(
            data,
            company_slug=parsed.company_slug,
            source_url=parsed.raw_url,
            query_used=query_used,
            default_job_id=parsed.job_id,
        )
        if raw is None:
            return ExtractionResult(
                outcome=ExtractionOutcome.NOT_FOUND,
                raw=None,
                status_code=404,
                error_summary="Failed to build raw posting from Greenhouse payload",
                attempts=get_current_attempts(),
            )

        return ExtractionResult(
            outcome=ExtractionOutcome.SUCCESS,
            raw=raw,
            status_code=200,
            attempts=get_current_attempts(),
        )

    async def fetch_raw(
        self,
        parsed: ParsedATSUrl,
        client: httpx.AsyncClient,
        fallback_snippet: str | None = None,
        query_used: str = "",
    ) -> RawJobPosting | None:
        res = await self.fetch_raw_result(parsed, client, fallback_snippet, query_used)
        if res.outcome == ExtractionOutcome.NOT_FOUND:
            return None
        if res.raw is not None:
            return res.raw
        if res.status_code is not None and res.status_code != 200:
            import httpx
            raise httpx.HTTPStatusError(
                f"HTTP Error {res.status_code}",
                request=httpx.Request("GET", parsed.raw_url),
                response=httpx.Response(res.status_code),
            )
        raise RuntimeError(res.error_summary or "Greenhouse fetch failed")

    async def fetch_result(
        self,
        parsed: ParsedATSUrl,
        client: httpx.AsyncClient,
        fallback_snippet: str | None = None,
        query_used: str = "",
    ) -> tuple[JobListing | None, ExtractionResult]:
        res = await self.fetch_raw_result(parsed, client, fallback_snippet, query_used)
        if res.outcome == ExtractionOutcome.NOT_FOUND:
            return None, res
        if res.outcome == ExtractionOutcome.SUCCESS and res.raw is not None:
            canonical = JobExtractionService.extract(res.raw)
            return CanonicalJobAdapter.to_listing(canonical), res
        # Degradation to snippet fallback
        listing = _fallback(parsed, fallback_snippet, query_used)
        listing.extraction_outcome = res.outcome.value
        listing.degraded_from = "api"
        res.degraded_from = "api"
        return listing, res

    async def fetch(
        self,
        parsed: ParsedATSUrl,
        client: httpx.AsyncClient,
        fallback_snippet: str | None = None,
        query_used: str = "",
    ) -> JobListing | None:
        listing, _ = await self.fetch_result(parsed, client, fallback_snippet, query_used)
        return listing



_GREENHOUSE_IDENTITY_INFLIGHT: dict[tuple[int, str, int], asyncio.Task[tuple[str | None, LogoResult]]] = {}


def _extract_greenhouse_board_company_name(soup: BeautifulSoup, slug: str) -> str | None:
    name: str | None = None
    title_tag = soup.find("title")
    if title_tag:
        t_text = title_tag.get_text(strip=True)
        m_title = re.search(r"Jobs\s+at\s+([^\n\-–|]+)", t_text, re.IGNORECASE)
        if m_title:
            name = m_title.group(1).strip()
        else:
            m_title_dash = re.search(r"^([^\n\-–|]+?)\s*[-–|]\s*Jobs", t_text, re.IGNORECASE)
            if m_title_dash:
                name = m_title_dash.group(1).strip()

    if not name:
        h1_tag = soup.find("h1")
        if h1_tag:
            h_text = h1_tag.get_text(strip=True)
            m_h = re.search(r"Current\s+openings\s+at\s+([^\n\-–|]+)", h_text, re.IGNORECASE)
            if m_h:
                name = m_h.group(1).strip()

    if not name:
        name = humanize_slug(slug)

    # Strip internal board suffixes like "_managed_posts", "_jobs", "_careers"
    name = re.sub(r"[_ -]managed[_ -]posts?\b", "", name, flags=re.IGNORECASE).strip()
    name = re.sub(r"[_ -]jobs\b", "", name, flags=re.IGNORECASE).strip()
    name = re.sub(r"[_ -]careers\b", "", name, flags=re.IGNORECASE).strip()
    return name or humanize_slug(slug)


async def enrich_greenhouse_board_identity(
    company_slug: str,
    client: httpx.AsyncClient,
    *,
    registry: CompanyBoardRegistry | None = None,
    ttl_seconds: int = 7 * 86400,
) -> tuple[str | None, LogoResult]:
    """
    Bounded Greenhouse board-page identity enrichment (company name + verified logo)
    with negative caching and per-slug concurrency coalescing.
    Normalizes polluted slug variants like 'canonical_managed_posts' -> 'Canonical'.
    """
    slug = (company_slug or "").strip()
    slug_lower = slug.lower()
    if not slug or "/" in slug or "?" in slug or not is_valid_board_slug("greenhouse", slug_lower):
        return None, LogoResult()

    target_reg = registry or company_board_registry
    now = time.time()
    board = target_reg.get_board("greenhouse", slug_lower)
    if board is not None:
        checked_ts = board.company_logo_checked_at or board.company_logo_updated_at
        if board.company_logo_url and board.company_logo_verified:
            if checked_ts is None or (now - checked_ts) < ttl_seconds:
                return board.company_name, LogoResult(
                    url=board.company_logo_url,
                    source=board.company_logo_source,
                    raw_value=board.company_logo_url,
                    verified=True,
                )
        elif board.company_logo_checked_at is not None and (now - board.company_logo_checked_at) < ttl_seconds:
            return board.company_name, LogoResult()

    loop = asyncio.get_running_loop()
    inflight_key = (id(loop), slug_lower, id(target_reg))
    existing_task = _GREENHOUSE_IDENTITY_INFLIGHT.get(inflight_key)
    if existing_task is not None:
        return await existing_task

    async def _fetch_identity() -> tuple[str | None, LogoResult]:
        board_url = f"https://job-boards.greenhouse.io/{slug_lower}"
        try:
            resp = await client.get(
                board_url,
                headers=browser_headers(board_url, "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"),
                timeout=min(float(settings.ats_request_timeout_seconds), 8.0),
            )
        except (asyncio.CancelledError, SafetyError):
            raise
        except Exception as exc:
            logger.debug(f"[greenhouse] Board identity fetch failed for {slug_lower}: {exc}")
            existing_logo = (
                LogoResult(
                    url=board.company_logo_url,
                    source=board.company_logo_source,
                    raw_value=board.company_logo_url,
                    verified=bool(board.company_logo_verified),
                )
                if board and board.company_logo_url
                else LogoResult()
            )
            return (board.company_name if board else None), existing_logo

        if resp.status_code != 200:
            existing_logo = (
                LogoResult(
                    url=board.company_logo_url,
                    source=board.company_logo_source,
                    raw_value=board.company_logo_url,
                    verified=bool(board.company_logo_verified),
                )
                if board and board.company_logo_url
                else LogoResult()
            )
            return (board.company_name if board else None), existing_logo

        content_type = (resp.headers.get("content-type") or "").lower()
        body_text = resp.text or ""
        if "json" in content_type or not body_text.lstrip().startswith("<"):
            return (board.company_name if board else None), LogoResult()

        soup = BeautifulSoup(body_text, "html.parser")
        extracted_name = _extract_greenhouse_board_company_name(soup, slug_lower)
        logo_res = extract_company_logo_for_provider(
            "greenhouse",
            soup=soup,
            page_url=board_url,
            company_name=extracted_name or (board.company_name if board else None),
        )
        updated = target_reg.set_board_identity(
            ats_provider="greenhouse",
            board_token=slug_lower,
            company_name=extracted_name,
            logo_url=logo_res.url,
            logo_source=logo_res.source,
            logo_verified=logo_res.verified,
            board_url=f"https://job-boards.greenhouse.io/{slug_lower}",
        )
        final_name = extracted_name or (updated.company_name if updated else (board.company_name if board else None))
        if logo_res.url:
            return final_name, logo_res
        if board and board.company_logo_url and board.company_logo_verified:
            return final_name, LogoResult(
                url=board.company_logo_url,
                source=board.company_logo_source,
                raw_value=board.company_logo_url,
                verified=True,
            )
        return final_name, LogoResult()

    task = asyncio.create_task(_fetch_identity())
    _GREENHOUSE_IDENTITY_INFLIGHT[inflight_key] = task
    try:
        return await task
    finally:
        if _GREENHOUSE_IDENTITY_INFLIGHT.get(inflight_key) is task:
            _GREENHOUSE_IDENTITY_INFLIGHT.pop(inflight_key, None)


