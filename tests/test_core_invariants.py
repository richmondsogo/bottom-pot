"""High-signal unit tests for security boundaries and core extraction invariants."""

from __future__ import annotations

from src.api.seo_pages import sanitize_untrusted_html
from src.extraction.eligibility_extractor import (
    evaluate_eligibility_for_country,
    extract_eligibility,
)
from src.extraction.salary_parser import parse_text_salary
from src.extraction.url_normalizer import normalize_job_url
from src.safety.url_safety import is_safe_public_https_url


def test_ssrf_url_guard_blocks_internal_and_non_https_targets() -> None:
    assert is_safe_public_https_url("http://boards.greenhouse.io/acme/jobs/1") is False
    assert is_safe_public_https_url("https://127.0.0.1/admin") is False
    assert is_safe_public_https_url("https://169.254.169.254/latest/meta-data/") is False
    assert is_safe_public_https_url("https://10.0.0.5/internal") is False
    assert is_safe_public_https_url("https://localhost:8000/health") is False
    assert is_safe_public_https_url("javascript:alert(1)") is False


def test_eligibility_unknown_beats_wrong_and_country_rules() -> None:
    # Plain "Remote" without global claim stays unknown — never guessed as worldwide
    plain_remote = extract_eligibility(
        location="Remote", work_model="remote", description="Build web apps.", provider="greenhouse"
    )
    assert plain_remote.classification == "unknown"
    assert evaluate_eligibility_for_country(plain_remote, "NG", work_model="remote").status == "unknown"

    # Explicit US-only residence restriction blocks NG and allows US
    us_only = extract_eligibility(
        location="Remote - United States",
        work_model="remote",
        description="Candidates must reside in the United States and be authorized to work in the US.",
        provider="greenhouse",
    )
    assert evaluate_eligibility_for_country(us_only, "US", work_model="remote").status == "eligible"
    assert evaluate_eligibility_for_country(us_only, "NG", work_model="remote").status == "restricted"

    # Explicit work-from-anywhere allows NG
    worldwide = extract_eligibility(
        location="Remote (Global)",
        work_model="remote",
        description="Work from anywhere in the world. This role is open worldwide.",
        provider="greenhouse",
    )
    assert evaluate_eligibility_for_country(worldwide, "NG", work_model="remote").status == "eligible"


def test_xss_sanitization_salary_and_url_normalization() -> None:
    cleaned = sanitize_untrusted_html(
        '<p>Hello</p><script>alert(1)</script><a href="javascript:evil()" onclick="steal()">Click</a>'
    )
    assert "<script" not in cleaned.lower()
    assert "javascript:" not in cleaned.lower()
    assert "onclick=" not in cleaned.lower()
    assert "Hello" in cleaned

    parsed = parse_text_salary("$120,000 - $150,000 per year")
    assert parsed is not None
    assert parsed.currency == "USD"
    assert parsed.minimum == 120000
    assert parsed.maximum == 150000

    norm = normalize_job_url("https://boards.greenhouse.io/acme/jobs/123?utm_source=x&gh_src=abc")
    assert norm is not None
    assert "utm_source" not in norm
