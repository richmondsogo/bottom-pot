"""Tests for Stapply v1 manifest shards, SimplifyJobs 2027 retry, MyJobMag Markdown, and dynamic OG cards."""

from __future__ import annotations

import asyncio
import io
import json
from datetime import datetime, timezone

import httpx
from fastapi.testclient import TestClient
from PIL import Image

from src.api.main import app
from src.api.seo_pages import build_leaf_job_path, job_short_id
from src.core.models import JobEligibility, JobListing, JobSalary
from src.core.settings import settings
from src.discovery.simplify_jobs_connector import (
    DEFAULT_SIMPLIFY_FEEDS,
    SimplifyJobsConfig,
    SimplifyJobsConnector,
)
from src.discovery.stapply_parquet_connector import (
    DEFAULT_STAPPLY_MANIFEST_URL,
    StapplyCohortConfig,
    StapplyParquetConnector,
    filter_and_plan_stapply_cohort,
)
from src.extraction.field_normalizer import (
    format_myjobmag_markdown,
    strip_leaked_board_chrome,
)
from src.storage.companies_store import set_company_blocked
from src.storage.company_board_registry import CompanyBoardRegistry


def test_stapply_v1_manifest_shards_filters_and_mapping() -> None:
    assert settings.stapply_parquet_enabled is True
    assert DEFAULT_STAPPLY_MANIFEST_URL == "https://storage.stapply.ai/jobs/v1/manifest.json"

    now_iso = datetime.now(timezone.utc).isoformat()
    manifest = {
        "by_ats": {
            "pinpoint": {
                "parquet": "https://storage.stapply.ai/jobs/v1/pinpoint/jobs.parquet",
                "parquet_size_bytes": 13_829_270,
            }
        }
    }
    long_desc = (
        "Design, build, and maintain reliable distributed backend services across global teams "
        "using Python, PostgreSQL, and modern cloud infrastructure with strong testing habits."
    )
    shard_rows = [
        # Valid remote role -> keep, map pinpoint -> pinpointhq, parse structured salary + domain
        {
            "title": "Senior Backend Engineer",
            "company": "Paystack",
            "ats_type": "pinpoint",
            "apply_url": "https://paystack.pinpointhq.com/en/postings/101",
            "location": "Remote",
            "country_iso": "",
            "is_remote": True,
            "workplace_type": "remote",
            "salary_min": 80000,
            "salary_max": 120000,
            "salary_currency": "USD",
            "salary_period": "year",
            "company_website": "https://paystack.com/careers",
            "description": long_desc,
            "posted_at": now_iso,
            "is_stale": False,
        },
        # Valid Nigeria onsite role -> keep under remote_or_africa_only
        {
            "title": "Product Operations Manager",
            "company": "Paystack",
            "ats_type": "pinpoint",
            "apply_url": "https://paystack.pinpointhq.com/en/postings/102",
            "location": "Lagos, Nigeria",
            "country_iso": "NG",
            "is_remote": False,
            "workplace_type": "onsite",
            "company_website": "https://paystack.pinpointhq.com",
            "description": long_desc,
            "posted_at": now_iso,
            "is_stale": False,
        },
        # Stale row -> drop
        {
            "title": "Stale Engineer",
            "company": "StaleCo",
            "ats_type": "pinpoint",
            "apply_url": "https://staleco.pinpointhq.com/en/postings/999",
            "location": "Remote",
            "is_remote": True,
            "description": long_desc,
            "posted_at": now_iso,
            "is_stale": True,
        },
        # US onsite only -> drop under remote_or_africa_only=True
        {
            "title": "Warehouse Supervisor",
            "company": "LocalUSCo",
            "ats_type": "pinpoint",
            "apply_url": "https://localus.pinpointhq.com/en/postings/201",
            "location": "Dallas, TX",
            "country_iso": "US",
            "is_remote": False,
            "workplace_type": "onsite",
            "description": long_desc,
            "posted_at": now_iso,
            "is_stale": False,
        },
        # Junk roundup title -> drop
        {
            "title": "Latest Jobs",
            "company": "SpamCo",
            "ats_type": "pinpoint",
            "apply_url": "https://spam.pinpointhq.com/en/postings/301",
            "location": "Remote",
            "is_remote": True,
            "description": long_desc,
            "posted_at": now_iso,
            "is_stale": False,
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == DEFAULT_STAPPLY_MANIFEST_URL:
            return httpx.Response(200, json=manifest)
        if str(request.url) == "https://storage.stapply.ai/jobs/v1/pinpoint/jobs.parquet":
            body = "\n".join(json.dumps(r) for r in shard_rows).encode("utf-8")
            return httpx.Response(200, content=body)
        return httpx.Response(404)

    cfg = StapplyCohortConfig(
        ats_shards=("pinpoint",),
        max_jobs_per_run=50,
        max_per_company=1,  # Verify company cap keeps only 1 Paystack job
        remote_or_africa_only=True,
    )
    plan = asyncio.run(
        StapplyParquetConnector(cfg, transport=httpx.MockTransport(handler)).fetch_plan()
    )
    assert plan.shards_loaded == ["pinpoint"]
    assert len(plan.net_new_jobs) == 1
    job = plan.net_new_jobs[0]
    assert job.provider == "pinpointhq"
    assert job.ats_source == "pinpointhq"
    assert job.company_domain == "paystack.com"
    assert isinstance(job.salary, JobSalary)
    assert job.salary.minimum == 80000 and job.salary.currency == "USD"
    assert job.category == "engineering"


def test_stapply_coerces_float_salaries_nan_swap_and_string_bools() -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    long_desc = (
        "Design, build, and maintain reliable distributed backend services across global teams "
        "using Python, PostgreSQL, and modern cloud infrastructure with strong testing habits."
    )
    rows = [
        # Fractional hourly floats + blank salary_period -> rounded ints & period=None (never "year")
        {
            "title": "Support Specialist",
            "company": "AlphaCo",
            "ats_type": "pinpoint",
            "apply_url": "https://alpha.pinpointhq.com/en/postings/1",
            "location": "Remote",
            "is_remote": "true",
            "is_stale": "false",
            "salary_min": 20.75,
            "salary_max": 23.5,
            "salary_currency": "usd",
            "salary_period": "",
            "description": long_desc,
            "posted_at": now_iso,
        },
        # NaN salary values -> cleanly None without ValidationError
        {
            "title": "Platform Engineer",
            "company": "BetaCo",
            "ats_type": "pinpoint",
            "apply_url": "https://beta.pinpointhq.com/en/postings/2",
            "location": "Remote",
            "is_remote": True,
            "is_stale": "false",
            "salary_min": float("nan"),
            "salary_max": float("inf"),
            "salary_currency": "USD",
            "salary_period": "year",
            "description": long_desc,
            "posted_at": now_iso,
        },
        # Inverted min > max float salaries -> swapped and rounded
        {
            "title": "Staff Backend Engineer",
            "company": "GammaCo",
            "ats_type": "lever",
            "apply_url": "https://jobs.lever.co/gamma/3",
            "location": "Remote",
            "is_remote": True,
            "is_stale": False,
            "salary_min": 120000.4,
            "salary_max": 90000.2,
            "salary_currency": "USD",
            "salary_period": "annual",
            "description": long_desc,
            "posted_at": now_iso,
        },
        # String "false" for is_remote on US onsite -> MUST be dropped under remote_or_africa_only
        {
            "title": "Warehouse Clerk",
            "company": "DeltaCo",
            "ats_type": "pinpoint",
            "apply_url": "https://delta.pinpointhq.com/en/postings/4",
            "location": "Dallas, TX",
            "country_iso": "US",
            "is_remote": "false",
            "workplace_type": "onsite",
            "is_stale": "false",
            "description": long_desc,
            "posted_at": now_iso,
        },
        # String "true" for is_stale -> MUST be dropped
        {
            "title": "Old Remote Engineer",
            "company": "EpsilonCo",
            "ats_type": "pinpoint",
            "apply_url": "https://epsilon.pinpointhq.com/en/postings/5",
            "location": "Remote",
            "is_remote": "true",
            "is_stale": "true",
            "description": long_desc,
            "posted_at": now_iso,
        },
    ]
    cfg = StapplyCohortConfig(
        max_jobs_per_run=50,
        max_per_company=4,
        remote_or_africa_only=True,
    )
    plan = filter_and_plan_stapply_cohort(rows, config=cfg)
    assert len(plan.net_new_jobs) == 3
    by_company = {j.company: j for j in plan.net_new_jobs}
    assert set(by_company) == {"AlphaCo", "BetaCo", "GammaCo"}

    sal_a = by_company["AlphaCo"].salary
    assert isinstance(sal_a, JobSalary)
    assert sal_a.minimum == 21 and sal_a.maximum == 24
    assert sal_a.currency == "USD" and sal_a.period is None

    assert by_company["BetaCo"].salary is None

    sal_g = by_company["GammaCo"].salary
    assert isinstance(sal_g, JobSalary)
    assert sal_g.minimum == 90000 and sal_g.maximum == 120000
    assert sal_g.currency == "USD" and sal_g.period == "year"


def test_simplify_2027_feed_and_retries_transient_503(monkeypatch) -> None:
    urls = dict(DEFAULT_SIMPLIFY_FEEDS)
    assert "Summer2027-Internships" in urls["simplify_internships"]
    assert "New-Grad-Positions" in urls["simplify_new_grad"]

    calls = {"list": 0}
    now_ts = int(datetime.now(timezone.utc).timestamp())

    async def _no_sleep(_sec: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _no_sleep)

    def handler(request: httpx.Request) -> httpx.Response:
        if "listings.json" in str(request.url):
            calls["list"] += 1
            if calls["list"] == 1:
                return httpx.Response(503, text="upstream hiccup")
            return httpx.Response(
                200,
                json=[
                    {
                        "company_name": "Acme",
                        "title": "Software Engineering Intern",
                        "url": "https://acme.example/jobs/intern-2027",
                        "locations": ["Remote"],
                        "date_posted": now_ts,
                        "active": True,
                        "is_visible": True,
                        "sponsorship": "Other",
                    }
                ],
            )
        return httpx.Response(200, text="<html><body>too short</body></html>")

    conn = SimplifyJobsConnector(
        SimplifyJobsConfig(
            source_id="simplify_internships",
            listings_json_url=urls["simplify_internships"],
            max_items_per_run=5,
            hydrate_detail=True,
        ),
        transport=httpx.MockTransport(handler),
    )
    asyncio.run(conn.fetch_jobs())
    assert calls["list"] == 2

    # Regression check: Greenhouse URL uses real ATS_CLIENTS registry (never broken ATSClient import)
    def gh_handler(request: httpx.Request) -> httpx.Response:
        if "listings.json" in str(request.url):
            return httpx.Response(
                200,
                json=[
                    {
                        "company_name": "Acme",
                        "title": "SWE Intern",
                        "url": "https://boards.greenhouse.io/acme/jobs/123456",
                        "locations": ["Remote"],
                        "date_posted": now_ts,
                        "active": True,
                        "is_visible": True,
                        "sponsorship": "Other",
                    }
                ],
            )
        if "boards-api.greenhouse.io" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "id": 123456,
                    "title": "SWE Intern",
                    "absolute_url": "https://boards.greenhouse.io/acme/jobs/123456",
                    "location": {"name": "Remote"},
                    "content": "<p>Build scalable backend services and APIs in Python and PostgreSQL across global engineering teams with mentorship and testing.</p>",
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
            )
        return httpx.Response(404)

    gh_conn = SimplifyJobsConnector(
        SimplifyJobsConfig(
            source_id="simplify_internships",
            listings_json_url=urls["simplify_internships"],
            max_items_per_run=5,
            hydrate_detail=True,
        ),
        transport=httpx.MockTransport(gh_handler),
    )
    gh_jobs = asyncio.run(gh_conn.fetch_jobs())
    assert len(gh_jobs) == 1
    assert gh_jobs[0].provider == "greenhouse"
    assert "backend services" in (gh_jobs[0].description or "").lower()


def test_myjobmag_footer_chrome_strip_markdown_and_idempotency() -> None:
    hydropet_raw = (
        "Experience\n"
        "2 years\n"
        "Location\n"
        "Rivers\n"
        "City\n"
        "Port Harcourt\n"
        "Job Field\n"
        "Finance / Accounting / Audit\n"
        "Key Responsibilities\n"
        "Manage day-to-day financial transactions and ensure accurate record-keeping\n"
        "Prepare monthly, quarterly, and annual financial reports\n"
        "Requirements\n"
        "Bachelor's degree in Accounting\n"
        "Proficiency in accounting software (e.g., Sage)\n"
        "Method of Application\n"
        "Send your CV to\n"
        "recruitment@hydropet.com.ng\n"
        "with the subject line: Application for Accountant Position\n"
        "Build your CV for free.\n"
        "Download in different templates.\n"
        "Save\nShare\nReport job\n"
        "Get new Finance / Accounting / Audit jobs on Telegram\n"
        "Send your application\nYour Name\nAbia\nAbuja\nZamfara\n"
        "Find Your Dream Job!\nSignup and complete your profile"
    )
    cleaned = strip_leaked_board_chrome(hydropet_raw, provider="myjobmag")
    assert "Build your CV for free" not in cleaned
    assert "Send your application" not in cleaned
    assert "Abia" not in cleaned
    assert "Find Your Dream Job" not in cleaned
    assert "- **Experience:** 2 years" in cleaned
    assert "- **Location:** Rivers" in cleaned
    assert "- **City:** Port Harcourt" in cleaned
    assert "- **Job Field:** Finance / Accounting / Audit" in cleaned
    assert "### Key Responsibilities" in cleaned
    assert "- Manage day-to-day financial transactions" in cleaned
    assert "### Requirements" in cleaned
    assert "### Method of Application" in cleaned
    assert "Send your CV to recruitment@hydropet.com.ng with the subject line: Application for Accountant Position" in cleaned
    assert format_myjobmag_markdown(cleaned) == cleaned

    # Real multi-role TOC + View All Jobs + empty Qualification + Label: detail + NGN salary
    driver_raw = (
        "At E.W.H. we offer both orthodox and alternative medicine.\n"
        "View All Jobs at Eastern & Western Hospital\n"
        "Driver\n"
        "Job Type\nFull Time\n"
        "Qualification\nExperience\n5 - 10 years\n"
        "Location\nAbuja\n"
        "Job Field\nDriving\n"
        "Salary Range\n₦100,000 - ₦150,000/month\n"
        "Key Responsibilities\n"
        "Vehicle maintenance: Perform regular inspections and report issues promptly\n"
        "go to method of application »\n"
        "Method of Application\n"
        "Interested and qualified? Go to\nVirtual Nation on www.vtnation.com\nto apply"
    )
    cleaned_drv = strip_leaked_board_chrome(driver_raw, provider="myjobmag")
    assert "View All Jobs at" not in cleaned_drv
    assert "go to method of application" not in cleaned_drv.lower()
    assert "**Qualification:**" not in cleaned_drv
    assert "- **Job Type:** Full Time" in cleaned_drv
    assert "- **Experience:** 5 - 10 years" in cleaned_drv
    assert "- **Salary Range:** ₦100,000 - ₦150,000/month" in cleaned_drv
    assert "- **Vehicle maintenance:** Perform regular inspections and report issues promptly" in cleaned_drv
    assert "Interested and qualified? Go to Virtual Nation on www.vtnation.com to apply" in cleaned_drv
    assert format_myjobmag_markdown(cleaned_drv) == cleaned_drv

    # The Rock University Contents / Open Jobs TOC stripped when detailed body follows
    rock_raw = (
        "The Rock University is a private university in Imo State.\n"
        "View All Jobs at The Rock University\n"
        "Contents\nOpen Jobs\nAssociate Professor - Computer Science\nAssociate Professor - Cyber Security\n"
        "Method of Application\n"
        "Associate Professor - Computer Science\n"
        "Job Type\nFull Time\n"
        "Job Field\nFinance / Accounting / Audit\n,\nHuman Resources / HR\n"
        "Requirements\nPh.D., minimum 9 years experience."
    )
    cleaned_rock = strip_leaked_board_chrome(rock_raw, provider="myjobmag")
    assert "Open Jobs" not in cleaned_rock
    assert "- **Job Field:** Finance / Accounting / Audit, Human Resources / HR" in cleaned_rock
    assert "### Associate Professor - Computer Science" in cleaned_rock
    assert format_myjobmag_markdown(cleaned_rock) == cleaned_rock

    # Real collapsed single-line RSS dump (myjobmag_ng:b95fd6042c77a220) with webinar + inline CV promo
    copper_raw = (
        "- Register for our free webinar, "
        "[Proven Strategies to Stand Out and Get Hired in 2027](/course/proven-strategies-to-stand-out-and-get-hired-in-2027) "
        "and find out what’s stopping you from getting called back. "
        "TRUE METALS MAURITIUS LTD. (GROUP) is a leading Export and Import group dealing in Non-ferrous metals. "
        "[View All Jobs at True Metals Nigeria Limited](/jobs-at/true-metals-nigeria-limited) "
        "## [Supervisor, Copper Plant](/job/supervisor-copper-plant-true-metals-nigeria-limited) "
        "- Job Type [Full Time](/jobs-by-type/full-time) "
        "- Qualification [OND](/jobs-by-education/ond) "
        "- Experience 1 - 3 years "
        "- Location [Ogun](/jobs-location/ogun) "
        "- Job Field [Engineering / Technical](/jobs-by-field/engineering) , [Manufacturing](/jobs-by-field/manufacturing) "
        "- Salary Range ₦200,000 - ₦300,000/month "
        "## **Method of Application** "
        "Interested and qualified candidates should forward their CV to: **hrops@truemetalex.com** using the position as subject of email. "
        "**Build your CV for free.** [Download in different templates.](/cv)"
    )
    cleaned_copper = strip_leaked_board_chrome(copper_raw, provider="myjobmag")
    assert "webinar" not in cleaned_copper.lower()
    assert "build your cv" not in cleaned_copper.lower()
    assert "view all jobs at" not in cleaned_copper.lower()
    assert "](/jobs-" not in cleaned_copper
    assert "### Supervisor, Copper Plant" in cleaned_copper
    assert "- **Job Type:** Full Time" in cleaned_copper
    assert "- **Qualification:** OND" in cleaned_copper
    assert "- **Experience:** 1 - 3 years" in cleaned_copper
    assert "- **Location:** Ogun" in cleaned_copper
    assert "- **Job Field:** Engineering / Technical, Manufacturing" in cleaned_copper
    assert "- **Salary Range:** ₦200,000 - ₦300,000/month" in cleaned_copper
    assert "### Method of Application" in cleaned_copper
    assert "**hrops@truemetalex.com**" in cleaned_copper
    assert format_myjobmag_markdown(cleaned_copper) == cleaned_copper


def test_dynamic_og_image_ssr_job_preview_and_canonical_path(clean_pg: str) -> None:
    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    board = reg.register_candidate(company_name="Paystack", ats_provider="greenhouse", board_token="paystack")
    assert board is not None
    now = datetime.now(timezone.utc)
    job = JobListing(
        id="gh:paystack:og1",
        provider="greenhouse",
        ats_source="greenhouse",
        data_source="api",
        scraped_at=now,
        query_used="board_monitor",
        title="Senior Backend Engineer",
        company="Paystack",
        company_slug="paystack",
        location="Remote (Worldwide)",
        work_model="remote",
        description=(
            "### About the Role\n\n"
            "Build distributed payment APIs in Python and PostgreSQL across global engineering teams.\n\n"
            "### Requirements\n\n"
            "- 5+ years backend engineering\n"
            "- Strong SQL and distributed systems experience\n"
            "<script>alert('xss')</script>"
        ),
        apply_url="https://boards.greenhouse.io/paystack/jobs/12345",
        source_url="https://boards.greenhouse.io/paystack/jobs/12345",
        eligibility=JobEligibility(
            classification="worldwide",
            global_remote_explicit=True,
            nigeria_eligible=True,
        ),
    )
    reg.upsert_monitored_jobs_batch([job], board_id=board.id)

    client = TestClient(app)
    short_id = job_short_id(job.id)
    leaf_path = build_leaf_job_path(job)

    # 1) Feed & detail endpoints expose shareable canonical_path
    r_feed = client.get("/api/jobs/feed?limit=5&applicant_country=NG")
    assert r_feed.status_code == 200
    assert r_feed.json()["jobs"][0]["canonical_path"] == leaf_path

    r_detail = client.get(f"/api/jobs/{job.id}")
    assert r_detail.status_code == 200
    assert r_detail.json()["canonical_path"] == leaf_path

    # 2) Dynamic 1200x630 OG PNG card
    r_og = client.get(f"/api/og/job/{short_id}.png")
    assert r_og.status_code == 200
    assert r_og.headers["content-type"] == "image/png"
    with Image.open(io.BytesIO(r_og.content)) as im:
        assert im.size == (1200, 630)
        assert im.format == "PNG"

    # 3) Missing returns 404
    assert client.get("/api/og/job/notfound00.png").status_code == 404

    # 4) SSR leaf job page emits dynamic OG tags, no 'Salary: Not stated', rendered headings/lists, no XSS
    r_html = client.get(leaf_path, headers={"Accept": "text/html"})
    assert r_html.status_code == 200
    html_body = r_html.text
    assert f"/api/og/job/{short_id}.png" in html_body
    assert 'property="og:image:width" content="1200"' in html_body
    assert 'property="og:image:height" content="630"' in html_body
    assert "Salary: Not stated" not in html_body
    assert "Senior Backend Engineer at Paystack. ·" not in html_body
    assert "Senior Backend Engineer at Paystack · Remote" in html_body
    assert "<h3" in html_body and "<li>" in html_body
    assert "<script>alert" not in html_body

    # 5) Blocked company returns 410 on OG card endpoint
    with reg._get_connection() as conn:
        set_company_blocked(conn, "paystack", blocked=True)
    assert client.get(f"/api/og/job/{short_id}.png").status_code == 410
