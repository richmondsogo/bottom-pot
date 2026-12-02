from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
import pytest

from src.ats.ats_api_client import (
    AshbyClient,
    BambooHRClient,
    GreenhouseClient,
    LeverClient,
    RecruiteeClient,
    SmartRecruitersClient,
    WorkableClient,
)
from src.ats.ats_url_parser import SUPPORTED_ATS_PATTERNS, parse_ats_url
from src.core.models import DoneEvent
from src.core.settings import ATS_PLATFORMS
from src.discovery.search_pipeline import SearchOrchestrator
from src.extraction.work_model import resolve_work_model

REAL_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "real"


# ---------------------------------------------------------------------------
# 1. Real API Fixtures & Workplace-Type Field Verification
# ---------------------------------------------------------------------------

def test_greenhouse_real_fixture_workplace_field():
    fixture_path = REAL_FIXTURES_DIR / "greenhouse" / "job_8860302002.json"
    assert fixture_path.exists()
    payload = json.loads(fixture_path.read_text(encoding="utf-8"))

    assert payload.get("id") == 8860302002
    assert "title" in payload
    assert "location" in payload
    # Greenhouse jobs API does not expose an explicit workplace-type enum field
    raw_workplace_type = payload.get("workplace_type") or payload.get("workplaceType")
    assert raw_workplace_type is None


def test_lever_real_fixture_workplace_field():
    fixture_path = REAL_FIXTURES_DIR / "lever" / "job_caadac8e.json"
    assert fixture_path.exists()
    payload = json.loads(fixture_path.read_text(encoding="utf-8"))

    # Assert workplace-type field exists in the real payload
    assert "workplaceType" in payload
    raw_val = payload["workplaceType"]
    assert raw_val == "remote"
    wm = resolve_work_model(workplace_type=raw_val)
    assert wm.value == "remote"
    assert wm.source == "api_enum"
    assert wm.evidence == "remote"


def test_ashby_real_fixture_workplace_field():
    fixture_path = REAL_FIXTURES_DIR / "ashby" / "linear_board.json"
    assert fixture_path.exists()
    payload = json.loads(fixture_path.read_text(encoding="utf-8"))

    jobs = payload.get("jobs", [])
    assert len(jobs) > 0
    job = next(j for j in jobs if j.get("id") == "d3bc1ced-3ce4-4086-a050-555055dbb1ff")
    # Assert workplace-type field exists in the real payload
    assert "workplaceType" in job
    raw_val = job["workplaceType"]
    assert raw_val == "Remote"
    wm = resolve_work_model(workplace_type=raw_val)
    assert wm.value == "remote"
    assert wm.source == "api_enum"


def test_smartrecruiters_real_fixture_workplace_field():
    fixture_path = REAL_FIXTURES_DIR / "smartrecruiters" / "job_3743990000051828.json"
    assert fixture_path.exists()
    payload = json.loads(fixture_path.read_text(encoding="utf-8"))

    loc = payload.get("location", {})
    assert "city" in loc
    # Verify remoteType mapping: remoteType does not exist in SmartRecruiters posting payload
    # (SmartRecruiters uses boolean 'remote' and 'hybrid' fields)
    assert "remoteType" not in loc
    raw_remote_type = loc.get("remoteType")
    assert raw_remote_type is None


