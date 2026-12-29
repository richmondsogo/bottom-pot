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


def test_myjobmag_moa_extraction_apply_resolver_and_share_html() -> None:
    from src.api.seo_renderers import render_leaf_job_html
    from src.discovery.universal_connectors import GenericRssConnector, RssFeedConfig
    from src.extraction.field_normalizer import (
        extract_application_email,
        extract_myjobmag_apply_redirect_url,
        extract_myjobmag_detail_markdown,
    )

    mjm_html = """
    <html><body>
      <ul class="read-ul">
        <li id="printable" class="job-description">
          <ul><li>Register for our free webinar, <a href="/course/win">Stand Out</a> and get hired.</li></ul>
          <p>Acme Nigeria builds reliable payment software for African merchants.</p>
          <a href="/jobs-at/acme">View All Jobs at Acme</a>
          <h2><a href="/job/backend-engineer-acme">Backend Engineer</a></h2>
          <div class="job-details">
            <ul>
              <li>Job Type <a href="/jobs-by-type/full-time">Full Time</a></li>
              <li>Qualification</li>
              <li>Experience</li>
              <li>Location <a href="/jobs-location/lagos">Lagos</a></li>
            </ul>
            <p><strong>Responsibilities:</strong></p>
            <ul>
              <li>Design resilient payment APIs and PostgreSQL schemas for high-throughput merchant settlements.</li>
              <li>Mentor junior engineers and maintain clean automated integration tests across services.</li>
            </ul>
          </div>
          <h2 id="application-method"><b>Method of Application</b></h2>
          <div class="mag-b bm-b-30">
            <p>Interested and qualified candidates should send their CV to: <strong>careers@acmenigeria.ng</strong></p>
          </div>
          <p><b>Build your CV for free.</b> <a href="/cv">Download in different templates.</a></p>
        </li>
      </ul>
    </body></html>
    """
    extracted = extract_myjobmag_detail_markdown(mjm_html)
    assert extracted is not None
    assert "webinar" not in extracted.lower()
    assert "build your cv" not in extracted.lower()
    assert "**Qualification:** - Experience" not in extracted
    assert "- **Job Type:** Full Time" in extracted
    assert "- **Location:** Lagos" in extracted
    assert "### Method of Application" in extracted
    assert "**careers@acmenigeria.ng**" in extracted
    assert format_myjobmag_markdown(extracted) == extracted

    # extract_application_email scans ONLY Method of Application / How to Apply and skips aggregator/example domains
    assert extract_application_email(extracted) == "careers@acmenigeria.ng"
    assert extract_application_email("Contact press@acme.com for media.\n\n### Requirements\n- Python") is None
    assert extract_application_email("### Method of Application\nSend CV to support@myjobmag.com or hr@realco.ng") == "hr@realco.ng"

    # GenericRssConnector: JSON-LD missing MoA + HTML #application-method + /apply-now 302 UTM stripping
    portal_html = """
    <html><head><script type="application/ld+json">{
      "@context": "https://schema.org",
      "@type": "JobPosting",
      "title": "Home Driver",
      "description": "Drive executive team safely across Lagos mainland routes with valid license and strong knowledge of traffic regulations.",
      "hiringOrganization": {"name": "The Place"},
      "jobLocation": {"address": {"addressLocality": "Lagos"}}
    }</script></head><body>
      <ul class="read-ul">
        <li id="printable" class="job-description">
          <div class="job-details">
            <p>Drive executive team safely across Lagos mainland routes with valid license and strong knowledge of traffic regulations.</p>
          </div>
          <h2 id="application-method"><b>Method of Application</b></h2>
          <div class="mag-b bm-b-30">
            Interested and qualified? Go to <a href="/apply-now/1426700">The Place on SmartRecruiters</a> to apply.
          </div>
        </li>
      </ul>
    </body></html>
    """
    assert extract_myjobmag_apply_redirect_url(portal_html) == "https://www.myjobmag.com/apply-now/1426700"

    rss_xml = (
        '<?xml version="1.0"?><rss version="2.0"><channel><title>MJM</title>'
        "<item><title>Home Driver at The Place</title>"
        "<link>https://www.myjobmag.com/jobs/home-driver-at-the-place</link>"
        "<description>Short summary</description></item></channel></rss>"
    )

    def _rss_handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if u.endswith("jobsxml.xml"):
            return httpx.Response(200, content=rss_xml.encode("utf-8"))
        if u.endswith("home-driver-at-the-place"):
            return httpx.Response(200, text=portal_html)
        if u.endswith("/apply-now/1426700"):
            return httpx.Response(
                302,
                headers={"Location": "https://jobs.smartrecruiters.com/ThePlace1/744?utm_source=MyJobMag&ref=ok"},
            )
        return httpx.Response(404)

    rss_jobs = asyncio.run(
        GenericRssConnector(
            RssFeedConfig(
                source_id="myjobmag_ng",
                feed_url="https://www.myjobmag.com/jobsxml.xml",
                provider_name="myjobmag",
                default_country="Nigeria",
                hydrate_detail=True,
                max_items_per_run=5,
            ),
            transport=httpx.MockTransport(_rss_handler),
        ).fetch_jobs()
    )
    assert len(rss_jobs) == 1
    assert "### Method of Application" in (rss_jobs[0].description or "")
    assert rss_jobs[0].apply_url == "https://jobs.smartrecruiters.com/ThePlace1/744?ref=ok"
    assert rss_jobs[0].source_url == "https://www.myjobmag.com/jobs/home-driver-at-the-place"

    # SSR leaf HTML embeds bp-ssr-job-data outside #root, uses data-ssr-job-page, preserves og:image, uses mailto fallback
    email_job = JobListing(
        id="myjobmag_ng:email1",
        provider="myjobmag",
        ats_source="myjobmag",
        data_source="scrape",
        scraped_at=datetime.now(timezone.utc),
        query_used="myjobmag_ng",
        title="Account Officer",
        company="Citi Residence",
        location="Lagos",
        work_model="in_person",
        description=extracted,
        apply_url="https://www.myjobmag.com/jobs/account-officer",
        source_url="https://www.myjobmag.com/jobs/account-officer",
    )
    html_out = render_leaf_job_html(
        email_job,
        template_html='<!doctype html><html><head></head><body><div id="root"></div></body></html>',
        site_origin="https://bottom-pot-puce.vercel.app",
    )
    assert 'data-ssr-job-page="true"' in html_out
    assert '<script id="bp-ssr-job-data" type="application/json">' in html_out
    assert html_out.index('id="bp-ssr-job-data"') > html_out.index("</div>")
    assert f"/api/og/job/{job_short_id(email_job.id)}.png" in html_out
    assert 'href="mailto:careers@acmenigeria.ng?subject=Application%20for%20Account%20Officer"' in html_out
    assert "Apply by email" in html_out


