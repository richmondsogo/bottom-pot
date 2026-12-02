"""Tests for batched Serper page-1 cache reads and atomic per-request budget reservations."""

from __future__ import annotations

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

from src.core.models import SearchParams
from src.core.settings import ATS_PLATFORMS, settings
from src.discovery.search_pipeline import DoneEvent, SearchOrchestrator, _cache
from src.storage.cache_store import CacheStore, cache_store


def _make_sqlite_store(tmp_path) -> CacheStore:
    db_file = tmp_path / "serper_batch_test.sqlite"
    return CacheStore(db_path=str(db_file))


def test_get_serper_cache_batch_single_connection_and_expiry(tmp_path):
    store = _make_sqlite_store(tmp_path)
    store.set_serper_cache("k1", {"organic": [{"title": "Role 1"}]}, ttl_hours=1.0)
    store.set_serper_cache("k2", {"organic": [{"title": "Role 2"}]}, ttl_hours=1.0)

    # Expired key
    with store._get_connection() as conn:
        conn.execute(
            """
            INSERT INTO serper_cache (key, response_json, created_at, expires_at)
            VALUES (?, ?, ?, ?)
            """,
            ("k_expired", json.dumps({"organic": []}), time.time() - 100, time.time() - 10),
        )
        conn.commit()

    conn_calls = 0
    orig_get_conn = store._get_connection

    @contextmanager
    def spy_conn(*args, **kwargs):
        nonlocal conn_calls
        conn_calls += 1
        with orig_get_conn(*args, **kwargs) as conn:
            yield conn

    keys = ["k1", "k2", "k_expired"] + [f"k_miss_{i}" for i in range(7)]
    with patch.object(store, "_get_connection", side_effect=spy_conn):
        hits = store.get_serper_cache_batch(keys)

    assert conn_calls == 1
    assert set(hits.keys()) == {"k1", "k2"}
    assert hits["k1"]["organic"][0]["title"] == "Role 1"
    assert hits["k2"]["organic"][0]["title"] == "Role 2"

    # Empty input must not touch DB
    conn_calls = 0
    with patch.object(store, "_get_connection", side_effect=spy_conn):
        assert store.get_serper_cache_batch([]) == {}
    assert conn_calls == 0


def test_get_serper_cache_batch_honors_get_serper_cache_monkeypatch(tmp_path):
    store = _make_sqlite_store(tmp_path)
    store.get_serper_cache = lambda k: {"organic": [{"title": k}]} if k == "patched" else None  # type: ignore[method-assign]
    hits = store.get_serper_cache_batch(["patched", "other"])
    assert hits == {"patched": {"organic": [{"title": "patched"}]}}


def test_get_serper_cache_batch_stays_batched_after_monkeypatch_undo(tmp_path):
    store = _make_sqlite_store(tmp_path)
    store.set_serper_cache("k1", {"organic": [{"title": "One"}]}, ttl_hours=12)

    mp = pytest.MonkeyPatch()
    mp.setattr(store, "get_serper_cache", lambda _k: {"organic": [{"title": "Patched"}]})
    assert store.get_serper_cache_batch(["k1"]) == {"k1": {"organic": [{"title": "Patched"}]}}
    mp.undo()
    # pytest.MonkeyPatch.undo() stores the restored bound method in store.__dict__
    assert "get_serper_cache" in store.__dict__

    sql_seen: list[str] = []
    orig_get_conn = store._get_connection

    @contextmanager
    def _spy_conn(*args, **kwargs):
        with orig_get_conn(*args, **kwargs) as conn:
            class _Proxy:
                def execute(self, sql, params=()):
                    sql_seen.append(" ".join(sql.split()))
                    return conn.execute(sql, params)

                def __getattr__(self, name):
                    return getattr(conn, name)

            yield _Proxy()

    store._get_connection = _spy_conn  # type: ignore[method-assign]
    hits = store.get_serper_cache_batch(["k1", "k2"])
    assert hits == {"k1": {"organic": [{"title": "One"}]}}
    assert any("SELECT key, response_json FROM serper_cache WHERE key IN" in s for s in sql_seen)
    assert not any("SELECT response_json FROM serper_cache WHERE key =" in s for s in sql_seen)


