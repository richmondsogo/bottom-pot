"""Regression tests for Workstream 2: application links & result consistency."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from src.api.allowlist import ADMIN_JOB_FIELDS, USER_JOB_FIELDS, serialize_event_for_user
from src.core.models import JobEligibility, JobListing, ResultsBatch
from src.extraction.url_selection import (
    classify_job_url_kind,
    is_public_job_listing_url,
    sanitize_listing_urls,
    validate_external_job_url,
)


def _make_job(**overrides) -> JobListing:
    defaults = dict(
        id="job-link-1",
        provider="workable",
        data_source="api",
        title="Product Designer",
        company="Paystack",
        company_slug="paystack",
        location="Lagos, Nigeria",
        is_remote=False,
        scraped_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
        apply_url="https://apply.workable.com/paystack/j/ABC123/apply",
        source_url="https://apply.workable.com/paystack/j/ABC123",
        query_used="Product Designer",
        ats_source="workable",
    )
    defaults.update(overrides)
    return JobListing(**defaults)


def test_validate_external_job_url_accepts_public_urls_and_mailto():
    assert (
        validate_external_job_url("  https://jobs.lever.co/monzo/123/apply  ")
        == "https://jobs.lever.co/monzo/123/apply"
    )
    assert (
        validate_external_job_url("http://careers.example.com/roles/designer")
        == "http://careers.example.com/roles/designer"
    )
    assert (
        validate_external_job_url("mailto:jobs@example.com?subject=Designer")
        == "mailto:jobs@example.com?subject=Designer"
    )
    assert is_public_job_listing_url("https://www.jobberman.com/listings/product-designer-abc")


def test_validate_external_job_url_rejects_malformed_and_unsafe_urls():
    bad_urls = [
        None,
        "",
        "   ",
        "/jobs/123",
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "ftp://example.com/job",
        "https://user:pass@example.com/apply",
        "http://localhost:8000/jobs/1",
        "http://127.0.0.1/jobs/1",
        "http://169.254.169.254/latest/meta-data/",
        "https://10.0.0.5/apply",
        "https://boards-api.greenhouse.io/v1/boards/demo/jobs",
        "https://not-a-domain/job",
        "https://example.com/has space",
        "mailto:invalid-email",
    ]
    for bad in bad_urls:
        assert validate_external_job_url(bad) is None, f"Should reject {bad!r}"
        assert classify_job_url_kind(bad) == "none"


def test_classify_job_url_kind_distinguishes_apply_employer_and_board_links():
    assert (
        classify_job_url_kind("https://apply.workable.com/paystack/j/ABC123/apply")
        == "employer_apply"
    )
    assert (
        classify_job_url_kind("https://jobs.lever.co/monzo/123/apply")
        == "employer_apply"
    )
    assert (
        classify_job_url_kind("https://careers.example.org/jobs/product-designer")
        == "employer_listing"
    )
    assert (
        classify_job_url_kind("https://www.jobberman.com/listings/product-designer-123")
        == "job_board_listing"
    )
    assert (
        classify_job_url_kind("https://www.myjobmag.com/job/product-designer")
        == "job_board_listing"
    )
    assert (
        classify_job_url_kind("https://www.hotnigerianjobs.com/hotjobs/12345")
        == "job_board_listing"
    )
    assert classify_job_url_kind("mailto:talent@acme.io") == "mailto"


def test_sanitize_listing_urls_never_invents_links_or_promotes_evidence_url():
    job = _make_job(
        apply_url="javascript:void(0)",
        source_url="https://apply.workable.com/paystack/j/ABC123",
        eligibility=JobEligibility(
            evidence_url="https://example.com/handbook/remote-policy",
        ),
    )
    sanitized = sanitize_listing_urls(job)

    assert sanitized.apply_url == ""
    assert sanitized.listing_url == "https://apply.workable.com/paystack/j/ABC123"
    assert sanitized.apply_url != job.eligibility.evidence_url
    assert sanitized.listing_url != job.eligibility.evidence_url

    missing_both = _make_job(
        apply_url="not-a-valid-url",
        source_url="/relative/only",
        eligibility=JobEligibility(
            evidence_url="https://example.com/eligibility-proof",
        ),
    )
    sanitize_listing_urls(missing_both)
    assert missing_both.apply_url == ""
    assert missing_both.listing_url is None


def test_user_sse_allowlist_surfaces_listing_url_without_exposing_source_url():
    job = _make_job(
        apply_url="",
        source_url="https://www.jobberman.com/listings/product-designer-999",
    )
    sanitize_listing_urls(job)
    assert "listing_url" in USER_JOB_FIELDS
    assert "source_url" in ADMIN_JOB_FIELDS

    serialized = serialize_event_for_user(
        "results",
        ResultsBatch(batch=[job], total_so_far=1),
    )
    assert serialized is not None
    payload = json.loads(serialized)["batch"][0]
    assert payload["apply_url"] == ""
    assert payload["listing_url"] == "https://www.jobberman.com/listings/product-designer-999"
    assert "source_url" not in payload
