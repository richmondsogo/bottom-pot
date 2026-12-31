"""Tests for compact slim canonical_json, live feed API, dedup/diversity, and ATS vendor domain denylist."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from src.api.main import app
from src.core.models import JobEligibility, JobListing, JobSalary
from src.extraction.domain_extractor import extract_registrable_domain, resolve_company_domain
from src.storage.company_board_registry import CompanyBoardRegistry
from src.storage.feed_query import apply_company_diversity, deduplicate_jobs_by_company_title
from src.storage.registry_schema import (
    deserialize_monitored_job,
    extract_monitored_job_fields,
    serialize_slim_canonical_json,
)

client = TestClient(app)


def _make_job(
    job_id: str,
    title: str,
    company: str,
    *,
    location: str = "Remote (Worldwide)",
    work_model: str = "remote",
    provider: str = "greenhouse",
    salary: JobSalary | None = None,
    description: str | None = None,
    apply_url: str | None = None,
    eligibility: JobEligibility | None = None,
) -> JobListing:
    now = datetime.now(timezone.utc)
    desc = description or (
        "Build scalable distributed payment APIs with Python, FastAPI, and PostgreSQL across global teams. " * 3
    )
    return JobListing(
        id=job_id,
        provider=provider,
        ats_source=provider,
        data_source="api",
        scraped_at=now,
        posted_at=now,
        query_used="board_monitor",
        title=title,
        company=company,
        company_slug=company.lower().replace(" ", "-"),
        location=location,
        work_model=work_model,
        salary=salary,
        description=desc,
        apply_url=apply_url or f"https://boards.greenhouse.io/{company.lower().replace(' ', '')}/jobs/{job_id.split(':')[-1]}",
        source_url=apply_url or f"https://boards.greenhouse.io/{company.lower().replace(' ', '')}/jobs/{job_id.split(':')[-1]}",
        eligibility=eligibility,
    )


def test_slim_canonical_json_strips_sql_columns_and_round_trips() -> None:
    job = _make_job(
        "greenhouse:paystack:42",
        "Senior Data Engineer",
        "Paystack",
        salary=JobSalary(minimum=110000, maximum=140000, currency="USD", period="year", raw_text="USD 110,000 – 140,000 / year"),
        eligibility=JobEligibility(classification="worldwide", global_remote_explicit=True),
    )
    fields = extract_monitored_job_fields(job)
    raw = serialize_slim_canonical_json(job)
    parsed = json.loads(raw)

    for col_key in ("id", "provider", "title", "company", "location", "work_model", "salary", "description", "category", "seniority"):
        assert col_key not in parsed

    rebuilt = deserialize_monitored_job(
        raw,
        job_id=fields["job_id"],
        ats_provider=fields["provider"],
        company_slug=fields["company_slug"],
        company_name=fields["company_name"],
        title=fields["title"],
        location=fields["location"],
        work_model=fields["work_model"],
        employment_type=fields["emp_type"],
        salary=fields["salary_str"],
        posted_at=fields["posted_at_iso"],
        source_url=fields["source_url"],
        apply_url=fields["apply_url"],
        category=fields["category"],
        seniority=fields["seniority"],
    )
    assert rebuilt.id == "greenhouse:paystack:42"
    assert rebuilt.title == "Senior Data Engineer"
    assert rebuilt.category == "data_ai"
    assert rebuilt.seniority == "senior"
    assert rebuilt.salary is not None and rebuilt.salary.minimum == 110000


def test_domain_extractor_blocks_third_party_ats_vendor_hosts() -> None:
    for vendor_url in (
        "https://sjobs.brassring.com/TGnewUI/Search/Home/Home?partnerid=123",
        "https://acme.breezy.hr/p/abc",
        "https://career2.successfactors.cloud.sap/careers",
        "https://app.eightfold.ai/careers/job/123",
        "https://acme.wd5.myworkday.com/en-US/jobs",
    ):
        domain, source = resolve_company_domain(
            provider="greenhouse",
            company_slug="acme",
            apply_url=vendor_url,
        )
        assert domain is None, f"Expected vendor host blocked for {vendor_url}, got {domain} ({source})"

    assert extract_registrable_domain("https://careers.paystack.com/role/1") == "paystack.com"


def test_dedup_and_company_diversity_cap_flooding() -> None:
    jobs = [
        (_make_job("gh:bae:1", "Software Engineer 2", "BAE Systems", location="Manchester, NH"), 400),
        (_make_job("gh:bae:2", "Software Engineer 2", "BAE Systems", location="Manchester, NH", salary=JobSalary(minimum=120000, currency="USD", period="year")), 500),
        (_make_job("gh:bae:3", "Software Engineer 3", "BAE Systems", location="Austin, TX"), 400),
        (_make_job("gh:bae:4", "Software Engineer 4", "BAE Systems", location="Austin, TX"), 400),
        (_make_job("gh:bae:5", "Staff Engineer", "BAE Systems", location="Austin, TX"), 400),
        (_make_job("gh:pay:1", "Backend Engineer", "Paystack"), 400),
        (_make_job("gh:sup:1", "Product Designer", "Supabase"), 400),
        (_make_job("gh:net:1", "Frontend Engineer", "Netlify"), 400),
        (_make_job("gh:lin:1", "Staff Designer", "Linear"), 400),
    ]
    deduped = deduplicate_jobs_by_company_title(jobs)
    # Duplicate "Software Engineer 2" collapsed, keeping the richer row with salary
    se2_rows = [j for j, _ in deduped if j.title == "Software Engineer 2"]
    assert len(se2_rows) == 1
    assert se2_rows[0].salary is not None

    diverse = apply_company_diversity([j for j, _ in deduped], query=None, top_window=5, max_in_top_window=2)
    top5_bae = sum(1 for j in diverse[:5] if j.company == "BAE Systems")
    assert top5_bae <= 2

    # When explicitly searching the company name, diversity cap is skipped
    explicit = apply_company_diversity([j for j, _ in deduped], query="BAE Systems", top_window=5, max_in_top_window=2)
    assert sum(1 for j in explicit[:4] if j.company == "BAE Systems") == 4


def test_live_feed_endpoint_empty_query_categories_and_zero_desc_egress(clean_pg: str) -> None:
    from datetime import timedelta

    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    board = reg.register_candidate(company_name="Paystack", ats_provider="greenhouse", board_token="paystack")
    assert board is not None
    null_posted_fresh = _make_job(
        "gh:ops:6",
        "Growth Marketing Manager",
        "OpsCo",
        eligibility=JobEligibility(classification="worldwide", global_remote_explicit=True),
    )
    null_posted_fresh.posted_at = None
    old_job = _make_job(
        "gh:old:7",
        "Staff Backend Engineer",
        "OldCo",
        eligibility=JobEligibility(classification="worldwide", global_remote_explicit=True),
    )
    old_job.posted_at = datetime.now(timezone.utc) - timedelta(days=60)
    jobs = [
        _make_job("gh:paystack:1", "Backend Engineer", "Paystack", eligibility=JobEligibility(classification="worldwide", global_remote_explicit=True)),
        _make_job("gh:acme:2", "Machine Learning Engineer", "Acme AI", eligibility=JobEligibility(classification="worldwide", global_remote_explicit=True)),
        _make_job("gh:studio:3", "Software Engineering Intern", "Studio Labs", eligibility=JobEligibility(classification="country_restricted", allowed_country_codes=["US"])),
        null_posted_fresh,
        old_job,
        _make_job("gh:junk:4", "Jobs", "JunkCo", description="short"),
        _make_job("gh:stub:5", "Sponsorship Role", "StubCo", description="Sponsorship metadata: Other"),
    ]
    reg.upsert_monitored_jobs_batch(jobs, board_id=board.id)

    res = client.get("/api/jobs/feed", params={"applicant_country": "NG", "days_back": 30, "limit": 20})
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 4
    assert body["facets"]["total_active_jobs"] == body["total"]
    assert body["facets"]["categories"]["intern_junior"] == 1
    assert body["facets"]["categories"]["ops_growth"] == 1
    ids = {item["id"] for item in body["items"]}
    assert ids == {"gh:paystack:1", "gh:acme:2", "gh:studio:3", "gh:ops:6"}
    assert "gh:old:7" not in ids
    assert all("description" not in item for item in body["items"])
    assert "s-maxage=300" in res.headers.get("cache-control", "")

    data_ai = client.get("/api/jobs/feed", params={"category": "data_ai", "days_back": 30, "applicant_country": "NG"}).json()
    assert [i["id"] for i in data_ai["items"]] == ["gh:acme:2"]
    assert data_ai["facets"]["total_active_jobs"] == 4

    intern = client.get("/api/jobs/feed", params={"category": "intern_junior", "days_back": 30, "applicant_country": "NG"}).json()
    assert [i["id"] for i in intern["items"]] == ["gh:studio:3"]

    ops_growth = client.get("/api/jobs/feed", params={"category": "ops_growth", "days_back": 30, "applicant_country": "NG"}).json()
    assert [i["id"] for i in ops_growth["items"]] == ["gh:ops:6"]

    # Omitting days_back returns full active clean DB (including >30d rows)
    all_open = client.get("/api/jobs/feed", params={"applicant_country": "NG", "limit": 20}).json()
    assert all_open["total"] == 5
    assert all_open["facets"]["total_active_jobs"] == 5
    assert "gh:old:7" in {i["id"] for i in all_open["items"]}


def test_live_feed_dedup_and_blocked_companies_match_totals_and_facets(clean_pg: str) -> None:
    from src.storage.companies_store import set_company_blocked
    from src.storage.db_conn import managed_postgres_connection

    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    board = reg.register_candidate(company_name="DedupCo", ats_provider="greenhouse", board_token="dedupco")
    assert board is not None
    jobs = [
        _make_job("gh:dup:1", "Backend Engineer", "DedupCo"),
        _make_job("gh:dup:2", "Backend Engineer", "DedupCo", salary=JobSalary(minimum=120000, maximum=140000, currency="USD", period="year")),
        _make_job("gh:blocked:1", "Data Engineer", "Blocked Corp"),
        _make_job("gh:keep:1", "Product Designer", "DesignCo"),
    ]
    # Add a cross-category duplicate whose richer row sits in 'data_ai' while an older row sits in 'engineering'
    cross_old = _make_job("gh:xcat:1", "Platform Lead", "CrossCo")
    cross_old.category = "engineering"
    cross_rich = _make_job(
        "gh:xcat:2",
        "Platform Lead",
        "CrossCo",
        salary=JobSalary(minimum=150000, maximum=170000, currency="USD", period="year"),
    )
    cross_rich.category = "data_ai"
    jobs.extend([cross_old, cross_rich])
    reg.upsert_monitored_jobs_batch(jobs, board_id=board.id)
    with managed_postgres_connection(clean_pg) as conn:
        set_company_blocked(conn, slug="blocked-corp", blocked=True)

    res = client.get("/api/jobs/feed", params={"limit": 1, "offset": 0})
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 3
    assert body["facets"]["total_active_jobs"] == 3
    assert body["facets"]["categories"].get("data_ai", 0) == 1
    assert body["facets"]["categories"]["engineering"] == 1
    assert body["facets"]["categories"]["design"] == 1
    assert body["has_more"] is True
    assert len(body["items"]) == 1

    page2 = client.get("/api/jobs/feed", params={"limit": 1, "offset": 1}).json()
    assert page2["total"] == 3
    assert page2["has_more"] is True
    assert len(page2["items"]) == 1
    assert page2["items"][0]["id"] != body["items"][0]["id"]

    page3 = client.get("/api/jobs/feed", params={"limit": 1, "offset": 2}).json()
    assert page3["total"] == 3
    assert page3["has_more"] is False
    assert len(page3["items"]) == 1

    eng = client.get("/api/jobs/feed", params={"category": "engineering", "limit": 10}).json()
    assert eng["total"] == eng["facets"]["categories"]["engineering"] == 1
    assert eng["facets"]["total_active_jobs"] == 3
    assert eng["items"][0]["id"] == "gh:dup:2"

    dai = client.get("/api/jobs/feed", params={"category": "data_ai", "limit": 10}).json()
    assert dai["total"] == dai["facets"]["categories"]["data_ai"] == 1
    assert dai["items"][0]["id"] == "gh:xcat:2"


def test_prune_preserves_live_ats_roles_and_batched_ghost_detector_tracks_reposts(clean_pg: str) -> None:
    import time
    from datetime import timedelta

    from src.extraction.ghost_detector import record_job_repost_fingerprints
    from src.storage.db_conn import managed_postgres_connection
    from src.storage.neon_retention import prune_neon_storage

    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    board = reg.register_candidate(company_name="LiveCo", ats_provider="ashby", board_token="liveco")
    assert board is not None
    old_posted = datetime.now(timezone.utc) - timedelta(days=140)
    live_job = _make_job("ashby:liveco:1", "Senior Systems Engineer", "LiveCo", provider="ashby")
    live_job.posted_at = old_posted
    boardless_old = _make_job("simplify:old:2", "Old Backend Role", "OldCo", provider="simplifyjobs")
    boardless_old.posted_at = old_posted
    reg.upsert_monitored_jobs_batch([live_job], board_id=board.id)
    reg.upsert_monitored_jobs_batch([boardless_old], board_id=None)

    now = time.time()
    with managed_postgres_connection(clean_pg) as conn:
        res = prune_neon_storage(conn, now=now, stale_active_days=90)
        remaining = {
            str(r[0]) for r in conn.execute("SELECT job_id FROM monitored_jobs WHERE status = 'active'").fetchall()
        }
        assert "ashby:liveco:1" in remaining
        assert "simplify:old:2" not in remaining
        assert res["pruned_stale_active"] == 1

        # Verify batched ghost detector still increments repost_count across distinct job IDs
        repost_a = _make_job("ashby:liveco:10", "Staff Engineer", "LiveCo", location="Remote")
        repost_b = _make_job("ashby:liveco:11", "Staff Engineer", "LiveCo", location="Remote")
        record_job_repost_fingerprints(conn, [repost_a, repost_b], now=now)
        row = conn.execute(
            "SELECT repost_count, last_job_id FROM job_repost_fingerprints WHERE company_norm = 'liveco' AND title_norm = 'staff engineer'"
        ).fetchone()
        assert row is not None
        assert int(row[0]) == 1
        assert str(row[1]) == "ashby:liveco:11"
