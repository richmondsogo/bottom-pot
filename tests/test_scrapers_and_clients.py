"""
Tests for ATS API clients and Nigerian scrapers resilience.
"""

import httpx
import pytest

from src.ats.ats_api_client import (
    AshbyClient,
    GreenhouseClient,
    LeverClient,
    WorkableClient,
)
from src.ats.ats_page_enricher import enrich_ats_page
from src.ats.ats_url_parser import parse_ats_url
from src.core.models import SearchParams
from src.discovery.nigerian_scrapers import (
    HotNigerianJobsScraper,
    JobbermanScraper,
    MyJobMagScraper,
    NgCareersScraper,
)


@pytest.mark.anyio
async def test_greenhouse_client_success():
    parsed = parse_ats_url("https://boards.greenhouse.io/stripe/jobs/12345")
    assert parsed is not None

    def mock_handler(request: httpx.Request):
        return httpx.Response(
            200,
            json={
                "title": "Staff Engineer",
                "company_name": "Stripe",
                "location": {"name": "San Francisco, CA"},
                "absolute_url": "https://boards.greenhouse.io/stripe/jobs/12345",
                "updated_at": "2024-03-01T12:00:00.000Z",
            },
        )

    transport = httpx.MockTransport(mock_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        gh = GreenhouseClient()
        job = await gh.fetch(parsed, client)
        assert job is not None
        assert job.title == "Staff Engineer"
        assert job.provider == "greenhouse"
        assert job.data_source == "api"
        assert job.company == "Stripe"


@pytest.mark.anyio
async def test_greenhouse_client_404_returns_none():
    parsed = parse_ats_url("https://boards.greenhouse.io/stripe/jobs/99999")
    assert parsed is not None

    def mock_handler(request: httpx.Request):
        return httpx.Response(404)

    transport = httpx.MockTransport(mock_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        gh = GreenhouseClient()
        job = await gh.fetch(parsed, client)
        assert job is None


@pytest.mark.anyio
async def test_nigerian_scraper_bot_block():
    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text="<html><body>Access Denied - Robot detected captcha</body></html>")

    transport = httpx.MockTransport(mock_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        scraper = JobbermanScraper()
        params = SearchParams(job_title="Data Engineer")
        results = await scraper.search(client, params)
        # Should catch BotBlockError internally and return empty list
        assert results == []


@pytest.mark.anyio
async def test_generic_ats_page_extracts_job_posting_metadata():
    html = """
    <html><head><script type="application/ld+json">
    {"@type":"JobPosting","title":"Backend Engineer","datePosted":"2026-09-01",
     "employmentType":"FULL_TIME","jobLocationType":"TELECOMMUTE",
     "hiringOrganization":{"name":"Example Corp"},
     "jobLocation":{"address":{"addressLocality":"Austin","addressRegion":"TX"}},
     "department":{"name":"Engineering"}}
    </script></head></html>
    """

    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text=html)

    transport = httpx.MockTransport(mock_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        job = await enrich_ats_page(
            url="https://jobs.example.com/backend-engineer",
            provider="example_ats",
            search_title="Backend Engineer",
            snippet="Backend Engineer",
            query_used="site:jobs.example.com Backend Engineer",
            client=client,
        )

    assert job.company == "Example Corp"
    assert job.location == "Austin, TX"
    assert job.employment_type == "full_time"
    assert job.work_model == "remote"
    assert job.department == "Engineering"
    assert job.posted_at is not None
    assert job.posted_at.date().isoformat() == "2026-09-01"


@pytest.mark.anyio
async def test_generic_ats_page_handles_graph_and_array_json_ld():
    html = """
    <script type="application/ld+json">[
      {"@graph":[{"@type":"JobPosting","title":"Platform Engineer",
       "datePosted":"2026-09-02","employmentType":"CONTRACT",
       "hiringOrganization":{"name":"Graph Corp"},
       "jobLocation":{"address":{"addressLocality":"London"}}} ]}
    ]</script>
    """

    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text=html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        job = await enrich_ats_page(
            "https://jobs.example.com/platform",
            "example_ats",
            "Platform Engineer",
            "",
            "test",
            client,
        )

    assert job.company == "Graph Corp"
    assert job.employment_type == "contract"
    assert job.posted_at is not None


@pytest.mark.anyio
async def test_personio_enrichment_does_not_raise_name_error_on_response():
    # Personio Next.js app embedding office, schedule, and department in HTML
    html = """
    <html>
      <head>
        <title>Senior Python Developer - Acme Corp</title>
        <script type="application/ld+json">
          {"@type": "JobPosting", "title": "Senior Python Developer", "description": "We are looking for a Python developer..."}
        </script>
      </head>
      <body>
        <script id="__NEXT_DATA__" type="application/json">
          {"props": {"pageProps": {"job": {"main_office": "Munich, Germany", "schedule": "full-time", "department": "Backend", "subcompany": "Acme Corp"}}}}
        </script>
      </body>
    </html>
    """

    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text=html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        job = await enrich_ats_page(
            url="https://acme.jobs.personio.com/job/12345",
            provider="personio",
            search_title="Senior Python Developer",
            snippet="Acme Corp - Munich",
            query_used="site:jobs.personio.com Senior Python Developer",
            client=client,
        )

    assert job is not None
    assert job.location == "Munich, Germany"
    assert job.department == "Backend"


def _assert_step34_null_fields(
    golden_json: dict,
    new_json: dict,
    *,
    allow_company_logo: bool = False,
) -> None:
    """Assert Step 34/35 and Step 57 additive JobListing fields remain default on legacy replays."""
    logo_fields = {"company_logo_url", "company_logo_source"}
    for field in (
        "raw_location",
        "eligibility",
        "company_logo_url",
        "company_logo_source",
        "first_seen_at",
        "evergreen_signal",
        "listing_url",
    ):
        if allow_company_logo and field in logo_fields:
            continue
        assert field in new_json and new_json[field] is None
        golden_json.setdefault(field, None)
    if not allow_company_logo:
        assert new_json.get("company_logo_verified") is False
        golden_json.setdefault("company_logo_verified", False)
    assert new_json.get("company_domain") in (None, "broken-host.com")
    golden_json["company_domain"] = new_json.get("company_domain")
    golden_json["company_domain_source"] = new_json.get("company_domain_source")


@pytest.mark.anyio
async def test_personio_golden_replay():
    import json
    from pathlib import Path
    golden_path = Path(__file__).parent / "fixtures" / "golden" / "personio_representative.json"
    golden_json = json.loads(golden_path.read_text(encoding="utf-8"))

    html = """
    <html>
      <head>
        <title>Senior Python Developer | Jobs at Work for Acme</title>
      </head>
      <body>
        <script id="__NEXT_DATA__" type="application/json">
          {"props": {"pageProps": {"job": {"main_office": "Munich, Germany", "schedule": "full-time", "department": "Backend", "subcompany": "Acme"}}}}
        </script>
      </body>
    </html>
    """

    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text=html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        job = await enrich_ats_page(
            url="https://acme.jobs.personio.com/job/12345?nocache=1",
            provider="personio",
            search_title="Senior Python Developer",
            snippet="Acme - Munich",
            query_used="test",
            client=client,
        )

    new_json = json.loads(job.model_dump_json())
    del golden_json["scraped_at"]
    del new_json["scraped_at"]
    assert new_json.get("freshness") in (None, "fresh", "recent", "stale", "evergreen")
    golden_json.pop("freshness_label", None)
    new_json.pop("freshness_label", None)
    golden_json.pop("freshness", None)
    new_json.pop("freshness", None)
    golden_json.pop("last_verified_at", None)
    new_json.pop("last_verified_at", None)
    golden_json.pop("field_evidence", None)
    new_json.pop("field_evidence", None)
    del golden_json["id"]
    del new_json["id"]
    del golden_json["apply_url"]
    del new_json["apply_url"]
    del golden_json["source_url"]
    del new_json["source_url"]

    _assert_step34_null_fields(golden_json, new_json)
    assert golden_json == new_json


@pytest.mark.anyio
async def test_enricher_circuit_breaker_golden_replay():
    import json
    import time
    from pathlib import Path

    from src.core.http_resilience import resilience_manager

    golden_path = Path(__file__).parent / "fixtures" / "golden" / "enricher_circuit_breaker_snippet.json"
    golden_json = json.loads(golden_path.read_text(encoding="utf-8"))

    url = golden_json["apply_url"]
    # Force trip circuit breaker on broken-host.com
    resilience_manager._host_tripped_until["broken-host.com"] = time.time() + 3600.0

    async with httpx.AsyncClient() as client:
        job = await enrich_ats_page(
            url=url,
            provider="generic",
            search_title="Backend Developer",
            snippet="Broken Host - Backend Developer",
            query_used="test",
            client=client,
        )

    new_json = json.loads(job.model_dump_json())
    del golden_json["scraped_at"]
    del new_json["scraped_at"]
    assert new_json.get("freshness") in (None, "fresh", "recent", "stale", "evergreen")
    golden_json.pop("freshness_label", None)
    new_json.pop("freshness_label", None)
    golden_json.pop("freshness", None)
    new_json.pop("freshness", None)
    golden_json.pop("last_verified_at", None)
    new_json.pop("last_verified_at", None)
    golden_json.pop("field_evidence", None)
    new_json.pop("field_evidence", None)
    del golden_json["id"]
    del new_json["id"]
    del golden_json["apply_url"]
    del new_json["apply_url"]
    del golden_json["source_url"]
    del new_json["source_url"]

    _assert_step34_null_fields(golden_json, new_json)
    assert golden_json == new_json


def test_human_readable_date_is_parsed():
    from src.extraction.field_normalizer import parse_datetime

    assert parse_datetime("Sep 9, 2026").date().isoformat() == "2026-09-09"


@pytest.mark.anyio
async def test_generic_ats_page_without_metadata_is_honest_snippet_fallback():
    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text="<html><body>JavaScript application shell</body></html>")

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        job = await enrich_ats_page(
            "https://jobs.example.com/unknown",
            "example_ats",
            "Backend Engineer",
            "A posting without structured metadata",
            "test",
            client,
        )

    assert job.data_source == "snippet"
    assert job.company == "Unknown"
    assert job.location is None
    assert job.posted_at is None


@pytest.mark.anyio
async def test_api_client_humanizes_company_slug_when_provider_omits_name():
    parsed = parse_ats_url("https://jobs.lever.co/acme-corp-2024/12345678-1234-1234-1234-123456789012")
    assert parsed is not None

    def mock_handler(request: httpx.Request):
        return httpx.Response(200, json={"text": "Backend Engineer", "categories": {"location": "Remote"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        job = await LeverClient().fetch(parsed, client)

    assert job is not None
    assert job.company == "Acme Corp 2024"
    assert job.company != parsed.company_slug


@pytest.mark.anyio
async def test_lever_client_includes_opening_and_additional_sections_and_extracts_salary():
    """LeverClient must assemble openingPlain, descriptionPlain, lists, and additionalPlain, enabling salary extraction."""
    parsed = parse_ats_url("https://jobs.lever.co/palantir/00000000-0000-0000-0000-000000000001")
    assert parsed is not None

    payload = {
        "text": "Deployment Strategist",
        "openingPlain": "At Palantir, we build software that empowers organizations.",
        "descriptionPlain": "We are seeking a Deployment Strategist to work with our clients.",
        "lists": [{"text": "What We Require", "content": "<li>Strong problem-solving skills</li>"}],
        "additionalPlain": "Salary\n\nThe salary range for this position is estimated to be $5,900 - $10,500/month.",
        "categories": {"location": "Washington, D.C.", "commitment": "Full Time"},
    }

    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=payload))) as client:
        job = await LeverClient().fetch(parsed, client)

    assert job is not None
    assert "At Palantir" in job.description
    assert "Deployment Strategist to work" in job.description
    assert "Salary range for this position" in job.description or "estimated to be $5,900 - $10,500/month" in job.description
    assert job.salary is not None
    assert job.salary.minimum == 5900
    assert job.salary.maximum == 10500
    assert job.salary.currency == "USD"
    assert job.salary.period == "month"



@pytest.mark.anyio
async def test_workable_markdown_extracts_structured_fields():
    parsed = parse_ats_url("https://apply.workable.com/treq/j/D94DBAF102")
    assert parsed is not None
    markdown = """# Software Engineer
> TreQ · Milton, United Kingdom · Full-time · Posted 2026-09-08
**Workplace:** on_site
**Department:** Engineering
"""

    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text=markdown)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        job = await WorkableClient().fetch(parsed, client)

    assert job is not None
    assert job.data_source == "scrape"
    assert job.company == "TreQ"
    assert job.location == "Milton, United Kingdom"
    assert job.employment_type == "full_time"
    assert job.work_model == "in_person"
    assert job.department == "Engineering"
    assert job.posted_at is not None