@pytest.mark.anyio
async def test_smartrecruiters_location_booleans_mapping():
    """Verify SmartRecruiters remote and hybrid booleans map to confirmed work models and never map false to in_person."""
    sr_client = SmartRecruitersClient()

    # 1. Wise: remote=False, hybrid=True -> hybrid
    wise_path = REAL_FIXTURES_DIR / "smartrecruiters" / "744000155937924.json"
    assert wise_path.exists()
    wise_data = json.loads(wise_path.read_text(encoding="utf-8"))
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=wise_data))
    async with httpx.AsyncClient(transport=transport) as client:
        parsed = parse_ats_url("https://jobs.smartrecruiters.com/Wise/744000155937924-lead")
        listing = await sr_client.fetch(parsed=parsed, client=client)
        assert listing is not None
        assert listing.work_model == "hybrid"
        assert listing.work_model_source == "api_enum"
        assert listing.raw_workplace_type == "remote=False,hybrid=True"

    # 2. Sutherland: remote=True, hybrid=False -> remote
    suth_path = REAL_FIXTURES_DIR / "smartrecruiters" / "744000155825759.json"
    assert suth_path.exists()
    suth_data = json.loads(suth_path.read_text(encoding="utf-8"))
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=suth_data))
    async with httpx.AsyncClient(transport=transport) as client:
        parsed = parse_ats_url("https://jobs.smartrecruiters.com/Sutherland/744000155825759-developer")
        listing = await sr_client.fetch(parsed=parsed, client=client)
        assert listing is not None
        assert listing.work_model == "remote"
        assert listing.work_model_source == "api_enum"
        assert listing.raw_workplace_type == "remote=True,hybrid=False"

    # 3. Continental: remote=False, hybrid=False -> None (never map false to in_person)
    conti_path = REAL_FIXTURES_DIR / "smartrecruiters" / "744000155969710.json"
    assert conti_path.exists()
    conti_data = json.loads(conti_path.read_text(encoding="utf-8"))
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=conti_data))
    async with httpx.AsyncClient(transport=transport) as client:
        parsed = parse_ats_url("https://jobs.smartrecruiters.com/Continental/744000155969710-estagio")
        listing = await sr_client.fetch(parsed=parsed, client=client)
        assert listing is not None
        assert listing.work_model is None
        assert listing.raw_workplace_type == "remote=False,hybrid=False"


def test_workable_real_fixture_workplace_field():
    fixture_path = REAL_FIXTURES_DIR / "workable" / "job_D94DBAF102.md"
    assert fixture_path.exists()
    content = fixture_path.read_text(encoding="utf-8")

    # Assert workplace line exists in the markdown payload
    match = re.search(r"\*\*Workplace:\*\*\s*(.+)", content, re.IGNORECASE)
    assert match is not None
    raw_val = match.group(1).strip()
    assert raw_val == "on_site"
    wm = resolve_work_model(workplace_type=raw_val)
    assert wm.value == "in_person"
    assert wm.source == "api_enum"


def test_bamboohr_real_fixture_workplace_field():
    fixture_path = REAL_FIXTURES_DIR / "bamboohr" / "deel_list.json"
    assert fixture_path.exists()
    payload = json.loads(fixture_path.read_text(encoding="utf-8"))

    results = payload.get("result", [])
    assert len(results) > 0
    job = next(j for j in results if str(j.get("id")) == "15")
    # Assert locationType field exists in the real payload
    assert "locationType" in job
    raw_val = job["locationType"]
    wm = resolve_work_model(workplace_type=raw_val)
    # The public page https://deel.bamboohr.com/careers/15 has no On-site label
    # (only physical location "Mayfair, London, City of"), so "0" is unverified and returns None
    assert wm.value is None
    assert wm.source is None


def test_recruitee_real_fixture_workplace_field():
    fixture_path = REAL_FIXTURES_DIR / "recruitee" / "offer_2774909.json"
    assert fixture_path.exists()
    payload = json.loads(fixture_path.read_text(encoding="utf-8"))

    offer = payload.get("offer", payload)
    assert "title" in offer
    # Verify workplace_type mapping: workplace_type key is not present in Recruitee public API
    assert "workplace_type" not in offer
    raw_wt = offer.get("workplace_type")
    assert raw_wt is None


