"""Tests for 16MB ATS board response cap and Greenhouse metadata-only fallback hydration."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import patch

import httpx
import pytest

from src.core.models import JobListing
from src.core.settings import settings
from src.providers.ashby import AshbyBoardAdapter
from src.providers.contract import FailureKind
from src.providers.greenhouse import GreenhouseBoardAdapter
from src.providers.lever import LeverBoardAdapter
from src.storage.company_board_registry import CompanyBoard


def _make_board(
    provider: str = "greenhouse",
    token: str = "acme",
    *,
    etag: str | None = None,
    last_modified: str | None = None,
    content_fingerprint: str | None = None,
) -> CompanyBoard:
    now = 1_700_000_000.0
    return CompanyBoard(
        id=1,
        company_name="Acme",
        company_slug=token,
        ats_provider=provider,
        board_token=token,
        board_url=f"https://boards.greenhouse.io/{token}",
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
        etag=etag,
        last_modified=last_modified,
        content_fingerprint=content_fingerprint,
        active_job_count=0,
    )


def _gh_job(
    jid: int,
    *,
    title: str | None = None,
    updated_at: str = "2026-12-01T12:00:00Z",
    with_content: bool = False,
) -> dict:
    item: dict = {
        "id": jid,
        "title": title or f"Role {jid}",
        "absolute_url": f"https://boards.greenhouse.io/acme/jobs/{jid}",
        "location": {"name": "Remote"},
        "updated_at": updated_at,
        "first_published": updated_at,
    }
    if with_content:
        item["content"] = f"<p>Build scalable backend platforms and APIs for role {jid}.</p>"
    return item


@pytest.mark.anyio
async def test_adapters_default_to_monitored_board_caps_and_honor_override():
    assert settings.monitored_board_max_response_bytes == 16 * 1024 * 1024
    assert settings.greenhouse_full_content_max_bytes == 8 * 1024 * 1024
    assert settings.greenhouse_metadata_fallback_max_bytes == 28 * 1024 * 1024
    seen_max_bytes: list[int | None] = []

    async def fake_fetch(client, url, **kwargs):
        seen_max_bytes.append(kwargs.get("max_bytes"))
        if "greenhouse" in url:
            body = json.dumps({"jobs": []}).encode("utf-8")
        elif "ashby" in url:
            body = json.dumps({"jobs": []}).encode("utf-8")
        else:
            body = json.dumps([]).encode("utf-8")
        return 200, body, httpx.Headers({})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(404))
    ) as client:
        with patch("src.providers.greenhouse.fetch_provider_bytes", side_effect=fake_fetch):
            await GreenhouseBoardAdapter().check_board(_make_board("greenhouse", "acme"), client)
            await GreenhouseBoardAdapter().check_board(
                _make_board("greenhouse", "acme"), client, max_response_bytes=12345
            )
        with patch("src.providers.ashby.fetch_provider_bytes", side_effect=fake_fetch):
            await AshbyBoardAdapter().check_board(_make_board("ashby", "acme"), client)
            await AshbyBoardAdapter().check_board(
                _make_board("ashby", "acme"), client, max_response_bytes=23456
            )
        with patch("src.providers.lever.fetch_provider_bytes", side_effect=fake_fetch):
            await LeverBoardAdapter().check_board(_make_board("lever", "acme"), client)
            await LeverBoardAdapter().check_board(
                _make_board("lever", "acme"), client, max_response_bytes=34567
            )

    assert seen_max_bytes == [
        8 * 1024 * 1024,
        12345,
        16 * 1024 * 1024,
        23456,
        16 * 1024 * 1024,
        34567,
    ]


@pytest.mark.anyio
@pytest.mark.parametrize("trigger_mode", ["too_large", "timeout"])
async def test_greenhouse_metadata_fallback_and_bounded_hydration(monkeypatch, trigger_mode):
    monkeypatch.setattr(settings, "greenhouse_max_detail_fetches_per_poll", 2)

    board = _make_board(
        "greenhouse",
        "megacorp",
        etag='"content-etag-old"',
        last_modified="Mon, 01 Dec 2026 00:00:00 GMT",
    )
    meta_jobs = [
        _gh_job(101, updated_at="2026-11-28T09:00:00Z"),
        _gh_job(102, updated_at="2026-12-01T15:00:00Z"),
        _gh_job(103, updated_at="2026-11-30T11:00:00Z"),
        _gh_job(104, updated_at="2026-12-02T01:00:00Z"),
    ]

    requested_urls: list[str] = []
    request_headers: list[dict[str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        requested_urls.append(url)
        request_headers.append(dict(req.headers))
        if "content=true" in url:
            if trigger_mode == "too_large":
                return httpx.Response(
                    200,
                    json={"jobs": [_gh_job(i, with_content=True) for i in range(40)]},
                )
            raise httpx.ReadTimeout("timed out reading full board")
        if url.endswith("/jobs"):
            return httpx.Response(200, json={"jobs": meta_jobs}, headers={"etag": '"meta-etag-1"'})
        if "/jobs/" in url:
            jid = int(url.split("/jobs/")[1].split("?")[0])
            return httpx.Response(
                200,
                json=_gh_job(jid, with_content=True),
            )
        return httpx.Response(404)

    max_bytes = 512 if trigger_mode == "too_large" else 16 * 1024 * 1024
    fallback_seen_max_bytes: list[int | None] = []
    # In too_large mode use smaller per-endpoint check: patch ResponseTooLargeError on content=true
    adapter = GreenhouseBoardAdapter()
    if trigger_mode == "too_large":
        from src.core.http_resilience import ResponseTooLargeError

        orig_handler = handler

        async def mock_fetch(client, url, **kwargs):
            requested_urls.append(url)
            request_headers.append({k.lower(): v for k, v in (kwargs.get("headers") or {}).items()})
            if "content=true" in url:
                raise ResponseTooLargeError(url=url, limit_bytes=512)
            if url.endswith("/jobs"):
                fallback_seen_max_bytes.append(kwargs.get("max_bytes"))
                return 200, json.dumps({"jobs": meta_jobs}).encode("utf-8"), httpx.Headers({"etag": '"meta-etag-1"'})
            jid = int(url.split("/jobs/")[1].split("?")[0])
            return 200, json.dumps(_gh_job(jid, with_content=True)).encode("utf-8"), httpx.Headers({})

        async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(404))
    ) as client:
            with patch("src.providers.greenhouse.fetch_provider_bytes", side_effect=mock_fetch):
                res = await adapter.check_board(
                    board, client, fetch_publication_dates=True, max_response_bytes=max_bytes
                )
        assert callable(orig_handler)
    else:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            res = await adapter.check_board(board, client, fetch_publication_dates=True)

    assert res.success is True
    assert res.snapshot_complete is True
    assert len(res.listings) == 4
    if trigger_mode == "too_large":
        assert fallback_seen_max_bytes == [512]

    # Fallback endpoint omitted content=true and stripped stale content=true conditional headers
    meta_idx = next(i for i, u in enumerate(requested_urls) if u.endswith("/jobs"))
    assert "if-none-match" not in request_headers[meta_idx]
    assert "if-modified-since" not in request_headers[meta_idx]

    # Only 2 newest jobs (104 and 102) were detail-hydrated on this poll
    detail_urls = [u for u in requested_urls if "/jobs/" in u]
    assert len(detail_urls) == 2
    assert any("/jobs/104" in u for u in detail_urls)
    assert any("/jobs/102" in u for u in detail_urls)
    by_id = {j.id: j for j in res.listings}
    assert "scalable backend" in by_id["greenhouse:megacorp:104"].description.lower()
    assert "scalable backend" in by_id["greenhouse:megacorp:102"].description.lower()


@pytest.mark.anyio
async def test_greenhouse_metadata_fallback_preserves_known_descriptions_and_progressively_hydrates(
    monkeypatch,
):
    monkeypatch.setattr(settings, "greenhouse_max_detail_fetches_per_poll", 1)

    now = datetime.now(timezone.utc)
    known_104 = JobListing(
        id="greenhouse:megacorp:104",
        provider="greenhouse",
        data_source="api",
        ats_source="greenhouse",
        title="Role 104",
        company="Acme",
        company_slug="megacorp",
        location="Remote",
        description="Already hydrated full description for role 104 with plenty of context.",
        description_ok=True,
        requirements="Python, FastAPI",
        apply_url="https://boards.greenhouse.io/acme/jobs/104",
        source_url="https://boards.greenhouse.io/acme/jobs/104",
        query_used="megacorp",
        posted_at=now,
        scraped_at=now,
    )
    meta_jobs = [
        _gh_job(103, updated_at="2026-12-01T10:00:00Z"),
        _gh_job(104, updated_at="2026-12-02T01:00:00Z"),
    ]

    # Run poll #1 to get the exact metadata_only fingerprint, then simulate poll #2 with identical fingerprint
    adapter = GreenhouseBoardAdapter()
    detail_fetched: list[str] = []

    async def mock_fetch(client, url, **kwargs):
        if "content=true" in url:
            raise httpx.ReadTimeout("timeout")
        if url.endswith("/jobs"):
            assert kwargs.get("max_bytes") == 28 * 1024 * 1024
            return 200, json.dumps({"jobs": meta_jobs}).encode("utf-8"), httpx.Headers({})
        detail_fetched.append(url)
        return 200, json.dumps(_gh_job(103, with_content=True)).encode("utf-8"), httpx.Headers({})

    known_map = {"greenhouse:megacorp:104": (known_104, now.timestamp())}
    board_first = _make_board("greenhouse", "megacorp")

    # Determine matching fingerprint first without corrupting board_first
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(404))
    ) as client:
        with patch("src.providers.greenhouse.fetch_provider_bytes", side_effect=mock_fetch):
            probe = await adapter.check_board(
                board_first,
                client,
                fetch_publication_dates=True,
                known_monitored_jobs=known_map,
            )
    fp = probe.content_fingerprint
    assert fp is not None

    detail_fetched.clear()
    board_repeat = _make_board("greenhouse", "megacorp", content_fingerprint=fp)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(404))
    ) as client:
        with patch("src.providers.greenhouse.fetch_provider_bytes", side_effect=mock_fetch):
            res = await adapter.check_board(
                board_repeat,
                client,
                fetch_publication_dates=True,
                known_monitored_jobs=known_map,
            )

    # Even with identical fingerprint, job 103 was unhydrated -> did NOT short-circuit not_modified!
    assert res.success is True
    assert res.not_modified is False
    assert len(detail_fetched) == 1 and "/jobs/103" in detail_fetched[0]
    by_id = {j.id: j for j in res.listings}
    # Known hydrated job 104 preserved its description and requirements
    assert "Already hydrated full description for role 104" in by_id["greenhouse:megacorp:104"].description
    assert by_id["greenhouse:megacorp:104"].requirements == "Python, FastAPI"
    # Newly hydrated job 103 got full content
    assert "scalable backend" in by_id["greenhouse:megacorp:103"].description.lower()


@pytest.mark.anyio
async def test_greenhouse_full_board_caps_publication_date_detail_fetches(monkeypatch):
    monkeypatch.setattr(settings, "greenhouse_max_detail_fetches_per_poll", 3)

    # 10 jobs all missing first_published on a normal ?content=true payload
    full_jobs = []
    for idx in range(10):
        item = _gh_job(200 + idx, updated_at=f"2026-12-01T{idx:02d}:00:00Z", with_content=True)
        item.pop("first_published", None)
        full_jobs.append(item)

    detail_urls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if "/jobs/" in u:
            detail_urls.append(u)
            jid = int(u.split("/jobs/")[1].split("?")[0])
            return httpx.Response(200, json=_gh_job(jid, with_content=True))
        return httpx.Response(200, json={"jobs": full_jobs})

    board = _make_board("greenhouse", "largeboard")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await GreenhouseBoardAdapter().check_board(board, client, fetch_publication_dates=True)

    assert res.success is True
    assert len(res.listings) == 10
    # Strictly capped at 3 newest jobs (209, 208, 207)
    assert len(detail_urls) == 3
    assert any("/jobs/209" in u for u in detail_urls)
    assert any("/jobs/208" in u for u in detail_urls)
    assert any("/jobs/207" in u for u in detail_urls)
    assert FailureKind.NOT_FOUND.value == "not_found"
