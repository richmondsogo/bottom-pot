"""Tests for query location extraction, ambiguous word preservation, and end-to-end search."""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest

from src.core.models import JobListing, SearchParams
from src.core.settings import settings
from src.discovery.nigerian_scrapers import MyJobMagScraper
from src.discovery.query_location import extract_query_location
from src.discovery.search_pipeline import SearchOrchestrator, _cache
from src.storage.company_board_registry import CompanyBoardRegistry


def test_extract_query_location_required_and_phrase_cases():
    p1 = extract_query_location("Accountant Lagos")
    assert p1.role_query == "Accountant"
    assert p1.extracted_location == "Lagos"
    assert p1.effective_location == "Lagos"
    assert p1.is_location_only is False

    p2 = extract_query_location("Nurse Lagos")
    assert p2.role_query == "Nurse"
    assert p2.effective_location == "Lagos"
    assert p2.is_location_only is False

    p3 = extract_query_location("Lagos")
    assert p3.role_query == ""
    assert p3.extracted_location == "Lagos"
    assert p3.effective_location == "Lagos"
    assert p3.is_location_only is True

    p4 = extract_query_location("Software Engineer London")
    assert p4.role_query == "Software Engineer"
    assert p4.extracted_location == "London"
    assert p4.effective_location == "London"
    assert p4.is_location_only is False

    p5 = extract_query_location("Accountant in Lagos")
    assert p5.role_query == "Accountant"
    assert p5.extracted_location == "Lagos"

    p6 = extract_query_location("Product Manager New York")
    assert p6.role_query == "Product Manager"
    assert p6.extracted_location == "New York"


def test_extract_query_location_preserves_ambiguous_role_and_name_words():
    for raw_query in (
        "Go Developer",
        "Java Developer",
        "Ruby Engineer",
        "QA Engineer",
        "IT Manager",
        "Lead Engineer",
        "Mobile Developer",
        "Oracle Administrator",
        "Jordan Engineer",
        "Georgia Designer",
        "Austin Software Engineer",
        "Reading Specialist",
        "Bath Architect",
        "Turkey Data Analyst",
        "China Operations Manager",
    ):
        parsed = extract_query_location(raw_query)
        assert parsed.role_query == raw_query
        assert parsed.extracted_location is None
        assert parsed.is_location_only is False

    # Explicit preposition + remaining role terms allows extracting ambiguous locations
    prep1 = extract_query_location("Software Engineer in Austin")
    assert prep1.role_query == "Software Engineer"
    assert prep1.extracted_location == "Austin"

    prep2 = extract_query_location("Product Manager in Jordan")
    assert prep2.role_query == "Product Manager"
    assert prep2.extracted_location == "Jordan"


def test_extract_query_location_respects_explicit_location():
    parsed = extract_query_location("Accountant Lagos", explicit_location="Abuja")
    assert parsed.role_query == "Accountant"
    assert parsed.effective_location == "Abuja"


def _make_listing(
    job_id: str,
    title: str,
    location: str,
    *,
    provider: str = "myjobmag",
    ats_source: str | None = None,
) -> JobListing:
    now = datetime.now(timezone.utc)
    return JobListing(
        id=job_id,
        provider=provider,
        data_source="scrape" if ats_source is None else "api",
        ats_source=ats_source or provider,
        title=title,
        company="Example Co",
        location=location,
        work_model="in_person",
        is_remote=False,
        apply_url=f"https://example.com/jobs/{job_id}",
        source_url=f"https://example.com/jobs/{job_id}",
        posted_at=now,
        scraped_at=now,
        query_used="test",
    )