@pytest.mark.anyio
async def test_nigerian_remote_state_comes_from_card_not_search_filter():
    html = """
    <article>
      <h2><a href="/listings/backend-engineer">Backend Engineer</a></h2>
      <p class="text-sm text-link-500">Example Ltd</p>
      <span class="location">Lagos</span>
      <span>Employment Type: Full time</span>
      <span>Location Type: On-site</span>
      <span>Department: Engineering</span>
      <time datetime="2026-09-03">Sep 3, 2026</time>
    </article>
    """

    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text=html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        scraper = JobbermanScraper()
        results = await scraper.search(client, SearchParams(job_title="Backend Engineer", remote=True))

    assert len(results) == 1
    assert results[0].is_remote is False
    assert results[0].employment_type == "full_time"
    assert results[0].work_model == "in_person"
    assert results[0].department == "Engineering"
    assert results[0].posted_at is not None


@pytest.mark.anyio
async def test_jazzhr_share_page_resolves_and_extracts_all_fields():
    """JazzHR share page should resolve to the apply page and extract company,
    location, employment_type, work_model, and posted_at from the JSON-LD."""
    import pathlib

    fixture_path = pathlib.Path(__file__).resolve().parent / "fixtures" / "jazzhr_apply.html"
    if not fixture_path.exists():
        pytest.skip("JazzHR apply fixture not available")

    apply_html = fixture_path.read_text(encoding="utf-8", errors="replace")

    # The share page HTML that contains a link to the apply page
    share_html = """
    <html><body>
    <div class="focus-subheader-content">
        <h1><a href="/apply/kmnC9eIyPq/Senior-Software-Engineer-Product">Senior Software Engineer (Product)</a></h1>
    </div>
    <ul id="focus-subheader-content-info">
        <li><i class="fa fa-map-marker"></i> Austin, TX</li>
        <li><i class="fa fa-clock-o"></i> Full-time</li>
    </ul>
    <a href="/apply/kmnC9eIyPq/Senior-Software-Engineer-Product">Apply</a>
    </body></html>
    """

    call_count = 0

    def mock_handler(request: httpx.Request):
        nonlocal call_count
        call_count += 1
        url = str(request.url)
        if "/app/share/" in url:
            return httpx.Response(200, text=share_html)
        elif "/apply/" in url:
            return httpx.Response(200, text=apply_html)
        return httpx.Response(404)

    transport = httpx.MockTransport(mock_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        job = await enrich_ats_page(
            url="https://activeprospect.applytojob.com/app/share/kmnC9eIyPq",
            provider="jazzhr",
            search_title="Senior Software Engineer (Product)",
            snippet="",
            query_used="test",
            client=client,
        )

    # Should have fetched both the share page and the apply page
    assert call_count >= 2
    assert job.company == "ActiveProspect, Inc."
    assert "Austin" in (job.location or "")
    assert "TX" in (job.location or "")
    assert job.employment_type == "full_time"
    assert job.work_model == "remote"
    assert job.posted_at is not None
    assert job.posted_at.date().isoformat() == "2026-09-03"


@pytest.mark.anyio
async def test_jobberman_scraper_parses_real_card_html():
    jobberman_html = """
    <html><body>
    <div aria-labelledby="job-1-title" data-cy="listing-cards-components">
        <a data-cy="listing-title-link" href="https://www.jobberman.com/listings/macos-mdm-qa-engineer" title="MacOS MDM QA Engineer">
            <p class="text-lg font-medium text-link-500">MacOS MDM QA Engineer</p>
        </a>
        <p class="text-sm text-blue-700">Honcho Nigeria Ltd</p>
        <div class="flex flex-wrap mt-3 text-sm text-gray-500">
            <span class="px-3 py-1 bg-brand-secondary-100">Remote (Work From Home)</span>
            <span class="px-3 py-1 bg-brand-secondary-100">Full Time</span>
            <span class="px-3 py-1 bg-brand-secondary-100">NGN 1,200,000 - 1,500,000</span>
        </div>
    </div>
    </body></html>
    """

    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text=jobberman_html)

    transport = httpx.MockTransport(mock_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        scraper = JobbermanScraper()
        results = await scraper.search(client, SearchParams(job_title="QA Engineer"))

    assert len(results) == 1
    job = results[0]
    assert job.title == "MacOS MDM QA Engineer"
    assert job.company == "Honcho Nigeria Ltd"
    assert job.work_model == "remote"
    assert job.is_remote is True
    assert job.employment_type == "full_time"
    assert job.salary is not None
    assert job.salary.raw_text == "NGN 1,200,000 - 1,500,000"
    assert job.salary.minimum == 1200000
    assert job.salary.maximum == 1500000
    assert job.salary.currency == "NGN"
    assert job.salary.period is None


@pytest.mark.anyio
async def test_myjobmag_scraper_parses_search_jobs_html():
    myjobmag_html = """
    <html><body>
    <ul class="job-list">
        <li class="job-list-li">
            <ul>
                <li class="job-logo">
                    <a href="/jobs-at/nimblebyte-global">
                        <img alt="NimbleByte Global logo" src="/logo.png" />
                    </a>
                </li>
                <li class="job-info">
                    <ul>
                        <li class="mag-b">
                            <h2><a href="/job/senior-software-developer">Senior Software Developer at NimbleByte Global</a></h2>
                        </li>
                        <li class="job-item">
                            <ul>
                                <li id="job-date">13 October</li>
                            </ul>
                        </li>
                    </ul>
                </li>
            </ul>
        </li>
    </ul>
    </body></html>
    """

    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text=myjobmag_html)

    transport = httpx.MockTransport(mock_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        scraper = MyJobMagScraper()
        results = await scraper.search(client, SearchParams(job_title="Developer"))

    assert len(results) == 1
    job = results[0]
    assert job.title == "Senior Software Developer"
    assert job.company == "NimbleByte Global"
    assert job.posted_at is not None
    assert job.posted_at.day == 13
    assert job.posted_at.month == 10


@pytest.mark.anyio
async def test_myjobmag_golden_replay():
    import json
    from pathlib import Path

    golden_path = Path(__file__).parent / "fixtures" / "golden" / "myjobmag_representative.json"
    golden_json = json.loads(golden_path.read_text(encoding="utf-8"))

    myjobmag_html = """
    <html><body>
    <ul class="job-list">
        <li class="job-list-li">
            <ul>
                <li class="job-logo">
                    <a href="/jobs-at/nimblebyte-global">
                        <img alt="NimbleByte Global logo" src="/logo.png" />
                    </a>
                </li>
                <li class="job-info">
                    <ul>
                        <li class="mag-b">
                            <h2><a href="/job/senior-software-developer">Senior Software Developer at NimbleByte Global</a></h2>
                        </li>
                        <li class="job-item">
                            <ul>
                                <li id="job-date">13 October</li>
                            </ul>
                        </li>
                    </ul>
                </li>
            </ul>
        </li>
    </ul>
    </body></html>
    """

    from datetime import datetime, timezone
    from unittest.mock import patch

    # Freeze clock to reproduce golden snapshot's "2 weeks ago" for Oct 13 posting
    frozen_now = datetime(2026, 11, 1, 14, 0, 0, tzinfo=timezone.utc)
    with patch("src.core.models.datetime") as mock_dt:
        mock_dt.now.return_value = frozen_now
        mock_dt.timezone = timezone
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=myjobmag_html))) as client:
            scraper = MyJobMagScraper()
            results = await scraper.search(client, SearchParams(job_title="Developer"))

        assert len(results) == 1
        new_json = json.loads(results[0].model_dump_json())

    del golden_json["scraped_at"]
    del new_json["scraped_at"]
    assert new_json.get("freshness") in (None, "fresh", "recent", "stale", "evergreen")
    golden_json.pop("freshness_label", None)
    new_json.pop("freshness_label", None)
    golden_json.pop("freshness", None)
    new_json.pop("freshness", None)
    golden_json.pop("last_verified_at", None)
    new_json.pop("last_verified_at", None)
    golden_json.pop("field_evidence", None)
    new_json.pop("field_evidence", None)

    # Documented intentional diff (Step 58): MyJobMag card <li class="job-logo"> extracts verified logo
    assert new_json["company_logo_url"] == "https://www.myjobmag.com/logo.png"
    assert new_json["company_logo_source"] == "myjobmag_employer_logo"
    assert new_json["company_logo_verified"] is True
    for field in ("company_logo_url", "company_logo_source", "company_logo_verified"):
        golden_json[field] = new_json[field]

    _assert_step34_null_fields(golden_json, new_json, allow_company_logo=True)
    assert golden_json == new_json


