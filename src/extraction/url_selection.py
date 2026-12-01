"""Centralized external job URL validation, classification, and sanitization."""

from __future__ import annotations

import ipaddress
import re
from typing import Literal
from urllib.parse import urlsplit

from src.core.models import JobListing

JobUrlKind = Literal[
    "employer_apply",
    "employer_listing",
    "job_board_listing",
    "mailto",
    "none",
]

_SIMPLE_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")

_BLOCKED_EXTERNAL_HOSTS: frozenset[str] = frozenset({
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata",
    "metadata.google.internal",
    "metadata.goog",
    "169.254.169.254",
    "google.serper.dev",
    "serper.dev",
    "boards-api.greenhouse.io",
    "api.lever.co",
    "api.ashbyhq.com",
    "api.smartrecruiters.com",
})

_BLOCKED_HOST_SUFFIXES: tuple[str, ...] = (
    ".local",
    ".internal",
    ".localhost",
    ".arpa",
    ".home.arpa",
)

_JOB_BOARD_HOSTS: tuple[str, ...] = (
    "jobberman.com",
    "myjobmag.com",
    "hotnigerianjobs.com",
    "ngcareers.com",
)


def _is_public_ip_literal(hostname: str) -> bool | None:
    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        return None
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_public_ip_literal(str(ip_obj.ipv4_mapped))
    return not (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    )


def validate_external_job_url(url: str | None) -> str | None:
    """
    Validate that *url* is a safe, well-formed external application or listing URL.

    Accepts public ``https://`` or ``http://`` URLs (rejecting internal, loopback,
    private IP, embedded credential, relative, and scripting URLs) and valid
    ``mailto:`` addresses (preserving query params like ``?subject=...``).
    Never invents or reconstructs URLs.
    """
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        return None

    lower = cleaned.lower()
    if lower.startswith("mailto:"):
        rest = cleaned[7:]
        address = rest.split("?", 1)[0].split("#", 1)[0].strip()
        if _SIMPLE_EMAIL_RE.match(address):
            return cleaned
        return None

    if not lower.startswith(("https://", "http://")):
        return None
    if any(ch.isspace() for ch in cleaned):
        return None

    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return None

    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        return None
    if parts.username or parts.password or "@" in parts.netloc:
        return None

    hostname = (parts.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        return None
    if hostname in _BLOCKED_EXTERNAL_HOSTS or hostname.endswith(_BLOCKED_HOST_SUFFIXES):
        return None

    ip_public = _is_public_ip_literal(hostname)
    if ip_public is not None:
        return cleaned if ip_public else None

    if "." not in hostname or hostname.startswith(".") or ".." in hostname:
        return None

    return cleaned


def is_public_job_listing_url(url: str | None) -> bool:
    """Return True only when *url* is a safe external HTTP(S) or mailto job URL."""
    return validate_external_job_url(url) is not None


def _is_job_board_host(hostname: str) -> bool:
    return any(
        hostname == board or hostname.endswith("." + board)
        for board in _JOB_BOARD_HOSTS
    )


def classify_job_url_kind(url: str | None) -> JobUrlKind:
    """Classify a validated job URL into application, employer listing, job board, mailto, or none."""
    safe = validate_external_job_url(url)
    if not safe:
        return "none"
    if safe.lower().startswith("mailto:"):
        return "mailto"

    parts = urlsplit(safe)
    hostname = (parts.hostname or "").strip().lower().rstrip(".")
    path_lower = (parts.path or "").lower().rstrip("/")
    query_lower = (parts.query or "").lower()

    if _is_job_board_host(hostname):
        return "job_board_listing"

    if (
        path_lower.endswith("/apply")
        or path_lower.endswith("/application")
        or path_lower.endswith("/applications/new")
        or path_lower.endswith("/c/new")
        or "oga=true" in query_lower
    ):
        return "employer_apply"

    return "employer_listing"


def sanitize_listing_urls(listing: JobListing) -> JobListing:
    """
    Validate and normalize ``apply_url`` and user-safe ``listing_url`` in place.

    - Invalid/unsafe URLs are cleared rather than guessed or fabricated.
    - Proof/evidence URLs (``eligibility.evidence_url``) are never copied into
      application or listing fields.
    - When ``source_url`` is a valid external job URL, ``listing_url`` exposes it
      cleanly to user-mode UI without leaking internal API/provenance URLs.
    """
    valid_apply = validate_external_job_url(getattr(listing, "apply_url", None))
    valid_source = validate_external_job_url(getattr(listing, "source_url", None))

    listing.apply_url = valid_apply or ""
    if valid_source:
        listing.listing_url = valid_source
    elif getattr(listing, "listing_url", None):
        listing.listing_url = validate_external_job_url(listing.listing_url)
    else:
        listing.listing_url = None
    return listing