@pytest.mark.anyio
async def test_search_orchestrator_extracts_location_before_relevance_and_handles_location_only(
    tmp_path, monkeypatch
):
    from src.discovery import search_pipeline as sp_mod

    _cache.clear()
    reg = CompanyBoardRegistry(db_path=str(tmp_path / "boards.sqlite"))
    monkeypatch.setattr(sp_mod, "company_board_registry", reg)
    monkeypatch.setattr(settings, "serper_api_key", "")

    now = datetime.now(timezone.utc)
    mon_london = JobListing(
        id="greenhouse:acme:1",
        provider="greenhouse",
        data_source="api",
        ats_source="greenhouse",
        title="Software Engineer",
        company="Acme",
        location="London, UK",
        work_model="in_person",
        is_remote=False,
        apply_url="https://boards.greenhouse.io/acme/jobs/1",
        source_url="https://boards.greenhouse.io/acme/jobs/1",
        posted_at=now,
        scraped_at=now,
        query_used="acme",
    )
    mon_berlin = JobListing(
        id="greenhouse:acme:2",
        provider="greenhouse",
        data_source="api",
        ats_source="greenhouse",
        title="Software Engineer",
        company="Acme",
        location="Berlin, Germany",
        work_model="in_person",
        is_remote=False,
        apply_url="https://boards.greenhouse.io/acme/jobs/2",
        source_url="https://boards.greenhouse.io/acme/jobs/2",
        posted_at=now,
        scraped_at=now,
        query_used="acme",
    )
    mon_lagos_nurse = JobListing(
        id="greenhouse:healthco:3",
        provider="greenhouse",
        data_source="api",
        ats_source="greenhouse",
        title="Registered Nurse",
        company="HealthCo",
        location="Lagos, Nigeria",
        work_model="in_person",
        is_remote=False,
        apply_url="https://boards.greenhouse.io/healthco/jobs/3",
        source_url="https://boards.greenhouse.io/healthco/jobs/3",
        posted_at=now,
        scraped_at=now,
        query_used="healthco",
    )
    reg.upsert_monitored_jobs_batch([mon_london, mon_berlin, mon_lagos_nurse])

    fake_myjobmag_results = [
        _make_listing("mjm:1", "Accountant", "Lagos"),
        _make_listing("mjm:2", "Senior Accountant", "Lagos, Nigeria"),
        _make_listing("mjm:3", "Accountant", "Abuja"),
        _make_listing("mjm:4", "Software Developer", "Lagos"),
        _make_listing("mjm:5", "Staff Nurse", "Lagos"),
    ]

    orchestrator = SearchOrchestrator()
    fake_scraper = MyJobMagScraper()
    monkeypatch.setattr(sp_mod, "NIGERIAN_SCRAPERS", [fake_scraper])

    async def fake_ng_search(scraper, params, client, relevance_query=None):
        listings = list(fake_myjobmag_results)
        rel_q = params.job_title if relevance_query is None else relevance_query
        return scraper.site_name, orchestrator._filter_by_relevance(rel_q, listings), False

    monkeypatch.setattr(orchestrator, "_search_nigerian_scraper", fake_ng_search)

    probed_slugs: list[list[str]] = []

    async def spy_direct_boards(slugs, params, platforms, client):
        probed_slugs.append(list(slugs))
        return ("direct_board_routing", [], False)

    monkeypatch.setattr(orchestrator, "_search_direct_boards", spy_direct_boards)

    async def _collect(q: str, include_ng: bool = True) -> list[JobListing]:
        _cache.clear()
        out: list[JobListing] = []
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(404))) as client:
            async for ev, payload in orchestrator.run(
                SearchParams(job_title=q, include_nigerian_sites=include_ng),
                client=client,
            ):
                if ev == "results":
                    out.extend(payload.batch)
        return out

    # 1. "Accountant Lagos" keeps Lagos accountants (without requiring "Lagos" in title) and drops Abuja / unrelated roles
    acct_lagos = await _collect("Accountant Lagos")
    assert {j.id for j in acct_lagos} == {"mjm:1", "mjm:2"}

    # 2. "Nurse Lagos" returns Lagos Nurse jobs across index and Nigerian scrapers
    nurse_lagos = await _collect("Nurse Lagos")
    assert {j.id for j in nurse_lagos} == {"greenhouse:healthco:3", "mjm:5"}

    # 3. "Lagos" alone works as location-only query, returns all Lagos jobs, and never probes "lagos" as a company
    probed_slugs.clear()
    lagos_only = await _collect("Lagos")
    assert {j.id for j in lagos_only} == {"greenhouse:healthco:3", "mjm:1", "mjm:2", "mjm:4", "mjm:5"}
    assert probed_slugs == []

    # 4. "Software Engineer London" returns London SW Engineer and excludes Berlin
    london_swe = await _collect("Software Engineer London", include_ng=False)
    assert [j.id for j in london_swe] == ["greenhouse:acme:1"]