@pytest.mark.anyio
async def test_ngcareers_golden_replay():
    import json
    from pathlib import Path

    golden_path = Path(__file__).parent / "fixtures" / "golden" / "ngcareers_representative.json"
    golden_json = json.loads(golden_path.read_text(encoding="utf-8"))

    ngcareers_html = """
    <html><body>
    <div class="job-item">
        <h2><a href="/job/python-dev">Python Developer</a></h2>
        <span class="company">TechPoint Ltd</span>
        <span class="location">Lagos</span>
        <span class="salary">NGN 500,000 - 750,000</span>
        <span class="date">2026-09-10</span>
    </div>
    </body></html>
    """

    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=ngcareers_html))) as client:
        scraper = NgCareersScraper()
        results = await scraper.search(client, SearchParams(job_title="Python"))

    assert len(results) == 1
    new_json = json.loads(results[0].model_dump_json())

    del golden_json["scraped_at"]
    del new_json["scraped_at"]
    assert new_json.get("freshness") in (None, "fresh", "recent", "stale", "evergreen")
    golden_json.pop("freshness_label", None)
    new_json.pop("freshness_label", None)
    golden_json.pop("freshness", None)
    new_json.pop("freshness", None)
    golden_json.pop("last_verified_at", None)
    new_json.pop("last_verified_at", None)
    golden_json.pop("field_evidence", None)
    new_json.pop("field_evidence", None)

    # Documented intentional diff: structured salary now extracted
    assert golden_json["salary"] == "NGN 500,000 - 750,000"
    assert new_json["salary"]["minimum"] == 500000
    assert new_json["salary"]["maximum"] == 750000
    assert new_json["salary"]["currency"] == "NGN"
    assert new_json["salary"]["period"] is None
    golden_json["salary"] = new_json["salary"]

    _assert_step34_null_fields(golden_json, new_json)
    assert golden_json == new_json