# ---------------------------------------------------------------------------
# 2. End-to-End Client Fetch with Real Payloads
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_all_7_clients_fetch_real_payloads():
    # 1. Greenhouse
    gh_raw = (REAL_FIXTURES_DIR / "greenhouse" / "job_8860302002.json").read_bytes()
    gh_parsed = parse_ats_url("https://boards.greenhouse.io/gitlab/jobs/8860302002")
    assert gh_parsed is not None
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=gh_raw))) as client:
        gh_job = await GreenhouseClient().fetch(gh_parsed, client)
    assert gh_job is not None
    assert gh_job.provider == "greenhouse"
    assert gh_job.data_source == "api"

    # 2. Lever
    lever_raw = (REAL_FIXTURES_DIR / "lever" / "job_caadac8e.json").read_bytes()
    lever_parsed = parse_ats_url("https://jobs.lever.co/kinsta/caadac8e-381f-42a2-9801-202b351fff28")
    assert lever_parsed is not None
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=lever_raw))) as client:
        lever_job = await LeverClient().fetch(lever_parsed, client)
    assert lever_job is not None
    assert lever_job.work_model == "remote"

    # 3. Ashby
    ashby_raw = (REAL_FIXTURES_DIR / "ashby" / "linear_board.json").read_bytes()
    ashby_parsed = parse_ats_url("https://jobs.ashbyhq.com/linear/d3bc1ced-3ce4-4086-a050-555055dbb1ff")
    assert ashby_parsed is not None
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=ashby_raw))) as client:
        ashby_job = await AshbyClient().fetch(ashby_parsed, client)
    assert ashby_job is not None
    assert ashby_job.work_model == "remote"

    # 4. SmartRecruiters
    sr_raw = (REAL_FIXTURES_DIR / "smartrecruiters" / "job_3743990000051828.json").read_bytes()
    sr_parsed = parse_ats_url("https://jobs.smartrecruiters.com/uber/3743990000051828")
    assert sr_parsed is not None
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=sr_raw))) as client:
        sr_job = await SmartRecruitersClient().fetch(sr_parsed, client)
    assert sr_job is not None
    assert sr_job.provider == "smartrecruiters"

    # 5. Workable
    workable_raw = (REAL_FIXTURES_DIR / "workable" / "job_D94DBAF102.md").read_bytes()
    workable_parsed = parse_ats_url("https://apply.workable.com/treq/j/D94DBAF102")
    assert workable_parsed is not None
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=workable_raw))) as client:
        workable_job = await WorkableClient().fetch(workable_parsed, client)
    assert workable_job is not None
    assert workable_job.work_model == "in_person"

    # 6. BambooHR
    bamboo_raw = (REAL_FIXTURES_DIR / "bamboohr" / "deel_list.json").read_bytes()
    bamboo_parsed = parse_ats_url("https://deel.bamboohr.com/careers/15")
    assert bamboo_parsed is not None
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=bamboo_raw))) as client:
        bamboo_job = await BambooHRClient().fetch(bamboo_parsed, client)
    assert bamboo_job is not None
    # BambooHR locationType "0" is unverified on the public job page, so work_model is None
    assert bamboo_job.work_model is None
    assert bamboo_job.raw_workplace_type == "0"

    # 7. Recruitee
    rec_raw = (REAL_FIXTURES_DIR / "recruitee" / "offer_2774909.json").read_bytes()
    rec_parsed = parse_ats_url("https://miaplaza.recruitee.com/o/2774909-academic-dean")
    assert rec_parsed is not None
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=rec_raw))) as client:
        rec_job = await RecruiteeClient().fetch(rec_parsed, client)
    assert rec_job is not None
    assert rec_job.provider == "recruitee"


@pytest.mark.anyio
async def test_short_authentic_description_classifies_work_model_via_client():
    # Proves that Step 21/22 work-model change correctly classifies a job from a
    # short authentic description (<300 chars, so description_ok=False) that was previously unknown.
    # Uses synthetic fixture file: tests/fixtures/synthetic/greenhouse_short_authentic_desc.json
    fixture_path = Path(__file__).resolve().parent / "fixtures" / "synthetic" / "greenhouse_short_authentic_desc.json"
    payload = json.loads(fixture_path.read_text(encoding="utf-8"))
    short_desc = payload["content"]
    assert len(short_desc) < 300

    parsed = parse_ats_url("https://boards.greenhouse.io/distributedco/jobs/9999999")
    assert parsed is not None

    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=payload))) as client:
        job = await GreenhouseClient().fetch(parsed, client)

    assert job is not None
    assert job.work_model == "remote"
    assert job.is_remote is True
    # UI display threshold is strictly preserved: description_ok remains False because len < 300
    assert job.description_ok is False
    assert job.description is not None
    assert "remote backend engineer" in job.description