@pytest.mark.anyio
async def test_dual_reading_for_ambiguous_place_words_across_index_and_live_lanes(
    tmp_path, monkeypatch
):
    from src.discovery import search_pipeline as sp_mod

    _cache.clear()
    reg = CompanyBoardRegistry(db_path=str(tmp_path / "dual_reading.sqlite"))
    monkeypatch.setattr(sp_mod, "company_board_registry", reg)
    monkeypatch.setattr(settings, "serper_api_key", "")

    now = datetime.now(timezone.utc)

    def _mon(job_id: str, title: str, location: str, *, company: str = "Acme", description: str = "Build things"):
        return JobListing(
            id=job_id,
            provider="greenhouse",
            data_source="api",
            ats_source="greenhouse",
            title=title,
            company=company,
            location=location,
            description=description,
            work_model="in_person",
            is_remote=False,
            apply_url=f"https://boards.greenhouse.io/acme/jobs/{job_id.split(':')[-1]}",
            source_url=f"https://boards.greenhouse.io/acme/jobs/{job_id.split(':')[-1]}",
            posted_at=now,
            scraped_at=now,
            query_used="acme",
        )

    reg.upsert_monitored_jobs_batch([
        # Nurse Georgia cases
        _mon("greenhouse:acme:101", "Registered Nurse", "Atlanta, Georgia"),
        _mon("greenhouse:acme:102", "Nurse Practitioner", "Savannah, GA"),
        _mon("greenhouse:acme:103", "Georgia Nurse Coordinator", "Remote"),
        _mon("greenhouse:acme:104", "Registered Nurse", "Chicago, IL"),
        _mon("greenhouse:acme:105", "Registered Nurse", "Remote", description="Hospital system in Georgia"),
        _mon("greenhouse:acme:106", "Software Engineer", "Atlanta, Georgia"),
        # Software Engineer Austin + Berlin false-positive check
        _mon("greenhouse:acme:201", "Software Engineer", "Austin, TX"),
        _mon("greenhouse:acme:202", "Senior Backend Engineer", "Austin, TX"),
        _mon("greenhouse:acme:203", "Software Engineer", "Melbourne", company="Austin Health"),
        _mon("greenhouse:acme:204", "Software Engineer", "Berlin, Germany"),
        _mon("greenhouse:acme:205", "Accountant", "Austin, TX"),
        # Pure tech/role ambiguous words must stay role-only (no location leakage)
        _mon("greenhouse:acme:301", "Senior Java Developer", "London, UK"),
        _mon("greenhouse:acme:302", "Office Manager", "Java, Indonesia", description="Supports engineering teams"),
        _mon("greenhouse:acme:303", "Lead Software Engineer", "Berlin, Germany"),
        _mon("greenhouse:acme:304", "Junior Engineer", "Berlin, Germany", description="Reports to tech lead"),
        _mon("greenhouse:acme:305", "Accountant", "Lead, SD", description="Uses lead accounting tools"),
        # Jordan alone + case-sensitive Indiana abbr check
        _mon("greenhouse:acme:401", "Accountant", "Amman, Jordan"),
        _mon("greenhouse:acme:402", "Jordan Brand Manager", "Portland, OR"),
        _mon("greenhouse:acme:403", "Product Manager", "Remote", company="Jordan"),
        _mon("greenhouse:acme:404", "Accountant", "Lagos, Nigeria"),
        _mon("greenhouse:acme:501", "Staff Nurse", "Indianapolis, IN"),
        _mon("greenhouse:acme:502", "Staff Nurse", "Based in Berlin"),
    ])

    orchestrator = SearchOrchestrator()
    fake_scraper = MyJobMagScraper()
    monkeypatch.setattr(sp_mod, "NIGERIAN_SCRAPERS", [fake_scraper])

    live_nurse = _make_listing("mjm:live1", "Registered Nurse", "Atlanta, Georgia")
    live_nurse_chicago = _make_listing("mjm:live2", "Registered Nurse", "Chicago, IL")

    async def fake_ng_search(scraper, params, client, relevance_query=None, parsed_loc=None):
        listings = [live_nurse, live_nurse_chicago]
        if hasattr(orchestrator, "_filter_by_relevance"):
            rel_q = params.job_title if relevance_query is None else relevance_query
            sig_params = set(orchestrator._filter_by_relevance.__code__.co_varnames)
            if "parsed_loc" in sig_params and parsed_loc is not None:
                listings = orchestrator._filter_by_relevance(rel_q, listings, parsed_loc=parsed_loc)
            else:
                listings = orchestrator._filter_by_relevance(rel_q, listings)
        return scraper.site_name, listings, False

    monkeypatch.setattr(orchestrator, "_search_nigerian_scraper", fake_ng_search)
    async def _noop_direct(slugs, params, platforms, client):
        return ("direct_board_routing", [], False)

    monkeypatch.setattr(orchestrator, "_search_direct_boards", _noop_direct)

    async def _collect(q: str, include_ng: bool = False) -> list[JobListing]:
        _cache.clear()
        out: list[JobListing] = []
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(404))) as client:
            async for ev, payload in orchestrator.run(
                SearchParams(job_title=q, include_nigerian_sites=include_ng),
                client=client,
            ):
                if ev == "results":
                    out.extend(payload.batch)
        return out

    # 1. Nurse Georgia: title reading + location reading (Georgia / GA) + live scraper filtering, no description leakage
    nurse_ga = await _collect("Nurse Georgia", include_ng=True)
    assert {j.id for j in nurse_ga} == {
        "greenhouse:acme:101",
        "greenhouse:acme:102",
        "greenhouse:acme:103",
        "mjm:live1",
    }

    # 2. Software Engineer Austin: Austin SWE, Tier 2d Austin Backend Engineer, company-qualified Austin Health; no Berlin SWE
    swe_austin = await _collect("Software Engineer Austin")
    assert {j.id for j in swe_austin} == {
        "greenhouse:acme:201",
        "greenhouse:acme:202",
        "greenhouse:acme:203",
    }

    # 3. Java Developer: stays role-only, does not match non-Java roles even when location is "Java, Indonesia"
    java_dev = await _collect("Java Developer")
    assert "greenhouse:acme:301" in [j.id for j in java_dev]
    assert "greenhouse:acme:302" not in [j.id for j in java_dev]

    # 4. Lead Engineer: stays role-only, does not match Junior Engineer or "Lead, SD" accountant
    lead_eng = await _collect("Lead Engineer")
    lead_ids = [j.id for j in lead_eng]
    assert "greenhouse:acme:303" in lead_ids
    assert "greenhouse:acme:304" not in lead_ids
    assert "greenhouse:acme:305" not in lead_ids

    # 5. Jordan alone: Jordan Brand Manager + company Jordan (Tier 1) + Amman, Jordan location-only (Tier 2); excludes Lagos
    jordan = await _collect("Jordan")
    assert {j.id for j in jordan} == {
        "greenhouse:acme:401",
        "greenhouse:acme:402",
        "greenhouse:acme:403",
    }
    jordan_ids = [j.id for j in jordan]
    assert jordan_ids.index("greenhouse:acme:402") < jordan_ids.index("greenhouse:acme:401")
    assert jordan_ids.index("greenhouse:acme:403") < jordan_ids.index("greenhouse:acme:401")

    # 6. Case-sensitive US state abbr check: "Nurse Indiana" matches "Indianapolis, IN", NOT "Based in Berlin"
    nurse_in = await _collect("Nurse Indiana")
    assert [j.id for j in nurse_in] == ["greenhouse:acme:501"]
