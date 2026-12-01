"""Resilience, post-enrichment filter consistency, and query validation helpers."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime, timedelta, timezone
from typing import Any

from src.core.clock import utc_now
from src.core.exceptions import SafetyError
from src.core.models import JobListing, SearchParams

MIN_SEARCH_QUERY_LENGTH = 2
MAX_SEARCH_QUERY_LENGTH = 100


async def gather_with_budget(
    coros: Iterable[Awaitable[Any]],
    *,
    timeout: float,
) -> tuple[list[Any], bool]:
    """
    Await *coros* concurrently up to *timeout* seconds without discarding finished results.

    Returns ``(completed_results, timed_out)`` where ``completed_results`` preserves
    order and inserts ``None`` (or caught non-safety ``Exception``) for unfinished/failed
    items. Always re-raises ``asyncio.CancelledError`` and ``SafetyError``.
    """
    tasks = [asyncio.ensure_future(coro) for coro in coros]
    if not tasks:
        return [], False

    budget = max(0.05, float(timeout))
    done, pending = await asyncio.wait(tasks, timeout=budget)
    timed_out = bool(pending)
    if pending:
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    results: list[Any] = []
    for task in tasks:
        if task in pending or task.cancelled():
            results.append(None)
            continue
        exc = task.exception()
        if exc is not None:
            if isinstance(exc, (asyncio.CancelledError, SafetyError)):
                raise exc
            results.append(exc)
        else:
            results.append(task.result())
    return results, timed_out


def _normalize_work_model(listing: JobListing) -> str | None:
    raw = (getattr(listing, "work_model", None) or "").strip().lower()
    if not raw:
        return None
    slug = re.sub(r"[\s_-]+", "_", raw)
    if slug == "remote":
        return "remote"
    if slug == "hybrid":
        return "hybrid"
    if slug in ("in_person", "onsite", "on_site"):
        return "in_person"
    return None


def _matches_location_filter(listing: JobListing, location_query: str) -> bool:
    """Return True if listing explicitly matches *location_query* or explicit worldwide remote."""
    loc_clean = re.sub(r"[^\w\s]", " ", location_query.lower()).strip()
    tokens = [tok for tok in loc_clean.split() if len(tok) >= 2]
    if not tokens:
        return True

    elig = getattr(listing, "eligibility", None)
    if (
        elig is not None
        and getattr(elig, "global_remote_explicit", False) is True
        and _normalize_work_model(listing) != "in_person"
    ):
        return True

    haystacks: list[str] = []
    if getattr(listing, "location", None):
        haystacks.append(str(listing.location).lower())
    if elig is not None:
        if getattr(elig, "physical_location_country", None):
            haystacks.append(str(elig.physical_location_country).lower())
        for country in getattr(elig, "allowed_residence_countries", None) or []:
            haystacks.append(str(country).lower())
        for region in getattr(elig, "allowed_regions", None) or []:
            haystacks.append(str(region).lower())

    combined = " ".join(haystacks)
    if not combined:
        desc = (getattr(listing, "description", None) or "").lower()
        if not desc:
            return False
        combined = desc

    if loc_clean in combined:
        return True
    return all(
        re.search(rf"(?<!\w){re.escape(tok)}(?!\w)", combined)
        for tok in tokens
    )


async def call_storage_offload(
    store: Any,
    fn: Callable[..., Any],
    *args: Any,
    **kwargs: Any,
) -> Any:
    """Offload blocking DB store calls off the event loop except on ``:memory:`` SQLite."""
    if str(getattr(store, "db_path", "")) == ":memory:":
        return fn(*args, **kwargs)
    return await asyncio.to_thread(fn, *args, **kwargs)


def apply_search_filters(
    listings: list[JobListing],
    params: SearchParams,
    *,
    now: datetime | None = None,
) -> list[JobListing]:
    """
    Apply structured search filters consistently after enrichment.

    Preserves ADR 0001 ("unknown stays unknown"): unknown posting dates are not
    guessed or dropped when filtering by ``days_back``, whereas explicit old dates,
    mismatched work arrangements, mismatched explicit locations, and excluded title
    keywords are filtered deterministically.
    """
    if not listings:
        return []

    reference_now = now or utc_now()
    if reference_now.tzinfo is None:
        reference_now = reference_now.replace(tzinfo=timezone.utc)

    cutoff: datetime | None = None
    if params.days_back and params.days_back > 0:
        cutoff = reference_now - timedelta(days=int(params.days_back))

    location_filter = (params.location or "").strip()
    excluded = [
        kw.strip().lower()
        for kw in (params.exclude_keywords or [])
        if isinstance(kw, str) and kw.strip()
    ]

    filtered: list[JobListing] = []
    for job in listings:
        wm = _normalize_work_model(job)
        if params.remote is True:
            if not (wm == "remote" or (wm is None and job.is_remote is True)):
                continue
        elif params.remote is False:
            if wm == "remote" or (wm is None and job.is_remote is True):
                continue

        if cutoff is not None and job.posted_at is not None:
            posted_dt = (
                job.posted_at
                if job.posted_at.tzinfo is not None
                else job.posted_at.replace(tzinfo=timezone.utc)
            )
            if posted_dt < cutoff:
                continue

        if location_filter and not _matches_location_filter(job, location_filter):
            continue

        if excluded:
            title_low = (job.title or "").lower()
            if any(
                re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", title_low)
                for kw in excluded
            ):
                continue

        filtered.append(job)

    return filtered


def sanitize_serper_organic_items(payload: Any) -> tuple[list[dict[str, Any]], bool]:
    """Validate Serper JSON payload and return ``(dict_items, malformed_flag)``."""
    if not isinstance(payload, dict):
        return [], True
    organic = payload.get("organic")
    if organic is None:
        return [], False
    if not isinstance(organic, list):
        return [], True

    valid: list[dict[str, Any]] = []
    malformed = False
    for entry in organic:
        if isinstance(entry, dict):
            valid.append(entry)
        else:
            malformed = True
    return valid, malformed


def build_search_query_validation_error(raw_q: str | None) -> tuple[str | None, str | None]:
    """
    Validate and normalize search query string.

    Returns ``(cleaned_query, None)`` when valid, or ``(None, user_message)``
    matching frontend validation limits.
    """
    if raw_q is None:
        return None, "Enter a job title, skill, or keyword to search."
    cleaned = raw_q.strip()
    if not cleaned:
        return None, "Enter a job title, skill, or keyword to search."
    if len(cleaned) < MIN_SEARCH_QUERY_LENGTH:
        return (
            None,
            "Search query must be at least 2 characters (for example: AI, Go, QA, or Designer).",
        )
    if len(cleaned) > MAX_SEARCH_QUERY_LENGTH:
        return (
            None,
            f"Search query must be {MAX_SEARCH_QUERY_LENGTH} characters or fewer.",
        )
    return cleaned, None
