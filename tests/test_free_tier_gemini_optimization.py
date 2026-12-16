"""Offline unit tests for Free Tier Gemini optimization (priority SQL, model fallback rotation, pacing)."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from src.core.models import JobEligibility, JobListing
from src.core.settings import settings
from src.monitoring.eligibility_enricher import _prepare_and_load_candidates, run_enrichment
from src.storage.company_board_registry import CompanyBoardRegistry


def _make_job(
    jid: str,
    *,
    provider: str = "greenhouse",
    work_model: str = "remote",
    location: str = "Remote",
    company: str = "Acme",
    title: str = "Backend Engineer",
    desc_tag: str = "unique",
) -> JobListing:
    return JobListing(
        id=jid,
        provider=provider,
        data_source="api",
        title=title,
        company=company,
        location=location,
        work_model=work_model,
        description=(
            f"[{desc_tag}] Full role description for {title} at {company}. "
            "Candidates may work from Nigeria, Kenya, or anywhere in Africa. " * 4
        ),
        apply_url=f"https://boards.greenhouse.io/acme/jobs/{jid}",
        source_url=f"https://boards.greenhouse.io/acme/jobs/{jid}",
        query_used="engineer",
        ats_source=provider,
        scraped_at=datetime.now(timezone.utc),
        eligibility=JobEligibility(classification="unknown"),
    )


def _mock_gemini_ok(quote: str) -> dict:
    return {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps(
                                {
                                    "category": "software",
                                    "seniority": "mid",
                                    "work_model": "remote",
                                    "onsite_days_per_week": None,
                                    "employment_type": "full_time",
                                    "physical_country_code": None,
                                    "allowed_country_codes": ["NG", "KE"],
                                    "excluded_country_codes": [],
                                    "allowed_regions": ["Africa"],
                                    "is_global_remote": False,
                                    "visa_sponsorship": "unknown",
                                    "citizenship_required_codes": [],
                                    "work_auth_required_codes": [],
                                    "security_clearance_required": None,
                                    "relocation_assistance": None,
                                    "languages_required": ["en"],
                                    "timezone_requirements": None,
                                    "closing_date": None,
                                    "salary": None,
                                    "is_spam_or_multi_job_digest": False,
                                    "evidence_quotes": {"eligibility": quote},
                                    "confidence": "high",
                                }
                            )
                        }
                    ]
                }
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 320,
            "candidatesTokenCount": 140,
            "thoughtsTokenCount": 0,
        },
    }


def test_priority_sql_orders_nigerian_and_remote_before_newer_onsite_jobs(tmp_path: Path) -> None:
    reg = CompanyBoardRegistry(db_path=str(tmp_path / "prio.sqlite"))
    ng_job = _make_job("ng-1", provider="myjobmag", work_model="onsite", location="Lagos, Nigeria", desc_tag="ng1")
    remote_job = _make_job("rem-1", provider="greenhouse", work_model="remote", location="Remote", desc_tag="rem1")
    onsite_us = _make_job("us-1", provider="greenhouse", work_model="onsite", location="Austin, TX", desc_tag="us1")

    assert reg.upsert_monitored_job(ng_job)
    assert reg.upsert_monitored_job(remote_job)
    assert reg.upsert_monitored_job(onsite_us)

    # Make onsite_us artificially NEWER than ng_job and remote_job
    now = time.time()
    with reg._get_connection() as conn:
        conn.execute("UPDATE monitored_jobs SET first_discovered_at = ? WHERE job_id = ?", (now - 1000, "ng-1"))
        conn.execute("UPDATE monitored_jobs SET first_discovered_at = ? WHERE job_id = ?", (now - 500, "rem-1"))
        conn.execute("UPDATE monitored_jobs SET first_discovered_at = ? WHERE job_id = ?", (now, "us-1"))
        conn.commit()

    candidates, _, _, _ = _prepare_and_load_candidates(reg, limit=10)
    ids = [jid for jid, _ in candidates]
    assert ids.index("ng-1") < ids.index("rem-1") < ids.index("us-1")


def test_free_tier_rotates_to_fallback_model_on_429_and_completes_run(tmp_path: Path, monkeypatch) -> None:
    reg = CompanyBoardRegistry(db_path=str(tmp_path / "free_rot.sqlite"))
    j1 = _make_job("job-1", desc_tag="one")
    j2 = _make_job("job-2", desc_tag="two")
    assert reg.upsert_monitored_job(j1)
    assert reg.upsert_monitored_job(j2)

    monkeypatch.setattr(settings, "gemini_api_key", "fake-free-key")
    monkeypatch.setattr(settings, "gemini_model", "gemini-3.5-flash-lite")
    monkeypatch.setattr(settings, "gemini_fallback_models", "gemini-3.1-flash-lite")
    monkeypatch.setattr(settings, "gemini_free_tier_mode", True)

    seen_models: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        body = json.loads(req.content.decode("utf-8"))
        if "gemini-3.5-flash-lite" in url:
            seen_models.append("gemini-3.5-flash-lite")
            assert body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "minimal"}
            # Primary model hits free-tier 429
            return httpx.Response(429, json={"error": {"code": 429, "message": "quota"}})
        if "gemini-3.1-flash-lite" in url:
            seen_models.append("gemini-3.1-flash-lite")
            assert body["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}
            return httpx.Response(
                200,
                json=_mock_gemini_ok("Candidates may work from Nigeria, Kenya, or anywhere in Africa."),
            )
        return httpx.Response(404)

    stats = asyncio.run(run_enrichment(reg, http_transport=httpx.MockTransport(handler)))
    assert stats["free_tier_mode"] is True
    assert stats["rate_limited"] is False
    assert stats["llm_calls"] == 2
    assert stats["models_used"] == {"gemini-3.1-flash-lite": 2}
    # Primary was tried once, hit 429, and remaining calls rotated straight to 3.1-flash-lite
    assert seen_models == ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.1-flash-lite"]


def test_free_tier_stops_cleanly_when_all_models_429(tmp_path: Path, monkeypatch) -> None:
    reg = CompanyBoardRegistry(db_path=str(tmp_path / "all_429.sqlite"))
    assert reg.upsert_monitored_job(_make_job("job-a", desc_tag="aaa"))

    monkeypatch.setattr(settings, "gemini_api_key", "fake-free-key")
    monkeypatch.setattr(settings, "gemini_model", "gemini-3.5-flash-lite")
    monkeypatch.setattr(settings, "gemini_fallback_models", "gemini-3.1-flash-lite")
    monkeypatch.setattr(settings, "gemini_free_tier_mode", True)

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"code": 429}})

    stats = asyncio.run(run_enrichment(reg, http_transport=httpx.MockTransport(handler)))
    assert stats["rate_limited"] is True
    assert stats["llm_calls"] == 0