def test_workday_cxs_location_jsonld_markdown_and_microsoft_star_bullets_salary() -> None:
    from src.ats.ats_url_parser import parse_workday_url
    from src.discovery.universal_connectors import extract_job_posting_jsonld
    from src.extraction.field_normalizer import to_markdown

    # 1) parse_workday_url keeps location_segment in cxs_url
    wd = parse_workday_url(
        "https://mtb.wd5.myworkdayjobs.com/Campus/job/Amherst-NY/Corporate-Summer-Intern_R92326"
    )
    assert wd is not None
    assert (
        wd.cxs_url
        == "https://mtb.wd5.myworkdayjobs.com/wday/cxs/mtb/Campus/job/Amherst-NY/Corporate-Summer-Intern_R92326"
    )

    # 2) extract_job_posting_jsonld preserves Markdown structure instead of flat text
    treatspace_html = """
    <html><head><script type="application/ld+json">{
      "@context": "https://schema.org",
      "@type": "JobPosting",
      "title": "Associate Full-Stack Product Engineer",
      "description": "&lt;p&gt;Build healthcare software.&lt;/p&gt;&lt;h3&gt;What you will do&lt;/h3&gt;&lt;ul&gt;&lt;li&gt;Ship APIs&lt;/li&gt;&lt;li&gt;Test end to end&lt;/li&gt;&lt;/ul&gt;",
      "hiringOrganization": {"name": "Treatspace"}
    }</script></head><body></body></html>
    """
    jld = extract_job_posting_jsonld(treatspace_html)
    assert jld is not None
    jld_desc = jld["description"]
    assert "\n" in jld_desc
    assert "- Ship APIs" in jld_desc
    assert "- Test end to end" in jld_desc

    # 3) Inline plain-text ' * ' bullets expand cleanly + Simplify extracts disclosed salary
    ms_wall = (
        "Implement maintainable, testable code for features that protect sensitive data across global cloud systems. "
        "* Partner with product, privacy, and security stakeholders to clarify requirements and communicate tradeoffs. "
        "* Explore design options with experienced engineers and document dependencies between services carefully. "
        "* Create and execute unit, integration, and security-focused tests reviewing code for reliability. "
        "* Support safe implementation and deployment practices with monitoring and rollback readiness. "
        "Software Engineering IC2 - The typical base pay range for this role across the U.S. is USD $85,400 - $168,100 per year."
    )
    ms_md = to_markdown(ms_wall)
    assert ms_md is not None and "\n\n- Partner with product" in ms_md

    now_ts = int(datetime.now(timezone.utc).timestamp())

    def ms_handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if "listings.json" in u:
            return httpx.Response(
                200,
                json=[
                    {
                        "company_name": "Microsoft",
                        "title": "Software Engineer",
                        "url": "https://apply.careers.microsoft.com/careers/job/1970393557159027",
                        "locations": ["Redmond, WA"],
                        "date_posted": now_ts,
                        "active": True,
                        "is_visible": True,
                        "sponsorship": "Other",
                    }
                ],
            )
        if "apply.careers.microsoft.com" in u:
            page = (
                '<html><head><script type="application/ld+json">'
                + json.dumps(
                    {
                        "@context": "https://schema.org",
                        "@type": "JobPosting",
                        "title": "Software Engineer",
                        "description": ms_wall,
                        "hiringOrganization": {"name": "Microsoft"},
                    }
                )
                + "</script></head><body></body></html>"
            )
            return httpx.Response(200, text=page)
        return httpx.Response(404)

    ms_jobs = asyncio.run(
        SimplifyJobsConnector(
            SimplifyJobsConfig(
                source_id="simplify_new_grad",
                listings_json_url=dict(DEFAULT_SIMPLIFY_FEEDS)["simplify_new_grad"],
                max_items_per_run=5,
                hydrate_detail=True,
            ),
            transport=httpx.MockTransport(ms_handler),
        ).fetch_jobs()
    )
    assert len(ms_jobs) == 1
    assert "\n\n- Partner with product" in (ms_jobs[0].description or "")
    assert isinstance(ms_jobs[0].salary, JobSalary)
    assert ms_jobs[0].salary.minimum == 85400 and ms_jobs[0].salary.maximum == 168100
    assert ms_jobs[0].salary.currency == "USD" and ms_jobs[0].salary.period == "year"


