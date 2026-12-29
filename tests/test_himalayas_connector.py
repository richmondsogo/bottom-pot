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
        if "worldwide=true" in str(request.url):
            return httpx.Response(200, json={"jobs": rows})
        return httpx.Response(200, json={"jobs": []})

    conn = HimalayasConnector(
        HimalayasFeedConfig(max_pages_worldwide=1, max_pages_nigeria=1, max_items_per_run=50, max_per_company=4),
        transport=httpx.MockTransport(_handler),
    )
    jobs = asyncio.run(conn.fetch_jobs())
    assert len(jobs) == 4
    assert all(j.company == "GoodCo" for j in jobs)
    assert conn.last_stats["spam_dropped"] == 2
    assert conn.last_stats["company_capped"] == 2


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