def test_reserve_daily_budget_partial_grant_release_and_rollover(tmp_path):
    store = _make_sqlite_store(tmp_path)
    day1 = "2026-12-01"
    day2 = "2026-12-02"

    granted, new_count = store.reserve_daily_budget(requested=4, budget_limit=6, day_utc=day1)
    assert (granted, new_count) == (4, 4)

    # Request 10 when only 2 remain -> partial grant of 2
    granted, new_count = store.reserve_daily_budget(requested=10, budget_limit=6, day_utc=day1)
    assert (granted, new_count) == (2, 6)

    # Exhausted -> 0 granted
    granted, new_count = store.reserve_daily_budget(requested=10, budget_limit=6, day_utc=day1)
    assert (granted, new_count) == (0, 6)

    # Rollover to next day starts fresh
    granted_d2, count_d2 = store.reserve_daily_budget(requested=3, budget_limit=6, day_utc=day2)
    assert (granted_d2, count_d2) == (3, 3)

    # Release unused slots and clamp at 0
    remaining = store.release_daily_budget(2, day_utc=day1)
    assert remaining == 4
    assert store.release_daily_budget(99, day_utc=day1) == 0


def test_reserve_daily_budget_atomic_under_concurrent_threads(tmp_path):
    store = _make_sqlite_store(tmp_path)
    day = "2026-12-02"

    def worker(_i: int) -> tuple[int, int]:
        return store.reserve_daily_budget(requested=3, budget_limit=6, day_utc=day)

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(worker, range(20)))

    total_granted = sum(g for g, _ in results)
    assert total_granted == 6
    assert all(c <= 6 for _, c in results)

    # DB row reflects exact cap with no overshoot
    with store._get_connection() as conn:
        row = conn.execute(
            "SELECT call_count FROM serper_daily_budget WHERE day_utc = ?", (day,)
        ).fetchone()
    assert row is not None and int(row[0]) == 6


def test_postgres_reserve_and_release_sql_contract(tmp_path):
    store = _make_sqlite_store(tmp_path)
    executed: list[tuple[str, tuple]] = []

    class _FakePgConn:
        is_postgres = True
        in_transaction = True

        def execute(self, sql: str, params=()):
            executed.append((" ".join(sql.split()), tuple(params)))
            if "RETURNING (b.call_count - old.prev_count)" in sql:
                return SimpleNamespace(fetchone=lambda: (2, 6))
            if "RETURNING call_count" in sql:
                return SimpleNamespace(fetchone=lambda: (4,))
            return SimpleNamespace(fetchone=lambda: None)

        def commit(self) -> None:
            pass

    @contextmanager
    def fake_pg_conn(*args, **kwargs):
        yield _FakePgConn()

    with patch.object(store, "_get_connection", side_effect=fake_pg_conn):
        granted, count = store.reserve_daily_budget(requested=5, budget_limit=6, day_utc="2026-12-02")
        released = store.release_daily_budget(2, day_utc="2026-12-02")

    assert (granted, count) == (2, 6)
    assert released == 4
    assert len(executed) == 3
    assert "INSERT INTO serper_daily_budget" in executed[0][0]
    assert "ON CONFLICT(day_utc) DO NOTHING" in executed[0][0]
    assert "FOR UPDATE" in executed[1][0]
    assert "LEAST(?, GREATEST(0, ? - b.call_count))" in executed[1][0]
    assert "GREATEST(0, call_count - ?)" in executed[2][0]