@pytest.mark.anyio
async def test_replay_all_real_fixtures_against_golden_snapshots():
    golden_dir = Path(__file__).resolve().parent / "fixtures" / "golden"
    assert golden_dir.exists()

    replays = [
        (GreenhouseClient(), REAL_FIXTURES_DIR / "greenhouse" / "job_8860302002.json", "https://boards.greenhouse.io/gitlab/jobs/8860302002", "greenhouse_8860302002.json", None),
        (LeverClient(), REAL_FIXTURES_DIR / "lever" / "job_caadac8e.json", "https://jobs.lever.co/kinsta/caadac8e-381f-42a2-9801-202b351fff28", "lever_caadac8e.json", None),
        (AshbyClient(), REAL_FIXTURES_DIR / "ashby" / "linear_board.json", "https://jobs.ashbyhq.com/linear/d3bc1ced-3ce4-4086-a050-555055dbb1ff", "ashby_d3bc1ced.json", None),
        (SmartRecruitersClient(), REAL_FIXTURES_DIR / "smartrecruiters" / "job_3743990000051828.json", "https://jobs.smartrecruiters.com/uber/3743990000051828", "smartrecruiters_3743990000051828.json", None),
        (SmartRecruitersClient(), REAL_FIXTURES_DIR / "smartrecruiters" / "744000155825759.json", "https://jobs.smartrecruiters.com/Sutherland/744000155825759-developer", "smartrecruiters_744000155825759.json", None),
        (SmartRecruitersClient(), REAL_FIXTURES_DIR / "smartrecruiters" / "744000155969710.json", "https://jobs.smartrecruiters.com/Continental/744000155969710-estagio", "smartrecruiters_744000155969710.json", None),
        (SmartRecruitersClient(), REAL_FIXTURES_DIR / "smartrecruiters" / "744000155937924.json", "https://jobs.smartrecruiters.com/Wise/744000155937924-lead", "smartrecruiters_744000155937924.json", None),
        (WorkableClient(), REAL_FIXTURES_DIR / "workable" / "job_D94DBAF102.md", "https://apply.workable.com/treq/j/D94DBAF102", "workable_D94DBAF102.json", None),
        (BambooHRClient(), REAL_FIXTURES_DIR / "bamboohr" / "deel_list.json", "https://deel.bamboohr.com/careers/15", "bamboohr_15.json", None),
        (RecruiteeClient(), REAL_FIXTURES_DIR / "recruitee" / "offer_2774909.json", "https://miaplaza.recruitee.com/o/2774909-academic-dean", "recruitee_2774909.json", {"minimum": 40, "maximum": 48, "currency": "USD", "period": "hour"}),
    ]

    for client_inst, fix_path, url, golden_filename, intentional_sal in replays:
        raw_bytes = fix_path.read_bytes()
        golden_json = json.loads((golden_dir / golden_filename).read_text(encoding="utf-8"))
        parsed = parse_ats_url(url)
        assert parsed is not None

        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=raw_bytes))) as client:
            listing = await client_inst.fetch(parsed, client)

        assert listing is not None
        new_json = json.loads(listing.model_dump_json())

        # Exclude non-deterministic scraped_at, last_verified_at, and time-dependent freshness fields
        assert new_json.get("freshness") in (None, "fresh", "recent", "stale", "evergreen")
        del golden_json["scraped_at"]
        del new_json["scraped_at"]
        del golden_json["freshness_label"]
        del new_json["freshness_label"]
        golden_json.pop("freshness", None)
        new_json.pop("freshness", None)
        golden_json.pop("last_verified_at", None)
        new_json.pop("last_verified_at", None)
        golden_json.pop("field_evidence", None)
        new_json.pop("field_evidence", None)

        if intentional_sal is not None:
            # Documented intentional diff: structured salary now extracted
            assert golden_json["salary"] is None
            assert new_json["salary"]["minimum"] == intentional_sal["minimum"]
            assert new_json["salary"]["maximum"] == intentional_sal["maximum"]
            assert new_json["salary"]["currency"] == intentional_sal["currency"]
            assert new_json["salary"]["period"] == intentional_sal["period"]
            golden_json["salary"] = new_json["salary"]

        # Documented Step 34-37 additive nullable schema fields
        assert new_json.get("raw_location") is None
        if golden_filename.startswith("lever_"):
            assert new_json.get("eligibility") is not None
            assert new_json["eligibility"]["physical_location_country"] == "Philippines"
            assert new_json["eligibility"]["physical_location_country_code"] == "PH"
            assert new_json["eligibility"]["classification"] == "unknown"
            assert new_json["eligibility"]["nigeria_eligible"] is None
            golden_json["eligibility"] = new_json["eligibility"]
        elif golden_filename.startswith("greenhouse_"):
            # Step 37 documented diff: Greenhouse now extracts eligibility and requirements
            assert golden_json.get("eligibility") is None
            assert new_json.get("eligibility") is not None
            assert new_json["eligibility"]["physical_location_country"] == "France"
            assert new_json["eligibility"]["allowed_residence_countries"] == ["France"]
            assert new_json["eligibility"]["nigeria_eligible"] is False
            golden_json["eligibility"] = new_json["eligibility"]

            assert golden_json.get("requirements") is None
            assert new_json.get("requirements") is not None
            assert "Experience selling software as a service (SaaS) solutions." in new_json["requirements"]
            golden_json["requirements"] = new_json["requirements"]
        elif golden_filename.startswith("ashby_"):
            # Step 39 documented diff: Ashby now extracts location, requirements, and eligibility
            assert golden_json.get("location") is None
            assert new_json.get("location") == "Europe"
            golden_json["location"] = new_json["location"]

            assert golden_json.get("requirements") is None
            assert new_json.get("requirements") is not None
            assert "5+ years of experience building customer-facing products" in new_json["requirements"]
            golden_json["requirements"] = new_json["requirements"]

            assert golden_json.get("eligibility") is None
            assert new_json.get("eligibility") is not None
            assert new_json["eligibility"]["physical_location_country"] is None
            assert new_json["eligibility"]["allowed_residence_countries"] == ["North America", "Europe"]
            assert new_json["eligibility"]["nigeria_eligible"] is False
            golden_json["eligibility"] = new_json["eligibility"]

            assert golden_json.get("extraction_confidence") == 0.72
            assert new_json.get("extraction_confidence") == 0.86
            golden_json["extraction_confidence"] = new_json["extraction_confidence"]
        elif golden_filename.startswith("workable_"):
            # Step 41 documented diff: Workable strips chrome, preserves distinct /apply URL,
            # and extracts requirements and eligibility
            assert golden_json.get("description", "").startswith("# Software Engineer")
            assert new_json.get("description", "").startswith("## Description")
            assert "Powered by" not in (new_json.get("description") or "")
            assert "35 days annual leave" in (new_json.get("description") or "")
            golden_json["description"] = new_json["description"]

            assert golden_json.get("apply_url") == "https://apply.workable.com/treq/j/D94DBAF102"
            assert new_json.get("apply_url") == "https://apply.workable.com/treq/j/D94DBAF102/apply"
            golden_json["apply_url"] = new_json["apply_url"]

            assert golden_json.get("requirements") is None
            assert new_json.get("requirements") is not None
            assert "You will be a success in this role if:" in new_json["requirements"]
            golden_json["requirements"] = new_json["requirements"]

            assert golden_json.get("eligibility") is None
            assert new_json.get("eligibility") is not None
            assert new_json["eligibility"]["physical_location_country"] == "United Kingdom"
            assert new_json["eligibility"]["nigeria_eligible"] is False
            golden_json["eligibility"] = new_json["eligibility"]
        elif golden_filename.startswith("recruitee_"):
            # Step 43 documented diff: Recruitee uses canonical careers_url/careers_apply_url,
            # structured location/published_at/workplace booleans, and extracts requirements & eligibility
            assert golden_json.get("source_url") == "https://miaplaza.recruitee.com/o/2774909-academic-dean"
            assert new_json.get("source_url") == "https://miaplaza.recruitee.com/o/academic-dean-for-miaprep-online-academy-of-ohio-moao"
            golden_json["source_url"] = new_json["source_url"]

            assert golden_json.get("apply_url") == "https://miaplaza.recruitee.com/o/academic-dean-for-miaprep-online-academy-of-ohio-moao"
            assert new_json.get("apply_url") == "https://miaplaza.recruitee.com/o/academic-dean-for-miaprep-online-academy-of-ohio-moao/c/new"
            golden_json["apply_url"] = new_json["apply_url"]

            assert golden_json.get("location") == "Remote job"
            assert new_json.get("location") == "Ohio, United States"
            golden_json["location"] = new_json["location"]

            assert golden_json.get("posted_at") is None
            assert new_json.get("posted_at") == "2026-10-09T21:32:44Z"
            golden_json["posted_at"] = new_json["posted_at"]

            assert golden_json.get("raw_workplace_type") is None
            assert new_json.get("raw_workplace_type") == "remote=true"
            assert new_json.get("work_model_source") == "api_enum"
            assert new_json.get("work_model_evidence") == "remote=true"
            golden_json["raw_workplace_type"] = new_json["raw_workplace_type"]
            golden_json["work_model_source"] = new_json["work_model_source"]
            golden_json["work_model_evidence"] = new_json["work_model_evidence"]

            assert golden_json.get("requirements") is None
            assert new_json.get("requirements") is not None
            assert "Bachelor's degree required" in new_json["requirements"]
            golden_json["requirements"] = new_json["requirements"]

            assert golden_json.get("eligibility") is None
            assert new_json.get("eligibility") is not None
            assert new_json["eligibility"]["physical_location_country"] == "United States"
            golden_json["eligibility"] = new_json["eligibility"]
        elif golden_filename.startswith("smartrecruiters_"):
            # Step 45 documented diff: SmartRecruiters normalizes lowercase company_slug/id,
            # uses authoritative postingUrl/applyUrl (?oga=true), and enables eligibility extraction.
            expected_sr_meta = {
                "smartrecruiters_3743990000051828.json": (
                    "smartrecruiters:uber:3743990000051828",
                    "uber",
                    "https://jobs.smartrecruiters.com/Uber/3743990000051828-test-uat",
                    "https://jobs.smartrecruiters.com/Uber/3743990000051828-test-uat?oga=true",
                    "United States",
                ),
                "smartrecruiters_744000155825759.json": (
                    "smartrecruiters:sutherland:744000155825759",
                    "sutherland",
                    "https://jobs.smartrecruiters.com/Sutherland/744000155825759-spanish-customer-service-representatives-emergency-virginia-state-residents-",
                    "https://jobs.smartrecruiters.com/Sutherland/744000155825759-spanish-customer-service-representatives-emergency-virginia-state-residents-?oga=true",
                    "United States",
                ),
                "smartrecruiters_744000155969710.json": (
                    "smartrecruiters:continental:744000155969710",
                    "continental",
                    "https://jobs.smartrecruiters.com/Continental/744000155969710-banco-de-talentos-estagio-conti-2027",
                    "https://jobs.smartrecruiters.com/Continental/744000155969710-banco-de-talentos-estagio-conti-2027?oga=true",
                    "Brazil",
                ),
                "smartrecruiters_744000155937924.json": (
                    "smartrecruiters:wise:744000155937924",
                    "wise",
                    "https://jobs.smartrecruiters.com/Wise/744000155937924-senior-engineering-lead-group-finance-systems",
                    "https://jobs.smartrecruiters.com/Wise/744000155937924-senior-engineering-lead-group-finance-systems?oga=true",
                    "United Kingdom",
                ),
            }
            exp_id, exp_slug, exp_source, exp_apply, exp_country = expected_sr_meta[golden_filename]
            assert new_json["id"] == exp_id
            assert new_json["company_slug"] == exp_slug
            assert new_json["source_url"] == exp_source
            assert new_json["apply_url"] == exp_apply
            assert golden_json.get("eligibility") is None
            assert new_json.get("eligibility") is not None
            assert new_json["eligibility"]["physical_location_country"] == exp_country
            golden_json["id"] = new_json["id"]
            golden_json["company_slug"] = new_json["company_slug"]
            golden_json["source_url"] = new_json["source_url"]
            golden_json["apply_url"] = new_json["apply_url"]
            golden_json["eligibility"] = new_json["eligibility"]
        else:
            assert new_json.get("eligibility") is None
        assert new_json.get("company_logo_url") is None
        assert new_json.get("company_logo_source") is None
        assert new_json.get("company_logo_verified") is False
        golden_json.setdefault("raw_location", None)
        golden_json.setdefault("eligibility", None)
        golden_json.setdefault("company_logo_url", None)
        golden_json.setdefault("company_logo_source", None)
        golden_json.setdefault("company_logo_verified", False)
        assert new_json.get("first_seen_at") is None
        assert new_json.get("evergreen_signal") is None
        golden_json.setdefault("first_seen_at", None)
        golden_json.setdefault("evergreen_signal", None)
        golden_json.setdefault("listing_url", None)
        from src.extraction.domain_extractor import resolve_company_domain
        expected_domain, expected_domain_source = resolve_company_domain(
            provider=new_json.get("provider"),
            company_slug=new_json.get("company_slug"),
            apply_url=new_json.get("apply_url"),
        )
        assert new_json.get("company_domain") == expected_domain
        assert new_json.get("company_domain_source") == expected_domain_source
        golden_json["company_domain"] = expected_domain
        golden_json["company_domain_source"] = expected_domain_source

        assert golden_json == new_json, f"Mismatch for {golden_filename}"


