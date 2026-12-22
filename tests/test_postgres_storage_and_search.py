"""Real PostgreSQL storage, FTS search, moderation preservation, budget, and lease tests."""

from __future__ import annotations

from datetime import datetime, timezone

from src.core.models import JobEligibility, JobListing
from src.storage.cache_store import CacheStore
from src.storage.companies_store import set_company_blocked
from src.storage.company_board_registry import CompanyBoardRegistry
from src.storage.db_conn import managed_postgres_connection
from src.storage.subscriptions import delete_subscription, save_subscription


def _make_job(
    job_id: str,
    title: str,
    company: str = "Acme Corp",
    company_slug: str = "acme",
    provider: str = "greenhouse",
    location: str = "Remote - Worldwide",
    work_model: str = "remote",
    description: str = "Build distributed backend systems in Python and PostgreSQL across global teams." * 3,
    eligibility: JobEligibility | None = None,
) -> JobListing:
    return JobListing(
        id=job_id,
        provider=provider,
        ats_source=provider,
        data_source="api",
        scraped_at=datetime.now(timezone.utc),
        query_used="board_monitor",
        title=title,
        company=company,
        company_slug=company_slug,
        location=location,
        work_model=work_model,
        description=description,
        posted_at=datetime.now(timezone.utc),
        apply_url=f"https://boards.greenhouse.io/{company_slug}/jobs/{job_id.split(':')[-1]}",
        source_url=f"https://boards.greenhouse.io/{company_slug}/jobs/{job_id.split(':')[-1]}",
        eligibility=eligibility,
    )


def test_board_lifecycle_and_due_scheduling(clean_pg: str) -> None:
    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    board = reg.register_candidate(
        company_name="Acme Corp",
        ats_provider="greenhouse",
        board_token="acme",
        discovery_source="curated",
    )
    assert board is not None
    assert board.monitoring_capability == "supported"

    due = reg.get_due_monitoring_boards(limit=10)
    assert any(b.id == board.id for b in due)

    reg.record_check_success(board.id, active_job_count=3, interval_seconds=3600)
    updated = reg.get_board("greenhouse", "acme")
    assert updated is not None
    assert updated.verification_status == "verified"
    assert updated.active_job_count == 3
    assert updated.failure_count == 0
    assert not any(b.id == board.id for b in reg.get_due_monitoring_boards(limit=10))

    # Permanent 404 rejects after 2 consecutive failures
    reg.record_check_failure(board.id, error="404", failure_kind="not_found")
    reg.record_check_failure(board.id, error="404", failure_kind="not_found")
    rejected = reg.get_board("greenhouse", "acme")
    assert rejected is not None
    assert rejected.verification_status == "rejected"


def test_postgres_search_filters_and_blocked_company_preservation(clean_pg: str) -> None:
    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    board = reg.register_candidate(company_name="Acme Corp", ats_provider="greenhouse", board_token="acme")
    assert board is not None

    jobs = [
        _make_job("greenhouse:acme:101", "Senior Python Backend Engineer", location="Remote", work_model="remote"),
        _make_job("greenhouse:acme:102", "Frontend React Engineer", location="Lagos, Nigeria", work_model="onsite"),
        _make_job(
            "greenhouse:blockedco:201",
            "Senior Python Backend Engineer",
            company="Blocked Co",
            company_slug="blockedco",
            location="Remote",
            work_model="remote",
        ),
    ]
    v0 = reg.get_monitored_store_version()
    assert reg.upsert_monitored_jobs_batch(jobs, board_id=board.id) == 3
    assert reg.get_monitored_store_version() == v0 + 1

    # Full-text Postgres search + remote filter
    remote_py = reg.search_monitored_jobs("Python Backend", is_remote=True, limit=10)
    assert {j.id for j in remote_py} == {"greenhouse:acme:101", "greenhouse:blockedco:201"}

    # Blocking a company hides it from search AND survives re-polling upserts
    with managed_postgres_connection(clean_pg) as conn:
        set_company_blocked(conn, "blockedco", blocked=True)
    after_block = reg.search_monitored_jobs("Python Backend", is_remote=True, limit=10)
    assert [j.id for j in after_block] == ["greenhouse:acme:101"]

    # Re-polling the blocked job must NOT reactivate it
    reg.upsert_monitored_jobs_batch([jobs[2]], board_id=board.id)
    _, status = reg.get_monitored_job_with_status("greenhouse:blockedco:201")
    assert status == "blocked"

    # Closing missing jobs transitions absent jobs to closed without deleting history
    closed = reg.mark_missing_jobs_closed(board.id, {"greenhouse:acme:101"})
    assert closed >= 1
    _, closed_status = reg.get_monitored_job_with_status("greenhouse:acme:102")
    assert closed_status == "closed"


def test_leases_cache_budget_and_subscriptions(clean_pg: str) -> None:
    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    assert reg.acquire_lease("board_monitor", "worker-a", ttl_seconds=60.0) is True
    assert reg.acquire_lease("board_monitor", "worker-b", ttl_seconds=60.0) is False
    assert reg.renew_lease("board_monitor", "worker-a", ttl_seconds=90.0) is True
    reg.release_lease("board_monitor", "worker-a")
    assert reg.acquire_lease("board_monitor", "worker-b", ttl_seconds=60.0) is True
    reg.release_lease("board_monitor", "worker-b")

    cs = CacheStore(database_url=clean_pg, _defer_init=True)
    granted, count = cs.reserve_daily_budget(3, budget_limit=5, day_utc="2026-12-22")
    assert (granted, count) == (3, 3)
    granted2, count2 = cs.reserve_daily_budget(5, budget_limit=5, day_utc="2026-12-22")
    assert (granted2, count2) == (2, 5)
    assert cs.release_daily_budget(2, day_utc="2026-12-22") == 3

    cs.set_serper_cache("k1", {"organic": [{"title": "Role"}]})
    assert cs.get_serper_cache("k1") == {"organic": [{"title": "Role"}]}

    job = _make_job("greenhouse:acme:555", "Staff Engineer")
    cs.set_url_cache(job.source_url, job)
    cached = cs.get_url_cache(job.source_url)
    assert cached is not None and cached.id == job.id

    assert save_subscription("alice@example.com", "backend", unsubscribe_token="tok-1", database_url=clean_pg) == "postgres"
    assert delete_subscription(unsubscribe_token="tok-1", database_url=clean_pg) == 1
    assert delete_subscription(unsubscribe_token="tok-1", database_url=clean_pg) == 0
