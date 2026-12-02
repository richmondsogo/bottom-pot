"""Tests for batched search-time employer board registration and DB round-trip savings."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone

import httpx
import pytest

from src.core.models import JobListing, SearchParams
from src.core.settings import settings
from src.discovery.search_pipeline import SearchOrchestrator, _cache
from src.storage.cache_store import CacheStore
from src.storage.company_board_registry import CompanyBoardRegistry
from src.storage.registry_schema import BoardCandidateInput


def _serper_heavy_jobs(count_valid_unique: int = 30) -> list[JobListing]:
    now = datetime.now(timezone.utc)
    jobs: list[JobListing] = []
    # 1. Include duplicate hits for the same boards + invalid placeholder slugs
    for i in range(count_valid_unique):
        slug = f"acme{i:02d}"
        for dup_idx in range(2):
            jobs.append(
                JobListing(
                    id=f"greenhouse:{slug}:{dup_idx}",
                    provider="greenhouse",
                    data_source="api",
                    ats_source="greenhouse",
                    title="Software Engineer",
                    company=f"Acme {i:02d}",
                    company_slug=slug,
                    location="Remote",
                    work_model="remote",
                    is_remote=True,
                    apply_url=f"https://boards.greenhouse.io/{slug}/jobs/{dup_idx + 1}",
                    source_url=f"https://boards.greenhouse.io/{slug}/jobs/{dup_idx + 1}",
                    posted_at=now,
                    scraped_at=now,
                    query_used="software engineer",
                )
            )
    # 2. Invalid/placeholder slugs that must be rejected by ats_url_parser.is_valid_board_slug
    for bad_slug in ("jobs", "careers", "company1", "greenhouse"):
        jobs.append(
            JobListing(
                id=f"greenhouse:{bad_slug}:99",
                provider="greenhouse",
                data_source="api",
                ats_source="greenhouse",
                title="Software Engineer",
                company="Bad",
                company_slug=bad_slug,
                apply_url=f"https://boards.greenhouse.io/{bad_slug}/jobs/99",
                source_url=f"https://boards.greenhouse.io/{bad_slug}/jobs/99",
                posted_at=now,
                scraped_at=now,
                query_used="software engineer",
            )
        )
    return jobs


@pytest.mark.anyio
async def test_serper_heavy_search_batches_board_registrations_with_single_upsert_and_cap(
    tmp_path, monkeypatch
):
    from src.discovery import search_pipeline as sp_mod

    _cache.clear()
    db_legacy = str(tmp_path / "legacy_rt.sqlite")
    reg_legacy = CompanyBoardRegistry(db_path=db_legacy)

    db_batched = str(tmp_path / "batched_rt.sqlite")
    reg_batched = CompanyBoardRegistry(db_path=db_batched)
    cache_batched = CacheStore(db_path=db_batched)

    monkeypatch.setattr(sp_mod, "company_board_registry", reg_batched)
    monkeypatch.setattr(sp_mod, "cache_store", cache_batched)
    monkeypatch.setattr(settings, "serper_api_key", "test-key")
    monkeypatch.setattr(settings, "serper_mode", "live")
    monkeypatch.setattr(settings, "max_board_registrations_per_search", 25)

    fixture_jobs = _serper_heavy_jobs(30)  # 60 duplicate valid hits + 4 invalid slug hits

    def _count_company_boards_ops(reg: CompanyBoardRegistry):
        counts = {"exec_calls": 0}
        orig_get_conn = reg._get_connection

        @contextmanager
        def counting_conn(*, operation: str = "connect"):
            with orig_get_conn(operation=operation) as raw_conn:
                class CountingProxy:
                    def __getattr__(self, name):
                        return getattr(raw_conn, name)

                    def execute(self, sql, params=()):
                        if "company_boards" in sql:
                            counts["exec_calls"] += 1
                        return raw_conn.execute(sql, params)

                    def executemany(self, sql, seq):
                        if "company_boards" in sql:
                            counts["exec_calls"] += 1
                        return raw_conn.executemany(sql, seq)

                yield CountingProxy()

        return counting_conn, counts

    legacy_conn_fn, legacy_counts = _count_company_boards_ops(reg_legacy)
    monkeypatch.setattr(reg_legacy, "_get_connection", legacy_conn_fn)
    for job in fixture_jobs:
        reg_legacy.register_candidate(
            ats_provider="greenhouse",
            board_token=job.company_slug,
            company_name=job.company,
            source_url=job.source_url,
        )

    batched_conn_fn, batched_counts = _count_company_boards_ops(reg_batched)
    monkeypatch.setattr(reg_batched, "_get_connection", batched_conn_fn)

    orchestrator = SearchOrchestrator()

    async def mock_ats_search(platform, query_str, params, client, stats=None, is_halted=None, relevance_query=None):
        for j in fixture_jobs:
            from src.discovery.board_registration import record_board_candidate_async

            await record_board_candidate_async(
                BoardCandidateInput(
                    ats_provider="greenhouse",
                    board_token=j.company_slug,
                    company_name=j.company,
                    source_url=j.source_url,
                ),
                registry=sp_mod.company_board_registry,
            )
        return (platform, fixture_jobs, True)

    import asyncio

    monkeypatch.setattr(orchestrator, "_search_ats_serper", mock_ats_search)
    monkeypatch.setattr(
        orchestrator,
        "_search_direct_boards",
        lambda *a, **kw: asyncio.sleep(0, result=("direct_board_routing", [], False)),
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(404))) as client:
        events = [
            e
            async for e in orchestrator.run(
                SearchParams(job_title="Software Engineer", include_nigerian_sites=False),
                platforms=["greenhouse"],
                client=client,
            )
        ]

    assert any(e[0] == "done" for e in events)
    # Before: per-candidate register_candidate executed 120+ SQL statements (SELECT+INSERT/UPDATE per hit)
    assert legacy_counts["exec_calls"] >= 120
    # After: single batched upsert executes exactly 1 company_boards statement per request
    assert batched_counts["exec_calls"] == 1

    boards = reg_batched.list_boards(limit=100)
    assert len(boards) == 25
    assert all(b.board_token not in {"jobs", "careers", "company1", "greenhouse"} for b in boards)


def test_register_candidates_batch_preserves_verified_logo_and_direct_board_check(tmp_path):
    reg = CompanyBoardRegistry(db_path=str(tmp_path / "batch_merge.sqlite"))
    inserted = reg.register_candidates_batch(
        [
            BoardCandidateInput(
                ats_provider="lever",
                board_token="acme",
                company_name="Acme",
                company_logo_url="https://cdn.example.com/verified.png",
                company_logo_source="lever_api",
                company_logo_verified=True,
                verified_active_job_count=4,
            ),
            # Duplicate unverified logo for same board must not overwrite verified logo
            BoardCandidateInput(
                ats_provider="lever",
                board_token="acme",
                company_name="acme",
                company_logo_url="https://cdn.example.com/unverified.png",
                company_logo_source="guess",
                company_logo_verified=False,
            ),
        ]
    )
    assert inserted == 1
    board = reg.get_board("lever", "acme")
    assert board is not None
    assert board.verification_status == "verified"
    assert board.active_job_count == 4
    assert board.company_logo_url == "https://cdn.example.com/verified.png"
    assert board.company_logo_verified is True