def test_fetch_public_https_response_and_workday_cxs_handle_gzip_headers() -> None:
    import gzip

    from src.ats.ats_url_parser import parse_ats_url
    from src.ats.clients.workday import WorkdayClient
    from src.safety.url_safety import fetch_public_https_response

    cxs_payload = {
        "jobPostingInfo": {
            "title": "Mortgage Servicing Analytics Intern",
            "location": "Amherst, NY",
            "jobDescription": (
                "<p>Join our campus analytics program working on real banking datasets.</p>"
                "<h3>Responsibilities</h3>"
                "<ul><li>Build SQL and Python reporting pipelines</li><li>Present findings to leaders</li></ul>"
            ),
            "timeType": "Full time",
            "postedOn": "Posted Today",
        }
    }
    compressed = gzip.compress(json.dumps(cxs_payload).encode("utf-8"))

    def _gzip_handler(request: httpx.Request) -> httpx.Response:
        # Mirror Cloudflare/Workday sending content-encoding: gzip + chunked framing
        return httpx.Response(
            200,
            content=compressed,
            headers={
                "content-type": "application/json",
                "content-encoding": "gzip",
                "transfer-encoding": "chunked",
            },
            request=request,
        )

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_gzip_handler)) as client:
            resp = await fetch_public_https_response(
                client,
                "https://mtb.wd5.myworkdayjobs.com/wday/cxs/mtb/Campus/job/Amherst-NY/Intern_R92326",
            )
            assert resp.status_code == 200
            assert "content-encoding" not in {k.lower() for k in resp.headers}
            assert "transfer-encoding" not in {k.lower() for k in resp.headers}
            assert resp.json()["jobPostingInfo"]["title"] == "Mortgage Servicing Analytics Intern"

            parsed = parse_ats_url(
                "https://mtb.wd5.myworkdayjobs.com/Campus/job/Amherst-NY/Intern_R92326"
            )
            assert parsed is not None
            res = await WorkdayClient().fetch_raw_result(parsed, client)
            assert res.raw is not None
            assert res.status_code == 200
            assert "<li>Build SQL and Python reporting pipelines</li>" in (res.raw.raw_description or "")

    asyncio.run(_run())