@pytest.mark.anyio
async def test_ten_platform_serper_uses_one_cache_read_and_one_budget_reservation(monkeypatch):
    _cache.clear()
    cache_store.clear()
    monkeypatch.setattr(settings, "serper_api_key", "fake-key")
    monkeypatch.setattr(settings, "serper_mode", "live")
    monkeypatch.setattr(settings, "serper_max_pages", 1)
    monkeypatch.setattr(settings, "max_serper_queries_per_search", 10)
    monkeypatch.setattr(settings, "serper_daily_budget", 100)
    monkeypatch.setattr(settings, "direct_board_max_probes_per_request", 0)

    platforms = [p.name for p in ATS_PLATFORMS]
    assert len(platforms) == 10

    orchestrator = SearchOrchestrator()
    monkeypatch.setattr(
        orchestrator,
        "_search_monitored_store",
        lambda *a, **kw: asyncio.sleep(0, result=("monitored_store", [], True)),
    )

    budget_cache_ops: list[str] = []
    db_sql_log: list[str] = []
    orig_batch_get = cache_store.get_serper_cache_batch
    orig_reserve = cache_store.reserve_daily_budget
    orig_get_conn = cache_store._get_connection

    class _ConnProxy:
        def __init__(self, inner):
            self._inner = inner

        def execute(self, sql: str, params=()):
            norm = " ".join(sql.split())
            if "SELECT key, response_json FROM serper_cache" in norm:
                db_sql_log.append("cache_select_batch")
            elif "SELECT response_json FROM serper_cache WHERE key =" in norm:
                db_sql_log.append("cache_select_single")
            elif "FROM serper_daily_budget" in norm or "INTO serper_daily_budget" in norm:
                if "UPDATE" in norm or "SELECT" in norm:
                    db_sql_log.append("budget_sql")
            return self._inner.execute(sql, params)

        def __getattr__(self, name):
            return getattr(self._inner, name)

    @contextmanager
    def spy_conn(*args, **kwargs):
        with orig_get_conn(*args, **kwargs) as conn:
            yield _ConnProxy(conn)

    def spy_batch_get(keys):
        budget_cache_ops.append(f"get_batch:{len(keys)}")
        return orig_batch_get(keys)

    def spy_reserve(*args, **kwargs):
        budget_cache_ops.append("reserve")
        return orig_reserve(*args, **kwargs)

    monkeypatch.setattr(cache_store, "_get_connection", spy_conn)
    monkeypatch.setattr(cache_store, "get_serper_cache_batch", spy_batch_get)
    monkeypatch.setattr(cache_store, "reserve_daily_budget", spy_reserve)

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"organic": []})

    params = SearchParams(job_title="BatchCacheBudgetCheck", include_nigerian_sites=False, live_discovery=True)

    # Run 1: all 10 platforms miss cache -> 1 batch cache read + 1 atomic reserve = 2 round trips (not 20)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events1 = [e async for e in orchestrator.run(params, platforms=platforms, client=client)]
    done1 = next(p for ev, p in events1 if ev == "done")
    assert done1.serper_calls == 10
    assert budget_cache_ops == ["get_batch:10", "reserve"]
    assert db_sql_log.count("cache_select_batch") == 1
    assert db_sql_log.count("cache_select_single") == 0
    assert any(s == "budget_sql" for s in db_sql_log)

    # Run 2 (warm Serper cache, cleared canonical cache): 1 batch cache read, 0 budget calls
    _cache.clear()
    budget_cache_ops.clear()
    db_sql_log.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events2 = [e async for e in orchestrator.run(params, platforms=platforms, client=client)]
    done2 = next(p for ev, p in events2 if ev == "done")
    assert done2.serper_cache_hits == 10
    assert done2.serper_calls == 0
    assert budget_cache_ops == ["get_batch:10"]
    assert db_sql_log == ["cache_select_batch"]

    # Run 3 (exhausted budget = 0 on fresh query): 10 misses -> 1 batch cache read + 1 budget reserve = 2 round trips
    _cache.clear()
    budget_cache_ops.clear()
    db_sql_log.clear()
    monkeypatch.setattr(settings, "serper_daily_budget", 0)
    params_ex = SearchParams(job_title="BatchCacheBudgetExhausted", include_nigerian_sites=False, live_discovery=True)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events3 = [e async for e in orchestrator.run(params_ex, platforms=platforms, client=client)]
    done3 = next(p for ev, p in events3 if ev == "done")
    assert done3.budget_exhausted is True
    assert done3.serper_calls == 0
    assert budget_cache_ops == ["get_batch:10", "reserve"]
    assert db_sql_log.count("cache_select_batch") == 1
    assert db_sql_log.count("cache_select_single") == 0


