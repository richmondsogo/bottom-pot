"""Shared helpers for ATS API clients."""

from __future__ import annotations

import httpx

from src.ats.ats_url_parser import ParsedATSUrl
from src.core.models import ExtractionMethod, JobListing
from src.core.retry import get_current_attempts
from src.core.settings import settings
from src.extraction.canonical_job_adapter import CanonicalJobAdapter
from src.extraction.extraction_outcome import (
    ExtractionResult,
    map_status_or_exception_to_outcome,
    sanitize_error_text,
)
from src.extraction.field_normalizer import (
    humanize_slug,
    normalize_fields,
    normalize_job_type,
    normalize_work_model,
    to_markdown,
)
from src.extraction.job_extraction_service import JobExtractionService, RawJobPosting

_TIMEOUT = httpx.Timeout(settings.ats_request_timeout_seconds)


def _make_id(provider: str, company_slug: str, job_id: str) -> str:
    return f"{provider}:{company_slug}:{job_id}"


def _unexpected_fetch_error_result(
    provider: str, url: str, exc: Exception, *, prefix: str = "Unexpected error for"
) -> ExtractionResult:
    """Map an unexpected non-HTTP exception during ATS raw fetch into an ExtractionResult."""
    return ExtractionResult(
        outcome=map_status_or_exception_to_outcome(exception=exc),
        raw=None,
        status_code=None,
        error_summary=sanitize_error_text(f"[{provider}] {prefix} {url}: {exc}"),
        attempts=get_current_attempts(),
    )


def _normalize_employment(raw: str | None) -> str | None:
    return normalize_job_type(raw)


def _normalize_work_model(raw: str | None, is_remote: bool | None = None, **kwargs: str | None) -> str | None:
    return normalize_work_model(raw, is_remote, **kwargs)


def _text_from_html(value: str | None) -> str | None:
    """Convert HTML or plain-text job-description body into clean Markdown."""
    return to_markdown(value)


def _first_name(value: object) -> str | None:
    """Read a name from common ATS object/list response shapes."""
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):
        name = value.get("name") or value.get("label") or value.get("title")
        return name.strip() if isinstance(name, str) and name.strip() else None
    if isinstance(value, list) and value:
        return _first_name(value[0])
    return None


def _fallback(
    parsed: ParsedATSUrl,
    fallback_snippet: str | None,
    query_used: str,
) -> JobListing:
    """Build a minimal snippet-based JobListing when the ATS API fails."""
    fields = normalize_fields(title=fallback_snippet, snippet=fallback_snippet)
    raw = RawJobPosting(
        provider=parsed.ats,
        source_url=parsed.raw_url,
        apply_url=parsed.raw_url,
        provider_job_id=parsed.job_id,
        company_slug=parsed.company_slug,
        raw_title=fields.get("title") or fallback_snippet or parsed.raw_url,
        raw_company=humanize_slug(parsed.company_slug) or "Unknown",
        raw_location=fields.get("location"),
        raw_description=None,
        raw_employment_type=fields.get("employment_type"),
        raw_fields={"snippet": fallback_snippet},
        description_is_authentic=False,
        query_used=query_used,
        extraction_method=ExtractionMethod.SNIPPET,
    )
    canonical = JobExtractionService.extract(raw)
    listing = CanonicalJobAdapter.to_listing(canonical)
    listing.id = _make_id(parsed.ats, parsed.company_slug, parsed.job_id)
    listing.provider = parsed.ats
    listing.data_source = "snippet"
    listing.ats_source = parsed.ats
    listing.description = None
    listing.description_ok = False
    return listing