def test_extract_salary_connectors_and_abbreviation_additive_guards() -> None:
    from src.discovery.universal_connectors import GenericRssConnector, RssFeedConfig
    from src.extraction.salary_parser import extract_salary

    # 1) Single U.S. range with abbreviation dot parses cleanly
    ms_single = (
        "The typical base pay range for this role across the U.S. is USD $85,400 - $168,100 per year."
    )
    sal_single = extract_salary("simplifyjobs", {}, description=ms_single, location_hint="Redmond, WA")
    assert sal_single is not None
    assert (sal_single.minimum, sal_single.maximum, sal_single.currency, sal_single.period) == (
        85400,
        168100,
        "USD",
        "year",
    )

    # 2) Microsoft 2-tier U.S. + SF/NYC stays None rather than mislabeling SF/NYC pay for Redmond
    ms_dual = (
        "The typical base pay range for this role across the U.S. is USD $85,400 - $168,100 per year. "
        "There is a different range applicable to specific work locations, within the San Francisco Bay area "
        "and New York City metropolitan area, and the base pay range for this role in those locations is "
        "USD $111,100 - $183,700 per year."
    )
    assert extract_salary("simplifyjobs", {}, description=ms_dual, location_hint="Redmond, WA") is None

    # 3) Bonus/OTE negative guards remain strict
    assert extract_salary("simplifyjobs", {}, description="Sign-on bonus: $15,000") is None
    assert (
        extract_salary("simplifyjobs", {}, description="Compensation: $150,000 OTE including bonus")
        is None
    )

    # 4) SimplifyJobs connector extracts labelled base pay even with years of experience, 401(k), bonus & equity
    now_ts = int(datetime.now(timezone.utc).timestamp())
    sj_html = (
        "<html><head><script type=\"application/ld+json\">"
        + json.dumps(
            {
                "@context": "https://schema.org",
                "@type": "JobPosting",
                "title": "Software Engineer",
                "hiringOrganization": {"name": "BetaCorp"},
                "description": (
                    "Requirements: 2+ years of experience in Python and distributed systems. "
                    "Comprehensive benefits including 401(k) matching. "
                    "The annual base salary range for this position is $120,000 - $155,000 plus annual bonus and equity."
                ),
            }
        )
        + "</script></head><body></body></html>"
    )

    def _sj_handler(request: httpx.Request) -> httpx.Response:
        if "listings.json" in str(request.url):
            return httpx.Response(
                200,
                json=[
                    {
                        "company_name": "BetaCorp",
                        "title": "Software Engineer",
                        "url": "https://betacorp.example/jobs/swe-1",
                        "locations": ["San Francisco, CA"],
                        "date_posted": now_ts,
                        "active": True,
                        "is_visible": True,
                        "sponsorship": "Other",
                    }
                ],
            )
        return httpx.Response(200, text=sj_html)

    sj_jobs = asyncio.run(
        SimplifyJobsConnector(
            SimplifyJobsConfig(
                source_id="simplify_new_grad",
                listings_json_url=dict(DEFAULT_SIMPLIFY_FEEDS)["simplify_new_grad"],
                max_items_per_run=5,
                hydrate_detail=True,
            ),
            transport=httpx.MockTransport(_sj_handler),
        ).fetch_jobs()
    )
    assert len(sj_jobs) == 1
    assert isinstance(sj_jobs[0].salary, JobSalary)
    assert (sj_jobs[0].salary.minimum, sj_jobs[0].salary.maximum, sj_jobs[0].salary.currency) == (
        120000,
        155000,
        "USD",
    )

    # 5) GenericRssConnector (myjobmag) extracts bare Naira salary even with years of experience & bonus text
    mjm_rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>MyJobMag</title>
      <item>
        <title>Senior Accountant at Zenith Foods</title>
        <link>https://www.myjobmag.com/jobs/senior-accountant-at-zenith-foods</link>
        <description>Accounting role in Lagos.</description>
      </item>
    </channel></rss>"""
    mjm_detail = """<html><body><ul class="read-body"><li id="printable" class="job-description">
      <h2>Job Description</h2>
      <p>We are looking for a Senior Accountant with 5+ years of experience in financial reporting across Nigeria.</p>
      <p>Salary: N250,000 - N350,000 / month.</p>
      <p>Bonus and pension included. Send applications early to join our growing Lagos finance department.</p>
    </li></ul></body></html>"""

    def _mjm_handler(request: httpx.Request) -> httpx.Response:
        if "jobsxml.xml" in str(request.url):
            return httpx.Response(200, text=mjm_rss)
        return httpx.Response(200, text=mjm_detail)

    mjm_jobs = asyncio.run(
        GenericRssConnector(
            RssFeedConfig(
                source_id="myjobmag_ng",
                feed_url="https://www.myjobmag.com/jobsxml.xml",
                provider_name="myjobmag",
                default_country="Nigeria",
                hydrate_detail=True,
                max_items_per_run=5,
            ),
            transport=httpx.MockTransport(_mjm_handler),
        ).fetch_jobs()
    )
    assert len(mjm_jobs) == 1
    assert isinstance(mjm_jobs[0].salary, JobSalary)
    assert (
        mjm_jobs[0].salary.minimum,
        mjm_jobs[0].salary.maximum,
        mjm_jobs[0].salary.currency,
        mjm_jobs[0].salary.period,
    ) == (250000, 350000, "NGN", "month")


def test_salary_parser_cad_dollar_label_period_and_currencyless_guards() -> None:
    from src.extraction.salary_parser import extract_salary, parse_text_salary

    cad_hr = extract_salary("simplifyjobs", {}, description="Compensation: CAD $20 - $25/Hour")
    assert cad_hr is not None
    assert (cad_hr.minimum, cad_hr.maximum, cad_hr.currency, cad_hr.period) == (
        20,
        25,
        "CAD",
        "hour",
    )

    cad_yr = extract_salary(
        "simplifyjobs",
        {},
        description="Salary is expected to be between CAD $171,000 and CAD $257,000 per year.",
    )
    assert cad_yr is not None
    assert (cad_yr.minimum, cad_yr.maximum, cad_yr.currency, cad_yr.period) == (
        171000,
        257000,
        "CAD",
        "year",
    )

    caci = extract_salary(
        "workday",
        {},
        description="From day one you make an impact. Pay range: $43,900 - 87,900 USD",
    )
    assert caci is not None
    assert (caci.minimum, caci.maximum, caci.currency, caci.period) == (
        43900,
        87900,
        "USD",
        None,
    )

    assert parse_text_salary("0-2+ years of experience", source="backfill_text") is None
    assert parse_text_salary("Budget 1000 - 1400", source="backfill_text") is None
    assert extract_salary("workday", {}, description="Salary: 1000 - 1400") is None


def test_board_adapters_never_emit_hollow_shells_and_preserve_present_ids() -> None:
    from src.providers.greenhouse import GreenhouseBoardAdapter
    from src.providers.lever import LeverBoardAdapter
    from src.providers.workable import WorkableBoardAdapter
    from src.storage.company_board_registry import CompanyBoard

    def _board(provider: str, token: str, name: str) -> CompanyBoard:
        return CompanyBoard(
            id=1,
            company_name=name,
            company_slug=token,
            ats_provider=provider,
            board_token=token,
            board_url=f"https://example.com/{token}",
            discovery_source="test",
            source_posting_url=None,
            first_discovered_at=1.0,
            last_discovered_at=1.0,
            last_successful_check=None,
            next_scheduled_check=None,
            verification_status="verified",
            monitoring_capability="supported",
            failure_count=0,
            active_job_count=0,
            content_fingerprint=None,
            etag=None,
            last_modified=None,
            polling_priority=1,
            company_logo_checked_at=1.0,
        )

    long_html = (
        "<p>Build resilient distributed systems in Python and PostgreSQL across global engineering "
        "teams with strong mentorship, automated testing, code review, and clear ownership.</p>"
    )

    # 1) Greenhouse metadata_only fallback (primary ?content=true exceeds byte cap)
    def _gh_handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if "/jobs?" in u and "content=true" in u:
            # Exceed tiny primary_max_bytes to trigger metadata_only fallback
            return httpx.Response(200, content=b"x" * 100_000, headers={"content-length": "100000"})
        if u.endswith("/jobs"):
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {"id": 101, "title": "Role A", "absolute_url": "https://boards.greenhouse.io/mega/jobs/101", "updated_at": "2026-12-29T00:00:00Z"},
                        {"id": 102, "title": "Role B", "absolute_url": "https://boards.greenhouse.io/mega/jobs/102", "updated_at": "2026-12-28T00:00:00Z"},
                        {"id": 103, "title": "Role C", "absolute_url": "https://boards.greenhouse.io/mega/jobs/103", "updated_at": "2026-12-27T00:00:00Z"},
                    ]
                },
            )
        if "/jobs/101" in u:
            return httpx.Response(
                200,
                json={
                    "id": 101,
                    "title": "Role A",
                    "absolute_url": "https://boards.greenhouse.io/mega/jobs/101",
                    "content": long_html,
                },
            )
        return httpx.Response(404)

    # 2) Lever skips blank 0-char posting and keeps hydrated posting
    def _lever_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "id": "blank-1",
                    "text": "Blank Role",
                    "hostedUrl": "https://jobs.lever.co/hp/blank-1",
                    "description": "",
                    "descriptionPlain": "",
                    "lists": [],
                },
                {
                    "id": "full-2",
                    "text": "Backend Engineer",
                    "hostedUrl": "https://jobs.lever.co/hp/full-2",
                    "description": long_html,
                    "descriptionPlain": long_html,
                    "lists": [],
                },
            ],
        )

    # 3) Workable emits ONLY hydrated role, 0 empty widget_fallback shells, preserves all 3 present_job_ids
    def _workable_handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if "/api/v1/widget/accounts/" in u:
            return httpx.Response(
                200,
                json={
                    "name": "Infleqtion",
                    "jobs": [
                        {"shortcode": "SC1", "title": "Quantum Eng 1", "url": "https://apply.workable.com/infleqtion/j/SC1/"},
                        {"shortcode": "SC2", "title": "Quantum Eng 2", "url": "https://apply.workable.com/infleqtion/j/SC2/"},
                        {"shortcode": "SC3", "title": "Quantum Eng 3", "url": "https://apply.workable.com/infleqtion/j/SC3/"},
                    ],
                },
            )
        if "/api/v2/accounts/infleqtion/jobs/SC1" in u:
            return httpx.Response(
                200,
                json={
                    "shortcode": "SC1",
                    "title": "Quantum Eng 1",
                    "url": "https://apply.workable.com/infleqtion/j/SC1/",
                    "description": long_html,
                },
            )
        return httpx.Response(404)

    async def _run() -> None:
        from src.core.settings import settings as _settings

        old_primary = _settings.greenhouse_full_content_max_bytes
        _settings.greenhouse_full_content_max_bytes = 1024
        try:
            async with httpx.AsyncClient(transport=httpx.MockTransport(_gh_handler)) as gh_client:
                gh_res = await GreenhouseBoardAdapter().check_board(
                    _board("greenhouse", "mega", "MegaCo"),
                    gh_client,
                    max_detail_fetches=1,
                )
        finally:
            _settings.greenhouse_full_content_max_bytes = old_primary
        assert gh_res.success is True
        assert [j.id for j in gh_res.listings] == ["greenhouse:mega:101"]
        assert all(len((j.description or "").strip()) >= 120 for j in gh_res.listings)
        assert gh_res.present_job_ids == {
            "greenhouse:mega:101",
            "greenhouse:mega:102",
            "greenhouse:mega:103",
        }

        async with httpx.AsyncClient(transport=httpx.MockTransport(_lever_handler)) as lv_client:
            lv_res = await LeverBoardAdapter().check_board(
                _board("lever", "hp", "HP"),
                lv_client,
            )
        assert lv_res.success is True
        assert [j.id for j in lv_res.listings] == ["lever:hp:full-2"]

        async with httpx.AsyncClient(transport=httpx.MockTransport(_workable_handler)) as wk_client:
            wk_res = await WorkableBoardAdapter(max_detail_fetches=1).check_board(
                _board("workable", "infleqtion", "Infleqtion"),
                wk_client,
            )
        assert wk_res.success is True
        assert [j.id for j in wk_res.listings] == ["workable:infleqtion:SC1"]
        assert wk_res.present_job_ids == {
            "workable:infleqtion:SC1",
            "workable:infleqtion:SC2",
            "workable:infleqtion:SC3",
        }

    asyncio.run(_run())


def test_strip_hotnigerianjobs_title_byline_and_bold_share_footer() -> None:
    sample_md = (
        "# [Credit Relationship Officer at Voedsel Capital Limited]"
        "(https://www.hotnigerianjobs.com/hotjobs/1011863/credit-relationship-officer.html)\n\n"
        "Posted on Mon 28th Dec, 2026 - hotnigerianjobs.com --- "
        "[(0 comments)](https://www.hotnigerianjobs.com/hotjobs/1011863/#comments)\n\n"
        "Voedsel Capital Limited is hiring a Credit Relationship Officer in Lagos.\n\n"
        "**Job Title: Credit Relationship Officer**\n\n"
        "**Location:** Lagos\n\n"
        "Responsibilities include evaluating credit files, managing client relationships, "
        "and growing the loan book responsibly across SME accounts.\n\n"
        "**Method of Application**\n\n"
        "Interested candidates should send their CV to careers@voedselcapital.ng.\n\n"
        "**Share this job:**"
    )
    cleaned = strip_leaked_board_chrome(sample_md, provider="hotnigerianjobs")
    assert "hotnigerianjobs.com" not in cleaned.lower()
    assert "0 comments" not in cleaned.lower()
    assert "Posted on Mon 28th" not in cleaned
    assert "Share this job" not in cleaned
    assert "Credit Relationship Officer in Lagos" in cleaned
    assert "careers@voedselcapital.ng" in cleaned

    plain_byline = (
        "Posted on Mon 28th Dec, 2026 - hotnigerianjobs.com --- (0 comments)\n\n"
        "Real job description body stays completely intact for candidates reading on Bottom Pot."
    )
    cleaned_plain = strip_leaked_board_chrome(plain_byline, provider="hotnigerianjobs")
    assert "hotnigerianjobs.com" not in cleaned_plain.lower()
    assert cleaned_plain.startswith("Real job description body")
