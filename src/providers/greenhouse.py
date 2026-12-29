"""
Greenhouse company-board monitoring adapter.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Mapping, Optional
from urllib.parse import quote

import httpx

from src.ats.ats_api_client import greenhouse_payload_to_raw
from src.core.clock import Clock, use_clock
from src.core.exceptions import SafetyError
from src.core.http_resilience import (
    CircuitBreakerOpenError,
    HostRateLimitedError,
    ResponseTooLargeError,
)
from src.core.models import JobListing
from src.core.settings import settings
from src.extraction.canonical_job_adapter import CanonicalJobAdapter
from src.extraction.field_normalizer import humanize_slug
from src.extraction.job_extraction_service import JobExtractionService
from src.providers.contract import (
    BoardCheckResult,
    FailureKind,
    classify_exception,
    classify_http_status,
    failure_result,
    get_reconciliation_policy,
)
from src.providers.fingerprint import canonical_content_hash, compute_board_fingerprint
from src.providers.http import (
    build_conditional_headers,
    fetch_provider_bytes,
    validate_board_token_safety,
)
from src.safety.url_safety import DnsResolver, UnsafeRedirectError
from src.storage.company_board_registry import CompanyBoard


def _lookup_known_job(
    known_monitored_jobs: Mapping[str, Any],
    board_token: str,
    job_id: str,
) -> JobListing | None:
    for key in (f"greenhouse:{board_token}:{job_id}", job_id):
        entry = known_monitored_jobs.get(key)
        if entry is None:
            continue
        return entry[0] if isinstance(entry, tuple) else entry
    return None


def _has_usable_description(listing: Any) -> bool:
    if listing is None:
        return False
    if getattr(listing, "has_description", False):
        return True
    if getattr(listing, "description_ok", False):
        return True
    desc = (getattr(listing, "description", "") or "").strip()
    return len(desc) >= 40


class GreenhouseBoardAdapter:
    """Adapter for Greenhouse public board API: GET /v1/boards/{slug}/jobs"""

    async def get_job_detail(
        self,
        board_token: str,
        job_id: str | int,
        client: httpx.AsyncClient,
        timeout: float = 5.0,
        *,
        resolver: DnsResolver | None = None,
        max_response_bytes: int | None = None,
    ) -> Optional[dict]:
        """Fetch individual job detail from Greenhouse public API:
        GET https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs/{job_id}
        Exposes authoritative 'first_published' date and individual job fields.
        """
        if not validate_board_token_safety(board_token):
            return None
        encoded_token = quote(board_token.strip(), safe="-_.~")
        encoded_job_id = quote(str(job_id).strip(), safe="-_.~")
        url = (
            f"https://boards-api.greenhouse.io/v1/boards/{encoded_token}/jobs/{encoded_job_id}"
            "?pay_transparency=true"
        )
        headers = build_conditional_headers(
            url, "application/json,text/plain;q=0.9,*/*;q=0.8"
        )
        try:
            status, body_bytes, _ = await fetch_provider_bytes(
                client,
                url,
                headers=headers,
                timeout=timeout,
                max_bytes=max_response_bytes,
                resolver=resolver,
            )
            if status == 200:
                data = json.loads(body_bytes.decode("utf-8"))
                if isinstance(data, dict):
                    return data
        except (asyncio.CancelledError, SafetyError):
            raise
        except (
            httpx.HTTPError,
            OSError,
            UnicodeDecodeError,
            ValueError,
            TypeError,
            CircuitBreakerOpenError,
            HostRateLimitedError,
            ResponseTooLargeError,
        ):
            pass
        return None

    async def check_board(
        self,
        board: CompanyBoard,
        client: httpx.AsyncClient,
        timeout: float = 15.0,
        fetch_publication_dates: bool = False,
        known_publication_dates: dict[str, str] | None = None,
        concurrency_limit: int = 5,
        clock: Clock | None = None,
        resolver: DnsResolver | None = None,
        max_response_bytes: int | None = None,
        **kwargs,
    ) -> BoardCheckResult:
        policy = get_reconciliation_policy("greenhouse")
        if not validate_board_token_safety(board.board_token):
            return failure_result(
                kind=FailureKind.UNSAFE_URL,
                error="Invalid Greenhouse board token",
                policy=policy,
            )

        encoded_token = quote(board.board_token.strip(), safe="-_.~")
        url = (
            f"https://boards-api.greenhouse.io/v1/boards/{encoded_token}/jobs"
            "?content=true&pay_transparency=true"
        )
        headers = build_conditional_headers(
            url,
            "application/json,text/plain;q=0.9,*/*;q=0.8",
            etag=board.etag,
            last_modified=board.last_modified,
        )
        primary_max_bytes = (
            int(max_response_bytes)
            if max_response_bytes is not None
            else int(kwargs.get("max_response_bytes") or settings.greenhouse_full_content_max_bytes)
        )
        fallback_max_bytes = (
            int(max_response_bytes)
            if max_response_bytes is not None
            else int(
                kwargs.get("max_response_bytes") or settings.greenhouse_metadata_fallback_max_bytes
            )
        )
        raw_max_detail = kwargs.get("max_detail_fetches")
        max_detail_fetches = max(
            0,
            int(
                raw_max_detail
                if raw_max_detail is not None
                else settings.greenhouse_max_detail_fetches_per_poll
            ),
        )
        known_jobs_map: Mapping[str, Any] = kwargs.get("known_monitored_jobs") or {}
        known_summaries_map: Mapping[str, Any] = kwargs.get("known_job_summaries") or {}
        load_known_jobs_by_ids = kwargs.get("load_known_jobs_by_ids")

        with use_clock(clock):
            try:
                metadata_only = False
                try:
                    status, body_bytes, resp_headers = await fetch_provider_bytes(
                        client,
                        url,
                        headers=headers,
                        timeout=min(timeout, 15.0),
                        max_bytes=primary_max_bytes,
                        resolver=resolver,
                    )
                except (ResponseTooLargeError, httpx.TimeoutException, TimeoutError):
                    metadata_only = True
                    fallback_url = (
                        f"https://boards-api.greenhouse.io/v1/boards/{encoded_token}/jobs"
                    )
                    fallback_headers = build_conditional_headers(
                        fallback_url,
                        "application/json,text/plain;q=0.9,*/*;q=0.8",
                    )
                    status, body_bytes, resp_headers = await fetch_provider_bytes(
                        client,
                        fallback_url,
                        headers=fallback_headers,
                        timeout=timeout,
                        max_bytes=fallback_max_bytes,
                        resolver=resolver,
                    )

                if status == 304:
                    return BoardCheckResult(
                        success=True,
                        not_modified=True,
                        etag=resp_headers.get("etag") or board.etag,
                        last_modified=resp_headers.get("last-modified") or board.last_modified,
                        content_fingerprint=board.content_fingerprint,
                        reconciliation_policy=policy,
                    )
                if status == 404:
                    return failure_result(
                        kind=FailureKind.NOT_FOUND,
                        error="Board not found (HTTP 404)",
                        policy=policy,
                    )
                if status != 200:
                    return failure_result(
                        kind=classify_http_status(status),
                        error=f"HTTP {status}",
                        policy=policy,
                    )

                try:
                    data = json.loads(body_bytes.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    return failure_result(
                        kind=FailureKind.PARSE_ERROR,
                        error=f"Invalid Greenhouse JSON payload: {exc}",
                        policy=policy,
                    )

                if not isinstance(data, dict) or "jobs" not in data or not isinstance(data.get("jobs"), list):
                    return failure_result(
                        kind=FailureKind.PARSE_ERROR,
                        error="Invalid Greenhouse payload shape",
                        policy=policy,
                    )
                raw_jobs = data["jobs"]
                new_etag = None if metadata_only else resp_headers.get("etag")
                new_last_mod = None if metadata_only else resp_headers.get("last-modified")

                fingerprint_items: list[tuple[str, str | None, str | None]] = []
                seen_ids: set[str] = set()
                for j in raw_jobs:
                    if not isinstance(j, dict) or not j.get("id"):
                        continue
                    jid = str(j.get("id")).strip()
                    if jid in seen_ids:
                        return failure_result(
                            kind=FailureKind.INCOMPLETE_SNAPSHOT,
                            error=f"Duplicate Greenhouse job id in snapshot: {jid}",
                            policy=policy,
                        )
                    seen_ids.add(jid)
                    ts = str(j.get("updated_at") or "")
                    fp_payload: dict[str, Any] = {
                        "id": jid,
                        "title": j.get("title"),
                        "location": j.get("location"),
                        "content": j.get("content"),
                        "updated_at": j.get("updated_at"),
                        "first_published": j.get("first_published"),
                        "absolute_url": j.get("absolute_url"),
                        "departments": j.get("departments"),
                        "offices": j.get("offices"),
                        "metadata": j.get("metadata"),
                        "pay_input_ranges": j.get("pay_input_ranges"),
                    }
                    if metadata_only:
                        fp_payload["metadata_only"] = True
                    ch = canonical_content_hash(fp_payload)
                    fingerprint_items.append((jid, ts, ch))

                fingerprint = compute_board_fingerprint(fingerprint_items)

                known_dates = known_publication_dates or {}
                jobs_needing_detail: list[dict] = []
                for item in raw_jobs:
                    if not isinstance(item, dict) or not item.get("id"):
                        continue
                    jid = str(item.get("id")).strip()
                    if metadata_only:
                        known_job = (
                            _lookup_known_job(known_jobs_map, board.board_token, jid)
                            or _lookup_known_job(known_summaries_map, board.board_token, jid)
                        )
                        needs_desc = not _has_usable_description(known_job)
                        needs_date = (
                            fetch_publication_dates
                            and not item.get("first_published")
                            and jid not in known_dates
                            and f"greenhouse:{board.board_token}:{jid}" not in known_dates
                        )
                        if needs_desc or needs_date:
                            jobs_needing_detail.append(item)
                    elif (
                        fetch_publication_dates
                        and not item.get("first_published")
                        and jid not in known_dates
                        and f"greenhouse:{board.board_token}:{jid}" not in known_dates
                    ):
                        jobs_needing_detail.append(item)

                if (
                    board.content_fingerprint
                    and fingerprint == board.content_fingerprint
                    and not (metadata_only and jobs_needing_detail)
                ):
                    return BoardCheckResult(
                        success=True,
                        not_modified=True,
                        etag=new_etag or board.etag,
                        last_modified=new_last_mod or board.last_modified,
                        content_fingerprint=fingerprint,
                        reconciliation_policy=policy,
                    )

                company_name = board.company_name or humanize_slug(board.board_token)
                listings: list[JobListing] = []
                present_job_ids: set[str] = set()

                jobs_needing_detail.sort(
                    key=lambda item: (
                        str(item.get("updated_at") or item.get("first_published") or ""),
                        str(item.get("id") or ""),
                    ),
                    reverse=True,
                )
                selected_detail_jobs = jobs_needing_detail[:max_detail_fetches]

                fetched_details_map: dict[str, dict] = {}
                if selected_detail_jobs and (metadata_only or fetch_publication_dates):
                    sem = asyncio.Semaphore(max(1, concurrency_limit))

                    async def _fetch_single_detail(jid: str) -> tuple[str, Optional[dict]]:
                        async with sem:
                            detail = await self.get_job_detail(
                                board.board_token,
                                jid,
                                client,
                                timeout=min(timeout, 4.0),
                                resolver=resolver,
                                max_response_bytes=fallback_max_bytes,
                            )
                            return jid, detail

                    tasks = [_fetch_single_detail(str(item["id"])) for item in selected_detail_jobs]
                    detail_results = await asyncio.gather(*tasks, return_exceptions=True)
                    for res in detail_results:
                        if isinstance(res, asyncio.CancelledError):
                            raise res
                        if isinstance(res, tuple) and res[1] is not None:
                            fetched_details_map[res[0]] = res[1]

                # On rare oversized metadata_only fallback, selectively load cached rows only for
                # jobs that were not freshly fetched and actually have stored descriptions.
                if metadata_only and not known_jobs_map and callable(load_known_jobs_by_ids):
                    preserve_ids = [
                        f"greenhouse:{board.board_token}:{str(item.get('id') or '').strip()}"
                        for item in raw_jobs
                        if isinstance(item, dict)
                        and item.get("id")
                        and str(item.get("id")).strip() not in fetched_details_map
                        and _has_usable_description(
                            _lookup_known_job(
                                known_summaries_map,
                                board.board_token,
                                str(item.get("id")).strip(),
                            )
                        )
                    ]
                    if preserve_ids:
                        known_jobs_map = await asyncio.to_thread(load_known_jobs_by_ids, preserve_ids)

                for item in raw_jobs:
                    if not isinstance(item, dict):
                        continue
                    job_id = str(item.get("id") or "")
                    title = (item.get("title") or "").strip()
                    apply_url = (item.get("absolute_url") or "").strip()
                    if not title or not apply_url:
                        continue
                    if job_id:
                        present_job_ids.add(f"greenhouse:{board.board_token}:{job_id}")

                    detail = fetched_details_map.get(job_id) or {}
                    item_for_raw = dict(item)
                    if detail:
                        for dk, dv in detail.items():
                            if dv is not None and item_for_raw.get(dk) is None:
                                item_for_raw[dk] = dv

                    first_published = (
                        item_for_raw.get("first_published")
                        or known_dates.get(job_id)
                        or known_dates.get(f"greenhouse:{board.board_token}:{job_id}")
                        or detail.get("first_published")
                    )
                    if first_published:
                        item_for_raw["first_published"] = first_published

                    raw = greenhouse_payload_to_raw(
                        item_for_raw,
                        company_slug=board.board_token,
                        source_url=apply_url,
                        query_used=board.board_token,
                        default_job_id=job_id,
                        default_company_name=company_name,
                        is_board_monitor=True,
                        company_logo_url=board.company_logo_url if board.company_logo_verified else None,
                        company_logo_source=board.company_logo_source if board.company_logo_verified else None,
                        company_logo_verified=bool(board.company_logo_verified),
                    )
                    if raw is None:
                        continue
                    canonical = JobExtractionService.extract(raw)
                    listing = CanonicalJobAdapter.to_listing(canonical)
                    listing.provider = "greenhouse"
                    listing.ats_source = "greenhouse"
                    listing.data_source = "api"
                    if metadata_only and not detail:
                        known_job = _lookup_known_job(known_jobs_map, board.board_token, job_id)
                        if known_job is not None:
                            if (not listing.description or not listing.description_ok) and known_job.description:
                                listing.description = known_job.description
                                listing.description_ok = bool(known_job.description_ok)
                            if not listing.requirements and known_job.requirements:
                                listing.requirements = known_job.requirements
                            if listing.salary is None and known_job.salary is not None:
                                listing.salary = known_job.salary
                            if listing.posted_at is None and known_job.posted_at is not None:
                                listing.posted_at = known_job.posted_at
                    if len((listing.description or "").strip()) < 120:
                        continue
                    listings.append(listing)

                return BoardCheckResult(
                    success=True,
                    not_modified=False,
                    listings=listings,
                    etag=new_etag,
                    last_modified=new_last_mod,
                    content_fingerprint=fingerprint,
                    present_job_ids=present_job_ids,
                    reconciliation_policy=policy,
                )
            except asyncio.CancelledError:
                raise
            except UnsafeRedirectError as exc:
                return failure_result(
                    kind=FailureKind.UNSAFE_URL,
                    error=str(exc),
                    policy=policy,
                )
            except SafetyError:
                raise
            except Exception as exc:  # broad-except-ok: adapter check_board classifies failures into BoardCheckResult  # noqa: BLE001
                return failure_result(
                    kind=classify_exception(exc),
                    error=str(exc),
                    policy=policy,
                )