@pytest.mark.anyio
async def test_repeat_query_when_budget_exhausted_is_never_canonically_cached_and_hits_serper_cache(monkeypatch):
    _cache.clear()
    cache_store.clear()
    monkeypatch.setattr(settings, "serper_api_key", "fake-key")
    monkeypatch.setattr(settings, "serper_mode", "live")
    monkeypatch.setattr(settings, "serper_max_pages", 1)
    monkeypatch.setattr(settings, "serper_daily_budget", 1)
    monkeypatch.setattr(settings, "direct_board_max_probes_per_request", 0)

    orchestrator = SearchOrchestrator()
    monkeypatch.setattr(
        orchestrator,
        "_search_monitored_store",
        lambda *a, **kw: asyncio.sleep(0, result=("monitored_store", [], True)),
    )

    serper_http_calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal serper_http_calls
        if "google.serper.dev" in str(req.url):
            serper_http_calls += 1
            return httpx.Response(
                200,
                json={
                    "organic": [
                        {
                            "title": "ExhaustBudgetRole",
                            "link": "https://boards.greenhouse.io/acme/jobs/101",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "id": 101,
                "title": "ExhaustBudgetRole",
                "absolute_url": "https://boards.greenhouse.io/acme/jobs/101",
                "location": {"name": "Remote"},
                "content": "<p>Build backend systems</p>",
            },
        )

    params = SearchParams(job_title="ExhaustBudgetRole", include_nigerian_sites=False, live_discovery=True)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events1 = [e async for e in orchestrator.run(params, platforms=["greenhouse", "lever"], client=client)]
    done1 = next(p for ev, p in events1 if ev == "done")
    assert done1.budget_exhausted is True
    assert done1.serper_calls == 1
    assert serper_http_calls == 1
    assert len(_cache) == 0

    # Repeat identical query while budget still exhausted:
    # greenhouse serves from serper_cache, lever sees budget exhausted -> NO HTTP call, still not canonically cached.
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events2 = [e async for e in orchestrator.run(params, platforms=["greenhouse", "lever"], client=client)]
    done2 = next(p for ev, p in events2 if ev == "done")
    assert isinstance(done2, DoneEvent)
    assert done2.cached is False
    assert done2.budget_exhausted is True
    assert done2.serper_cache_hits == 1
    assert done2.serper_calls == 0
    assert serper_http_calls == 1
    assert len(_cache) == 0

    # Raise budget -> remaining platform runs and canonical cache now stores healthy result
    monkeypatch.setattr(settings, "serper_daily_budget", 5)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events3 = [e async for e in orchestrator.run(params, platforms=["greenhouse", "lever"], client=client)]
    done3 = next(p for ev, p in events3 if ev == "done")
    assert done3.budget_exhausted is False
    assert done3.serper_cache_hits == 1
    assert done3.serper_calls == 1
    assert serper_http_calls == 2
    assert len(_cache) == 1


@pytest.mark.anyio
async def test_concurrent_orchestrator_searches_never_exceed_daily_budget(monkeypatch):
    _cache.clear()
    cache_store.clear()
    monkeypatch.setattr(settings, "serper_api_key", "fake-key")
    monkeypatch.setattr(settings, "serper_mode", "live")
    monkeypatch.setattr(settings, "serper_max_pages", 1)
    monkeypatch.setattr(settings, "serper_daily_budget", 3)
    monkeypatch.setattr(settings, "direct_board_max_probes_per_request", 0)

    orchestrator = SearchOrchestrator()
    monkeypatch.setattr(
        orchestrator,
        "_search_monitored_store",
        lambda *a, **kw: asyncio.sleep(0, result=("monitored_store", [], True)),
    )

    serper_http_calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal serper_http_calls
        if "google.serper.dev" in str(req.url):
            serper_http_calls += 1
        return httpx.Response(200, json={"organic": []})

    async def run_one(idx: int) -> DoneEvent:
        params = SearchParams(
            job_title=f"ConcurrentBudgetRole{idx}",
            include_nigerian_sites=False,
            live_discovery=True,
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            events = [e async for e in orchestrator.run(params, platforms=["greenhouse", "lever"], client=client)]
        return next(p for ev, p in events if ev == "done")

    dones = await asyncio.gather(*(run_one(i) for i in range(5)))
    assert serper_http_calls == 3
    assert sum(d.serper_calls for d in dones) == 3
    assert any(d.budget_exhausted for d in dones)


@pytest.mark.anyio
async def test_unused_reserved_budget_slots_refunded_on_early_halt(monkeypatch):
    _cache.clear()
    cache_store.clear()
    monkeypatch.setattr(settings, "serper_api_key", "fake-key")
    monkeypatch.setattr(settings, "serper_mode", "live")
    monkeypatch.setattr(settings, "serper_max_pages", 1)
    monkeypatch.setattr(settings, "serper_daily_budget", 20)
    monkeypatch.setattr(settings, "direct_board_max_probes_per_request", 0)

    orchestrator = SearchOrchestrator()
    # Monitored store returns >= 1 listing and client stops via max_results=1 while Serper tasks were queued/halted
    from datetime import datetime, timezone

    from src.core.models import JobListing

    now = datetime.now(timezone.utc)
    listing = JobListing(
        id="mon-1",
        title="EarlyHaltRole",
        company="Acme",
        url="https://boards.greenhouse.io/acme/jobs/1",
        apply_url="https://boards.greenhouse.io/acme/jobs/1",
        source_url="https://boards.greenhouse.io/acme/jobs/1",
        location="Remote",
        provider="greenhouse",
        ats_source="greenhouse",
        data_source="api",
        query_used="EarlyHaltRole",
        posted_at=now,
        scraped_at=now,
    )

    monkeypatch.setattr(
        orchestrator,
        "_search_monitored_store",
        lambda *a, **kw: asyncio.sleep(0, result=("monitored_store", [listing], True)),
    )

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"organic": []})

    params = SearchParams(
        job_title="EarlyHaltRole",
        include_nigerian_sites=False,
        live_discovery=True,
        max_results=1,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events = [
            e
            async for e in orchestrator.run(
                params, platforms=[p.name for p in ATS_PLATFORMS], client=client
            )
        ]
    done = next(p for ev, p in events if ev == "done")
    assert cache_store.get_daily_budget_count() == done.serper_calls
