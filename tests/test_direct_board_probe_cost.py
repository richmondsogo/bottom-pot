"""Tests for direct-board negative caching, registry lookup, probe cap, and streaming."""

from __future__ import annotations

import asyncio
import socket
import time

import httpx
import pytest

from src.ats.direct_board_router import (
    DIRECT_BOARD_PROVIDERS,
    probe_single_board_with_outcome,
)
from src.core.models import SearchParams
from src.core.settings import settings
from src.discovery.search_pipeline import SearchOrchestrator, _cache
from src.storage.cache_store import CacheStore
from src.storage.company_board_registry import CompanyBoardRegistry


@pytest.mark.anyio
async def test_role_word_query_makes_zero_external_requests_on_second_run(tmp_path, monkeypatch):
    from src.discovery import search_pipeline as sp_mod

    _cache.clear()
    db_file = str(tmp_path / "neg_cache.sqlite")
    reg = CompanyBoardRegistry(db_path=db_file)
    cache = CacheStore(db_path=db_file)
    monkeypatch.setattr(sp_mod, "company_board_registry", reg)
    monkeypatch.setattr(sp_mod, "cache_store", cache)
    monkeypatch.setattr(settings, "serper_api_key", "")

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if "recruitee.com" in str(request.url):
            raise httpx.ConnectError(
                "DNS failure",
                request=request,
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        "src.ats.direct_board_router._is_nxdomain_error",
        lambda exc: "DNS failure" in str(exc),
    )

    orchestrator = SearchOrchestrator()
    params = SearchParams(job_title="nurse", include_nigerian_sites=False)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events1 = [e async for e in orchestrator.run(params, client=client)]
    assert len(calls) == len(DIRECT_BOARD_PROVIDERS)
    assert any(e[0] == "done" for e in events1)

    # Verify second run skips all 9 negative-cached probes before any network call
    calls.clear()
    _cache.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events2 = [e async for e in orchestrator.run(params, client=client)]
    assert calls == []
    assert any(e[0] == "done" for e in events2)


@pytest.mark.anyio
async def test_known_company_routes_even_with_negative_cache_and_skips_other_providers(tmp_path, monkeypatch):
    from src.discovery import search_pipeline as sp_mod

    _cache.clear()
    db_file = str(tmp_path / "known_co.sqlite")
    reg = CompanyBoardRegistry(db_path=db_file)
    cache = CacheStore(db_path=db_file)
    monkeypatch.setattr(sp_mod, "company_board_registry", reg)
    monkeypatch.setattr(sp_mod, "cache_store", cache)
    monkeypatch.setattr(settings, "serper_api_key", "")

    reg.register_candidate(
        company_name="Acme Corp",
        ats_provider="greenhouse",
        board_token="acme",
        board_url="https://boards.greenhouse.io/acme",
    )
    # Even if an old negative-cache entry existed, known companies bypass negative suppression
    cache.set_board_probe_negative_cache("greenhouse", "acme", "http_404")

    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        requested_urls.append(u)
        if "boards-api.greenhouse.io/v1/boards/acme/jobs" in u:
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 77,
                            "title": "Platform Engineer",
                            "absolute_url": "https://boards.greenhouse.io/acme/jobs/77",
                            "location": {"name": "Remote"},
                        }
                    ]
                },
            )
        return httpx.Response(404)

    orchestrator = SearchOrchestrator()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events = [
            e
            async for e in orchestrator.run(
                SearchParams(job_title="acme", include_nigerian_sites=False),
                client=client,
            )
        ]

    # Routed only to known Greenhouse board (plus optional GH identity enrichment), never Lever/Ashby/etc.
    assert all("greenhouse" in u for u in requested_urls)
    results = [j for ev, p in events if ev == "results" for j in p.batch]
    assert [j.id for j in results] == ["greenhouse:acme:77"]


@pytest.mark.anyio
async def test_transient_failures_429_5xx_and_timeout_are_never_cached(tmp_path, monkeypatch):
    from src.discovery import search_pipeline as sp_mod

    _cache.clear()
    db_file = str(tmp_path / "transient.sqlite")
    reg = CompanyBoardRegistry(db_path=db_file)
    cache = CacheStore(db_path=db_file)
    monkeypatch.setattr(sp_mod, "company_board_registry", reg)
    monkeypatch.setattr(sp_mod, "cache_store", cache)
    monkeypatch.setattr(settings, "serper_api_key", "")

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        calls.append(u)
        if "boards-api.greenhouse.io" in u:
            return httpx.Response(429)
        if "api.lever.co" in u:
            return httpx.Response(503)
        raise httpx.ReadTimeout("timed out", request=request)

    orchestrator = SearchOrchestrator()
    params = SearchParams(job_title="transientco", include_nigerian_sites=False)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        _ = [
            e
            async for e in orchestrator.run(
                params,
                platforms=["greenhouse", "lever", "ashby"],
                client=client,
            )
        ]

    assert len(calls) == 3
    for prov in ("greenhouse", "lever", "ashby"):
        assert cache.get_board_probe_negative_cache(prov, "transientco") is None

    # Second run must retry all 3 because none were negative-cached
    calls.clear()
    _cache.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        _ = [
            e
            async for e in orchestrator.run(
                params,
                platforms=["greenhouse", "lever", "ashby"],
                client=client,
            )
        ]
    assert len(calls) == 3


