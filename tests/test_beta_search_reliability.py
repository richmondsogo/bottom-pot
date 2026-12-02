"""Regression tests for Workstream 1: search reliability, query validation, and quality."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone

import httpx
from fastapi.testclient import TestClient

from src.api.main import app, limiter
from src.core.models import DoneEvent, JobEligibility, JobListing, ResultsBatch, SearchParams
from src.core.settings import settings
from src.discovery.search_pipeline import SearchOrchestrator, _cache
from src.discovery.search_resilience import apply_search_filters, sanitize_serper_organic_items


def _make_job(**overrides) -> JobListing:
    defaults = dict(
        id="job-rel-1",
        provider="greenhouse",
        data_source="api",
        title="Product Designer",
        company="Monzo",
        company_slug="monzo",
        location="Remote",
        is_remote=True,
        work_model="remote",
        scraped_at=datetime.now(timezone.utc),
        apply_url="https://boards.greenhouse.io/monzo/jobs/123",
        source_url="https://boards.greenhouse.io/monzo/jobs/123",
        query_used="Product Designer",
        ats_source="greenhouse",
    )
    defaults.update(overrides)
    return JobListing(**defaults)


def test_slow_nigerian_provider_does_not_delay_fallback_or_drop_healthy_results(monkeypatch):
    """A hanging Nigerian scraper hits provider timeout while healthy ATS results arrive quickly."""
    async def _run():
        _cache.clear()
        monkeypatch.setattr(settings, "serper_mode", "fallback")
        monkeypatch.setattr(settings, "serper_fallback_min_results", 10)
        monkeypatch.setattr(settings, "provider_timeout_nigerian_seconds", 0.15)
        monkeypatch.setattr(settings, "provider_timeout_ats_seconds", 2.0)
        monkeypatch.setattr(settings, "search_hard_timeout_seconds", 5)

        pipeline = SearchOrchestrator()
        fallback_started = asyncio.Event()

        async def fake_monitored_store(params, platforms, stats=None):
            return (
                "monitored_store",
                [
                    _make_job(
                        id="greenhouse:monzo:1",
                        title="Product Designer",
                        apply_url="https://boards.greenhouse.io/monzo/jobs/1",
                        source_url="https://boards.greenhouse.io/monzo/jobs/1",
                    )
                ],
                False,
            )

        async def fake_ats_serper(platform, query_str, params, client, stats=None, is_halted=None):
            fallback_started.set()
            return (
                platform,
                [
                    _make_job(
                        id=f"{platform}:paystack:2",
                        provider=platform,
                        ats_source=platform,
                        title="Senior Product Designer",
                        apply_url=f"https://example.com/{platform}/2",
                        source_url=f"https://example.com/{platform}/2",
                    )
                ],
                1,
            )

        async def slow_nigerian(scraper, params, client):
            # Fallback must already be able to trigger without waiting for a 10s Nigerian hang
            await asyncio.sleep(5.0)
            return (scraper.site_name, [], False)

        monkeypatch.setattr(pipeline, "_search_monitored_store", fake_monitored_store)
        monkeypatch.setattr(pipeline, "_search_ats_serper", fake_ats_serper)
        monkeypatch.setattr(pipeline, "_search_nigerian_scraper", slow_nigerian)

        events = []

        async def collect():
            async for ev in pipeline.run(
                SearchParams(job_title="Product Designer", remote=True),
                platforms=["greenhouse", "jobberman"],
            ):
                events.append(ev)

        await asyncio.wait_for(collect(), timeout=2.0)
        assert fallback_started.is_set()

        batches = [ev for name, ev in events if name == "results" and isinstance(ev, ResultsBatch)]
        done = next(ev for name, ev in events if name == "done" and isinstance(ev, DoneEvent))
        collected_titles = [j.title for b in batches for j in b.batch]
        assert "Product Designer" in collected_titles
        assert "Senior Product Designer" in collected_titles
        assert done.partial is True
        assert done.unavailable_source_count >= 1
        assert "jobberman" in done.providers_skipped

    asyncio.run(_run())


def test_failed_provider_preserves_healthy_results_and_marks_partial(monkeypatch):
    """When one provider raises or returns error, healthy providers still yield results with partial=True."""
    async def _run():
        _cache.clear()
        monkeypatch.setattr(settings, "serper_mode", "live")
        monkeypatch.setattr(settings, "search_hard_timeout_seconds", 5)

        pipeline = SearchOrchestrator()
        monkeypatch.setattr(
            pipeline,
            "_search_monitored_store",
            lambda *a, **kw: asyncio.sleep(0, result=("monitored_store", [], False)),
        )
        monkeypatch.setattr(
            pipeline,
            "_search_direct_boards",
            lambda *a, **kw: asyncio.sleep(0, result=("direct_board_routing", [], False)),
        )

        async def flaky_ats(platform, query_str, params, client, stats=None, is_halted=None):
            if platform == "lever":
                raise httpx.ConnectError("upstream failed")
            return (
                platform,
                [
                    _make_job(
                        id=f"{platform}:ok:1",
                        provider=platform,
                        ats_source=platform,
                        apply_url=f"https://jobs.example.com/{platform}/1",
                        source_url=f"https://jobs.example.com/{platform}/1",
                    )
                ],
                1,
            )

        monkeypatch.setattr(pipeline, "_search_ats_serper", flaky_ats)

        events = [
            ev
            async for ev in pipeline.run(
                SearchParams(job_title="Product Designer", remote=True),
                platforms=["greenhouse", "lever"],
            )
        ]
        done = next(ev for name, ev in events if name == "done" and isinstance(ev, DoneEvent))
        batches = [
            j
            for name, ev in events
            if name == "results" and isinstance(ev, ResultsBatch)
            for j in ev.batch
        ]
        assert len(batches) == 1
        assert done.total == 1
        assert done.partial is True
        assert done.unavailable_source_count >= 1
        assert "lever" in done.providers_skipped

    asyncio.run(_run())


def test_hard_timeout_preserves_partial_results_and_sets_timed_out_flag(monkeypatch):
    """Overall hard timeout stops waiting cleanly, retains collected jobs, and flags timed_out=True."""
    async def _run():
        _cache.clear()
        monkeypatch.setattr(settings, "serper_mode", "live")
        monkeypatch.setattr(settings, "search_hard_timeout_seconds", 0.2)
        monkeypatch.setattr(settings, "provider_timeout_ats_seconds", 5.0)

        pipeline = SearchOrchestrator()
        monkeypatch.setattr(
            pipeline,
            "_search_monitored_store",
            lambda *a, **kw: asyncio.sleep(0, result=("monitored_store", [], False)),
        )
        monkeypatch.setattr(
            pipeline,
            "_search_direct_boards",
            lambda *a, **kw: asyncio.sleep(0, result=("direct_board_routing", [], False)),
        )

        async def mixed_speed(platform, query_str, params, client, stats=None, is_halted=None):
            if platform == "ashby":
                await asyncio.sleep(2.0)
                return (platform, [], 0)
            return (
                platform,
                [
                    _make_job(
                        id=f"{platform}:fast:1",
                        provider=platform,
                        ats_source=platform,
                        apply_url="https://boards.greenhouse.io/acme/jobs/10",
                        source_url="https://boards.greenhouse.io/acme/jobs/10",
                    )
                ],
                1,
            )

        monkeypatch.setattr(pipeline, "_search_ats_serper", mixed_speed)

        events = [
            ev
            async for ev in pipeline.run(
                SearchParams(job_title="Product Designer", remote=True),
                platforms=["greenhouse", "ashby"],
            )
        ]
        done = next(ev for name, ev in events if name == "done" and isinstance(ev, DoneEvent))
        batches = [
            j
            for name, ev in events
            if name == "results" and isinstance(ev, ResultsBatch)
            for j in ev.batch
        ]
        assert len(batches) == 1
        assert done.partial is True
        assert done.timed_out is True
        assert done.unavailable_source_count >= 1

    asyncio.run(_run())


def test_duplicate_jobs_deduplicated_across_sources(monkeypatch):
    """Same job URL across monitored store, direct boards, and ATS search emits only once."""
    async def _run():
        _cache.clear()
        monkeypatch.setattr(settings, "serper_mode", "live")
        monkeypatch.setattr(settings, "search_hard_timeout_seconds", 5)

        pipeline = SearchOrchestrator()
        dup_url = "https://boards.greenhouse.io/monzo/jobs/999"

        monkeypatch.setattr(
            pipeline,
            "_search_monitored_store",
            lambda *a, **kw: asyncio.sleep(
                0,
                result=("monitored_store", [_make_job(id="m-1", apply_url=dup_url, source_url=dup_url)], False),
            ),
        )
        monkeypatch.setattr(
            pipeline,
            "_search_direct_boards",
            lambda *a, **kw: asyncio.sleep(
                0,
                result=("direct_board_routing", [_make_job(id="d-1", apply_url=dup_url, source_url=dup_url)], False),
            ),
        )
        monkeypatch.setattr(
            pipeline,
            "_search_ats_serper",
            lambda platform, *a, **kw: asyncio.sleep(
                0,
                result=(platform, [_make_job(id="s-1", apply_url=dup_url, source_url=dup_url)], 1),
            ),
        )

        events = [
            ev
            async for ev in pipeline.run(
                SearchParams(job_title="Product Designer", remote=True),
                platforms=["greenhouse"],
            )
        ]
        all_jobs = [
            j
            for name, ev in events
            if name == "results" and isinstance(ev, ResultsBatch)
            for j in ev.batch
        ]
        done = next(ev for name, ev in events if name == "done" and isinstance(ev, DoneEvent))
        assert len(all_jobs) == 1
        assert done.total == 1

    asyncio.run(_run())


def test_direct_boards_relevance_filter_rejects_irrelevant_roles(monkeypatch):
    """Direct company board probing must not surface unrelated roles when a role is also queried."""
    async def _run():
        async def fake_probe(slugs, client, platforms=None):
            return [
                _make_job(
                    id="greenhouse:monzo:pd",
                    title="Product Designer",
                    company="Monzo",
                    company_slug="monzo",
                    apply_url="https://boards.greenhouse.io/monzo/jobs/1",
                    source_url="https://boards.greenhouse.io/monzo/jobs/1",
                ),
                _make_job(
                    id="greenhouse:monzo:rec",
                    title="Senior Receptionist",
                    company="Monzo",
                    company_slug="monzo",
                    apply_url="https://boards.greenhouse.io/monzo/jobs/2",
                    source_url="https://boards.greenhouse.io/monzo/jobs/2",
                ),
            ]

        monkeypatch.setattr("src.discovery.search_pipeline.probe_direct_boards", fake_probe)
        monkeypatch.setattr(
            "src.discovery.search_pipeline.company_board_registry.register_candidate",
            lambda **kw: None,
        )
        pipeline = SearchOrchestrator()
        async with httpx.AsyncClient() as client:
            _, listings, _ = await pipeline._search_direct_boards(
                ["monzo"],
                SearchParams(job_title="Monzo Product Designer", remote=True),
                ["greenhouse"],
                client,
            )
        titles = [j.title for j in listings]
        assert titles == ["Product Designer"]

    asyncio.run(_run())


def test_malformed_serper_payload_handled_safely():
    items, malformed = sanitize_serper_organic_items(None)
    assert items == [] and malformed is True

    items2, malformed2 = sanitize_serper_organic_items({"organic": "unexpected"})
    assert items2 == [] and malformed2 is True

    items3, malformed3 = sanitize_serper_organic_items(
        {"organic": [{"link": "https://boards.greenhouse.io/x/jobs/1"}, "bad-entry", None]}
    )
    assert len(items3) == 1
    assert malformed3 is True


def test_query_validation_boundaries_consistent(monkeypatch):
    """Empty and 1-char queries return clear 422 JSON; valid short keywords ('AI', 'Go', 'QA') succeed."""
    monkeypatch.setattr(limiter, "enabled", False)

    async def fake_search(params, platforms=None, is_disconnected=None):
        yield ("done", DoneEvent(
            total=0,
            search_time_ms=10,
            serper_queries_used=0,
            providers_searched=["greenhouse"],
            providers_skipped=[],
            cached=False,
        ))

    monkeypatch.setattr("src.api.main.orchestrator.run", fake_search)

    with TestClient(app) as client:
        for bad_q in ["", "   ", "a", " a ", "x" * 101]:
            res = client.get(
                "/search",
                params={"q": bad_q},
                headers={"Accept": "text/event-stream"},
            )
            assert res.status_code == 422, f"Expected 422 for {bad_q!r}, got {res.status_code}"
            body = res.json()
            assert isinstance(body.get("detail"), str) and body["detail"]
            assert "traceback" not in body["detail"].lower()

        for good_q in ["AI", "Go", "QA", "  Product Designer  "]:
            res = client.get(
                "/search",
                params={"q": good_q},
                headers={"Accept": "text/event-stream"},
            )
            assert res.status_code == 200, f"Expected 200 for {good_q!r}, got {res.status_code}"


def test_apply_search_filters_preserves_unknown_dates_and_enforces_filters():
    now = datetime(2026, 4, 15, tzinfo=timezone.utc)
    recent_remote = _make_job(
        id="j1",
        title="Product Designer",
        work_model="remote",
        is_remote=True,
        location="Remote - Global",
        posted_at=now - timedelta(days=2),
        eligibility=JobEligibility(global_remote_explicit=True),
    )
    unknown_date_remote = _make_job(
        id="j2",
        title="Staff Product Designer",
        work_model="remote",
        is_remote=True,
        location="Lagos, Nigeria (Remote)",
        posted_at=None,
    )
    stale_remote = _make_job(
        id="j3",
        title="Product Designer",
        work_model="remote",
        is_remote=True,
        location="Remote",
        posted_at=now - timedelta(days=30),
    )
    onsite_berlin = _make_job(
        id="j4",
        title="Product Designer",
        work_model="in_person",
        is_remote=False,
        location="Berlin, Germany",
        posted_at=now - timedelta(days=1),
    )
    excluded_senior = _make_job(
        id="j5",
        title="Senior Product Designer",
        work_model="remote",
        is_remote=True,
        location="Nigeria",
        posted_at=now - timedelta(days=1),
    )

    filtered = apply_search_filters(
        [recent_remote, unknown_date_remote, stale_remote, onsite_berlin, excluded_senior],
        SearchParams(
            job_title="Product Designer",
            remote=True,
            days_back=7,
            location="Nigeria",
            exclude_keywords=["Senior"],
        ),
        now=now,
    )
    kept_ids = {j.id for j in filtered}
    # recent_remote kept due to explicit global_remote_explicit; unknown_date_remote kept (unknown stays unknown)
    # stale_remote excluded (>7d); onsite_berlin excluded (not remote + wrong location); excluded_senior excluded
    assert kept_ids == {"j1", "j2"}


def test_monitored_store_streams_immediately_while_live_lane_blocks_10s(monkeypatch):
    """Index results emit immediately while a mocked live lane blocks 10s; dedupe, relevance, and partial metadata hold."""
    from src.discovery import search_pipeline as sp_mod

    async def _run():
        _cache.clear()
        monkeypatch.setattr(settings, "serper_mode", "live")
        monkeypatch.setattr(settings, "provider_timeout_ats_seconds", 0.5)
        monkeypatch.setattr(settings, "provider_timeout_direct_boards_seconds", 0.5)
        monkeypatch.setattr(settings, "search_hard_timeout_seconds", 3)

        pipeline = SearchOrchestrator()
        dup_url = "https://boards.greenhouse.io/acme/jobs/101"

        def fake_search_monitored_jobs(**kwargs):
            return [
                _make_job(
                    id="greenhouse:acme:101",
                    title="Registered Nurse",
                    company="Acme Health",
                    apply_url=dup_url,
                    source_url=dup_url,
                ),
                _make_job(
                    id="greenhouse:acme:102",
                    title="Office Manager",
                    company="Acme Health",
                    apply_url="https://boards.greenhouse.io/acme/jobs/102",
                    source_url="https://boards.greenhouse.io/acme/jobs/102",
                ),
            ]

        monkeypatch.setattr(sp_mod.company_board_registry, "search_monitored_jobs", fake_search_monitored_jobs)
        monkeypatch.setattr(
            pipeline,
            "_search_direct_boards",
            lambda *a, **kw: asyncio.sleep(0, result=("direct_board_routing", [], False)),
        )

        async def fake_ats_serper(platform, query_str, params, client, stats=None, is_halted=None):
            if platform == "lever":
                await asyncio.sleep(10.0)
                return (platform, [], False)
            await asyncio.sleep(0.05)
            return (
                platform,
                [
                    _make_job(
                        id="greenhouse:acme:serper-dup",
                        provider=platform,
                        ats_source=platform,
                        title="Registered Nurse",
                        company="Acme Health",
                        apply_url=dup_url,
                        source_url=dup_url,
                    )
                ],
                True,
            )

        monkeypatch.setattr(pipeline, "_search_ats_serper", fake_ats_serper)

        t0 = time.monotonic()
        first_result_elapsed: float | None = None
        done_elapsed: float | None = None
        emitted_jobs: list[JobListing] = []
        done_ev: DoneEvent | None = None

        async with httpx.AsyncClient() as shared_client:
            t0 = time.monotonic()
            async for ev_name, ev_data in pipeline.run(
                SearchParams(job_title="Nurse", include_nigerian_sites=False),
                platforms=["greenhouse", "lever"],
                client=shared_client,
            ):
                if ev_name == "results" and isinstance(ev_data, ResultsBatch):
                    if ev_data.batch and first_result_elapsed is None:
                        first_result_elapsed = time.monotonic() - t0
                    emitted_jobs.extend(ev_data.batch)
                elif ev_name == "done" and isinstance(ev_data, DoneEvent):
                    done_elapsed = time.monotonic() - t0
                    done_ev = ev_data

        assert first_result_elapsed is not None
        assert first_result_elapsed < 0.25, f"Expected immediate index emission, took {first_result_elapsed:.3f}s"
        assert done_elapsed is not None and done_elapsed >= 0.45
        assert [j.title for j in emitted_jobs] == ["Registered Nurse"]
        assert done_ev is not None
        assert done_ev.total == 1
        assert done_ev.partial is True
        assert done_ev.unavailable_source_count >= 1
        assert "lever" in done_ev.providers_skipped

    asyncio.run(_run())


def test_blocking_dns_in_live_lane_does_not_freeze_monitored_store_emission(monkeypatch):
    """Blocking DNS lookups in direct board probes must not stall monitored_store SSE emission."""
    from src.discovery import search_pipeline as sp_mod
    from src.providers.http import fetch_provider_bytes
    from src.safety.url_safety import create_ssrf_safe_async_client

    class BlockingDnsResolver:
        def resolve(self, hostname: str, port: int = 443) -> list[str]:
            time.sleep(0.45)
            raise OSError(f"Simulated slow NXDOMAIN for {hostname}")

    async def _run():
        _cache.clear()
        monkeypatch.setattr(settings, "serper_mode", "fallback")
        monkeypatch.setattr(settings, "serper_fallback_min_results", 25)
        monkeypatch.setattr(settings, "provider_timeout_direct_boards_seconds", 3.0)
        monkeypatch.setattr(settings, "search_hard_timeout_seconds", 5)

        pipeline = SearchOrchestrator()

        def fake_search_monitored_jobs(**kwargs):
            time.sleep(0.02)
            return [
                _make_job(
                    id="greenhouse:hospital:1",
                    title="Nurse Practitioner",
                    company="City Care",
                    apply_url="https://boards.greenhouse.io/hospital/jobs/1",
                    source_url="https://boards.greenhouse.io/hospital/jobs/1",
                )
            ]

        blocking_resolver = BlockingDnsResolver()

        async def slow_dns_probe(slugs, client, platforms=None):
            async def _probe_http():
                try:
                    await client.get("https://nurse.example.com/offers")
                except Exception:
                    pass

            async def _probe_validated():
                try:
                    await fetch_provider_bytes(
                        client,
                        "https://nurse.jobs.example.com/xml",
                        resolver=blocking_resolver,
                        validate_dns=True,
                        timeout=1.0,
                    )
                except Exception:
                    pass

            await asyncio.gather(_probe_http(), _probe_validated())
            return []

        monkeypatch.setattr(sp_mod.company_board_registry, "search_monitored_jobs", fake_search_monitored_jobs)
        monkeypatch.setattr(sp_mod, "probe_direct_boards", slow_dns_probe)

        async with create_ssrf_safe_async_client(resolver=blocking_resolver, timeout=2.0) as ssrf_client:
            t0 = time.monotonic()
            first_result_elapsed: float | None = None
            emitted_titles: list[str] = []

            async for ev_name, ev_data in pipeline.run(
                SearchParams(job_title="Nurse", include_nigerian_sites=False),
                platforms=["greenhouse"],
                client=ssrf_client,
            ):
                if ev_name == "results" and isinstance(ev_data, ResultsBatch):
                    if ev_data.batch and first_result_elapsed is None:
                        first_result_elapsed = time.monotonic() - t0
                    emitted_titles.extend(j.title for j in ev_data.batch)

        assert emitted_titles == ["Nurse Practitioner"]
        assert first_result_elapsed is not None
        assert first_result_elapsed < 0.25, (
            f"monitored_store waited behind blocking DNS in live lane ({first_result_elapsed:.3f}s)"
        )

    asyncio.run(_run())
