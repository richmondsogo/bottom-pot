"""
Request-scoped collector and batched flush helpers for employer board registration.

Collects discovered ATS board candidates across Serper, direct-board probes, and
Nigerian job-board scrapers during an active search run, deduplicating and bounding
them into a single database upsert per request instead of per-candidate round trips.
"""

from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar, Token
from typing import Any
from urllib.parse import quote, urlparse

from src.ats.ats_url_parser import (
    is_valid_board_slug,
    parse_ashby_board_root_url,
    parse_ats_url,
    parse_greenhouse_board_root_url,
    parse_lever_board_root_url,
    parse_personio_board_root_url,
    parse_pinpoint_board_root_url,
    parse_recruitee_board_root_url,
    parse_smartrecruiters_board_root_url,
    parse_teamtailor_board_root_url,
    parse_workable_board_root_url,
)
from src.core.models import JobListing
from src.discovery.search_resilience import call_storage_offload
from src.extraction.field_normalizer import humanize_slug
from src.storage.company_board_registry import company_board_registry
from src.storage.registry_schema import BoardCandidateInput

_BOARD_ROOT_SPECS: dict[str, tuple[Callable[[str], str | None], str]] = {
    "greenhouse": (parse_greenhouse_board_root_url, "https://boards.greenhouse.io/{slug}"),
    "lever": (parse_lever_board_root_url, "https://jobs.lever.co/{slug}"),
    "ashby": (parse_ashby_board_root_url, "https://jobs.ashbyhq.com/{q}"),
    "workable": (parse_workable_board_root_url, "https://apply.workable.com/{q}"),
    "recruitee": (parse_recruitee_board_root_url, "https://{q}.recruitee.com"),
    "smartrecruiters": (parse_smartrecruiters_board_root_url, "https://jobs.smartrecruiters.com/{q}"),
    "teamtailor": (parse_teamtailor_board_root_url, "https://{q}.teamtailor.com"),
    "personio": (parse_personio_board_root_url, "https://{q}.jobs.personio.com"),
    "pinpointhq": (parse_pinpoint_board_root_url, "https://{q}.pinpointhq.com"),
}


def candidate_from_board_root_url(platform: str, url: str) -> BoardCandidateInput | None:
    """Build a ``BoardCandidateInput`` when *url* is a recognized ATS board root page."""
    spec = _BOARD_ROOT_SPECS.get(platform)
    if spec is None:
        return None
    root_parser, url_tmpl = spec
    slug = root_parser(url)
    if not slug:
        return None
    return BoardCandidateInput(
        ats_provider=platform,
        board_token=slug,
        company_name=humanize_slug(slug) or slug,
        source_url=url,
        board_url=url_tmpl.format(slug=slug, q=quote(slug, safe="-_.~")),
    )

_CURRENT_BOARD_CANDIDATES: ContextVar[list[BoardCandidateInput] | None] = ContextVar(
    "_CURRENT_BOARD_CANDIDATES",
    default=None,
)


def begin_board_candidate_batch() -> tuple[list[BoardCandidateInput], Token[list[BoardCandidateInput] | None]]:
    """Start collecting board candidates in memory for the current async search context."""
    bucket: list[BoardCandidateInput] = []
    token = _CURRENT_BOARD_CANDIDATES.set(bucket)
    return bucket, token


def end_board_candidate_batch(token: Token[list[BoardCandidateInput] | None]) -> None:
    """Restore the prior board-candidate collection context."""
    _CURRENT_BOARD_CANDIDATES.reset(token)


def record_board_candidate(
    candidate: BoardCandidateInput,
    *,
    registry: Any | None = None,
) -> None:
    """Buffer *candidate* for batched request upsert, or flush immediately when standalone."""
    bucket = _CURRENT_BOARD_CANDIDATES.get()
    if bucket is not None:
        bucket.append(candidate)
        return
    target = company_board_registry if registry is None else registry
    target.register_candidates_batch([candidate])


async def record_board_candidate_async(
    candidate: BoardCandidateInput,
    *,
    registry: Any | None = None,
) -> None:
    """Async counterpart to :func:`record_board_candidate` for ``SearchOrchestrator``."""
    bucket = _CURRENT_BOARD_CANDIDATES.get()
    if bucket is not None:
        bucket.append(candidate)
        return
    target = company_board_registry if registry is None else registry
    await call_storage_offload(target, target.register_candidates_batch, [candidate])


def candidates_from_enriched_listings(listings: list[JobListing]) -> list[BoardCandidateInput]:
    """Extract validated ``BoardCandidateInput`` entries from enriched ATS job listings."""
    out: list[BoardCandidateInput] = []
    for job in listings:
        if job.data_source not in ("api", "scrape"):
            continue
        parsed_job = parse_ats_url(job.source_url or "") if job.source_url else None
        board_provider = parsed_job.ats if parsed_job else job.provider
        board_slug = (parsed_job.company_slug if parsed_job else None) or job.company_slug
        if not (board_provider and board_slug and is_valid_board_slug(board_provider, board_slug)):
            continue
        comp_name = job.company if (job.company and job.company != "Unknown Company") else None
        custom_board_url = None
        if board_provider == "teamtailor" and parsed_job is None and job.source_url:
            u_parsed = urlparse(job.source_url)
            if u_parsed.scheme.lower() == "https" and u_parsed.netloc:
                custom_board_url = f"https://{u_parsed.netloc.lower()}"
        out.append(
            BoardCandidateInput(
                ats_provider=board_provider,
                board_token=board_slug,
                company_name=comp_name,
                source_url=job.source_url,
                board_url=custom_board_url,
                company_logo_url=job.company_logo_url,
                company_logo_source=job.company_logo_source,
                company_logo_verified=bool(job.company_logo_verified),
            )
        )
    return out


def candidates_from_direct_board_listings(
    listings: list[JobListing],
    resolve_token_fn: Callable[[JobListing, str], str | None],
    monitorable_providers: frozenset[str],
) -> list[BoardCandidateInput]:
    """Group non-empty direct-board probe listings into verified ``BoardCandidateInput`` items."""
    boards_by_key: dict[tuple[str, str], list[JobListing]] = {}
    for job in listings:
        ats_prov = (job.ats_source or job.provider or "").strip().lower()
        if ats_prov not in monitorable_providers:
            continue
        token = resolve_token_fn(job, ats_prov)
        if not token or not is_valid_board_slug(ats_prov, token):
            continue
        boards_by_key.setdefault((ats_prov, token), []).append(job)

    out: list[BoardCandidateInput] = []
    for (ats_prov, token), board_jobs in boards_by_key.items():
        comp_name = next(
            (
                j.company.strip()
                for j in board_jobs
                if j.company and j.company.strip() not in ("Unknown Company", "Unknown")
            ),
            None,
        )
        posting_source_url = next(
            (
                u.strip()
                for j in board_jobs
                for u in (j.source_url, j.apply_url)
                if isinstance(u, str) and u.strip()
            ),
            None,
        )
        logo_job = next(
            (j for j in board_jobs if j.company_logo_verified and j.company_logo_url),
            next((j for j in board_jobs if j.company_logo_url), None),
        )
        out.append(
            BoardCandidateInput(
                ats_provider=ats_prov,
                board_token=token,
                company_name=comp_name,
                source_url=posting_source_url,
                company_logo_url=logo_job.company_logo_url if logo_job else None,
                company_logo_source=logo_job.company_logo_source if logo_job else None,
                company_logo_verified=bool(logo_job.company_logo_verified) if logo_job else False,
                verified_active_job_count=len(board_jobs),
            )
        )
    return out
