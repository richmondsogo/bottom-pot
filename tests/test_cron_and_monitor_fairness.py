"""Regression tests for Workstream 3: cron fairness, candidate queue drain, and timeouts."""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from src.api.main import app, limiter
from src.core.settings import settings
from src.monitoring.board_monitor import BoardMonitor
from src.providers.contract import BoardCheckResult
from src.storage.cache_store import CacheStore
from src.storage.company_board_registry import CompanyBoardRegistry


def _make_registry(tmp_path) -> CompanyBoardRegistry:
    return CompanyBoardRegistry(db_path=str(tmp_path / "monitor_test.sqlite"))


def _make_cache(tmp_path) -> CacheStore:
    return CacheStore(db_path=str(tmp_path / "cache_test.sqlite"))


def test_due_boards_prevent_starvation_of_unpolled_candidates_and_exclude_provisional(tmp_path):
    """
    Re-queued verified boards must not permanently starve supported unpolled candidates,
    provisional providers (bamboohr) must never be selected or promoted, and candidates are
    diversified across providers.
    """
    reg = _make_registry(tmp_path)
    now = time.time()

    # 12 due verified greenhouse boards (all overdue)
    verified_ids: list[int] = []
    for idx in range(12):
        board = reg.register_candidate(
            ats_provider="greenhouse",
            board_token=f"verifiedco-{idx:02d}",
            company_name=f"Verified Co {idx}",
            discovery_source="curated",
        )
        assert board is not None
        reg.record_check_success(board.id, active_job_count=3, interval_seconds=1800)
        verified_ids.append(board.id)

    # Make verified boards artificially overdue (oldest first)
    with reg._get_connection() as conn:
        for idx, bid in enumerate(verified_ids):
            conn.execute(
                "UPDATE company_boards SET next_scheduled_check = ? WHERE id = ?",
                (now - 600 + idx, bid),
            )
        conn.commit()

    # Unpolled supported candidates heavily skewed to ashby + 1 each lever & workable
    for idx in range(10):
        reg.register_candidate(
            ats_provider="ashby",
            board_token=f"ashbycand-{idx:02d}",
            discovery_source="serper",
        )
    reg.register_candidate(ats_provider="lever", board_token="levercand-00", discovery_source="serper")
    reg.register_candidate(ats_provider="workable", board_token="workablecand-00", discovery_source="serper")

    # Provisional unsupported candidate (bamboohr) must NEVER be selected
    reg.register_candidate(ats_provider="bamboohr", board_token="bamboocand-00", discovery_source="serper")

    due = reg.get_due_monitoring_boards(limit=10)
    assert len(due) == 10
    assert all(b.monitoring_capability == "supported" for b in due)
    assert all(b.ats_provider != "bamboohr" for b in due)

    unpolled_candidates = [
        b for b in due if b.verification_status == "candidate" and b.last_successful_check is None
    ]
    verified_selected = [b for b in due if b.verification_status == "verified"]
    assert len(unpolled_candidates) >= 3
    assert len(verified_selected) >= 3

    # Provider diversification: levercand-00 and workablecand-00 are not starved behind 10 ashby candidates
    cand_providers = {b.ats_provider for b in unpolled_candidates}
    assert {"ashby", "lever", "workable"} <= cand_providers

    status = reg.get_monitoring_status()
    assert status.get("unpolled_supported_candidates") == 12
    assert status.get("provisional_boards", 0) >= 1


def test_board_monitor_isolates_slow_board_timeout_and_records_run_summary(
    tmp_path, monkeypatch
):
    """One hanging board poll hits board_poll_timeout_seconds without stalling healthy boards."""
    async def _run():
        monkeypatch.setattr(settings, "board_poll_timeout_seconds", 0.15)
        reg = _make_registry(tmp_path)
        cache = _make_cache(tmp_path)

        slow = reg.register_candidate(ats_provider="ashby", board_token="hanging-board", discovery_source="serper")
        fast = reg.register_candidate(ats_provider="greenhouse", board_token="healthy-board", discovery_source="serper")
        assert slow is not None and fast is not None

        monitor = BoardMonitor(registry=reg, cache=cache)

        async def fake_check_single(board, client, cache_store=None):
            if board.board_token == "hanging-board":
                await asyncio.sleep(3.0)
                return BoardCheckResult(success=True, listings=[])
            reg.record_check_success(board.id, active_job_count=0)
            return BoardCheckResult(success=True, not_modified=True)

        monkeypatch.setattr(monitor, "check_single_board", fake_check_single)

        dummy_client = httpx.AsyncClient()
        try:
            await asyncio.wait_for(
                monitor.poll_due_boards(max_boards=5, client=dummy_client, cache_store=cache),
                timeout=1.5,
            )
        finally:
            await dummy_client.aclose()

        summary = getattr(monitor, "last_run_summary", None)
        assert summary is not None
        assert summary.boards_attempted == 2
        assert summary.boards_succeeded == 1
        assert summary.boards_timed_out == 1
        assert summary.boards_failed == 0
        assert any("hanging-board" in item for item in summary.failed_boards)

        # Timed-out board received backoff failure record and healthy board was verified
        updated_slow = reg.get_board("ashby", "hanging-board")
        updated_fast = reg.get_board("greenhouse", "healthy-board")
        assert updated_slow is not None and updated_slow.failure_count == 1
        assert updated_fast is not None and updated_fast.verification_status == "verified"

    asyncio.run(_run())


def test_cron_monitor_endpoint_reports_backlog_and_summary_metrics(tmp_path, monkeypatch):
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(settings, "cron_secret", "test-cron-secret")

    reg = _make_registry(tmp_path)
    cache = _make_cache(tmp_path)
    reg.register_candidate(ats_provider="greenhouse", board_token="alpha-co", discovery_source="serper")
    reg.register_candidate(ats_provider="bamboohr", board_token="prov-co", discovery_source="serper")

    monkeypatch.setattr(
        "src.monitoring.board_monitor.BoardMonitor.__init__",
        lambda self, *a, **kw: (
            setattr(self, "registry", reg),
            setattr(self, "_cache_store", cache),
            setattr(self, "reconciliation_policy", None),
            setattr(self, "clock", None),
            setattr(self, "last_run_summary", None),
        )[-1]
        and None,
    )

    async def fake_check_single(self, board, client, cache_store=None):
        reg.record_check_success(board.id, active_job_count=1)
        return BoardCheckResult(success=True, not_modified=True)

    monkeypatch.setattr("src.monitoring.board_monitor.BoardMonitor.check_single_board", fake_check_single)

    with TestClient(app) as client:
        res = client.post(
            "/api/cron/monitor?max_boards=5&seed=false",
            headers={"Authorization": "Bearer test-cron-secret"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        assert "unpolled_supported_candidates" in body
        assert "boards_attempted" in body
        assert "boards_succeeded" in body
        assert "boards_failed" in body
        assert "boards_timed_out" in body
        assert "test-cron-secret" not in res.text
