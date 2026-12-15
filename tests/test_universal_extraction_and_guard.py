"""Tests for deterministic Python ($0) helpers, single-job LLM schema, and Quote + Negation Guard."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from src.core.models import JobEligibility, JobListing
from src.extraction.llm_eligibility import (
    SINGLE_JOB_RESPONSE_SCHEMA,
    ThinkingBudgetViolationError,
    annualize_salary_to_usd,
    apply_single_job_facts,
    build_single_job_request_body,
    canonical_display_dedupe_key,
    content_hash_for_job,
    evaluate_applicant,
    parse_gemini_single_job_response,
    passes_hard_publish_gate,
    strip_eeo_boilerplate,
    verify_answer,
    verify_single_job_extraction,
)


def _make_job(**overrides) -> JobListing:
    base = dict(
        id="greenhouse:acme:42",
        provider="greenhouse",
        data_source="api",
        title="Senior Backend Engineer",
        company="Acme Corp",
        company_domain="acme.com",
        location="Remote",
        work_model="remote",
        salary=None,
        description=(
            "We are building distributed financial tools across Africa and Europe. " * 3
            + "This role is open to applicants anywhere in the world and offers full visa sponsorship. "
            + "Equal Opportunity Employer: we consider all qualified applicants without regard to race, "
            + "color, religion, sex, sexual orientation, gender identity, or national origin."
        ),
        apply_url="https://boards.greenhouse.io/acme/jobs/42?utm_source=linkedin",
        source_url="https://boards.greenhouse.io/acme/jobs/42",
        scraped_at=datetime.now(timezone.utc),
        query_used="backend",
        ats_source="greenhouse",
        eligibility=JobEligibility(classification="unknown"),
    )
    base.update(overrides)
    return JobListing(**base)


def test_deterministic_content_hash_eeo_strip_dedupe_key_and_salary_annualization():
    job = _make_job()
    stripped = strip_eeo_boilerplate(job.description or "")
    assert "Equal Opportunity Employer" not in stripped
    assert "distributed financial tools" in stripped

    h1 = content_hash_for_job(job, prompt_version="v2", model="gemini-3.5-flash-lite")
    h2 = content_hash_for_job(job, prompt_version="v2", model="gemini-3.5-flash-lite")
    h_diff_model = content_hash_for_job(job, prompt_version="v2", model="gemini-2.5-flash-lite")
    assert len(h1) == 64
    assert h1 == h2
    assert h1 != h_diff_model

    key = canonical_display_dedupe_key(job)
    assert "utm_source" not in key
    assert "acme" in key

    # Salary annualization to USD
    assert annualize_salary_to_usd(100_000, 140_000, "USD", "year") == pytest.approx(120_000.0)
    assert annualize_salary_to_usd(50, 50, "USD", "hour") == pytest.approx(104_000.0)
    assert annualize_salary_to_usd(5_000, 7_000, "USD", "month") == pytest.approx(72_000.0)
    assert annualize_salary_to_usd(None, None, "USD", "year") is None


def test_single_job_schema_and_thinking_budget_zero_enforcement():
    assert SINGLE_JOB_RESPONSE_SCHEMA["type"] == "OBJECT"
    props = SINGLE_JOB_RESPONSE_SCHEMA["properties"]
    for field in (
        "category",
        "seniority",
        "work_model",
        "onsite_days_per_week",
        "employment_type",
        "physical_country_code",
        "allowed_country_codes",
        "excluded_country_codes",
        "allowed_regions",
        "is_global_remote",
        "visa_sponsorship",
        "citizenship_required_codes",
        "work_auth_required_codes",
        "security_clearance_required",
        "relocation_assistance",
        "languages_required",
        "timezone_requirements",
        "closing_date",
        "salary",
        "is_spam_or_multi_job_digest",
        "evidence_quotes",
        "confidence",
    ):
        assert field in props, f"Missing schema field {field}"

    job = _make_job()
    req_body = build_single_job_request_body(job)
    assert req_body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "minimal"}
    req_body_25 = build_single_job_request_body(job, model="gemini-2.5-flash-lite")
    assert req_body_25["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}
    assert req_body["generationConfig"]["responseSchema"] == SINGLE_JOB_RESPONSE_SCHEMA
    assert "Equal Opportunity Employer" not in req_body["contents"][0]["parts"][0]["text"]

    # thoughtsTokenCount == 0 passes
    good_payload = {
        "candidates": [{"content": {"parts": [{"text": '{"category":"software","confidence":"high"}'}]}}],
        "usageMetadata": {
            "promptTokenCount": 420,
            "candidatesTokenCount": 95,
            "thoughtsTokenCount": 0,
        },
    }
    parsed, usage = parse_gemini_single_job_response(good_payload)
    assert parsed["category"] == "software"
    assert usage["thoughtsTokenCount"] == 0
    assert usage["promptTokenCount"] == 420

    # thoughtsTokenCount > 0 MUST fail hard
    bad_payload = {
        "candidates": [{"content": {"parts": [{"text": '{"category":"software"}'}]}}],
        "usageMetadata": {
            "promptTokenCount": 420,
            "candidatesTokenCount": 95,
            "thoughtsTokenCount": 128,
        },
    }
    with pytest.raises(ThinkingBudgetViolationError):
        parse_gemini_single_job_response(bad_payload)


def test_quote_and_60_char_preceding_negation_guard_flips_false_positives_to_unknown():
    negated_desc = (
        "We are building cloud tools for global teams. " * 4
        + "Please note that we do not offer visa sponsorship for this role. "
        + "Unfortunately we are unable to hire anywhere in the world; candidates must reside in Germany."
    )
    job = _make_job(description=negated_desc)

    # Cherry-picked positive quotes whose preceding 60 chars contain negation MUST flip to unknown
    raw = {
        "category": "software",
        "seniority": "senior",
        "work_model": "remote",
        "onsite_days_per_week": None,
        "employment_type": "full_time",
        "physical_country_code": "DE",
        "allowed_country_codes": ["DE"],
        "excluded_country_codes": [],
        "allowed_regions": [],
        "is_global_remote": True,
        "visa_sponsorship": "available",
        "citizenship_required_codes": [],
        "work_auth_required_codes": [],
        "security_clearance_required": False,
        "relocation_assistance": None,
        "languages_required": ["en"],
        "timezone_requirements": None,
        "closing_date": None,
        "salary": None,
        "is_spam_or_multi_job_digest": False,
        "evidence_quotes": {
            "eligibility": "hire anywhere in the world",
            "visa_sponsorship": "visa sponsorship for this role",
        },
        "confidence": "high",
    }
    verified = verify_single_job_extraction(raw, job)
    assert verified["is_global_remote"] is None
    assert verified["visa_sponsorship"] == "unknown"

    # Legacy verify_answer also blocks cherry-picked negated worldwide quote
    legacy_raw = {
        "scope": "worldwide",
        "countries": [],
        "regions": [],
        "excluded_countries": [],
        "evidence": "hire anywhere in the world",
        "confidence": "high",
    }
    assert verify_answer(legacy_raw, job) == {"scope": "unstated"}


def test_native_ground_truth_salary_never_overwritten_and_hard_publish_gate():
    # Native salary exists -> LLM salary ignored
    job_with_salary = _make_job(salary="$130,000 - $160,000 / year")
    raw = {
        "category": "software",
        "seniority": "senior",
        "work_model": "remote",
        "onsite_days_per_week": None,
        "employment_type": "full_time",
        "physical_country_code": None,
        "allowed_country_codes": [],
        "excluded_country_codes": [],
        "allowed_regions": [],
        "is_global_remote": True,
        "visa_sponsorship": "available",
        "citizenship_required_codes": [],
        "work_auth_required_codes": [],
        "security_clearance_required": None,
        "relocation_assistance": None,
        "languages_required": ["en"],
        "timezone_requirements": None,
        "closing_date": "2027-01-15",
        "salary": {"min": 90000, "max": 110000, "currency": "USD", "period": "year"},
        "is_spam_or_multi_job_digest": False,
        "evidence_quotes": {
            "eligibility": "open to applicants anywhere in the world",
            "visa_sponsorship": "offers full visa sponsorship",
            "salary": "90000 - 110000",
        },
        "confidence": "high",
    }
    verified = verify_single_job_extraction(raw, job_with_salary)
    assert verified["salary"] is None  # native salary is ground truth
    assert verified["is_global_remote"] is True
    assert verified["visa_sponsorship"] == "available"

    elig = apply_single_job_facts(job_with_salary, verified, content_hash_for_job(job_with_salary))
    assert elig.classification == "worldwide"
    assert evaluate_applicant(elig, "NG", work_model="remote").status == "eligible"

    # Hard publish gate rejects spam, unknown company, and expired closing_date
    ok, reason = passes_hard_publish_gate(job_with_salary, verified, today=date(2026, 12, 14))
    assert ok and reason is None

    ok_spam, reason_spam = passes_hard_publish_gate(
        job_with_salary, {**verified, "is_spam_or_multi_job_digest": True}, today=date(2026, 12, 14)
    )
    assert not ok_spam and reason_spam == "spam_or_digest"

    ok_exp, reason_exp = passes_hard_publish_gate(
        job_with_salary, {**verified, "closing_date": "2026-01-01"}, today=date(2026, 12, 14)
    )
    assert not ok_exp and reason_exp == "expired"

    unknown_co = _make_job(company="Unknown Company")
    ok_co, reason_co = passes_hard_publish_gate(unknown_co, verified, today=date(2026, 12, 14))
    assert not ok_co and reason_co == "missing_company"
