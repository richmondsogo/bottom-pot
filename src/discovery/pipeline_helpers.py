"""Stateless helper routines extracted from ``search_pipeline`` for module size hygiene."""

from __future__ import annotations

import asyncio
import hashlib
from datetime import timezone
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
from src.core.settings import settings
from src.discovery.query_location import ParsedQueryLocation, dual_reading_relevance_tier
from src.extraction.canonical_job_adapter import CanonicalJobAdapter
from src.extraction.extraction_outcome import ExtractionOutcome
from src.extraction.field_normalizer import clean_title
from src.extraction.freshness import compute_freshness, freshness_rank_key
from src.extraction.job_extraction_service import JobExtractionService, RawJobPosting
from src.extraction.relevance_classifier import relevance_tier
from src.safety.url_safety import UnsafeRedirectError


def sort_listings_by_relevance_and_freshness(
    listings: list[JobListing],
    query: str | None = None,
    parsed_loc: ParsedQueryLocation | None = None,
) -> list[JobListing]:
    """Refresh derived freshness tiers and sort by relevance tier (when filtering) then freshness."""
    for item in listings:
        item.freshness = compute_freshness(
            posted_at=item.posted_at,
            first_seen_at=item.first_seen_at,
            evergreen_signal=item.evergreen_signal,
            explicit_freshness=item.freshness,
        )

    use_relevance = bool(
        query
        and query.strip()
        and settings.relevance_mode.strip().lower() != "off"
    )
    use_dual = bool(parsed_loc is not None and parsed_loc.ambiguous_place_reading is not None)

    def sort_key(item: JobListing) -> tuple[int, int, float]:
        if use_relevance:
            if use_dual and parsed_loc is not None:
                rel_t, _ = dual_reading_relevance_tier(parsed_loc, item)
            else:
                rel_t, _ = relevance_tier(query or "", item.title or "", company=item.company)
            rel_rank = rel_t if rel_t is not None else 3
        else:
            rel_rank = 0
        tier_rank = freshness_rank_key(item)
        if not item.posted_at:
            return (rel_rank, tier_rank, float("inf"))
        dt = item.posted_at if item.posted_at.tzinfo is not None else item.posted_at.replace(tzinfo=timezone.utc)
        return (rel_rank, tier_rank, -dt.timestamp())

    return sorted(listings, key=sort_key)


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


def load_blocked_company_slugs_safe(registry) -> set[str]:
    """Load normalized blocked employer slugs from ``companies`` without failing on missing tables."""
    from src.storage.companies_store import get_blocked_company_slugs

    with registry._get_connection() as conn:
        return get_blocked_company_slugs(conn)


def filter_blocked_listings(
    listings: list[JobListing],
    blocked_slugs: set[str],
) -> list[JobListing]:
    """Drop listings belonging to employer-takedown blocked companies across all live SSE lanes."""
    if not listings or not blocked_slugs:
        return listings
    from src.storage.companies_store import normalize_company_slug

    return [
        item
        for item in listings
        if normalize_company_slug(item.company_slug or "") not in blocked_slugs
        and normalize_company_slug(item.company or "") not in blocked_slugs
    ]
