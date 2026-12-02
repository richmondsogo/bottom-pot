"""Stateless helper routines extracted from ``search_pipeline`` for module size hygiene."""

from __future__ import annotations

import asyncio
import hashlib
from urllib.parse import parse_qs, urlparse

import httpx
from loguru import logger

from src.ats import ats_url_parser
from src.ats.ats_page_enricher import browser_headers
from src.ats.ats_url_parser import (
    ParsedATSUrl,
    parse_ats_url,
    parse_teamtailor_custom_domain_url,
)
from src.core.exceptions import SafetyError
from src.core.http_resilience import fetch_public_https_with_validated_redirects
from src.core.models import ExtractionMethod, JobListing, ProviderOutcomeSummary
from src.extraction.canonical_job_adapter import CanonicalJobAdapter
from src.extraction.extraction_outcome import ExtractionOutcome
from src.extraction.field_normalizer import clean_title
from src.extraction.job_extraction_service import JobExtractionService, RawJobPosting
from src.safety.url_safety import UnsafeRedirectError


def build_snippet_listing(
    url: str,
    title: str,
    snippet: str,
    provider: str,
    query_used: str,
) -> JobListing:
    """Keep unsupported ATS results instead of discarding them during URL parsing."""
    listing_id = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    cleaned_title = clean_title(title, snippet) if (title or snippet) else url
    raw = RawJobPosting(
        provider=provider,
        source_url=url,
        apply_url=url,
        provider_job_id=listing_id,
        raw_title=cleaned_title,
        raw_company="Unknown",
        raw_description=None,
        raw_fields={"snippet": snippet},
        description_is_authentic=False,
        query_used=query_used,
        extraction_method=ExtractionMethod.SNIPPET,
    )
    canonical = JobExtractionService.extract(raw)
    listing = CanonicalJobAdapter.to_listing(canonical)
    listing.id = f"{provider}:{listing_id}"
    listing.provider = provider
    listing.data_source = "snippet"
    listing.ats_source = provider
    listing.description = None
    listing.description_ok = False
    return listing


def is_google_redirect_url(url: str) -> bool:
    """Return True if *url* is a Google SERP redirect wrapper."""
    try:
        p = urlparse(url)
    except ValueError:
        return False
    return (p.hostname or "").lower() in {"www.google.com", "google.com"} and p.path in {"/goto", "/url"}


def is_teamtailor_custom_job_candidate(url: str) -> bool:
    """Return True if an HTTPS custom-domain URL matches Teamtailor's ``/jobs/{id}`` shape."""
    try:
        p = urlparse(url)
    except ValueError:
        return False
    host = (p.hostname or "").lower()
    if not host or host == "teamtailor.com" or host.endswith(".teamtailor.com"):
        return False
    if p.scheme.lower() != "https":
        return False
    return bool(ats_url_parser._TEAMTAILOR_JOB_PATH.match(p.path or ""))


async def resolve_teamtailor_candidate(
    url: str,
    client: httpx.AsyncClient,
    stats=None,
) -> tuple[str, ParsedATSUrl, tuple[int, str, str] | None] | None:
    """
    Safely resolve Google redirect wrappers or ``/jobs/{id}`` custom-domain candidates
    for Teamtailor with SSRF checks on every hop and Teamtailor HTML proof.
    """
    is_google_redir = is_google_redirect_url(url)
    if not is_google_redir and not is_teamtailor_custom_job_candidate(url):
        return None

    if is_google_redir:
        try:
            qs = parse_qs(urlparse(url).query)
            explicit = (qs.get("url") or qs.get("q") or [None])[0]
            if explicit and isinstance(explicit, str) and explicit.lower().startswith(("http://", "https://")):
                if not ats_url_parser.is_safe_public_https_url(explicit):
                    return None
                parsed_direct = parse_ats_url(explicit)
                if parsed_direct is not None and parsed_direct.ats == "teamtailor":
                    return (explicit, parsed_direct, None)
        except (asyncio.CancelledError, SafetyError):
            raise
        except Exception:
            pass

    def _on_hop(_hop_url: str) -> None:
        if stats:
            stats.pages_fetched += 1

    try:
        status_code, html_text, _, final_url = await fetch_public_https_with_validated_redirects(
            client,
            url,
            headers_fn=lambda u: None if is_google_redirect_url(u) else browser_headers(u),
            timeout=8.0,
            max_hops=5,
            url_validator=ats_url_parser.is_safe_public_https_url,
            on_hop=_on_hop,
        )
    except UnsafeRedirectError as exc:
        logger.warning(f"[teamtailor] Blocked unsafe candidate redirect for {url}: {exc}")
        return None
    except (asyncio.CancelledError, SafetyError):
        raise
    except Exception:
        return None

    if 200 <= status_code < 300:
        parsed_direct = parse_ats_url(final_url)
        if parsed_direct is not None and parsed_direct.ats == "teamtailor":
            return (final_url, parsed_direct, (status_code, html_text, final_url))
        parsed_custom = parse_teamtailor_custom_domain_url(
            url,
            html_text=html_text,
            final_url=final_url,
        )
        if parsed_custom is not None:
            return (final_url, parsed_custom, (status_code, html_text, final_url))
        return None

    return None


def build_provider_outcomes_summary(
    source: dict[str, dict[str, int]],
) -> dict[str, ProviderOutcomeSummary]:
    """Summarize per-provider extraction outcomes and partial status for ``DoneEvent``."""
    partial_outcomes = (
        ExtractionOutcome.RETRYABLE_ERROR.value,
        ExtractionOutcome.RATE_LIMITED.value,
        ExtractionOutcome.PERMANENT_ERROR.value,
        ExtractionOutcome.PARSE_ERROR.value,
    )
    return {
        provider: ProviderOutcomeSummary(
            counts=dict(counts),
            partial=any(counts.get(k, 0) > 0 for k in partial_outcomes),
        )
        for provider, counts in source.items()
    }