@pytest.mark.anyio
async def test_later_created_board_found_after_7_day_ttl_expires(tmp_path, monkeypatch):
    from src.discovery import search_pipeline as sp_mod

    _cache.clear()
    db_file = str(tmp_path / "ttl_expire.sqlite")
    reg = CompanyBoardRegistry(db_path=db_file)
    cache = CacheStore(db_path=db_file)
    monkeypatch.setattr(sp_mod, "company_board_registry", reg)
    monkeypatch.setattr(sp_mod, "cache_store", cache)
    monkeypatch.setattr(settings, "serper_api_key", "")

    fake_now = [1_700_000_000.0]
    monkeypatch.setattr("src.storage.cache_store.time.time", lambda: fake_now[0])
    board_exists = [False]

    def handler(request: httpx.Request) -> httpx.Response:
        if "boards-api.greenhouse.io/v1/boards/newstartup/jobs" in str(request.url) and board_exists[0]:
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 901,
                            "title": "Founding Engineer",
                            "absolute_url": "https://boards.greenhouse.io/newstartup/jobs/901",
                            "location": {"name": "Remote"},
                        }
                    ]
                },
            )
        return httpx.Response(404)

    orchestrator = SearchOrchestrator()
    params = SearchParams(job_title="newstartup", include_nigerian_sites=False)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events1 = [e async for e in orchestrator.run(params, platforms=["greenhouse"], client=client)]
    assert [j for ev, p in events1 if ev == "results" for j in p.batch] == []
    assert cache.get_board_probe_negative_cache("greenhouse", "newstartup") == "http_404"

    # Board created later, but within 7 days still suppressed
    board_exists[0] = True
    fake_now[0] += 6 * 86400
    _cache.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events_mid = [e async for e in orchestrator.run(params, platforms=["greenhouse"], client=client)]
    assert [j for ev, p in events_mid if ev == "results" for j in p.batch] == []

    # Advance past 7-day TTL -> board is probed again and discovered
    fake_now[0] += 2 * 86400
    _cache.clear()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        events2 = [e async for e in orchestrator.run(params, platforms=["greenhouse"], client=client)]
    found = [j for ev, p in events2 if ev == "results" for j in p.batch]
    assert [j.id for j in found] == ["greenhouse:newstartup:901"]


@pytest.mark.anyio
async def test_direct_board_probes_stream_per_probe_and_respect_cap(tmp_path, monkeypatch):
    from src.discovery import search_pipeline as sp_mod

    _cache.clear()
    db_file = str(tmp_path / "stream_cap.sqlite")
    reg = CompanyBoardRegistry(db_path=db_file)
    cache = CacheStore(db_path=db_file)
    monkeypatch.setattr(sp_mod, "company_board_registry", reg)
    monkeypatch.setattr(sp_mod, "cache_store", cache)
    monkeypatch.setattr(settings, "serper_api_key", "")
    monkeypatch.setattr(settings, "direct_board_max_probes_per_request", 2)

    probed_providers: list[str] = []
    stream_times: dict[str, float] = {}
    t0 = time.monotonic()

    async def fake_single_probe(provider: str, slug: str, client):
        probed_providers.append(provider)
        if provider == "greenhouse":
            await asyncio.sleep(0.01)
            from tests.test_contracts_and_observability import _listing

            job = _listing()
            job.id = "greenhouse:fastco:1"
            job.provider = "greenhouse"
            job.ats_source = "greenhouse"
            job.company_slug = slug
            from src.ats.direct_board_router import DirectBoardProbeResult

            return DirectBoardProbeResult(provider, slug, [job])
        await asyncio.sleep(1.0)
        from src.ats.direct_board_router import DirectBoardProbeResult

        return DirectBoardProbeResult(provider, slug, [])

    monkeypatch.setattr(sp_mod, "probe_single_board_with_outcome", fake_single_probe)
    monkeypatch.setattr(settings, "serper_mode", "fallback")

    orchestrator = SearchOrchestrator()
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(404))) as client:
        async for ev, payload in orchestrator.run(
            SearchParams(job_title="fastco", include_nigerian_sites=False),
            platforms=["greenhouse", "lever", "ashby", "workable"],
            client=client,
        ):
            if ev == "results" and payload.batch and "first_result" not in stream_times:
                stream_times["first_result"] = time.monotonic() - t0
            elif ev == "done":
                stream_times["done"] = time.monotonic() - t0

    # Cap limited probes to 2 out of 4 providers, and fast probe streamed before slow probe finished
    assert len(probed_providers) == 2
    assert "first_result" in stream_times
    assert stream_times["done"] >= 0.95
    assert stream_times["done"] - stream_times["first_result"] >= 0.4


@pytest.mark.anyio
async def test_nxdomain_gaierror_is_marked_cacheable_while_timeout_is_not():
    def nxdomain_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("lookup failed", request=request) from socket.gaierror(
            getattr(socket, "EAI_NONAME", 11001),
            "Name or service not known",
        )

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(nxdomain_handler)) as c1:
        res_nx = await probe_single_board_with_outcome("recruitee", "missingco", c1)
        assert res_nx.cacheable_miss_reason == "nxdomain"

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler)) as c2:
        res_to = await probe_single_board_with_outcome("recruitee", "slowco", c2)
        assert res_to.cacheable_miss_reason is None
