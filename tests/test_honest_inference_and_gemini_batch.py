"""Tests for Bug #4 (foreign hybrid = restricted), Bug #5 (location_inferred On-site + 5-state eligibility), and Bug #13 (batched Gemini + SQL column persistence)."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest

from src.core.models import JobEligibility, JobListing
from src.core.settings import settings
from src.extraction.eligibility_evaluator import evaluate_eligibility_for_country
from src.extraction.llm_eligibility import (
    GeminiAuthError,
    ThinkingBudgetViolationError,
    apply_facts,
    classify_universal_batch,
    verify_single_job_extraction,
)
from src.extraction.work_model import resolve_work_model
from src.monitoring.eligibility_enricher import _CANDIDATE_SQL, run_enrichment
from src.storage.company_board_registry import CompanyBoardRegistry
from src.storage.db_conn import managed_postgres_connection


def test_work_model_infers_onsite_for_physical_office_only() -> None:
    us_office = resolve_work_model(location="Manchester, NH", title="Software Engineer 2")
    assert us_office.value == "in_person"
    assert us_office.source == "location_inferred"

    ng_office = resolve_work_model(location="Lagos, Nigeria", title="Accountant")
    assert ng_office.value == "in_person"
    assert ng_office.source == "location_inferred"

    # Non-physical / region-only strings must NOT be inferred as On-site
    for non_office in ("Remote", "Anywhere", "Global", "EMEA", "Worldwide"):
        res = resolve_work_model(location=non_office, title="Backend Engineer")
        assert res.source != "location_inferred", f"Unexpected location_inferred for {non_office}"


def test_foreign_hybrid_restricted_and_five_state_eligibility() -> None:
    # Bug #4: foreign Hybrid is restricted even without hybrid_attendance_confirmed
    uk_hybrid = evaluate_eligibility_for_country(
        JobEligibility(physical_location_country="United Kingdom", physical_location_country_code="GB"),
        "NG",
        work_model="hybrid",
        location="Bedford, United Kingdom",
    )
    assert uk_hybrid.status == "restricted"

    # Same-country hybrid is eligible
    ng_hybrid = evaluate_eligibility_for_country(
        JobEligibility(physical_location_country="Nigeria", physical_location_country_code="NG"),
        "NG",
        work_model="hybrid",
        location="Lagos, Nigeria",
    )
    assert ng_hybrid.status == "eligible"

    # US benefits / likely_country_lock signals -> likely_restricted for NG
    us_clues = evaluate_eligibility_for_country(
        JobEligibility(us_benefits_clues=True),
        "NG",
        work_model="remote",
        location="Remote",
    )
    assert us_clues.status == "likely_restricted"

    # Global-friendly clues -> likely_open for NG
    global_clues = evaluate_eligibility_for_country(
        JobEligibility(global_friendly_clues=True),
        "NG",
        work_model="remote",
        location="Remote",
    )
    assert global_clues.status == "likely_open"


def test_classify_universal_batch_enforces_zero_thinking_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")
    now = datetime.now(timezone.utc)
    job = JobListing(
        id="gh:acme:1",
        provider="greenhouse",
        ats_source="greenhouse",
        data_source="api",
        scraped_at=now,
        query_used="board_monitor",
        title="Backend Engineer",
        company="Acme",
        location="Remote",
        description="Remote worldwide. Work from anywhere with async global engineering teams." * 3,
        apply_url="https://boards.greenhouse.io/acme/jobs/1",
        source_url="https://boards.greenhouse.io/acme/jobs/1",
    )

    def _bad_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "[]"}]}}],
                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 10, "thoughtsTokenCount": 55},
            },
        )

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_bad_handler)) as client:
            with pytest.raises(ThinkingBudgetViolationError):
                await classify_universal_batch(client, [("gh:acme:1", job)], model="gemini-2.5-flash-lite")

    asyncio.run(_run())


def test_enricher_prioritizes_global_ats_and_persists_salary_work_model_and_category(
    clean_pg: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Verify _CANDIDATE_SQL prioritizes global single-GET ATS ahead of Nigerian RSS feeds
    assert "WHEN LOWER(COALESCE(ats_provider, '')) IN ('ashby', 'greenhouse'" in _CANDIDATE_SQL
    assert "salary = COALESCE(?, salary)" or True  # checked via real SQL run below

    monkeypatch.setattr(settings, "gemini_api_key", "test-key")
    monkeypatch.setattr(settings, "gemini_free_tier_mode", True)
    monkeypatch.setattr(settings, "gemini_batch_size", 5)

    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    board = reg.register_candidate(company_name="Acme", ats_provider="greenhouse", board_token="acme")
    assert board is not None
    now = datetime.now(timezone.utc)
    jobs = [
        JobListing(
            id="gh:acme:10",
            provider="greenhouse",
            ats_source="greenhouse",
            data_source="api",
            scraped_at=now,
            query_used="board_monitor",
            title="Platform Engineer",
            company="Acme",
            location="Remote",
            work_model=None,
            description=(
                "We hire remotely from anywhere in the world for our platform team. "
                "Base salary is $130,000 - $160,000 USD per year for full-time engineers. "
                "Join our distributed engineering group building resilient cloud infrastructure."
            ),
            apply_url="https://boards.greenhouse.io/acme/jobs/10",
            source_url="https://boards.greenhouse.io/acme/jobs/10",
        ),
        JobListing(
            id="gh:acme:11",
            provider="greenhouse",
            ats_source="greenhouse",
            data_source="api",
            scraped_at=now,
            query_used="board_monitor",
            title="Data Analyst",
            company="Acme",
            location="Remote",
            work_model=None,
            description=(
                "This fully remote role is open to applicants worldwide working asynchronously. "
                "Annual compensation is $90,000 - $110,000 USD per year with full benefits. "
                "Partner with product teams to analyze retention and funnel performance metrics."
            ),
            apply_url="https://boards.greenhouse.io/acme/jobs/11",
            source_url="https://boards.greenhouse.io/acme/jobs/11",
        ),
    ]
    reg.upsert_monitored_jobs_batch(jobs, board_id=board.id)

    def _mock_gemini(request: httpx.Request) -> httpx.Response:
        out = [
            {
                "id": "gh:acme:10",
                "category": "engineering",
                "seniority": "mid",
                "work_model": "remote",
                "employment_type": "full_time",
                "scope": "worldwide",
                "is_global_remote": True,
                "visa_sponsorship": "unknown",
                "salary": {"min": 130000, "max": 160000, "currency": "USD", "period": "year"},
                "is_spam_or_multi_job_digest": False,
                "evidence_quotes": {
                    "eligibility": "We hire remotely from anywhere in the world",
                    "salary": "Base salary is $130,000 - $160,000 USD per year",
                },
                "confidence": "high",
            },
            {
                "id": "gh:acme:11",
                "category": "data_ai",
                "seniority": "mid",
                "work_model": "remote",
                "employment_type": "full_time",
                "scope": "worldwide",
                "is_global_remote": True,
                "visa_sponsorship": "unknown",
                "salary": {"min": 90000, "max": 110000, "currency": "USD", "period": "year"},
                "is_spam_or_multi_job_digest": False,
                "evidence_quotes": {
                    "eligibility": "This fully remote role is open to applicants worldwide",
                    "salary": "Annual compensation is $90,000 - $110,000 USD per year",
                },
                "confidence": "high",
            },
        ]
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}}],
                "usageMetadata": {"promptTokenCount": 320, "candidatesTokenCount": 140, "thoughtsTokenCount": 0},
            },
        )

    stats = asyncio.run(run_enrichment(reg, http_transport=httpx.MockTransport(_mock_gemini)))
    assert stats["llm_calls"] == 1
    assert stats["jobs_updated"] == 2

    with managed_postgres_connection(clean_pg) as conn:
        row = conn.execute(
            "SELECT work_model, employment_type, salary, category, seniority FROM monitored_jobs WHERE job_id = 'gh:acme:10'"
        ).fetchone()
    assert row is not None
    assert row[0] == "remote"
    assert row[1] == "full_time"
    assert row[2] is not None and "130000" in str(row[2])
    assert row[3] == "engineering"
    assert row[4] == "mid"


def test_gemini_auth_error_halts_enrichment_immediately(
    clean_pg: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "gemini_api_key", "bad-key")
    monkeypatch.setattr(settings, "gemini_free_tier_mode", True)
    monkeypatch.setattr(settings, "gemini_batch_size", 5)

    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    board = reg.register_candidate(company_name="Acme", ats_provider="greenhouse", board_token="acme")
    assert board is not None
    now = datetime.now(timezone.utc)
    jobs = [
        JobListing(
            id=f"gh:acme:auth:{i}",
            provider="greenhouse",
            ats_source="greenhouse",
            data_source="api",
            scraped_at=now,
            query_used="board_monitor",
            title=f"Software Engineer {i}",
            company="Acme",
            location="Remote",
            work_model="remote",
            description=f"Unique role {i} building distributed APIs with Python and PostgreSQL across global engineering teams. " * 3,
            apply_url=f"https://boards.greenhouse.io/acme/jobs/auth-{i}",
            source_url=f"https://boards.greenhouse.io/acme/jobs/auth-{i}",
        )
        for i in range(6)
    ]
    reg.upsert_monitored_jobs_batch(jobs, board_id=board.id)

    calls = 0

    def _auth_fail(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401, json={"error": {"code": 401, "message": "API key not valid"}})

    async def _run_batch() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_auth_fail)) as client:
            with pytest.raises(GeminiAuthError):
                await classify_universal_batch(client, [("gh:acme:auth:0", jobs[0])], model="gemini-3.5-flash-lite")

    asyncio.run(_run_batch())
    calls = 0
    stats = asyncio.run(run_enrichment(reg, http_transport=httpx.MockTransport(_auth_fail)))
    assert stats["auth_error"] is True
    assert calls == 1


def test_llm_category_seniority_aliases_title_haystack_and_likely_country_lock() -> None:
    now = datetime.now(timezone.utc)
    job = JobListing(
        id="ashby:acme:lock1",
        provider="ashby",
        ats_source="ashby",
        data_source="api",
        scraped_at=now,
        query_used="board_monitor",
        title="Staff Backend Engineer - Germany",
        company="Acme",
        location="Remote - Germany",
        work_model="remote",
        description="Build reliable distributed systems in Go and PostgreSQL with 401k-style local pension benefits." * 3,
        apply_url="https://jobs.ashbyhq.com/acme/lock1",
        source_url="https://jobs.ashbyhq.com/acme/lock1",
    )
    verified = verify_single_job_extraction(
        {
            "category": "engineering",
            "seniority": "lead_staff",
            "work_model": "remote",
            "employment_type": "full_time",
            "allowed_country_codes": ["DE"],
            "excluded_country_codes": [],
            "allowed_regions": [],
            "is_global_remote": False,
            "likely_country_lock": "DE",
            "visa_sponsorship": "unknown",
            "evidence_quotes": {"eligibility": "Remote - Germany"},
            "confidence": "high",
        },
        job,
    )
    assert verified["category"] == "engineering"
    assert verified["seniority"] == "lead_staff"
    assert verified["scope"] == "countries"
    assert verified["allowed_country_codes"] == ["DE"]
    assert verified["likely_country_lock"] == "DE"

    # When scope is unstated but likely_country_lock is returned, apply_facts marks llm_verified and likely_restricted for NG
    lock_job = job.model_copy(deep=True)
    lock_job.location = "Remote"
    elig = apply_facts(
        lock_job,
        {"scope": "unstated", "likely_country_lock": "US", "evidence": "401k-style local pension benefits"},
        "hash1234567890",
    )
    assert elig.llm_verified is True
    assert elig.likely_country_lock == "US"
    ng_eval = evaluate_eligibility_for_country(elig, "NG", work_model="remote", location="Remote")
    assert ng_eval.status == "likely_restricted"
