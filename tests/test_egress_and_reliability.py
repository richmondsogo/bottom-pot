"""Regression tests for Neon egress minimization, fail-loud leases, and cron hygiene."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path

import httpx
import psycopg2
import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.api.seo_sitemaps import (
    build_hubs_sitemap_xml,
    parse_role_hub_slug,
    query_role_hub_cohort_and_jobs,
)
from src.core.models import JobEligibility, JobListing
from src.core.settings import settings
from src.monitoring.board_monitor import BoardMonitor
from src.providers.contract import BoardCheckResult
from src.storage.companies_store import _recompute_rates_for_slug, upsert_companies_from_jobs
from src.storage.company_board_registry import CompanyBoardRegistry
from src.storage.db_conn import managed_postgres_connection


def _make_job(
    job_id: str,
    title: str,
    *,
    company: str = "Acme Corp",
    company_slug: str = "acme",
    provider: str = "smartrecruiters",
    location: str = "Remote - Worldwide",
    work_model: str = "remote",
    description: str | None = None,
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
        description=description or ("Distributed backend systems role with full Postgres ownership. " * 10),
        posted_at=datetime.now(timezone.utc),
        apply_url=f"https://jobs.smartrecruiters.com/{company_slug}/{job_id.split(':')[-1]}",
        source_url=f"https://jobs.smartrecruiters.com/{company_slug}/{job_id.split(':')[-1]}",
        eligibility=eligibility,
    )


class _SqlSpyConn:
    """Thin wrapper around a real PostgresConnectionWrapper that records executed SQL."""

    def __init__(self, inner):
        self._inner = inner
        self.queries: list[str] = []

    def execute(self, sql: str, params=None):
        self.queries.append(sql)
        return self._inner.execute(sql, params)

    def __getattr__(self, name: str):
        return getattr(self._inner, name)


def test_recompute_rates_uses_sql_aggregate_without_streaming_canonical_json(clean_pg: str) -> None:
    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    board = reg.register_candidate(company_name="Acme Corp", ats_provider="greenhouse", board_token="acme")
    assert board is not None

    jobs = [
        _make_job(
            "greenhouse:acme:1",
            "Backend Engineer",
            provider="greenhouse",
            work_model="remote",
            eligibility=JobEligibility(
                classification="worldwide",
                visa_sponsorship_status="available",
            ),
        ),
        _make_job("greenhouse:acme:2", "Frontend Engineer", provider="greenhouse", work_model="remote"),
        _make_job("greenhouse:acme:3", "Site Engineer", provider="greenhouse", work_model="onsite"),
        _make_job("greenhouse:acme:4", "Ops Analyst", provider="greenhouse", work_model="hybrid"),
    ]
    reg.upsert_monitored_jobs_batch(jobs, board_id=board.id)

    # Inject one corrupt canonical_json row to verify the SQL aggregate handles non-JSON safely
    with managed_postgres_connection(clean_pg) as raw_conn:
        raw_conn.execute(
            "UPDATE monitored_jobs SET canonical_json = 'not-json' WHERE job_id = ?",
            ("greenhouse:acme:4",),
        )
        raw_conn.commit()

        spy = _SqlSpyConn(raw_conn)
        sponsor_rate, remote_rate, total = _recompute_rates_for_slug(spy, "acme", now=1_700_000_000.0)
        assert (sponsor_rate, remote_rate, total) == (0.25, 0.5, 4)
        assert any("COUNT(*)" in q.upper() for q in spy.queries)
        assert not any("SELECT WORK_MODEL, CANONICAL_JSON" in q.upper() for q in spy.queries)


def test_board_monitor_avoids_full_job_fetch_and_honors_present_job_ids(
    clean_pg: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    board = reg.register_candidate(
        company_name="Acme Corp",
        ats_provider="smartrecruiters",
        board_token="acme",
    )
    assert board is not None

    initial_jobs = [
        _make_job("smartrecruiters:acme:1", "Senior Python Engineer"),
        _make_job("smartrecruiters:acme:2", "Staff Platform Engineer"),
        _make_job("smartrecruiters:acme:3", "Data Engineer"),
    ]
    reg.upsert_monitored_jobs_batch(initial_jobs, board_id=board.id)

    # Lightweight summary + selective ID loader must work without pulling all descriptions
    summaries = reg.get_monitored_job_summaries_for_board(board.id)
    assert set(summaries.keys()) == {
        "smartrecruiters:acme:1",
        "smartrecruiters:acme:2",
        "smartrecruiters:acme:3",
    }
    assert summaries["smartrecruiters:acme:1"].has_description is True

    by_ids = reg.get_monitored_jobs_by_ids(["smartrecruiters:acme:2"])
    assert set(by_ids.keys()) == {"smartrecruiters:acme:2"}
    assert "Distributed backend systems" in (by_ids["smartrecruiters:acme:2"][0].description or "")

    # Routine BoardMonitor.check_single_board must NEVER call get_monitored_jobs_for_board
    def _forbid_full_fetch(_board_id: int):
        raise AssertionError("get_monitored_jobs_for_board must not be called on routine board poll")

    monkeypatch.setattr(reg, "get_monitored_jobs_for_board", _forbid_full_fetch)

    updated_one = _make_job("smartrecruiters:acme:1", "Principal Python Engineer")

    class _FakeAdapter:
        async def check_board(self, _board, _client, **kwargs):
            assert "known_job_summaries" in kwargs
            return BoardCheckResult(
                success=True,
                not_modified=False,
                listings=[updated_one],
                present_job_ids={
                    "smartrecruiters:acme:1",
                    "smartrecruiters:acme:2",
                    "smartrecruiters:acme:3",
                },
                content_fingerprint="fp-2",
            )

    monkeypatch.setitem(
        __import__("src.monitoring.board_monitor", fromlist=["BOARD_ADAPTERS"]).BOARD_ADAPTERS,
        "smartrecruiters",
        _FakeAdapter(),
    )

    monitor = BoardMonitor(registry=reg)

    async def _run():
        async with httpx.AsyncClient() as client:
            return await monitor.check_single_board(board, client)

    res = asyncio.run(_run())
    assert res.success is True

    # Unchanged jobs #2 and #3 must remain active (not marked missing/closed) and board count must be 3
    refreshed_board = reg.get_board("smartrecruiters", "acme")
    assert refreshed_board is not None
    assert refreshed_board.active_job_count == 3
    for jid in ("smartrecruiters:acme:1", "smartrecruiters:acme:2", "smartrecruiters:acme:3"):
        job_row, status = reg.get_monitored_job_with_status(jid)
        assert job_row is not None
        assert status == "active"


def test_seo_role_hub_and_hubs_sitemap_filter_in_sql(clean_pg: str, monkeypatch: pytest.MonkeyPatch) -> None:
    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    board = reg.register_candidate(company_name="Acme Corp", ats_provider="greenhouse", board_token="acme")
    assert board is not None

    elig_worldwide = JobEligibility(
        classification="worldwide",
        global_remote_explicit=True,
        objective_scope_label="Worldwide",
    )
    jobs = [
        _make_job(
            f"greenhouse:acme:{i}",
            f"Senior Software Engineer {i}",
            provider="greenhouse",
            work_model="remote",
            eligibility=elig_worldwide,
        )
        for i in range(1, 6)
    ]
    jobs.append(
        _make_job(
            "greenhouse:acme:99",
            "Executive Pastry Chef",
            provider="greenhouse",
            work_model="onsite",
            location="Paris, France",
        )
    )
    reg.upsert_monitored_jobs_batch(jobs, board_id=board.id)
    with managed_postgres_connection(clean_pg) as conn:
        upsert_companies_from_jobs(conn, jobs)

    executed_sql: list[str] = []
    orig_get_conn = reg._get_connection

    from contextlib import contextmanager

    @contextmanager
    def _spy_get_conn(*args, **kwargs):
        with orig_get_conn(*args, **kwargs) as conn:
            spy = _SqlSpyConn(conn)
            yield spy
            executed_sql.extend(spy.queries)

    monkeypatch.setattr(reg, "_get_connection", _spy_get_conn)

    parsed = parse_role_hub_slug("remote-software-jobs-nigeria")
    assert parsed is not None
    cohort, matched = query_role_hub_cohort_and_jobs(reg, parsed)
    assert len(cohort) == 5
    assert len(matched) == 5
    assert any("ILIKE" in q.upper() for q in executed_sql)
    assert not any("LIMIT ?" in q.upper() and "ILIKE" not in q.upper() and "FROM MONITORED_JOBS" in q.upper() for q in executed_sql)

    executed_sql.clear()
    sitemap_xml = build_hubs_sitemap_xml(reg, "https://bottom-pot-puce.vercel.app")
    assert "/companies/acme" in sitemap_xml
    assert "/roles/remote-software-jobs-nigeria" in sitemap_xml
    # Hubs sitemap must not stream full canonical_json blobs from monitored_jobs
    assert not any("SELECT NULL, CANONICAL_JSON" in q.upper() for q in executed_sql)


def test_acquire_lease_fails_loud_on_db_error_and_cron_returns_503(
    clean_pg: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)

    def _boom(*_args, **_kwargs):
        raise psycopg2.OperationalError("Your account or project has exceeded the quota.")

    monkeypatch.setattr(reg, "_get_connection", _boom)

    with pytest.raises(psycopg2.OperationalError, match="exceeded the quota"):
        reg.acquire_lease("board_monitor", "worker-test", ttl_seconds=60.0)

    # /api/cron/monitor must return 503 when DB lease acquisition fails (never fake 200 lease_busy)
    from src.storage import company_board_registry as cbr_mod

    monkeypatch.setattr(cbr_mod.CompanyBoardRegistry, "acquire_lease", _boom)
    client = TestClient(app)
    resp = client.post(
        "/api/cron/monitor",
        headers={"Authorization": f"Bearer {settings.cron_secret}"},
    )
    assert resp.status_code == 503


def test_egress_safe_cron_schedules_and_board_interval() -> None:
    assert settings.monitoring_board_interval_seconds >= 43200
    root = Path(__file__).resolve().parents[1]
    for wf_name in ("board-monitor.yml", "global-feeds-sync.yml"):
        text = (root / ".github" / "workflows" / wf_name).read_text(encoding="utf-8")
        assert "*/12" in text, f"{wf_name} should run twice daily (*/12)"
        assert "*/3" not in text and "*/4" not in text, f"{wf_name} must not poll every 3h/4h"
    enrich_text = (root / ".github" / "workflows" / "eligibility-enrich.yml").read_text(encoding="utf-8")
    assert "*/6" in enrich_text, "eligibility-enrich.yml should run every 6h (*/6) to drain free-tier backlogs"
    assert "*/3" not in enrich_text and "*/4" not in enrich_text, "eligibility-enrich.yml must not poll every 3h/4h"


def test_health_summary_reports_db_size_eligibility_and_ignores_unpolled_zero_job_alarms(
    clean_pg: str,
) -> None:
    from src.monitoring.observability_digest import collect_health_summary

    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    gh_board = reg.register_candidate(company_name="Acme Corp", ats_provider="greenhouse", board_token="acme")
    pp_board = reg.register_candidate(company_name="InDrive", ats_provider="pinpointhq", board_token="indrive")
    assert gh_board is not None and pp_board is not None
    reg.record_check_success(gh_board.id, active_job_count=3, interval_seconds=86400)

    jobs = [
        _make_job(
            "greenhouse:acme:1",
            "Backend Engineer",
            provider="greenhouse",
            eligibility=JobEligibility(classification="worldwide", global_remote_explicit=True),
        ),
        _make_job(
            "greenhouse:acme:2",
            "Platform Engineer",
            provider="greenhouse",
            eligibility=JobEligibility(classification="country_restricted", allowed_country_codes=["US"]),
        ),
        _make_job(
            "greenhouse:acme:3",
            "Data Analyst",
            provider="greenhouse",
            eligibility=JobEligibility(classification="unknown"),
        ),
    ]
    reg.upsert_monitored_jobs_batch(jobs, board_id=gh_board.id)

    # Mark job #2 as LLM-verified via llm_checked_fp in canonical_json
    with managed_postgres_connection(clean_pg) as conn:
        conn.execute(
            "UPDATE monitored_jobs SET canonical_json = jsonb_set(canonical_json::jsonb, '{eligibility,llm_checked_fp}', '\"fp123\"'::jsonb)::text "
            "WHERE job_id = ?",
            ("greenhouse:acme:2",),
        )
        conn.commit()

    summary = collect_health_summary(reg)
    assert summary["db_size_bytes"] > 0
    assert summary["db_size_mb"] > 0
    assert summary["db_limit_mb"] == 512
    assert 0.0 <= summary["db_usage_pct"] <= 100.0
    assert summary["failing_boards_count"] == 0
    assert summary["eligibility_resolved_count"] == 2
    assert summary["eligibility_unknown_count"] == 1
    assert summary["llm_verified_count"] == 1
    # Unpolled newly-discovered pinpointhq candidate board must NOT fire a false zero-job alarm
    assert "pinpointhq" not in summary["zero_job_alarms"]
    assert summary["polled_boards_by_source"]["greenhouse"] == 1
    assert summary["polled_boards_by_source"]["pinpointhq"] == 0

    # Once pinpointhq is actually polled and returns 0 jobs, the alarm SHOULD fire
    reg.record_check_success(pp_board.id, active_job_count=0, interval_seconds=86400)
    summary_after_poll = collect_health_summary(reg)
    assert "pinpointhq" in summary_after_poll["zero_job_alarms"]


def test_split_title_company_handles_real_hotnigerianjobs_patterns() -> None:
    from src.discovery.universal_connectors import _split_title_company

    # Hyphenated employer name (previously rejected by [^\-])
    t1, c1 = _split_title_company(
        "Senior Lecturer (Software Engineering) at Federal University Oye-Ekiti"
    )
    assert t1 == "Senior Lecturer (Software Engineering)"
    assert c1 == "Federal University Oye-Ekiti"

    # Generic descriptor + spaced dash + actual employer name
    t2, c2 = _split_title_company(
        "Facility Manager at a Property and Facilities Management Company - Lead Enterprise Support Company Limited"
    )
    assert t2 == "Facility Manager"
    assert c2 == "Lead Enterprise Support Company Limited"

    # Multi-position roundup recruitment titles
    for raw_title, expected_company in (
        ("Flex Films Africa Pvt Limited Job Recruitment (4 Positions)", "Flex Films Africa Pvt Limited"),
        ("5thWall Consulting Job Recruitment (5 Positions)", "5thWall Consulting"),
        (
            "Future Moves Recruitment (FMR) Agency Job Recruitment (26 Positions)",
            "Future Moves Recruitment (FMR) Agency",
        ),
        (
            "Sweet Sensations Confectionery Limited Job Recruitment (3 Positions)",
            "Sweet Sensations Confectionery Limited",
        ),
        (
            "R & R Recruiting Services Job Recruitment (17 Positions)",
            "R & R Recruiting Services",
        ),
    ):
        title_out, company_out = _split_title_company(raw_title)
        assert company_out == expected_company
        assert title_out == raw_title

    # Standard "Role at Company" still works cleanly
    t3, c3 = _split_title_company("Nursery Teacher at Beautiful Beginning Academy")
    assert (t3, c3) == ("Nursery Teacher", "Beautiful Beginning Academy")


def test_auto_discovery_pauses_at_board_cap_and_surfaces_in_health_summary(
    clean_pg: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.monitoring.observability_digest import collect_health_summary
    from src.storage.registry_schema import BoardCandidateInput

    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    monkeypatch.setattr(settings, "auto_discovery_max_boards", 2)
    monkeypatch.setattr(settings, "auto_discovery_max_db_usage_pct", 99.0)

    # Below cap: search auto-discovery registers candidates normally
    added = reg.register_candidates_batch(
        [
            BoardCandidateInput(ats_provider="greenhouse", board_token="co-one", company_name="Co One"),
            BoardCandidateInput(ats_provider="ashby", board_token="co-two", company_name="Co Two"),
        ]
    )
    assert added == 2

    # At cap (2/2): new search auto-discovery switches off cleanly and Admin health summary reports notice
    skipped = reg.register_candidates_batch(
        [
            BoardCandidateInput(ats_provider="lever", board_token="co-three", company_name="Co Three"),
        ]
    )
    assert skipped == 0
    assert reg.get_board("lever", "co-three") is None

    summary = collect_health_summary(reg)
    assert summary["auto_discovery_paused"] is True
    assert summary["auto_discovery_board_cap"] == 2
    assert summary["auto_discovery_pause_reason"]
    assert "2" in summary["auto_discovery_pause_reason"]