# ---------------------------------------------------------------------------
# 3. Drop-Rule Safety & URL Parser Coverage for Every Platform
# ---------------------------------------------------------------------------

SAMPLE_JOB_URLS: dict[str, str] = {
    "greenhouse": "https://boards.greenhouse.io/gitlab/jobs/8860302002",
    "lever": "https://jobs.lever.co/kinsta/caadac8e-381f-42a2-9801-202b351fff28",
    "ashby": "https://jobs.ashbyhq.com/linear/d3bc1ced-3ce4-4086-a050-555055dbb1ff",
    "workable": "https://apply.workable.com/treq/j/D94DBAF102",
    "bamboohr": "https://deel.bamboohr.com/careers/15",
    "jobvite": "https://jobs.jobvite.com/company/job/o123456",
    "smartrecruiters": "https://jobs.smartrecruiters.com/uber/3743990000051828",
    "icims": "https://jobs.icims.com/jobs/12345/senior-developer",
    "personio": "https://jobs.personio.com/job/software-engineer-12345",
    "teamtailor": "https://lendurai.teamtailor.com/jobs/8531586-software-engineer",
    "recruitee": "https://miaplaza.recruitee.com/o/2774909-academic-dean",
    "workday": "https://mycompany.myworkdayjobs.com/en-US/careers/job/Austin/Senior-Engineer_R12345",
    "taleo": "https://company.taleo.net/careersection/ex/jobdetail.ftl?job=123456",
    "jobadder": "https://apply.jobadder.com/au/tech/12345",
    "jazzhr": "https://applytojob.com/apply/abc123xyz",
    "avature": "https://koch.avature.net/en_US/careers/JobDetail/Data-Scientist/194843",
    "successfactors": "https://jobs.sap.com/job/Walldorf-Developer/1234567800",
    "pinpointhq": "https://pathify.pinpointhq.com/en/postings/5287daee-876a-4fd2-b6e2-ead3aa0c23e7",
}