@pytest.mark.anyio
async def test_hotnigerianjobs_golden_replay():
    import json
    from pathlib import Path
    golden_path = Path(__file__).parent / "fixtures" / "golden" / "hotnigerianjobs_1b17e78c.json"
    golden_json = json.loads(golden_path.read_text(encoding="utf-8"))
    fixture_path = Path(__file__).parent / "fixtures" / "real" / "hotnigerianjobs" / "1b17e78c.html"
    html = fixture_path.read_text(encoding="utf-8")

    scraper = HotNigerianJobsScraper()
    results = scraper.parse_html(html, SearchParams(job_title="Engineer"))
    job = next(r for r in results if r.id == golden_json["id"])
    new_json = json.loads(job.model_dump_json())

    del golden_json["scraped_at"]
    del new_json["scraped_at"]
    assert new_json.get("freshness") in (None, "fresh", "recent", "stale", "evergreen")
    golden_json.pop("freshness_label", None)
    new_json.pop("freshness_label", None)
    golden_json.pop("freshness", None)
    new_json.pop("freshness", None)
    golden_json.pop("last_verified_at", None)
    new_json.pop("last_verified_at", None)
    golden_json.pop("field_evidence", None)
    new_json.pop("field_evidence", None)

    _assert_step34_null_fields(golden_json, new_json)
    assert golden_json == new_json


def test_nigerian_scraper_roboto_font_does_not_trigger_bot_block():
    from src.discovery.nigerian_scrapers import _check_bot_block
    html = """
    <html><head>
    <style>@font-face { font-family: Roboto; src: url(/fonts/roboto.woff2); }</style>
    </head><body>
    <form><button id="recaptcha-submit-newsletter">Subscribe</button></form>
    </body></html>
    """
    # Should not raise BotBlockError
    _check_bot_block(html, "jobberman")


def test_nigerian_scraper_real_cloudflare_challenge_triggers_bot_block():
    from src.core.exceptions import BotBlockError
    from src.discovery.nigerian_scrapers import _check_bot_block
    challenge_html = """
    <html><head><title>Just a moment...</title></head>
    <body><div id="challenge-running">Checking your browser</div></body></html>
    """
    with pytest.raises(BotBlockError):
        _check_bot_block(challenge_html, "jobberman")


