"""Regression tests for Workstream 3: cron fairness, candidate queue drain, and timeouts."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from fastapi.testclient import TestClient

from src.api.main import app, limiter
from src.core.settings import settings
from src.monitoring.board_monitor import BoardMonitor
from src.providers.contract import BoardCheckResult, FailureKind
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


def test_permanent_failures_reject_after_2_while_transient_require_5(tmp_path):
    reg = _make_registry(tmp_path)

    for perm_kind in ("not_found", "gone", "unsafe_url"):
        tok = f"perm-{perm_kind}"
        board = reg.register_candidate(ats_provider="greenhouse", board_token=tok, discovery_source="serper")
        assert board is not None
        reg.record_check_failure(board.id, error="err 1", failure_kind=perm_kind)
        mid = reg.get_board("greenhouse", tok)
        assert mid is not None and mid.failure_count == 1 and mid.verification_status == "candidate"
        reg.record_check_failure(board.id, error="err 2", failure_kind=perm_kind)
        done = reg.get_board("greenhouse", tok)
        assert done is not None and done.failure_count == 2 and done.verification_status == "rejected"

    for trans_kind in ("timeout", "http_error", "rate_limited", None):
        tok = f"trans-{trans_kind or 'none'}"
        board = reg.register_candidate(ats_provider="greenhouse", board_token=tok, discovery_source="serper")
        assert board is not None
        for step in range(1, 5):
            reg.record_check_failure(board.id, error=f"err {step}", failure_kind=trans_kind)
            mid = reg.get_board("greenhouse", tok)
            assert mid is not None and mid.verification_status == "candidate"
        reg.record_check_failure(board.id, error="err 5", failure_kind=trans_kind)
        done = reg.get_board("greenhouse", tok)
        assert done is not None and done.failure_count == 5 and done.verification_status == "rejected"


def test_check_single_board_applies_7200s_interval_on_both_not_modified_and_modified(
    tmp_path, monkeypatch
):
    assert settings.monitoring_board_interval_seconds == 7200

    async def _run():
        reg = _make_registry(tmp_path)
        cache = _make_cache(tmp_path)
        b_nm = reg.register_candidate(ats_provider="greenhouse", board_token="nm-co", discovery_source="serper")
        b_mod = reg.register_candidate(ats_provider="greenhouse", board_token="mod-co", discovery_source="serper")
        assert b_nm is not None and b_mod is not None

        class _FakeAdapter:
            async def check_board(self, board, client, **kwargs):
                if board.board_token == "nm-co":
                    return BoardCheckResult(success=True, not_modified=True)
                return BoardCheckResult(success=True, not_modified=False, listings=[])

        monkeypatch.setattr("src.monitoring.board_monitor.BOARD_ADAPTERS", {"greenhouse": _FakeAdapter()})
        monitor = BoardMonitor(registry=reg, cache=cache)
        now_before = time.time()
        async with httpx.AsyncClient() as client:
            await monitor.check_single_board(b_nm, client, cache_store=cache)
            await monitor.check_single_board(b_mod, client, cache_store=cache)

        upd_nm = reg.get_board("greenhouse", "nm-co")
        upd_mod = reg.get_board("greenhouse", "mod-co")
        assert upd_nm is not None and upd_nm.next_scheduled_check is not None
        assert upd_mod is not None and upd_mod.next_scheduled_check is not None
        assert (upd_nm.next_scheduled_check - now_before) >= 6400
        assert (upd_mod.next_scheduled_check - now_before) >= 6400

    asyncio.run(_run())


def test_poll_due_boards_stops_gracefully_at_run_budget_and_defers_remaining(
    tmp_path, monkeypatch
):
    async def _run():
        monkeypatch.setattr(settings, "monitoring_concurrency_limit", 1)
        monkeypatch.setattr(settings, "board_poll_timeout_seconds", 0.2)
        reg = _make_registry(tmp_path)
        cache = _make_cache(tmp_path)
        for idx in range(4):
            reg.register_candidate(ats_provider="greenhouse", board_token=f"budget-co-{idx}", discovery_source="serper")

        monitor = BoardMonitor(registry=reg, cache=cache)

        async def slow_check(board, client, cache_store=None):
            await asyncio.sleep(0.08)
            reg.record_check_success(board.id, active_job_count=0)
            return BoardCheckResult(success=True, not_modified=True)

        monkeypatch.setattr(monitor, "check_single_board", slow_check)
        async with httpx.AsyncClient() as client:
            await monitor.poll_due_boards(
                max_boards=4, client=client, cache_store=cache, run_budget_seconds=0.15
            )

        summary = monitor.last_run_summary
        assert summary is not None
        assert summary.budget_exhausted is True
        assert summary.boards_deferred > 0
        assert summary.boards_attempted + summary.boards_deferred == 4
        assert summary.duration_ms < 500
        assert FailureKind.TIMEOUT.value == "timeout"

    asyncio.run(_run())


def test_cron_monitor_validates_bounds_uses_330s_lease_and_returns_budget_fields(monkeypatch):
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(settings, "cron_secret", "test-cron-secret")

    mock_registry = MagicMock()
    mock_registry.acquire_lease.return_value = True
    mock_registry.get_monitoring_status.return_value = {
        "active_monitored_jobs": 100,
        "due_boards": 12,
        "unpolled_supported_candidates": 4,
    }
    mock_monitor = MagicMock()
    mock_monitor.registry = mock_registry
    mock_monitor.seed_curated_boards.return_value = []
    mock_monitor.poll_due_boards = AsyncMock(return_value=[])
    mock_monitor.last_run_summary = MagicMock(
        boards_attempted=15,
        boards_succeeded=14,
        boards_failed=0,
        boards_timed_out=1,
        boards_deferred=5,
        budget_exhausted=True,
        duration_ms=4200,
        failed_boards=[],
    )

    with (
        patch("src.monitoring.board_monitor.BoardMonitor", return_value=mock_monitor),
        TestClient(app) as client,
    ):
        assert (
            client.post(
                "/api/cron/monitor?max_boards=51&seed=false",
                headers={"Authorization": "Bearer test-cron-secret"},
            ).status_code
            == 422
        )
        for max_b in (20, 50):
            res = client.post(
                f"/api/cron/monitor?max_boards={max_b}&seed=false",
                headers={"Authorization": "Bearer test-cron-secret"},
            )
            assert res.status_code == 200
            body = res.json()
            assert body["boards_deferred"] == 5
            assert body["run_budget_exhausted"] is True
            assert body["duration_ms"] == 4200
            holder_arg = mock_registry.acquire_lease.call_args.args[1]
            mock_registry.acquire_lease.assert_called_with(
                "board_monitor", holder_arg, ttl_seconds=330.0
            )
            assert holder_arg.startswith("cron-")
            mock_monitor.poll_due_boards.assert_called_with(
                max_boards=max_b, run_budget_seconds=settings.cron_run_budget_seconds
            )
