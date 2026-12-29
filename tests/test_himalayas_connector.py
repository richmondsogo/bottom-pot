"""Tests for guarded Himalayas JSON connector: spam filtering, per-company cap, contradiction guards, and expiry/salary parsing."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx

from src.discovery.himalayas_connector import (
    HimalayasConnector,
    HimalayasFeedConfig,
    parse_himalayas_job,
)


def _long_desc(extra: str = "") -> str:
    return (
        "<p>We are building global developer infrastructure with a fully distributed remote team across time zones. "
        "Responsibilities include designing resilient APIs, reviewing pull requests, shipping features end to end, "
        f"and collaborating asynchronously with engineering and product partners. {extra}</p>"
    )


def test_himalayas_blocks_spam_and_caps_per_company() -> None:
    now_ts = int(datetime.now(timezone.utc).timestamp())
    exp_ts = int((datetime.now(timezone.utc) + timedelta(days=30)).timestamp())
    rows = [
        {
            "title": "Computational Mathematician (Lean 4)",
            "companyName": "micro1",
            "companySlug": "micro1",
            "description": _long_desc(),
            "locationRestrictions": [],
            "pubDate": now_ts,
            "expiryDate": exp_ts,
            "applicationLink": "https://himalayas.app/companies/micro1/jobs/1",
            "guid": "https://himalayas.app/companies/micro1/jobs/1",
        },
        {
            "title": "Audio Engineer - AI Trainer",
            "companyName": "Mercor",
            "companySlug": "mercor",
            "description": _long_desc(),
            "locationRestrictions": [],
            "pubDate": now_ts,
            "expiryDate": exp_ts,
            "applicationLink": "https://himalayas.app/companies/mercor/jobs/2",
            "guid": "https://himalayas.app/companies/mercor/jobs/2",
        },
        *[
            {
                "title": f"Backend Engineer {i}",
                "companyName": "GoodCo",
                "companySlug": "goodco",
                "description": _long_desc(f"Unique role number {i}."),
                "locationRestrictions": [],
                "pubDate": now_ts,
                "expiryDate": exp_ts,
                "applicationLink": f"https://himalayas.app/companies/goodco/jobs/{i}",
                "guid": f"https://himalayas.app/companies/goodco/jobs/{i}",
            }
            for i in range(6)
        ],
    ]

    def _handler(request: httpx.Request) -> httpx.Response:
        url_s = str(request.url)
        if "worldwide=true" in url_s:
            return httpx.Response(200, json={"jobs": rows})
        if "country=Nigeria" in url_s:
            return httpx.Response(200, json={"jobs": []})
        if "boards-api.greenhouse.io/v1/boards/goodco/jobs" in url_s:
            return httpx.Response(
                200,
                json={
                    "name": "GoodCo",
                    "jobs": [
                        {
                            "id": 100 + i,
                            "title": f"Backend Engineer {i}",
                            "absolute_url": f"https://boards.greenhouse.io/goodco/jobs/{100 + i}",
                        }
                        for i in range(6)
                    ],
                },
            )
        return httpx.Response(404)

    conn = HimalayasConnector(
        HimalayasFeedConfig(max_pages_worldwide=1, max_pages_nigeria=1, max_items_per_run=50, max_per_company=4),
        transport=httpx.MockTransport(_handler),
    )
    jobs = asyncio.run(conn.fetch_jobs())
    assert len(jobs) == 4
    assert all(j.company == "GoodCo" for j in jobs)
    assert all(j.provider == "greenhouse" and "himalayas.app" not in j.apply_url for j in jobs)
    assert len(conn.discovered_board_candidates) == 1
    assert conn.discovered_board_candidates[0].ats_provider == "greenhouse"
    assert conn.discovered_board_candidates[0].board_token == "goodco"
    assert conn.last_stats["spam_dropped"] == 2
    assert conn.last_stats["company_capped"] == 2
    assert conn.last_stats["direct_jobs_resolved"] == 4
    assert conn.last_stats["proxy_skipped"] == 0


def test_himalayas_zero_proxy_rejects_minio_collision_and_never_emits_proxy_urls() -> None:
    now_ts = int(datetime.now(timezone.utc).timestamp())
    exp_ts = int((datetime.now(timezone.utc) + timedelta(days=30)).timestamp())
    rows = [
        {
            "title": "Remote Deal Maker | U.S. backyard-office sales",
            "companyName": "Mini-O",
            "companySlug": "mini-o",
            "description": _long_desc("Sell backyard studio offices remotely."),
            "locationRestrictions": [],
            "pubDate": now_ts,
            "expiryDate": exp_ts,
            "applicationLink": "https://himalayas.app/companies/mini-o/jobs/deal-maker?utm_source=api",
            "guid": "https://himalayas.app/companies/mini-o/jobs/deal-maker",
        },
        {
            "title": "Senior Backend Engineer",
            "companyName": "RealCo",
            "companySlug": "realco",
            "description": _long_desc("Build distributed APIs in Python."),
            "locationRestrictions": [],
            "pubDate": now_ts,
            "expiryDate": exp_ts,
            "applicationLink": "https://himalayas.app/companies/realco/jobs/be?utm_source=api",
            "guid": "https://himalayas.app/companies/realco/jobs/be",
        },
    ]

    def _handler(request: httpx.Request) -> httpx.Response:
        url_s = str(request.url)
        if "worldwide=true" in url_s:
            return httpx.Response(200, json={"jobs": rows})
        if "country=Nigeria" in url_s:
            return httpx.Response(200, json={"jobs": []})
        # False-positive collision: Mini-O resolves token "minio", whose real org is MinIO with unrelated titles
        if "boards-api.greenhouse.io/v1/boards/minio/jobs" in url_s:
            return httpx.Response(
                200,
                json={
                    "name": "MinIO",
                    "jobs": [
                        {
                            "id": 999,
                            "title": "Distributed Storage Systems Engineer",
                            "absolute_url": "https://boards.greenhouse.io/minio/jobs/999",
                        }
                    ],
                },
            )
        # Valid direct Ashby match for RealCo
        if "api.ashbyhq.com/posting-api/job-board/realco" in url_s:
            return httpx.Response(
                200,
                json={
                    "organizationName": "RealCo",
                    "jobs": [
                        {
                            "id": "ash-1",
                            "title": "Senior Backend Engineer (Remote)",
                            "jobUrl": "https://jobs.ashbyhq.com/realco/ash-1",
                        }
                    ],
                },
            )
        return httpx.Response(404)

    conn = HimalayasConnector(
        HimalayasFeedConfig(max_pages_worldwide=1, max_pages_nigeria=1, max_items_per_run=50, max_per_company=4),
        transport=httpx.MockTransport(_handler),
    )
    jobs = asyncio.run(conn.fetch_jobs())
    assert len(jobs) == 1
    assert jobs[0].company == "RealCo"
    assert jobs[0].provider == "ashby"
    assert jobs[0].apply_url == "https://jobs.ashbyhq.com/realco/ash-1"
    assert all("himalayas.app" not in j.apply_url for j in jobs)
    assert [(c.ats_provider, c.board_token) for c in conn.discovered_board_candidates] == [("ashby", "realco")]
    assert conn.last_stats["proxy_skipped"] == 1


def test_himalayas_guards_contradictory_titles_and_parses_worldwide_salary() -> None:
    now = datetime.now(timezone.utc)
    now_ts = int(now.timestamp())
    exp_dt = now + timedelta(days=20)
    exp_ts = int(exp_dt.timestamp())

    # 1. Contradictory title ("LATAM Only") with fake African countries must NOT be NG-eligible
    latam_job, reason = parse_himalayas_job(
        {
            "title": "Revenue Manager (Remote | LATAM Only)",
            "companyName": "Purple",
            "companySlug": "purple",
            "description": _long_desc(),
            "locationRestrictions": ["Nigeria", "Ghana", "Kenya", "South Africa"],
            "pubDate": now_ts,
            "expiryDate": exp_ts,
            "applicationLink": "https://himalayas.app/companies/purple/jobs/latam",
            "guid": "https://himalayas.app/companies/purple/jobs/latam",
        },
        now=now,
    )
    assert reason == "ok" and latam_job is not None
    assert latam_job.eligibility is not None
    assert latam_job.eligibility.nigeria_eligible is False

    # 2. Trailing country lock "(Georgia)" with empty locationRestrictions must NOT claim worldwide
    georgia_job, _ = parse_himalayas_job(
        {
            "title": "Cold Email Manager (Georgia)",
            "companyName": "Scalify",
            "companySlug": "scalify",
            "description": _long_desc(),
            "locationRestrictions": [],
            "pubDate": now_ts,
            "expiryDate": exp_ts,
            "applicationLink": "https://himalayas.app/companies/scalify/jobs/ge",
            "guid": "https://himalayas.app/companies/scalify/jobs/ge",
        },
        now=now,
    )
    assert georgia_job is not None and georgia_job.eligibility is not None
    assert georgia_job.eligibility.classification != "worldwide"
    assert georgia_job.eligibility.likely_country_lock == "GE"

    # 3. Clean worldwide job parses salary, expiry closing_date, and NG eligibility
    ww_job, _ = parse_himalayas_job(
        {
            "title": "Senior Backend Engineer",
            "companyName": "Humanity Protocol",
            "companySlug": "humanity-protocol",
            "description": _long_desc(),
            "locationRestrictions": [],
            "minSalary": 80000,
            "maxSalary": 100000,
            "currency": "USD",
            "salaryPeriod": "annual",
            "employmentType": "Full Time",
            "seniority": ["Senior"],
            "parentCategories": ["Engineering"],
            "pubDate": now_ts,
            "expiryDate": exp_ts,
            "applicationLink": "https://himalayas.app/companies/humanity-protocol/jobs/1",
            "guid": "https://himalayas.app/companies/humanity-protocol/jobs/1",
        },
        now=now,
    )
    assert ww_job is not None
    assert ww_job.salary is not None and ww_job.salary.minimum == 80000 and ww_job.salary.maximum == 100000
    assert ww_job.employment_type == "full_time"
    assert ww_job.category == "engineering"
    assert ww_job.seniority == "senior"
    assert ww_job.eligibility is not None
    assert ww_job.eligibility.classification == "worldwide"
    assert ww_job.eligibility.nigeria_eligible is True
    assert ww_job.eligibility.model_dump().get("closing_date") == exp_dt.date().isoformat()
    assert "<p>" not in (ww_job.description or "")

    # 4. Short description & junk title rejected
    short_job, short_reason = parse_himalayas_job(
        {
            "title": "Backend Engineer",
            "companyName": "TinyCo",
            "description": "Short.",
            "applicationLink": "https://himalayas.app/companies/tinyco/jobs/1",
            "guid": "https://himalayas.app/companies/tinyco/jobs/1",
        },
        now=now,
    )
    assert short_job is None and short_reason == "short_description"

    junk_job, junk_reason = parse_himalayas_job(
        {
            "title": "Job Vacancies",
            "companyName": "JunkCo",
            "description": _long_desc(),
            "applicationLink": "https://himalayas.app/companies/junkco/jobs/1",
            "guid": "https://himalayas.app/companies/junkco/jobs/1",
        },
        now=now,
    )
    assert junk_job is None and junk_reason == "junk_title"
    assert json.dumps({"ok": True})


def test_himalayas_strips_originally_posted_footer_standalone_and_inline() -> None:
    now = datetime.now(timezone.utc)
    now_ts = int(now.timestamp())
    exp_ts = int((now + timedelta(days=20)).timestamp())

    html_footer_job, reason = parse_himalayas_job(
        {
            "title": "Staff Platform Engineer",
            "companyName": "CleanCo",
            "companySlug": "cleanco",
            "description": _long_desc("Own observability and deploy reliability.")
            + '<p>Originally posted on <a href="https://himalayas.app">Himalayas</a></p>',
            "locationRestrictions": [],
            "pubDate": now_ts,
            "expiryDate": exp_ts,
            "applicationLink": "https://himalayas.app/companies/cleanco/jobs/1",
            "guid": "https://himalayas.app/companies/cleanco/jobs/1",
        },
        now=now,
    )
    assert reason == "ok" and html_footer_job is not None
    desc = html_footer_job.description or ""
    assert "Originally posted on" not in desc
    assert "himalayas.app" not in desc.lower()
    assert "Own observability and deploy reliability." in desc

    inline_footer_job, reason2 = parse_himalayas_job(
        {
            "title": "Product Designer",
            "companyName": "CleanCo",
            "companySlug": "cleanco",
            "description": (
                "We are building collaborative design systems across remote engineering teams, "
                "owning user research, interactive prototypes, and high-craft visual design end to end. "
                "Originally posted on [Himalayas](https://himalayas.app)"
            ),
            "locationRestrictions": [],
            "pubDate": now_ts,
            "expiryDate": exp_ts,
            "applicationLink": "https://himalayas.app/companies/cleanco/jobs/2",
            "guid": "https://himalayas.app/companies/cleanco/jobs/2",
        },
        now=now,
    )
    assert reason2 == "ok" and inline_footer_job is not None
    desc2 = inline_footer_job.description or ""
    assert "Originally posted on" not in desc2
    assert "himalayas.app" not in desc2.lower()
    assert desc2.endswith("high-craft visual design end to end.")


def test_himalayas_resolver_recovers_spotter_yodo1_humanity_mkopa_and_blocks_minio() -> None:
    from src.discovery.himalayas_connector import resolve_company_direct_ats

    probed_urls: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        probed_urls.append(u)
        # M-KOPA via known_boards (only ashby:m-kopa should be probed)
        if u == "https://api.ashbyhq.com/posting-api/job-board/m-kopa":
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": "mk-1",
                            "title": "Senior Product Engineer",
                            "jobUrl": "https://jobs.ashbyhq.com/m-kopa/mk-1",
                        }
                    ]
                },
            )
        # Spotter Labs: Greenhouse /jobs omits top-level "name", only jobs[0].company_name = "Spotter"
        if u == "https://boards-api.greenhouse.io/v1/boards/spotter/jobs":
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 42,
                            "title": "Creator Partnerships Lead",
                            "company_name": "Spotter",
                            "absolute_url": "https://boards.greenhouse.io/spotter/jobs/42",
                        }
                    ]
                },
            )
        # Yodo1: Pinpoint JSON omits company_name, HTML og:title says "Careers at Yodo1"
        if u == "https://yodo1.pinpointhq.com/postings.json":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": 7,
                            "title": "Game Operations Analyst",
                            "url": "https://yodo1.pinpointhq.com/en/postings/7",
                        }
                    ]
                },
            )
        if u == "https://yodo1.pinpointhq.com/":
            return httpx.Response(
                200,
                text='<html><head><meta property="og:title" content="Careers at Yodo1"><title>Jobs at Yodo1 | Yodo1 Careers</title></head></html>',
            )
        # Humanity Protocol: Lever list omits org name, compound slug >= 10 chars matches multi-word target
        if u == "https://api.lever.co/v0/postings/humanityprotocol?mode=json":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "hp-1",
                        "text": "Backend Developer",
                        "hostedUrl": "https://jobs.lever.co/humanityprotocol/hp-1",
                    }
                ],
            )
        # Mini-O -> MinIO collision MUST remain blocked on both Greenhouse and Lever
        if u == "https://boards-api.greenhouse.io/v1/boards/minio/jobs":
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 99,
                            "title": "Distributed Storage Engineer",
                            "company_name": "MinIO",
                            "absolute_url": "https://boards.greenhouse.io/minio/jobs/99",
                        }
                    ]
                },
            )
        if u == "https://api.lever.co/v0/postings/minio?mode=json":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "m-99",
                        "text": "Distributed Storage Engineer",
                        "hostedUrl": "https://jobs.lever.co/minio/m-99",
                    }
                ],
            )
        return httpx.Response(404)

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
            # 1) Known board short-circuits without probing other ATS providers
            probed_urls.clear()
            mkopa = await resolve_company_direct_ats(
                client,
                "M-KOPA",
                "m-kopa",
                ["Unlisted Title"],
                known_board=("ashby", "m-kopa"),
            )
            assert mkopa is not None
            assert (mkopa.provider, mkopa.token, mkopa.matched_by) == ("ashby", "m-kopa", "known_board")
            assert probed_urls == ["https://api.ashbyhq.com/posting-api/job-board/m-kopa"]

            # 2) Spotter Labs via Greenhouse jobs[0].company_name
            spotter = await resolve_company_direct_ats(
                client, "Spotter Labs", "spotter-labs", ["Different Open Role"]
            )
            assert spotter is not None
            assert (spotter.provider, spotter.token, spotter.matched_by) == (
                "greenhouse",
                "spotter",
                "org_name",
            )

            # 3) Yodo1 via Pinpoint og:title
            yodo1 = await resolve_company_direct_ats(
                client, "Yodo1", "yodo1", ["Different Open Role"]
            )
            assert yodo1 is not None
            assert (yodo1.provider, yodo1.token, yodo1.matched_by) == (
                "pinpointhq",
                "yodo1",
                "org_name",
            )

            # 4) Humanity Protocol via Lever strict compound slug
            hp = await resolve_company_direct_ats(
                client, "Humanity Protocol", "humanity-protocol", ["Different Open Role"]
            )
            assert hp is not None
            assert (hp.provider, hp.token, hp.matched_by) == (
                "lever",
                "humanityprotocol",
                "compound_slug",
            )

            # 5) Mini-O -> MinIO collision STILL rejected across Greenhouse and Lever
            minio_miss = await resolve_company_direct_ats(
                client, "Mini-O", "mini-o", ["Backyard Office Sales Rep"]
            )
            assert minio_miss is None

    asyncio.run(_run())


def test_himalayas_does_not_skip_closed_proxy_url_before_ats_resolution() -> None:
    now_ts = int(datetime.now(timezone.utc).timestamp())
    exp_ts = int((datetime.now(timezone.utc) + timedelta(days=30)).timestamp())
    proxy_url = "https://himalayas.app/companies/acme/jobs/backend-1?utm_source=api"
    direct_url = "https://boards.greenhouse.io/acme/jobs/701"
    rows = [
        {
            "title": "Senior Backend Engineer",
            "companyName": "Acme",
            "companySlug": "acme",
            "description": _long_desc("Build resilient distributed systems."),
            "locationRestrictions": [],
            "pubDate": now_ts,
            "expiryDate": exp_ts,
            "applicationLink": proxy_url,
            "guid": proxy_url,
        }
    ]

    def _handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if "worldwide=true" in u:
            return httpx.Response(200, json={"jobs": rows})
        if "country=Nigeria" in u:
            return httpx.Response(200, json={"jobs": []})
        if u == "https://boards-api.greenhouse.io/v1/boards/acme/jobs":
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 701,
                            "title": "Senior Backend Engineer",
                            "company_name": "Acme",
                            "absolute_url": direct_url,
                        }
                    ]
                },
            )
        return httpx.Response(404)

    conn = HimalayasConnector(
        HimalayasFeedConfig(max_pages_worldwide=1, max_pages_nigeria=1, max_items_per_run=10),
        transport=httpx.MockTransport(_handler),
    )
    # Closed himalayas.app URL in known_urls MUST NOT starve direct-ATS resolution
    jobs_first = asyncio.run(conn.fetch_jobs(known_urls={proxy_url}))
    assert len(jobs_first) == 1
    assert jobs_first[0].apply_url == direct_url
    assert conn.last_stats["direct_jobs_resolved"] == 1

    # Once the REAL direct ATS URL is already known, duplicate emit is skipped cleanly
    jobs_second = asyncio.run(conn.fetch_jobs(known_urls={proxy_url, direct_url}))
    assert jobs_second == []
    assert conn.last_stats["skipped_known"] == 1