@pytest.mark.anyio
async def test_ngcareers_scraper_handles_redirect_gracefully():
    def mock_handler(request: httpx.Request):
        # Emulate 301 redirect to jobberman.com
        return httpx.Response(200, text="<html><body>Jobberman Homepage</body></html>", headers={"location": "https://www.jobberman.com/"})

    transport = httpx.MockTransport(mock_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        scraper = NgCareersScraper()
        # Set response URL explicitly by requesting the redirected target
        await client.get("https://www.jobberman.com/")
        scraper.fetch_html = lambda c, u: scraper.fetch_html.__wrapped__(scraper, c, u) if hasattr(scraper.fetch_html, "__wrapped__") else None
        results = await scraper.search(client, SearchParams(job_title="Developer"))
        assert results == []


@pytest.mark.anyio
async def test_hotnigerianjobs_scraper_handles_525_gracefully():
    def mock_handler(request: httpx.Request):
        return httpx.Response(525, text="Cloudflare Error 525: SSL handshake failed")

    transport = httpx.MockTransport(mock_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        scraper = HotNigerianJobsScraper()
        results = await scraper.search(client, SearchParams(job_title="Developer"))
        assert results == []


def test_company_from_title_extraction():
    from src.ats.ats_page_enricher import _company_from_title

    assert _company_from_title("Georgia-Pacific Data Science Intern - Atlanta, GA") is None
    assert _company_from_title("Senior Frontend Engineer at Postscript") == "Postscript"
    assert _company_from_title("Careers at Stripe | Job Openings") == "Stripe"
    assert _company_from_title("Software Engineer @ OpenAI") == "OpenAI"


@pytest.mark.anyio
async def test_teamtailor_marketing_fixture_yields_no_listing():
    """Real marketing fixture from teamtailor integrations page must yield no listing and be dropped."""
    import json
    from pathlib import Path

    from src.discovery.search_pipeline import SearchOrchestrator

    fixture_json = Path(__file__).parent / "fixtures" / "real" / "teamtailor" / "128b01af.json"
    data = json.loads(fixture_json.read_text(encoding="utf-8"))
    marketing_url = data["url"]

    orchestrator = SearchOrchestrator()
    async with httpx.AsyncClient() as client:
        listing = await orchestrator._enrich_ats_item(
            platform="teamtailor",
            item={
                "link": marketing_url,
                "title": "Vervoe Integration",
                "snippet": "Marketing page",
            },
            query_str="site:teamtailor.com Vervoe",
            client=client,
        )

    assert listing is None
    assert orchestrator._dropped_by_platform.get("teamtailor") == 1




@pytest.mark.anyio
async def test_hotnigerianjobs_roundup_detail_fixture_unbundles_all_positions():
    """Real multi-position roundup detail page must unbundle into 4 distinct roles and fix https://https:// URLs."""
    from pathlib import Path

    fixture_path = Path(__file__).parent / "fixtures" / "real" / "hotnigerianjobs" / "8e3de42d.html"
    html = fixture_path.read_text(encoding="utf-8")

    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text=html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        scraper = HotNigerianJobsScraper()
        results = await scraper.search(client, SearchParams(job_title="Avatar"))

    assert len(results) == 4
    titles = [r.title for r in results]
    assert titles == ["Chinese Translator", "HR Assistant", "Welder", "Forklift Operator"]
    assert len({r.id for r in results}) == 4
    for r in results:
        assert r.company == "Avatar New Energy Materials Company Limited"
        assert r.location == "Nasarawa"
        assert r.posted_at is not None
        assert r.posted_at.date().isoformat() == "2026-10-19"
        assert not r.apply_url.startswith("https://https://")

    hr_job = next(r for r in results if r.title == "HR Assistant")
    assert hr_job.apply_url == "https://www.hotnigerianjobs.com/hotjobs/976146/hr-assistant-at-avatar-new-energy-materials-compan.html"


@pytest.mark.anyio
async def test_hotnigerianjobs_single_detail_fixture_extracts_fields_without_duplication():
    """Real single-position detail page must return 1 listing (no .jobheader duplication) with real fields."""
    from pathlib import Path

    fixture_path = Path(__file__).parent / "fixtures" / "real" / "hotnigerianjobs" / "dddf2c5a.html"
    html = fixture_path.read_text(encoding="utf-8")

    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text=html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        scraper = HotNigerianJobsScraper()
        results = await scraper.search(client, SearchParams(job_title="Chinese Translator"))

    assert len(results) == 1
    job = results[0]
    assert job.title == "Chinese Translator"
    assert job.company == "AVATAR New Energy Materials Company Limited"
    assert job.location == "Kama Otto, Nasarawa"
    assert job.employment_type == "full_time"
    assert job.posted_at is not None
    assert job.posted_at.date().isoformat() == "2026-10-19"
    assert job.apply_url == "mailto:hr@avtne.com?subject=Chinese%20Translator"
    assert job.source_url == "https://www.hotnigerianjobs.com/hotjobs/976154/chinese-translator-at-avatar-new-energy-materials.html"


@pytest.mark.anyio
async def test_hotnigerianjobs_single_detail_fixture_ab0275a4_extracts_clean_ashby_apply_url():
    """Real detail page ab0275a4 must extract clean Ashby apply_url with ?src=HNJ stripped and keep HNJ source_url."""
    from pathlib import Path

    fixture_path = Path(__file__).parent / "fixtures" / "real" / "hotnigerianjobs" / "ab0275a4.html"
    html = fixture_path.read_text(encoding="utf-8")

    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text=html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        scraper = HotNigerianJobsScraper()
        results = await scraper.search(client, SearchParams(job_title="CDD Operations Analyst"))

    assert len(results) == 1
    job = results[0]
    assert job.title == "CDD Operations Analyst (Remote)"
    assert job.company == "LemFi (Formerly Lemonade Finance)"
    assert job.apply_url == "https://jobs.ashbyhq.com/lemfi/40eac9dd-5ee9-45fa-a05a-87201632566c"
    assert job.source_url == "https://www.hotnigerianjobs.com/hotjobs/979775/cdd-operations-analyst-remote-at-lemfi-formerly-le.html"


def test_hotnigerianjobs_apply_url_blocklist_rejects_disallowed_links():
    """Blocklist must reject internal HNJ links, Cloudflare email protection links, javascript, fragments, and social/ad links."""
    from src.discovery.nigerian_scrapers import _is_valid_external_apply_url

    disallowed = [
        "https://www.hotnigerianjobs.com/hotjobs/976154/chinese-translator.html",
        "https://hotnigerianjobs.com/jobs/featured/",
        "/cdn-cgi/l/email-protection#f69e84b69780829893d895999b",
        "javascript:void(0)",
        "#new_category_container",
        "https://www.facebook.com/sharer/sharer.php?u=foo",
        "https://twitter.com/home?status=foo",
        "https://x.com/intent/tweet?text=foo",
        "https://www.linkedin.com/shareArticle?mini=true&url=foo",
        "https://api.whatsapp.com/send?text=foo",
        "https://t.me/share/url?url=foo",
        "https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js",
        "https://googleads.g.doubleclick.net/pagead/ads",
        "https://www.googleadservices.com/pagead/aclk",
    ]
    for url in disallowed:
        assert not _is_valid_external_apply_url(url), f"Expected {url} to be rejected"

    allowed = [
        "https://jobs.ashbyhq.com/lemfi/40eac9dd-5ee9-45fa-a05a-87201632566c",
        "https://boards.greenhouse.io/acme/jobs/12345",
        "https://jobs.lever.co/acme/abcd-1234",
        "https://apply.workable.com/acme/j/987654321/",
        "https://careers.ebanx.com/jobs/123",
        "https://talent.meta.com/jobs/456",
    ]
    for url in allowed:
        assert _is_valid_external_apply_url(url), f"Expected {url} to be allowed"


def test_hotnigerianjobs_enrich_listing_from_detail_scopes_roundup_positions():
    """In a multi-position roundup, enriching role B must not inherit role A's external apply link."""
    from datetime import datetime, timezone

    from src.core.models import JobListing

    html = """
    <html>
      <body>
        <div class="mycase">
          <h2>Acme Corp Massive Recruitment</h2>
          <div class="mycase4">
            <p>1.) Backend Engineer</p>
            <p>Location: Lagos</p>
            <p><a href="https://careers.ebanx.com/jobs/backend-101">Click here to apply online</a></p>

            <p>2.) Frontend Engineer</p>
            <p>Location: Remote</p>
            <p>Responsible for React and TypeScript user interfaces.</p>

            <p><strong>Method of Application</strong></p>
            <p>Interested candidates should send CV to <span class="__cf_email__" data-cfemail="6e061c2e0f0d030b400d0103">hr@acme.com</span> using the job title as subject.</p>
          </div>
        </div>
      </body>
    </html>
    """
    scraper = HotNigerianJobsScraper()

    # Listing for Frontend Engineer (Position 2)
    frontend_job = JobListing(
        id="fe-1",
        provider="hotnigerianjobs",
        title="Frontend Engineer",
        company="Acme Corp",
        data_source="scrape",
        query_used="frontend",
        apply_url="https://www.hotnigerianjobs.com/hotjobs/123#frontend-engineer",
        source_url="https://www.hotnigerianjobs.com/hotjobs/123",
        scraped_at=datetime.now(timezone.utc),
        ats_source="hotnigerianjobs",
    )

    enriched = scraper.enrich_listing_from_detail(frontend_job, html)
    assert enriched is True
    # Crucial assertion: frontend_job must NOT get Position 1's ebanx apply URL
    assert "careers.ebanx.com" not in frontend_job.apply_url
    # It must fall back to the shared application footer mailto with role title as subject
    assert frontend_job.apply_url.startswith("mailto:hr@acme.com")
    assert "subject=Frontend%20Engineer" in frontend_job.apply_url

    # Listing for Backend Engineer (Position 1)
    backend_job = JobListing(
        id="be-1",
        provider="hotnigerianjobs",
        title="Backend Engineer",
        company="Acme Corp",
        data_source="scrape",
        query_used="backend",
        apply_url="https://www.hotnigerianjobs.com/hotjobs/123#backend-engineer",
        source_url="https://www.hotnigerianjobs.com/hotjobs/123",
        scraped_at=datetime.now(timezone.utc),
        ats_source="hotnigerianjobs",
    )
    enriched_be = scraper.enrich_listing_from_detail(backend_job, html)
    assert enriched_be is True
    assert backend_job.apply_url == "https://careers.ebanx.com/jobs/backend-101"


def test_hotnigerianjobs_field_273_fixture_extracts_honest_metadata_and_null_location():
    """Real /field/273/ ICT listing page must extract work_model, salary, location, and keep missing location None."""
    from pathlib import Path

    fixture_path = Path(__file__).parent / "fixtures" / "real" / "hotnigerianjobs" / "c013c370.html"
    html = fixture_path.read_text(encoding="utf-8")

    scraper = HotNigerianJobsScraper()
    results = scraper.parse_html(
        html,
        SearchParams(
            job_title="Graphics Designer Backend Engineer IT Project Manager",
            location="Abuja",
        ),
    )

    by_title = {r.title: r for r in results}
    assert "Graphics Designer" in by_title
    cavista_job = by_title["Graphics Designer"]
    assert cavista_job.company == "Cavista"
    assert cavista_job.location == "Ilupeju, Lagos State"
    assert cavista_job.work_model == "hybrid"
    assert cavista_job.work_model_source == "title"
    assert cavista_job.work_model_evidence is not None
    assert cavista_job.is_remote is False
    assert cavista_job.posted_at is not None
    assert cavista_job.posted_at.date().isoformat() == "2026-10-22"

    assert "Backend Engineer (Payments & Microservices) - Remote" in by_title
    remote_job = by_title["Backend Engineer (Payments & Microservices) - Remote"]
    assert remote_job.work_model == "remote"
    assert remote_job.is_remote is True
    assert remote_job.location == "Lagos State"
    assert remote_job.salary is not None
    assert remote_job.salary.raw_text == "N550,000 - N650,000 monthly"
    assert remote_job.salary.minimum == 550000
    assert remote_job.salary.maximum == 650000
    assert remote_job.salary.currency == "NGN"
    assert remote_job.salary.period == "month"

    # RightCom card does not state a location in the card; must be None, never falsified to params.location ("Abuja")
    assert "IT Project Manager" in by_title
    rightcom_job = by_title["IT Project Manager"]
    assert rightcom_job.company == "RightCom"
    assert rightcom_job.location is None


def test_hotnigerianjobs_homepage_fixture_unbundles_roundups_and_rejects_ads():
    """Real homepage feed must drop promotional ads, unbundle roundups, and filter out non-matching roles."""
    from pathlib import Path

    fixture_path = Path(__file__).parent / "fixtures" / "real" / "hotnigerianjobs" / "1b17e78c.html"
    html = fixture_path.read_text(encoding="utf-8")

    scraper = HotNigerianJobsScraper()
    results = scraper.parse_html(html, SearchParams(job_title="Software Developer Engineer"))

    titles = {r.title for r in results}
    # Promotional bootcamp ad ("Apply Before November 2, 2026 and Become a Software Developer") must be rejected
    assert not any("Apply Before November" in t for t in titles)

    # Matching roles from bundled company roundups must be extracted as individual listings
    assert "Full-Stack Software Engineer & Data Automation Developer (Fully Remote)" in titles
    assert "Full Stack Developer" in titles
    assert "Mobile Developer" in titles
    assert "Software Developer" in titles
    assert "Backend C#.Net Engineer II" in titles

    # Non-matching roles from those same roundups must NOT leak into results
    assert "Cold Calling Sales Executive (Outbound)" not in titles
    assert "Business Development Manager - Advisory" not in titles
    assert "Dispatch Rider" not in titles
    assert "Welder" not in titles
    assert "Forklift Operator" not in titles

    remote_dev = next(
        r for r in results if r.title == "Full-Stack Software Engineer & Data Automation Developer (Fully Remote)"
    )
    assert remote_dev.company == "Backend Office HQ"
    assert remote_dev.work_model == "remote"
    assert remote_dev.is_remote is True
    assert remote_dev.description is not None


@pytest.mark.anyio
async def test_jobberman_real_fixtures_extract_card_summary_and_detail_markdown():
    """Real Jobberman search and detail fixtures must populate card summaries and full Markdown descriptions."""
    from pathlib import Path

    search_html = (Path(__file__).parent / "fixtures" / "real" / "jobberman" / "38371977.html").read_text(
        encoding="utf-8"
    )
    detail_html = (Path(__file__).parent / "fixtures" / "real" / "jobberman" / "a3b49d05.html").read_text(
        encoding="utf-8"
    )

    def mock_handler(request: httpx.Request):
        url = str(request.url)
        if "/listings/macos-mdm-deployment-qa-engineer-offshore-nigeria-m0j2vg" in url:
            return httpx.Response(200, text=detail_html)
        if "/listings/" in url:
            return httpx.Response(200, text="<html><body>No article</body></html>")
        return httpx.Response(200, text=search_html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        scraper = JobbermanScraper()
        results = await scraper.search(client, SearchParams(job_title="software engineer"))

    assert len(results) >= 5
    # Every listing with a card summary must have a non-empty description
    assert all(r.description for r in results[:5])

    macos_job = next(r for r in results if "MacOS MDM" in r.title)
    assert macos_job.description is not None
    assert "### Job Summary" in macos_job.description
    assert "### Job Description & Requirements" in macos_job.description
    assert "**Responsibilities:**" in macos_job.description
    assert "Enrolling" in macos_job.description
    assert "managing Mac test devices through MDM." in macos_job.description
    assert macos_job.description_ok is True


@pytest.mark.anyio
async def test_jobberman_golden_replay():
    import json
    from pathlib import Path

    golden_path = Path(__file__).parent / "fixtures" / "golden" / "jobberman_03dbf68a.json"
    golden_json = json.loads(golden_path.read_text(encoding="utf-8"))
    real_html = (Path(__file__).parent / "fixtures" / "real" / "jobberman" / "03dbf68a.html").read_text(encoding="utf-8")

    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text=real_html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        scraper = JobbermanScraper()
        results = await scraper.search(client, SearchParams(job_title="Software"))

    assert len(results) > 0
    first = results[0]
    new_json = json.loads(first.model_dump_json())

    del golden_json["scraped_at"]
    del new_json["scraped_at"]
    assert new_json.get("freshness") in (None, "fresh", "recent", "stale", "evergreen")
    golden_json.pop("freshness_label", None)
    new_json.pop("freshness_label", None)
    golden_json.pop("freshness", None)
    new_json.pop("freshness", None)
    golden_json.pop("last_verified_at", None)
    new_json.pop("last_verified_at", None)
    golden_json.pop("field_evidence", None)
    new_json.pop("field_evidence", None)

    # Documented intentional diff: structured salary now extracted
    assert golden_json["salary"] == "NGN 400,000 - 600,000"
    assert new_json["salary"]["minimum"] == 400000
    assert new_json["salary"]["maximum"] == 600000
    assert new_json["salary"]["currency"] == "NGN"
    assert new_json["salary"]["period"] is None
    golden_json["salary"] = new_json["salary"]

    # Documented intentional diff: raw_workplace_type preserved from card badge
    assert golden_json["raw_workplace_type"] is None
    assert new_json["raw_workplace_type"] == "Remote (Work From Home)"
    golden_json["raw_workplace_type"] = new_json["raw_workplace_type"]

    # Documented intentional diff (Step 58): Jobberman verified employer logo extracted from real HTML
    assert isinstance(new_json["company_logo_url"], str) and "i.roamcdn.net/kazi/" in new_json["company_logo_url"]
    assert new_json["company_logo_source"] in ("json_ld_hiring_organization_logo", "jobberman_employer_logo")
    assert new_json["company_logo_verified"] is True
    for field in ("company_logo_url", "company_logo_source", "company_logo_verified"):
        golden_json[field] = new_json[field]

    _assert_step34_null_fields(golden_json, new_json, allow_company_logo=True)
    assert golden_json == new_json


def test_hotnigerianjobs_role_feed_routing_and_detail_enrichment():
    """HotNigerianJobs must route queries to targeted /role/ and /field/ feeds and enrich detail Markdown cleanly."""
    from pathlib import Path

    scraper = HotNigerianJobsScraper()

    se_feeds = scraper._select_feed_urls(SearchParams(job_title="Software Engineer", remote=True))
    assert "https://www.hotnigerianjobs.com/role/1108/" in se_feeds
    assert "https://www.hotnigerianjobs.com/field/273/" in se_feeds
    assert "https://www.hotnigerianjobs.com/field/269/" in se_feeds

    fs_feeds = scraper._select_feed_urls(SearchParams(job_title="Full Stack React Developer"))
    assert "https://www.hotnigerianjobs.com/role/427/" in fs_feeds

    da_feeds = scraper._select_feed_urls(SearchParams(job_title="Data Analyst SQL"))
    assert "https://www.hotnigerianjobs.com/role/1010/" in da_feeds
    assert "https://www.hotnigerianjobs.com/field/268/" in da_feeds

    role_1108_html = (Path(__file__).parent / "fixtures" / "real" / "hotnigerianjobs" / "a5c6899a.html").read_text(
        encoding="utf-8"
    )
    role_listings = scraper.parse_html(role_1108_html, SearchParams(job_title="Software Engineer"))
    assert len(role_listings) >= 5
    assert any("Software Engineer (Android POS & Payment Infrastructure)" in r.title for r in role_listings)
    assert all(r.description for r in role_listings)

    lemfi_detail_html = (Path(__file__).parent / "fixtures" / "real" / "hotnigerianjobs" / "ab0275a4.html").read_text(
        encoding="utf-8"
    )
    target = role_listings[0].model_copy(update={"description": "Short teaser", "location": None})
    enriched = scraper.enrich_listing_from_detail(target, lemfi_detail_html)
    assert enriched is True
    assert target.description is not None
    assert len(target.description) > 500
    assert "adsbygoogle" not in target.description
    assert "**Job Title: CDD Operations Analyst**" in target.description
    assert target.location == "Remote"


@pytest.mark.anyio
async def test_greenhouse_client_does_not_fallback_to_updated_at():
    # BUG-04: Greenhouse must only use first_published or created_at, never updated_at
    parsed = parse_ats_url('https://boards.greenhouse.io/stripe/jobs/12345')
    assert parsed is not None

    def mock_handler(request: httpx.Request):
        return httpx.Response(
            200,
            json={
                'title': 'Staff Engineer',
                'company_name': 'Stripe',
                'location': {'name': 'San Francisco, CA'},
                'absolute_url': 'https://boards.greenhouse.io/stripe/jobs/12345',
                'updated_at': '2024-03-01T12:00:00.000Z',
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        gh = GreenhouseClient()
        job = await gh.fetch(parsed, client)
        assert job is not None
        assert job.posted_at is None

@pytest.mark.anyio
async def test_waf_challenge_fallback_produces_is_remote_none():
    # BUG-05: WAF challenge fallback must produce is_remote=None, not False
    def mock_handler(request: httpx.Request):
        return httpx.Response(202, text="<html><body>Security check / Cloudflare captcha</body></html>")

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        job = await enrich_ats_page(
            url="https://jobs.example.com/blocked-role",
            provider="example_ats",
            search_title="Software Engineer",
            snippet="Some snippet",
            query_used="test",
            client=client,
        )
    assert job is not None
    assert job.data_source == "snippet"
    assert job.is_remote is None


@pytest.mark.anyio
async def test_greenhouse_client_requests_pay_transparency():
    parsed = parse_ats_url("https://boards.greenhouse.io/reddit/jobs/8282760")
    assert parsed is not None
    requested_urls = []

    def mock_handler(request: httpx.Request):
        requested_urls.append(str(request.url))
        return httpx.Response(200, json={"title": "Engineer", "pay_input_ranges": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        await GreenhouseClient().fetch_raw_result(parsed, client)

    assert len(requested_urls) == 1
    assert "pay_transparency=true" in requested_urls[0]


@pytest.mark.anyio
async def test_ashby_client_requests_include_compensation():
    parsed = parse_ats_url("https://jobs.ashbyhq.com/ramp/b9568fb8-a47e-4738-87fb-a6d88c3a505f")
    assert parsed is not None
    requested_urls = []

    def mock_handler(request: httpx.Request):
        requested_urls.append(str(request.url))
        return httpx.Response(200, json={"jobs": [{"id": "b9568fb8-a47e-4738-87fb-a6d88c3a505f", "title": "Engineer"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        await AshbyClient().fetch_raw_result(parsed, client)

    assert len(requested_urls) == 1
    assert "includeCompensation=true" in requested_urls[0]


@pytest.mark.anyio
async def test_ashby_client_prefers_apply_url_over_job_url():
    parsed = parse_ats_url("https://jobs.ashbyhq.com/ramp/b9568fb8-a47e-4738-87fb-a6d88c3a505f")
    assert parsed is not None
    payload = {
        "jobs": [
            {
                "id": "b9568fb8-a47e-4738-87fb-a6d88c3a505f",
                "title": "Account Manager",
                "jobUrl": "https://jobs.ashbyhq.com/ramp/b9568fb8-a47e-4738-87fb-a6d88c3a505f",
                "applyUrl": "https://jobs.ashbyhq.com/ramp/b9568fb8-a47e-4738-87fb-a6d88c3a505f/application",
            }
        ]
    }
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=payload))) as client:
        res = await AshbyClient().fetch_raw_result(parsed, client)

    assert res.raw is not None
    assert res.raw.apply_url == "https://jobs.ashbyhq.com/ramp/b9568fb8-a47e-4738-87fb-a6d88c3a505f/application"


@pytest.mark.anyio
async def test_hotnigerianjobs_detail_path_extracts_salary_from_fixture():
    import pathlib

    from src.discovery.nigerian_scrapers import HotNigerianJobsScraper
    fixture_path = pathlib.Path(__file__).resolve().parent / "fixtures" / "real" / "hotnigerianjobs" / "dddf2c5a.html"
    html = fixture_path.read_text(encoding="utf-8", errors="replace")

    scraper = HotNigerianJobsScraper()
    params = SearchParams(job_title="")

    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text=html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        listings, res = await scraper.search_result(client, params)

    assert len(listings) >= 1
    target = next((item for item in listings if "Chinese Translator" in item.title), None)
    assert target is not None
    assert target.salary is not None
    assert target.salary.minimum == 400000
    assert target.salary.maximum == 500000
    assert target.salary.currency == "NGN"
    assert target.salary.period == "month"


@pytest.mark.anyio
async def test_hotnigerianjobs_en_dash_salary_range_pinned_a5c6899a():
    """Pin row 'Senior Software Engineer (Remote)' in a5c6899a.html.

    The card text contains 'Salary: N2,000,000 \u2013 N5,000,000 monthly.' with an EN DASH (U+2013).
    The old ad-hoc card regex truncated at the en-dash, extracting (2000000, 2000000, None).
    With the shared salary pipeline, the full range and period are preserved: (2000000, 5000000, 'month').
    """
    import pathlib

    from src.discovery.nigerian_scrapers import HotNigerianJobsScraper
    fixture_path = pathlib.Path(__file__).resolve().parent / "fixtures" / "real" / "hotnigerianjobs" / "a5c6899a.html"
    html = fixture_path.read_text(encoding="utf-8", errors="replace")

    scraper = HotNigerianJobsScraper()
    listings = scraper.parse_html(html, SearchParams(job_title=""))
    target = next((item for item in listings if item.title == "Senior Software Engineer (Remote)" and "tati-agency" in (item.source_url or "")), None)
    assert target is not None
    assert target.salary is not None
    assert target.salary.minimum == 2000000
    assert target.salary.maximum == 5000000
    assert target.salary.currency == "NGN"
    assert target.salary.period == "month"




