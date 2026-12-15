"""Tests for enrichment state machine, 48h batch reaper, 503 circuit breaker, $8/mo budget lock, and Neon retention."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from src.core.models import JobEligibility, JobListing
from src.core.settings import settings
from src.monitoring.eligibility_enricher import run_enrichment
from src.storage.company_board_registry import CompanyBoardRegistry
from src.storage.eligibility_budget import (
    BudgetExhaustedError,
    estimate_single_job_microusd,
    get_spend_summary,
    reap_expired_reservations,
    reconcile_budget,
    release_reservation,
    reserve_budget,
)
from src.storage.eligibility_state_machine import (
    FastLaneCircuitBreaker,
    build_bulk_lane_batches,
    classify_priority_tier,
    ensure_state_tables,
    get_job_state,
    mark_batch_submitted,
    reap_stale_batches,
    select_enrichment_lane,
    transition_job_state,
)
from src.storage.neon_retention import prune_neon_storage


def _job(
    jid: str,
    *,
    provider: str = "greenhouse",
    title: str = "Senior Backend Engineer",
    work_model: str | None = "remote",
    posted_at: datetime | None = None,
    desc: str | None = None,
) -> JobListing:
    body = desc or (
        "We build payment infrastructure for global teams. " * 4
        + "Candidates must reside in Nigeria or Kenya for this remote engineering role. "
        + "Full health benefits included."
    )
    return JobListing(
        id=jid,
        provider=provider,
        data_source="api",
        title=title,
        company="Paystack",
        location="Remote",
        work_model=work_model,
        description=body,
        posted_at=posted_at,
        apply_url=f"https://boards.greenhouse.io/paystack/jobs/{jid.split(':')[-1]}",
        source_url=f"https://boards.greenhouse.io/paystack/jobs/{jid.split(':')[-1]}",
        scraped_at=datetime.now(timezone.utc),
        query_used="backend",
        ats_source=provider,
        eligibility=JobEligibility(classification="unknown"),
    )


def test_state_machine_transitions_batch_chunking_and_48h_reaper():
    conn = sqlite3.connect(":memory:")
    ensure_state_tables(conn)
    now = 1_800_000_000.0

    transition_job_state(conn, "j1", "raw", content_hash="h1", now=now)
    transition_job_state(conn, "j1", "hydrated", content_hash="h1", now=now + 1)
    assert get_job_state(conn, "j1")["state"] == "hydrated"

    # Invalid jump raw -> published rejected
    transition_job_state(conn, "j2", "raw", content_hash="h2", now=now)
    with pytest.raises(ValueError):
        transition_job_state(conn, "j2", "published", content_hash="h2", now=now + 1)

    # Batch chunking bounds (250..500) and content_hash dedupe
    many = [(f"job-{i}", f"hash-{i % 600}") for i in range(700)]
    batches = build_bulk_lane_batches(many, max_batch_size=500)
    assert len(batches) == 2
    assert len(batches[0]) == 500
    assert len(batches[1]) == 100  # 600 unique hashes total -> 500 + 100

    # Mark batch submitted and verify 48h reaper resets unfinished batch back to hydrated
    mark_batch_submitted(conn, "batch-stale", ["j1"], submitted_at=now)
    assert get_job_state(conn, "j1")["state"] == "in_batch"

    # At +47h -> NOT reaped yet
    early = reap_stale_batches(conn, now=now + 47 * 3600)
    assert early["reaped_batches"] == 0
    assert get_job_state(conn, "j1")["state"] == "in_batch"

    # At +49h -> reaped back to hydrated with attempts incremented
    reaped = reap_stale_batches(conn, now=now + 49 * 3600)
    assert reaped["reaped_batches"] == 1
    assert reaped["reset_to_hydrated"] == 1
    row = get_job_state(conn, "j1")
    assert row["state"] == "hydrated"
    assert row["batch_id"] is None
    assert row["attempts"] == 1


def test_fast_lane_5_failure_503_circuit_breaker_and_priority_lane_routing():
    cb = FastLaneCircuitBreaker(failure_threshold=5)
    for _ in range(4):
        cb.record_503_failure()
        assert not cb.is_open
    cb.record_503_failure()
    assert cb.is_open

    cb.reset()
    assert not cb.is_open
    cb.record_503_failure()
    cb.record_success()
    assert cb.consecutive_failures == 0

    # Priority tiers: 1 (NG boards / remote tech) < 2 (global tech) < 3 (global non-tech)
    now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    ng_job = _job("jobberman:1", provider="jobberman", title="Accountant", work_model="onsite")
    remote_tech = _job("gh:1", provider="greenhouse", title="Senior Software Engineer", work_model="remote")
    onsite_tech = _job("gh:2", provider="greenhouse", title="Backend Engineer", work_model="onsite")
    global_nontech = _job("gh:3", provider="greenhouse", title="Office Facilities Coordinator", work_model="onsite")

    assert classify_priority_tier(ng_job) == 1
    assert classify_priority_tier(remote_tech) == 1
    assert classify_priority_tier(onsite_tech) == 2
    assert classify_priority_tier(global_nontech) == 3

    # Lane selection: <48h -> fast, >=48h -> bulk
    fresh_job = _job("gh:fresh", posted_at=now - timedelta(hours=12))
    old_job = _job("gh:old", posted_at=now - timedelta(days=5))
    assert select_enrichment_lane(fresh_job, now=now) == "fast"
    assert select_enrichment_lane(old_job, now=now) == "bulk"


def test_budget_lock_enforces_8_dollar_monthly_cap_and_26_cent_daily_throttle():
    conn = sqlite3.connect(":memory:")
    t0 = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc).timestamp()

    # Fast lane vs Bulk lane (50% discount)
    fast_est = estimate_single_job_microusd(input_chars=4000, max_output_tokens=1024, lane="fast")
    bulk_est = estimate_single_job_microusd(input_chars=4000, max_output_tokens=1024, lane="bulk")
    assert fast_est > 0
    assert bulk_est == pytest.approx(fast_est // 2, abs=1)

    # Reserve and reconcile $0.20 on Dec 14
    r1 = reserve_budget(conn, estimated_microusd=200_000, now=t0, monthly_cap_usd=8.0, daily_cap_usd=0.26)
    reconcile_budget(conn, r1, actual_microusd=200_000, input_tokens=1000, output_tokens=200, now=t0)

    # Another $0.10 on the same day exceeds $0.26/day throttle -> fail closed!
    with pytest.raises(BudgetExhaustedError, match="daily"):
        reserve_budget(conn, estimated_microusd=100_000, now=t0, monthly_cap_usd=8.0, daily_cap_usd=0.26)

    # Next day allows spending again until $8.00/month hard cap is hit
    r2 = reserve_budget(conn, estimated_microusd=7_750_000, now=t0 + 86400, monthly_cap_usd=8.0, daily_cap_usd=8.0)
    reconcile_budget(conn, r2, actual_microusd=7_750_000, input_tokens=50_000, output_tokens=10_000, now=t0 + 86400)

    # Monthly total is now $7.95 -> reserving $0.10 breaches $8.00/mo hard cap -> fail closed!
    with pytest.raises(BudgetExhaustedError, match="monthly"):
        reserve_budget(conn, estimated_microusd=100_000, now=t0 + 2 * 86400, monthly_cap_usd=8.0, daily_cap_usd=0.26)

    summary = get_spend_summary(conn, now=t0 + 2 * 86400)
    assert summary["month_spent_microusd"] == 7_950_000

    # Release and expired reservation reaping free locked funds
    r3 = reserve_budget(conn, estimated_microusd=40_000, now=t0 + 2 * 86400, monthly_cap_usd=8.0, daily_cap_usd=0.26, ttl_seconds=60)
    release_reservation(conn, r3, now=t0 + 2 * 86400)
    r4 = reserve_budget(conn, estimated_microusd=40_000, now=t0 + 2 * 86400, monthly_cap_usd=8.0, daily_cap_usd=0.26, ttl_seconds=60)
    reaped = reap_expired_reservations(conn, now=t0 + 2 * 86400 + 120)
    assert reaped == 1
    assert get_spend_summary(conn, now=t0 + 2 * 86400 + 120)["month_reserved_microusd"] == 0
    assert r4


def test_neon_retention_prunes_unseen_jobs_7d_and_rss_21d_without_touching_active_jobs(tmp_path):
    db_path = tmp_path / "retention.sqlite"
    registry = CompanyBoardRegistry(db_path=str(db_path))
    now = 1_800_000_000.0

    active_job = _job("gh:active")
    stale_closed = _job("gh:stale_closed")
    rss_old = _job("rss:old", provider="rss")
    assert registry.upsert_monitored_job(active_job)
    assert registry.upsert_monitored_job(stale_closed)
    assert registry.upsert_monitored_job(rss_old)

    with registry._get_connection() as conn:
        conn.execute(
            "UPDATE monitored_jobs SET status = 'inactive', last_checked_at = ? WHERE job_id = ?",
            (now - 10 * 86400, stale_closed.id),
        )
        conn.execute(
            "UPDATE monitored_jobs SET last_checked_at = ? WHERE job_id = ?",
            (now - 25 * 86400, rss_old.id),
        )
        conn.execute(
            "UPDATE monitored_jobs SET last_checked_at = ? WHERE job_id = ?",
            (now - 3600, active_job.id),
        )
        conn.commit()

        pruned = prune_neon_storage(conn, now=now, unseen_days=7, rss_ttl_days=21)
        assert pruned["pruned_unseen_jobs"] == 1
        assert pruned["pruned_rss_jobs"] == 1

    assert registry.get_monitored_job(active_job.id) is not None
    assert registry.get_monitored_job(stale_closed.id) is None
    assert registry.get_monitored_job(rss_old.id) is None


def test_run_enrichment_works_without_api_key_and_enforces_single_job_budget_and_503_breaker(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "enrich_e2e.sqlite"
    registry = CompanyBoardRegistry(db_path=str(db_path))
    j1 = _job("greenhouse:acme:101", posted_at=datetime.now(timezone.utc) - timedelta(hours=2))
    j2 = _job("greenhouse:acme:102", posted_at=datetime.now(timezone.utc) - timedelta(hours=3))
    assert registry.upsert_monitored_job(j1)
    assert registry.upsert_monitored_job(j2)

    # 1. Without API key: runs cleanly with 0 LLM calls and no errors
    monkeypatch.setattr(settings, "gemini_api_key", "")
    stats_no_key = asyncio.run(run_enrichment(registry))
    assert stats_no_key["llm_calls"] == 0
    assert stats_no_key["candidates"] == 2
    assert stats_no_key["budget_exhausted"] is False

    # 2. With fake API key + mocked single-job Gemini response: deduplicates identical hashes ($0 second hit!)
    monkeypatch.setattr(settings, "gemini_api_key", "fake-test-key")
    calls = {"count": 0}

    def fake_handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        body = json.loads(request.content.decode("utf-8"))
        assert body["generationConfig"]["thinkingConfig"] in (
            {"thinkingLevel": "minimal"},
            {"thinkingBudget": 0},
        )
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "category": "software",
                                            "seniority": "senior",
                                            "work_model": "remote",
                                            "onsite_days_per_week": None,
                                            "employment_type": "full_time",
                                            "physical_country_code": None,
                                            "allowed_country_codes": ["NG", "KE"],
                                            "excluded_country_codes": [],
                                            "allowed_regions": [],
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
                                            "evidence_quotes": {
                                                "eligibility": "Candidates must reside in Nigeria or Kenya for this remote engineering role."
                                            },
                                            "confidence": "high",
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 350,
                    "candidatesTokenCount": 110,
                    "thoughtsTokenCount": 0,
                },
            },
        )

    transport = httpx.MockTransport(fake_handler)
    stats = asyncio.run(run_enrichment(registry, http_transport=transport))
    assert calls["count"] == 1  # j1 and j2 have identical content_hash -> 1 LLM call, 2 jobs updated!
    assert stats["llm_calls"] == 1
    assert stats["jobs_updated"] == 2
    assert stats["resolved"] == 1
    assert stats["month_spent_usd"] > 0
    updated_j1 = registry.get_monitored_job(j1.id)
    assert updated_j1 is not None and updated_j1.eligibility is not None
    assert updated_j1.eligibility.allowed_country_codes == ["KE", "NG"]
    assert time.time() > 0


def test_run_enrichment_trips_5_failure_503_circuit_breaker_and_releases_budget(
    monkeypatch, tmp_path
):
    db_path = tmp_path / "enrich_503.sqlite"
    registry = CompanyBoardRegistry(db_path=str(db_path))
    for i in range(7):
        assert registry.upsert_monitored_job(
            _job(
                f"greenhouse:acme:{200 + i}",
                posted_at=datetime.now(timezone.utc) - timedelta(hours=1),
                desc=f"Unique engineering role #{i} " * 25 + "Must live in Germany.",
            )
        )

    monkeypatch.setattr(settings, "gemini_api_key", "fake-test-key")
    attempts = {"count": 0}

    def always_503(_request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(503, text="Service Unavailable")

    stats = asyncio.run(run_enrichment(registry, http_transport=httpx.MockTransport(always_503)))
    assert attempts["count"] == 5  # Halts on 5th consecutive 503 instead of hammering remaining jobs
    assert stats["circuit_open"] is True
    assert stats["llm_calls"] == 0
    assert stats["month_spent_usd"] == 0.0

