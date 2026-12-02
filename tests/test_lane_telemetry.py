"""Tests for monitored_store and direct_board_routing lane telemetry and admin-only index_only."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from src.api.allowlist import ADMIN_DONE_FIELDS, USER_DONE_FIELDS, serialize_event_for_user
from src.api.auth import create_session_token
from src.api.main import app, limiter
from src.core.models import DoneEvent, JobListing, SearchParams
from src.core.observability import source_telemetry
from src.core.settings import settings
from src.discovery.search_pipeline import SearchOrchestrator, _cache
from src.storage.company_board_registry import CompanyBoardRegistry


def _job(job_id: str, title: str = "Software Engineer") -> JobListing:
    now = datetime.now(timezone.utc)
    return JobListing(
        id=job_id,
        provider="greenhouse",
        data_source="api",
        ats_source="greenhouse",
        title=title,
        company="Acme",
        company_slug="acme",
        location="Remote",
        work_model="remote",
        is_remote=True,
        apply_url=f"https://boards.greenhouse.io/acme/jobs/{job_id.split(':')[-1]}",
        source_url=f"https://boards.greenhouse.io/acme/jobs/{job_id.split(':')[-1]}",
        posted_at=now,
        scraped_at=now,
        query_used="acme",
    )


@pytest.mark.anyio
async def test_telemetry_index_only_true_when_live_lanes_skipped_or_add_nothing_new(
    tmp_path, monkeypatch
):
    from src.discovery import search_pipeline as sp_mod

    _cache.clear()
    source_telemetry.reset()
    reg = CompanyBoardRegistry(db_path=str(tmp_path / "telemetry1.sqlite"))
    monkeypatch.setattr(sp_mod, "company_board_registry", reg)

    indexed = [_job(f"greenhouse:acme:{i}") for i in range(1, 27)]
    reg.upsert_monitored_jobs_batch(indexed)

    # Case A: serper_mode=fallback satisfied by >= 25 index results -> live Serper skipped
    monkeypatch.setattr(settings, "serper_mode", "fallback")
    monkeypatch.setattr(settings, "serper_fallback_min_results", 25)
    monkeypatch.setattr(settings, "serper_api_key", "key")

    orchestrator = SearchOrchestrator()
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(404))) as client:
        events_a = [
            e
            async for e in orchestrator.run(
                SearchParams(job_title="Software Engineer", include_nigerian_sites=False),
                platforms=["greenhouse"],
                client=client,
            )
        ]

    done_a = next(p for ev, p in events_a if ev == "done")
    assert done_a.index_only is True
    assert done_a.monitored_store_duration_ms is not None and done_a.monitored_store_duration_ms >= 0
    assert done_a.direct_board_routing_duration_ms is None

    # Case B: live lane runs (serper + direct_board_routing) but returns ONLY duplicate of index job -> index_only=True
    _cache.clear()
    source_telemetry.reset()
    monkeypatch.setattr(settings, "serper_mode", "live")
    monkeypatch.setattr(settings, "serper_api_key", "")

    async def dup_direct(slugs, params, platforms, client):
        return ("direct_board_routing", [_job("greenhouse:acme:1")], False)

    monkeypatch.setattr(orchestrator, "_search_direct_boards", dup_direct)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(404))) as client:
        events_b = [
            e
            async for e in orchestrator.run(
                SearchParams(job_title="acme", include_nigerian_sites=False),
                platforms=["greenhouse"],
                client=client,
            )
        ]

    done_b = next(p for ev, p in events_b if ev == "done")
    assert done_b.index_only is True
    assert done_b.monitored_store_duration_ms is not None and done_b.monitored_store_duration_ms >= 0
    assert done_b.direct_board_routing_duration_ms is not None and done_b.direct_board_routing_duration_ms >= 0

    lanes = {s.lane: s for s in source_telemetry.lane_snapshot()}
    assert "monitored_store" in lanes and lanes["monitored_store"].runs == 1
    assert "direct_board_routing" in lanes and lanes["direct_board_routing"].runs == 1
    run_snap = source_telemetry.search_run_snapshot()
    assert run_snap.total_runs == 1
    assert run_snap.index_only_runs == 1


@pytest.mark.anyio
async def test_telemetry_index_only_false_when_live_lane_adds_new_job(tmp_path, monkeypatch):
    from src.discovery import search_pipeline as sp_mod

    _cache.clear()
    source_telemetry.reset()
    reg = CompanyBoardRegistry(db_path=str(tmp_path / "telemetry2.sqlite"))
    monkeypatch.setattr(sp_mod, "company_board_registry", reg)
    reg.upsert_monitored_jobs_batch([_job("greenhouse:acme:1")])

    orchestrator = SearchOrchestrator()

    async def new_direct(slugs, params, platforms, client):
        return ("direct_board_routing", [_job("greenhouse:acme:999")], False)

    monkeypatch.setattr(orchestrator, "_search_direct_boards", new_direct)
    monkeypatch.setattr(settings, "serper_api_key", "")

    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(404))) as client:
        events = [
            e
            async for e in orchestrator.run(
                SearchParams(job_title="acme", include_nigerian_sites=False),
                platforms=["greenhouse"],
                client=client,
            )
        ]

    done = next(p for ev, p in events if ev == "done")
    assert done.index_only is False
    assert done.total == 2
    assert done.monitored_store_duration_ms is not None
    assert done.direct_board_routing_duration_ms is not None
    assert source_telemetry.search_run_snapshot().index_only_runs == 0


def test_done_telemetry_never_exposed_to_anonymous_users(monkeypatch):
    for field_name in (
        "monitored_store_duration_ms",
        "direct_board_routing_duration_ms",
        "index_only",
    ):
        assert field_name in ADMIN_DONE_FIELDS
        assert field_name not in USER_DONE_FIELDS

    done_model = DoneEvent(
        total=3,
        search_time_ms=120,
        serper_queries_used=0,
        providers_searched=["greenhouse"],
        providers_skipped=[],
        cached=False,
        monitored_store_duration_ms=18,
        direct_board_routing_duration_ms=42,
        index_only=True,
    )
    anon_payload = json.loads(serialize_event_for_user("done", done_model) or "{}")
    assert "monitored_store_duration_ms" not in anon_payload
    assert "direct_board_routing_duration_ms" not in anon_payload
    assert "index_only" not in anon_payload

    # End-to-end SSE verification via FastAPI TestClient
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(settings, "admin_password", "secret")
    monkeypatch.setattr(settings, "admin_session_secret", "session-secret")

    async def fake_run(*args, **kwargs):
        yield ("done", done_model)

    monkeypatch.setattr("src.api.main.orchestrator.run", fake_run)
    test_client = TestClient(app)

    anon_resp = test_client.get("/search?q=engineer&platforms=greenhouse")
    assert anon_resp.status_code == 200
    assert "index_only" not in anon_resp.text
    assert "monitored_store_duration_ms" not in anon_resp.text
    assert "direct_board_routing_duration_ms" not in anon_resp.text

    token = create_session_token()
    admin_resp = test_client.get(
        "/search?q=engineer&platforms=greenhouse",
        cookies={settings.admin_cookie_name: token},
    )
    assert admin_resp.status_code == 200
    assert '"index_only":true' in admin_resp.text
    assert '"monitored_store_duration_ms":18' in admin_resp.text
    assert '"direct_board_routing_duration_ms":42' in admin_resp.text