def test_every_platform_has_at_least_one_parsing_job_url():
    for platform in ATS_PLATFORMS:
        assert platform.name in SAMPLE_JOB_URLS, f"Missing sample URL for {platform.name}"
        sample_url = SAMPLE_JOB_URLS[platform.name]
        parsed = parse_ats_url(sample_url)
        assert parsed is not None, f"Failed to parse sample URL for {platform.name}: {sample_url}"
        assert parsed.ats == platform.name, f"Expected ats={platform.name}, got {parsed.ats}"


def test_every_platform_is_in_supported_ats_patterns():
    for platform in ATS_PLATFORMS:
        assert platform.name in SUPPORTED_ATS_PATTERNS


@pytest.mark.anyio
async def test_unsupported_platform_is_not_dropped_but_routed_to_enrich_ats_page():
    orchestrator = SearchOrchestrator()
    unsupported_url = "https://customats.example.com/jobs/view/123"

    html = """
    <html><head><script type="application/ld+json">
    {"@type":"JobPosting","title":"Platform Lead","datePosted":"2026-09-01",
     "hiringOrganization":{"name":"CustomCorp"}}
    </script></head><body><h1>Platform Lead</h1></body></html>
    """

    def mock_handler(request: httpx.Request):
        return httpx.Response(200, text=html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_handler)) as client:
        # Platform 'custom_unknown_ats' is NOT in SUPPORTED_ATS_PATTERNS
        result = await orchestrator._enrich_ats_item(
            platform="custom_unknown_ats",
            item={"link": unsupported_url, "title": "Platform Lead", "snippet": "A job"},
            query_str="test",
            client=client,
        )

    # Must NOT be dropped (i.e. not None)
    assert result is not None
    assert result.title == "Platform Lead"
    assert result.company == "CustomCorp"
    assert orchestrator._dropped_by_platform.get("custom_unknown_ats", 0) == 0


def test_done_event_exposes_dropped_count():
    event = DoneEvent(
        total=10,
        search_time_ms=120,
        serper_queries_used=1,
        providers_searched=["teamtailor", "greenhouse"],
        providers_skipped=[],
        cached=False,
        dropped_count={"teamtailor": 3, "greenhouse": 0},
    )
    assert event.dropped_count == {"teamtailor": 3, "greenhouse": 0}
