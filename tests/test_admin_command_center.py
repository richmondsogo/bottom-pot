"""Tests for Step 81 Zero-Noise Admin Command Center backend endpoints and storage ops."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from src.api import main as api_main
from src.api.auth import create_session_token
from src.core.models import JobEligibility, JobListing
from src.core.settings import settings
from src.discovery import search_pipeline
from src.extraction.fx_rates import save_fx_rates
from src.storage.company_board_registry import CompanyBoardRegistry

client = TestClient(api_main.app)


def _admin_cookies(monkeypatch) -> dict[str, str]:
    monkeypatch.setattr(settings, "admin_password", "test-admin-secret")
    token = create_session_token()
    return {settings.admin_cookie_name: token}


def _sample_job(
    jid: str,
    *,
    company: str = "Paystack",
    company_slug: str = "paystack",
    title: str = "Senior Frontend Engineer",
    provider: str = "greenhouse",
) -> JobListing:
    return JobListing(
        id=jid,
        provider=provider,
        data_source="api",
        title=title,
        company=company,
        company_slug=company_slug,
        company_domain=f"{company_slug}.com",
        location="Remote",
        work_model="remote",
        description="Building resilient distributed web systems for global teams. " * 8,
        requirements="TypeScript, React, Python.",
        posted_at=datetime.now(timezone.utc) - timedelta(days=1),
        scraped_at=datetime.now(timezone.utc),
        apply_url=f"https://boards.greenhouse.io/{company_slug}/jobs/{jid.split(':')[-1]}",
        source_url=f"https://boards.greenhouse.io/{company_slug}/jobs/{jid.split(':')[-1]}",
        query_used="frontend",
        ats_source=provider,
        eligibility=JobEligibility(classification="worldwide", global_remote_explicit=True),
    )


def test_admin_boards_crud_and_status_actions(monkeypatch, tmp_path):
    registry = CompanyBoardRegistry(db_path=str(tmp_path / "admin_boards.sqlite"))
    monkeypatch.setattr(api_main, "board_registry", registry)
    cookies = _admin_cookies(monkeypatch)

    # Unauthorized anonymous check
    assert client.get("/api/admin/boards").status_code == 401

    # Add a new monitorable board
    add_res = client.post(
        "/api/admin/boards",
        json={"ats_provider": "greenhouse", "board_token": "stripe", "company_name": "Stripe"},
        cookies=cookies,
    )
    assert add_res.status_code == 201
    board_id = add_res.json()["id"]
    assert add_res.json()["ats_provider"] == "greenhouse"
    assert add_res.json()["board_token"] == "stripe"

    # Reject unsupported provider
    bad_prov = client.post(
        "/api/admin/boards",
        json={"ats_provider": "unknown_ats", "board_token": "stripe"},
        cookies=cookies,
    )
    assert bad_prov.status_code == 422

    # List boards with search query
    list_res = client.get("/api/admin/boards?q=stripe", cookies=cookies)
    assert list_res.status_code == 200
    assert list_res.json()["count"] == 1
    assert list_res.json()["boards"][0]["id"] == board_id

    # Pause -> Resume -> Force Due -> Reset Failures
    for action, expected_status in [
        ("pause", "rejected"),
        ("resume", "verified"),
        ("force_due", None),
        ("reset_failures", None),
    ]:
        st_res = client.post(
            f"/api/admin/boards/{board_id}/status",
            json={"action": action},
            cookies=cookies,
        )
        assert st_res.status_code == 200
        assert st_res.json()["ok"] is True
        assert st_res.json()["action"] == action
        if expected_status:
            refreshed = client.get("/api/admin/boards?q=stripe", cookies=cookies).json()["boards"][0]
            assert refreshed["verification_status"] == expected_status

    # Verify audit log recorded board mutations
    audit_res = client.get("/api/admin/audit-log", cookies=cookies)
    assert audit_res.status_code == 200
    actions = [entry["action"] for entry in audit_res.json()["entries"]]
    assert "board_add" in actions
    assert "board_pause" in actions
    assert "board_resume" in actions


def test_admin_jobs_inspector_status_requeue_and_company_backfill(monkeypatch, tmp_path):
    registry = CompanyBoardRegistry(db_path=str(tmp_path / "admin_jobs.sqlite"))
    job1 = _sample_job("gh:monzo:101", company="Monzo", company_slug="monzo", title="Backend Engineer")
    job2 = _sample_job("gh:linear:202", company="Linear", company_slug="linear", title="Product Designer")
    assert registry.upsert_monitored_job(job1)
    assert registry.upsert_monitored_job(job2)

    # Clear companies table to simulate pre-Step-73 jobs lacking companies rows
    with registry._get_connection() as conn:
        conn.execute("DELETE FROM companies")

    monkeypatch.setattr(api_main, "board_registry", registry)
    cookies = _admin_cookies(monkeypatch)

    # Sync companies directly from monitored_jobs
    sync_res = client.post("/api/admin/actions/sync-companies", cookies=cookies)
    assert sync_res.status_code == 200
    assert sync_res.json()["ok"] is True
    assert sync_res.json()["companies_synced"] >= 2

    co_res = client.get("/api/admin/companies", cookies=cookies)
    assert co_res.status_code == 200
    slugs = {c["slug"] for c in co_res.json()["companies"]}
    assert {"monzo", "linear"}.issubset(slugs)

    # List jobs & filter by search query
    jobs_res = client.get("/api/admin/jobs?q=Backend", cookies=cookies)
    assert jobs_res.status_code == 200
    assert jobs_res.json()["count"] == 1
    assert jobs_res.json()["jobs"][0]["job_id"] == job1.id

    # Inspect full job detail
    detail_res = client.get(f"/api/admin/jobs/{job1.id}/detail", cookies=cookies)
    assert detail_res.status_code == 200
    assert detail_res.json()["job_id"] == job1.id
    assert "description_preview" in detail_res.json()

    # Hide -> Restore job
    hide_res = client.post(
        f"/api/admin/jobs/{job1.id}/status",
        json={"status": "closed"},
        cookies=cookies,
    )
    assert hide_res.status_code == 200
    assert hide_res.json()["status"] == "closed"

    restore_res = client.post(
        f"/api/admin/jobs/{job1.id}/status",
        json={"status": "active"},
        cookies=cookies,
    )
    assert restore_res.status_code == 200
    assert restore_res.json()["status"] == "active"

    # Re-queue job for Gemini enrichment
    req_res = client.post(f"/api/admin/jobs/{job1.id}/requeue", cookies=cookies)
    assert req_res.status_code == 200
    assert req_res.json()["enrichment_state"] == "hydrated"


def test_admin_multi_facet_sql_filters_pagination_and_batch_actions(monkeypatch, tmp_path):
    registry = CompanyBoardRegistry(db_path=str(tmp_path / "admin_filters.sqlite"))
    j_stripe_remote = _sample_job(
        "gh:stripe:1", company="Stripe", company_slug="stripe", title="Senior Frontend Engineer"
    )
    j_stripe_remote.location = "Lagos, Nigeria"
    j_stripe_remote.work_model = "remote"

    j_stripe_intern = _sample_job(
        "gh:stripe:2", company="Stripe", company_slug="stripe", title="Frontend Intern"
    )
    j_stripe_intern.location = "Dublin, Ireland"
    j_stripe_intern.work_model = "onsite"

    # Different company mentioning "Stripe" in its title (must NOT match company=Stripe!)
    j_other = _sample_job(
        "lv:acme:3", company="Acme Corp", company_slug="acme-corp", title="Stripe Payments Integrator", provider="lever"
    )
    j_other.location = "London, UK"
    j_other.work_model = "hybrid"

    for j in (j_stripe_remote, j_stripe_intern, j_other):
        assert registry.upsert_monitored_job(j)

    monkeypatch.setattr(api_main, "board_registry", registry)
    cookies = _admin_cookies(monkeypatch)

    # Exact company filter isolates Stripe without pulling Acme's "Stripe Payments Integrator"
    co_res = client.get("/api/admin/jobs?company=Stripe", cookies=cookies)
    assert co_res.status_code == 200
    assert co_res.json()["total_count"] == 2
    assert {j["job_id"] for j in co_res.json()["jobs"]} == {"gh:stripe:1", "gh:stripe:2"}

    # Composable company + multi-token q with -exclusion + work_model + location
    combo = client.get("/api/admin/jobs?company=Stripe&q=frontend+lagos+-intern&work_model=remote", cookies=cookies)
    assert combo.status_code == 200
    assert combo.json()["total_count"] == 1
    assert combo.json()["jobs"][0]["job_id"] == "gh:stripe:1"

    # Work model alias in_person matches onsite
    onsite_res = client.get("/api/admin/jobs?work_model=in_person", cookies=cookies)
    assert onsite_res.status_code == 200
    assert onsite_res.json()["total_count"] == 1
    assert onsite_res.json()["jobs"][0]["job_id"] == "gh:stripe:2"

    # Real offset/limit pagination with total_count
    p1 = client.get("/api/admin/jobs?limit=2&offset=0&sort=company", cookies=cookies).json()
    p2 = client.get("/api/admin/jobs?limit=2&offset=2&sort=company", cookies=cookies).json()
    assert p1["total_count"] == 3
    assert len(p1["jobs"]) == 2
    assert len(p2["jobs"]) == 1
    assert {j["job_id"] for j in p1["jobs"] + p2["jobs"]} == {"gh:stripe:1", "gh:stripe:2", "lv:acme:3"}

    # Batch hide -> verify closed -> batch restore
    batch_hide = client.post(
        "/api/admin/jobs/batch",
        json={"job_ids": ["gh:stripe:1", "gh:stripe:2"], "action": "hide"},
        cookies=cookies,
    )
    assert batch_hide.status_code == 200
    assert batch_hide.json()["updated"] == 2
    assert client.get("/api/admin/jobs?status=closed", cookies=cookies).json()["total_count"] == 2

    batch_requeue = client.post(
        "/api/admin/jobs/batch",
        json={"job_ids": ["gh:stripe:1"], "action": "requeue"},
        cookies=cookies,
    )
    assert batch_requeue.status_code == 200
    assert batch_requeue.json()["updated"] == 1
    assert client.get("/api/admin/jobs?enrichment_state=hydrated", cookies=cookies).json()["total_count"] == 1


def test_zero_job_alarms_only_trigger_for_providers_with_registered_boards(monkeypatch, tmp_path):
    registry = CompanyBoardRegistry(db_path=str(tmp_path / "alarm_check.sqlite"))
    # Register a single workable board with 0 active jobs; leave pinpointhq with 0 registered boards
    registry.register_candidate(
        company_name="EmptyCo",
        ats_provider="workable",
        board_token="emptyco",
        board_url="https://apply.workable.com/emptyco",
        discovery_source="test",
    )
    monkeypatch.setattr(api_main, "board_registry", registry)
    cookies = _admin_cookies(monkeypatch)

    res = client.get("/api/admin/health-summary", cookies=cookies)
    assert res.status_code == 200
    body = res.json()
    assert "pinpointhq" not in body["zero_job_alarms"]
    assert "workable" in body["zero_job_alarms"]
    assert body["boards_by_source"]["pinpointhq"] == 0
    assert body["boards_by_source"]["workable"] == 1


def test_admin_runtime_config_cache_flush_and_fx_rates(monkeypatch, tmp_path):
    registry = CompanyBoardRegistry(db_path=str(tmp_path / "admin_cfg.sqlite"))
    with registry._get_connection() as conn:
        save_fx_rates(conn, {"USD": 1.0, "NGN": 1550.0, "EUR": 0.92}, source="test")

    monkeypatch.setattr(api_main, "board_registry", registry)
    cookies = _admin_cookies(monkeypatch)

    # Snapshot original settings and restore via monkeypatch
    monkeypatch.setattr(settings, "enforce_hard_publish_gate", False)
    monkeypatch.setattr(settings, "gemini_free_tier_mode", True)
    monkeypatch.setattr(settings, "gemini_model", "gemini-3.5-flash-lite")
    monkeypatch.setattr(settings, "serper_mode", "fallback")

    cfg_res = client.get("/api/admin/config", cookies=cookies)
    assert cfg_res.status_code == 200
    assert cfg_res.json()["gemini_free_tier_mode"] is True
    assert "gemini_configured" in cfg_res.json()

    patch_res = client.patch(
        "/api/admin/config",
        json={
            "enforce_hard_publish_gate": True,
            "gemini_free_tier_mode": False,
            "serper_mode": "cache_only",
        },
        cookies=cookies,
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["enforce_hard_publish_gate"] is True
    assert patch_res.json()["gemini_free_tier_mode"] is False
    assert patch_res.json()["serper_mode"] == "cache_only"

    # Flush search_pipeline._cache
    search_pipeline._cache["synthetic-test-key"] = search_pipeline.CacheEntry(
        results=[], providers_searched=[], serper_queries_used=0
    )
    flush_res = client.post("/api/admin/actions/clear-cache", cookies=cookies)
    assert flush_res.status_code == 200
    assert flush_res.json()["ok"] is True
    assert flush_res.json()["cleared_entries"] >= 1
    assert len(search_pipeline._cache) == 0

    # FX rates table
    fx_res = client.get("/api/admin/fx-rates", cookies=cookies)
    assert fx_res.status_code == 200
    codes = {r["currency"] for r in fx_res.json()["rates"]}
    assert {"USD", "NGN", "EUR"}.issubset(codes)
