"""Tests for Recruitee NoneType strip fix, Workable hydration cap, SmartRecruiters parallel pages, and timeouts."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import patch

import httpx
import pytest

from src.core.settings import settings
from src.extraction.job_extraction_service import JobExtractionService, RawJobPosting
from src.providers.contract import FailureKind
from src.providers.greenhouse import GreenhouseBoardAdapter
from src.providers.smartrecruiters import SmartRecruitersBoardAdapter
from src.providers.workable import WorkableBoardAdapter
from src.storage.company_board_registry import CompanyBoard, CompanyBoardRegistry


def _make_board(provider: str, token: str, url: str) -> CompanyBoard:
    now = 1_700_000_000.0
    return CompanyBoard(
        id=1,
        company_name=token.title(),
        company_slug=token,
        ats_provider=provider,
        board_token=token,
        board_url=url,
        discovery_source="search",
        source_posting_url=None,
        first_discovered_at=now,
        last_discovered_at=now,
        verification_status="candidate",
        monitoring_capability="supported",
        last_successful_check=None,
        next_scheduled_check=None,
        failure_count=0,
        polling_priority=1,
        active_job_count=0,
    )


@pytest.mark.parametrize("raw_req_html", ["<p></p>", "<ul><li></li></ul>"])
def test_recruitee_empty_html_requirements_does_not_crash_with_nonetype_strip(raw_req_html: str):
    raw = RawJobPosting(
        provider="recruitee",
        source_url="https://transperfect.recruitee.com/o/senior-linguist",
        apply_url="https://transperfect.recruitee.com/o/senior-linguist",
        provider_job_id="12345",
        company_slug="transperfect",
        raw_title="Senior Linguist",
        raw_company="TransPerfect",
        raw_location="Remote",
        raw_description="<p>Translate and QA multilingual enterprise projects cleanly.</p>",
        raw_requirements=raw_req_html,
        raw_fields={"locations": [{"note": "Remote friendly"}]},
        description_is_authentic=True,
    )
    canonical = JobExtractionService.extract(raw)
    assert canonical.title == "Senior Linguist"
    assert canonical.eligibility is not None


@pytest.mark.anyio
async def test_workable_check_board_caps_detail_fetches_at_25_by_default_and_honors_override(tmp_path):
    reg = CompanyBoardRegistry(db_path=str(tmp_path / "wk_cap.sqlite"))
    board = _make_board("workable", "cobs-bread-2", "https://apply.workable.com/cobs-bread-2")

    widget_jobs = [
        {
            "title": f"Baker {idx}",
            "shortcode": f"WK{idx:03d}",
            "url": f"https://apply.workable.com/cobs-bread-2/j/WK{idx:03d}/",
            "published_on": "2026-11-30",
            "country": "Canada",
            "city": "Vancouver",
        }
        for idx in range(40)
    ]

    detail_requests: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if "/api/v1/widget/accounts/" in u:
            return httpx.Response(200, json={"name": "COBS Bread", "jobs": widget_jobs})
        if "/api/v2/accounts/" in u and "/jobs/" in u:
            sc = u.rsplit("/jobs/", 1)[-1].split("?")[0]
            detail_requests.append(sc)
            return httpx.Response(
                200,
                json={
                    "title": f"Baker {sc}",
                    "shortcode": sc,
                    "description": "<p>Full role description for baking operations and customer care.</p>",
                    "requirements": ["Teamwork"],
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res_default = await WorkableBoardAdapter().check_board(
            board,
            client,
            registry=reg,
            known_monitored_jobs={},
            known_detail_states={},
        )
        assert res_default.success is True
        assert len(res_default.listings) == 40
        assert len(detail_requests) == 25
        deferred_states = [
            st
            for st in (res_default.detail_states or {}).values()
            if st.detail_status == "widget_fallback"
        ]
        assert len(deferred_states) == 15

        detail_requests.clear()
        res_override = await WorkableBoardAdapter().check_board(
            board,
            client,
            registry=reg,
            known_monitored_jobs={},
            known_detail_states={},
            max_detail_fetches=5,
        )
        assert res_override.success is True
        assert len(res_override.listings) == 40
        assert len(detail_requests) == 5


@pytest.mark.anyio
async def test_smartrecruiters_fetches_remaining_pages_concurrently_and_validates_in_order(tmp_path):
    reg = CompanyBoardRegistry(db_path=str(tmp_path / "sr_parallel.sqlite"))
    board = _make_board("smartrecruiters", "hmgroup", "https://jobs.smartrecruiters.com/hmgroup")

    all_items = [
        {
            "id": str(20000 + i),
            "name": f"Sales Advisor {i}",
            "visibility": "PUBLIC",
            "releasedDate": "2026-12-01T10:00:00.000Z",
            "location": {"city": "Stockholm", "country": "se", "remote": False},
            "company": {"identifier": "hmgroup", "name": "H&M Group"},
            "ref": f"https://api.smartrecruiters.com/v1/companies/hmgroup/postings/{20000 + i}",
        }
        for i in range(320)
    ]

    in_flight = 0
    max_in_flight = 0

    async def handler(req: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        u = str(req.url)
        if "/postings?" in u:
            off = int(req.url.params["offset"])
            if off > 0:
                in_flight += 1
                max_in_flight = max(max_in_flight, in_flight)
                await asyncio.sleep(0.05)
                in_flight -= 1
            return httpx.Response(
                200,
                json={"offset": off, "limit": 100, "totalFound": 320, "content": all_items[off : off + 100]},
            )
        return httpx.Response(404)

    adapter = SmartRecruitersBoardAdapter(max_new_hydrations_per_poll=0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await adapter.check_board(
            board,
            client,
            known_monitored_jobs={},
            known_detail_states={},
            registry=reg,
        )
    assert res.success is True
    assert len(res.listings) == 320
    assert max_in_flight >= 2

    # Failing intermediate page (offset=200 -> 500) must fail closed without partial snapshot
    def fail_page_handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if "/postings?" in u:
            off = int(req.url.params["offset"])
            if off == 200:
                return httpx.Response(500)
            return httpx.Response(
                200,
                json={"offset": off, "limit": 100, "totalFound": 320, "content": all_items[off : off + 100]},
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_page_handler)) as client:
        res_err = await adapter.check_board(
            board,
            client,
            known_monitored_jobs={},
            known_detail_states={},
            registry=reg,
        )
    assert res_err.success is False
    assert res_err.snapshot_complete is False
    assert res_err.failure_kind == FailureKind.HTTP_ERROR

    # Duplicate ID across intermediate concurrent page must still return INCOMPLETE_SNAPSHOT
    def dup_page_handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if "/postings?" in u:
            off = int(req.url.params["offset"])
            items = list(all_items[off : off + 100])
            if off == 200:
                items[0] = all_items[0]
            return httpx.Response(
                200,
                json={"offset": off, "limit": 100, "totalFound": 320, "content": items},
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(dup_page_handler)) as client:
        res_dup = await adapter.check_board(
            board,
            client,
            known_monitored_jobs={},
            known_detail_states={},
            registry=reg,
        )
    assert res_dup.success is False
    assert res_dup.failure_kind == FailureKind.INCOMPLETE_SNAPSHOT


@pytest.mark.anyio
async def test_greenhouse_primary_timeout_capped_at_10s_while_fallback_gets_full_timeout_and_poll_40s():
    assert settings.board_poll_timeout_seconds == 40.0

    timeouts_seen: list[tuple[str, float | None]] = []

    async def fake_fetch(client, url, **kwargs):
        timeouts_seen.append((url, kwargs.get("timeout")))
        if "content=true" in url:
            raise httpx.ReadTimeout("slow full content")
        return 200, json.dumps({"jobs": []}).encode("utf-8"), httpx.Headers({})

    board = _make_board("greenhouse", "pulse", "https://boards.greenhouse.io/pulse")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(404))
    ) as client:
        with patch("src.providers.greenhouse.fetch_provider_bytes", side_effect=fake_fetch):
            res = await GreenhouseBoardAdapter().check_board(board, client, timeout=25.0)

    assert res.success is True
    assert len(timeouts_seen) == 2
    assert "content=true" in timeouts_seen[0][0] and timeouts_seen[0][1] == 10.0
    assert "content=true" not in timeouts_seen[1][0] and timeouts_seen[1][1] == 25.0
