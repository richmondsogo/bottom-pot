"""Comprehensive tests for Section 3: SEO, GEO & AEO Groundwork."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from src.api import main as api_main
from src.api.push_indexing import (
    GoogleIndexingClient,
    IndexNowClient,
    PushIndexingDispatcher,
)
from src.api.seo_pages import (
    build_job_posting_jsonld,
    build_leaf_job_path,
    compute_hub_market_stats,
    job_short_id,
    parse_role_hub_slug,
)
from src.core.models import JobEligibility, JobListing, JobSalary
from src.core.settings import settings
from src.storage.company_board_registry import CompanyBoardRegistry

REPO_ROOT = Path(__file__).resolve().parents[1]
client = TestClient(api_main.app)


def _make_job(
    jid: str,
    *,
    company: str = "Paystack",
    company_slug: str = "paystack",
    title: str = "Senior Software Engineer",
    location: str = "Lagos, Nigeria",
    work_model: str = "remote",
    employment_type: str = "full_time",
    salary: JobSalary | str | None = None,
    allowed_codes: list[str] | None = None,
    visa_status: str | None = "not_available",
    posted_days_ago: int = 3,
    closing_date: str | None = None,
) -> JobListing:
    posted = datetime.now(timezone.utc) - timedelta(days=posted_days_ago)
    elig_kwargs: dict[str, object] = {
        "classification": "country_restricted" if allowed_codes else "worldwide",
        "allowed_country_codes": allowed_codes or [],
        "global_remote_explicit": not bool(allowed_codes),
        "physical_location_country": "Nigeria",
        "physical_location_country_code": "NG",
        "visa_sponsorship_status": visa_status,
        "objective_scope_label": "Nigeria, Kenya" if allowed_codes else "Worldwide",
    }
    if closing_date:
        elig_kwargs["closing_date"] = closing_date
    return JobListing(
        id=jid,
        provider="greenhouse",
        data_source="api",
        title=title,
        company=company,
        company_slug=company_slug,
        company_domain=f"{company_slug}.com",
        company_logo_url=f"https://cdn.{company_slug}.com/logo.png",
        location=location,
        work_model=work_model,
        employment_type=employment_type,
        salary=salary
        if salary is not None
        else JobSalary(minimum=140000, maximum=240000, currency="USD", period="year"),
        description=(
            "We build modern payments infrastructure across Africa and Europe. " * 4
            + "Remote applicants in Nigeria, Kenya, and South Africa are welcome."
        ),
        requirements="Python, distributed systems, PostgreSQL.",
        posted_at=posted,
        scraped_at=datetime.now(timezone.utc),
        apply_url=f"https://boards.greenhouse.io/{company_slug}/jobs/{jid.split(':')[-1]}",
        source_url=f"https://boards.greenhouse.io/{company_slug}/jobs/{jid.split(':')[-1]}",
        query_used="software",
        ats_source="greenhouse",
        eligibility=JobEligibility(**elig_kwargs),
    )


def _seed_registry(tmp_path: Path, jobs: list[JobListing]) -> CompanyBoardRegistry:
    registry = CompanyBoardRegistry(db_path=str(tmp_path / "seo_groundwork.sqlite"))
    for job in jobs:
        assert registry.upsert_monitored_job(job)
    return registry


def _install_fake_vite_dist(monkeypatch, tmp_path: Path) -> Path:
    fake_dist = tmp_path / "dist"
    fake_dist.mkdir(exist_ok=True)
    (fake_dist / "index.html").write_text(
        "<!doctype html><html lang=\"en\"><head>"
        "<!-- bp:route-meta:start --><title>Placeholder</title><!-- bp:route-meta:end -->"
        "</head><body><div id=\"root\"></div>"
        "<script type=\"module\" src=\"/assets/app.js\"></script></body></html>",
        encoding="utf-8",
    )
    monkeypatch.setattr(api_main, "frontend_dir", fake_dist)
    monkeypatch.setattr(api_main, "dist_dir", fake_dist)
    return fake_dist


def test_leaf_job_page_vite_shell_ssr_301_redirect_jsonld_fact_snapshot_and_markdown(
    monkeypatch, tmp_path
):
    _install_fake_vite_dist(monkeypatch, tmp_path)
    remote_job = _make_job(
        "greenhouse:paystack:9001",
        title="Senior Backend Engineer",
        work_model="remote",
        allowed_codes=["NG", "KE", "ZA"],
        visa_status="not_available",
    )
    hybrid_job = _make_job(
        "greenhouse:paystack:9002",
        title="Product Designer",
        work_model="hybrid",
        allowed_codes=["NG"],
    )
    registry = _seed_registry(tmp_path, [remote_job, hybrid_job])
    monkeypatch.setattr(api_main, "board_registry", registry)

    canonical_path = build_leaf_job_path(remote_job)
    short = job_short_id(remote_job.id)
    assert canonical_path == f"/jobs/paystack/senior-backend-engineer-{short}"

    # 1. Wrong slug redirects 301 to canonical URL
    redirect_res = client.get(
        f"/jobs/old-company/stale-title-{short}", follow_redirects=False
    )
    assert redirect_res.status_code == 301
    assert redirect_res.headers["location"].endswith(canonical_path)

    # 2. Canonical leaf page injects semantic HTML into Vite dist/index.html (zero cloaking)
    res = client.get(canonical_path)
    assert res.status_code == 200
    cc = res.headers.get("cache-control", "")
    assert "s-maxage=3600" in cc
    assert "stale-while-revalidate=86400" in cc
    assert "/assets/app.js" in res.text
    assert '<div id="root">' in res.text
    assert "<h1>Senior Backend Engineer</h1>" in res.text
    assert 'data-geo-snapshot="true"' in res.text
    assert "Work Model:" in res.text
    assert "Visa Sponsorship:" in res.text
    assert "140k" in res.text or "140,000" in res.text

    # 3. Strict JobPosting JSON-LD on remote leaf page
    blocks = re.findall(
        r'<script type="application/ld\+json">(.*?)</script>', res.text, flags=re.DOTALL
    )
    assert blocks
    posting = next(b for b in (json.loads(x) for x in blocks) if b.get("@type") == "JobPosting")
    assert posting["title"] == "Senior Backend Engineer"
    assert posting["directApply"] is True
    assert posting["employmentType"] == "FULL_TIME"
    assert posting["jobLocationType"] == "TELECOMMUTE"
    assert posting["applicantLocationRequirements"]
    assert posting["baseSalary"]["currency"] == "USD"
    assert posting["hiringOrganization"]["name"] == "Paystack"
    assert "datePosted" in posting and "validThrough" in posting

    # 4. Hybrid role MUST NEVER emit jobLocationType: TELECOMMUTE
    hybrid_ld = build_job_posting_jsonld(
        hybrid_job, canonical_url=f"https://bottompot.example{build_leaf_job_path(hybrid_job)}"
    )
    assert hybrid_ld is not None
    assert "jobLocationType" not in hybrid_ld
    assert "applicantLocationRequirements" not in hybrid_ld

    # 5. Native Markdown routes: /jobs/{short_id}.md AND Accept: text/markdown
    md_res = client.get(f"/jobs/{short}.md")
    assert md_res.status_code == 200
    assert "text/markdown" in md_res.headers.get("content-type", "")
    assert "# Senior Backend Engineer" in md_res.text
    assert "Paystack" in md_res.text

    neg_md_res = client.get(canonical_path, headers={"Accept": "text/markdown"})
    assert neg_md_res.status_code == 200
    assert "text/markdown" in neg_md_res.headers.get("content-type", "")
    assert "# Senior Backend Engineer" in neg_md_res.text


def test_expired_job_policy_strips_jobposting_jsonld_and_shows_closed_banner_with_similar_roles(
    monkeypatch, tmp_path
):
    _install_fake_vite_dist(monkeypatch, tmp_path)
    closed_job = _make_job("greenhouse:paystack:closed1", title="Backend Engineer")
    similar_jobs = [
        _make_job(f"greenhouse:paystack:live{i}", title=f"Backend Engineer {i}")
        for i in range(6)
    ]
    registry = _seed_registry(tmp_path, [closed_job, *similar_jobs])
    # Mark closed_job inactive in DB
    with registry._get_connection() as conn:
        conn.execute(
            "UPDATE monitored_jobs SET status = 'inactive' WHERE job_id = ?", (closed_job.id,)
        )
        conn.commit()
    monkeypatch.setattr(api_main, "board_registry", registry)

    res = client.get(build_leaf_job_path(closed_job))
    assert res.status_code == 200
    assert "Position Closed" in res.text
    assert 'data-position-closed="true"' in res.text
    assert 'content="noindex, follow"' in res.text
    assert "JobPosting" not in res.text
    # Renders up to 5 similar live roles
    similar_links = re.findall(r'data-similar-role="true"', res.text)
    assert 1 <= len(similar_links) <= 5


def test_programmatic_hub_pages_market_stats_thin_noindex_and_no_jobposting_schema(
    monkeypatch, tmp_path
):
    _install_fake_vite_dist(monkeypatch, tmp_path)
    # Seed 6 remote software jobs open in Nigeria (qualifies >= 5 for indexing!)
    jobs = [
        _make_job(
            f"greenhouse:paystack:sw{i}",
            company="Paystack",
            company_slug="paystack",
            title=f"Software Engineer {i}",
            work_model="remote",
            allowed_codes=["NG", "KE"],
            visa_status="available" if i < 2 else "not_available",
        )
        for i in range(6)
    ]
    # Plus 2 nursing jobs in France (thin hub < 5 -> MUST be noindex, follow!)
    jobs.extend(
        [
            _make_job(
                f"greenhouse:clinic:fr{i}",
                company="Clinic Paris",
                company_slug="clinic-paris",
                title=f"Registered Nurse {i}",
                location="Paris, France",
                work_model="onsite",
                allowed_codes=["FR"],
            )
            for i in range(2)
        ]
    )
    registry = _seed_registry(tmp_path, jobs)
    monkeypatch.setattr(api_main, "board_registry", registry)

    # Parse role hub slugs cleanly
    parsed = parse_role_hub_slug("remote-software-jobs-nigeria")
    assert parsed is not None
    assert parsed.remote_only is True
    assert parsed.country_code == "NG"

    stats = compute_hub_market_stats(jobs[:6], target_country="NG")
    assert stats["total_live_jobs"] == 6
    assert stats["country_eligible_pct"] == 100
    assert stats["salary_disclosed_pct"] == 100
    assert stats["median_annualized_usd"] == 190000
    assert stats["visa_sponsorship_pct"] == 33

    # Rich hub (>= 5 live jobs): index, follow + Citation Bait stats + NO JobPosting schema
    rich_res = client.get("/roles/remote-software-jobs-nigeria")
    assert rich_res.status_code == 200
    assert "s-maxage=3600" in rich_res.headers.get("cache-control", "")
    assert 'content="index, follow"' in rich_res.text
    assert "x-robots-tag" not in rich_res.headers
    assert 'data-geo-market-stats="true"' in rich_res.text
    assert "JobPosting" not in rich_res.text

    # Thin hub (< 5 live jobs): MUST be noindex, follow
    thin_res = client.get("/roles/nursing-jobs-france")
    assert thin_res.status_code == 200
    assert 'content="noindex, follow"' in thin_res.text
    assert thin_res.headers.get("x-robots-tag") == "noindex, follow"
    assert "JobPosting" not in thin_res.text

    # Company hub (>= 5 live jobs)
    co_res = client.get("/companies/paystack")
    assert co_res.status_code == 200
    assert "Paystack" in co_res.text
    assert 'content="index, follow"' in co_res.text
    assert "JobPosting" not in co_res.text

    # Thin company hub (< 5 live jobs) -> noindex, follow
    thin_co = client.get("/companies/clinic-paris")
    assert thin_co.status_code == 200
    assert thin_co.headers.get("x-robots-tag") == "noindex, follow"

    # Dynamic ?q= search page -> noindex, follow
    q_res = client.get("/?q=backend", headers={"User-Agent": "Mozilla/5.0 Chrome/131.0"})
    assert q_res.status_code == 200
    assert q_res.headers.get("x-robots-tag") == "noindex, follow"


def test_dynamic_sharded_sitemaps_and_robots_for_ai_discovery_and_entity_schema(
    monkeypatch, tmp_path
):
    _install_fake_vite_dist(monkeypatch, tmp_path)
    active_jobs = [
        _make_job(f"greenhouse:paystack:sm{i}", title=f"Software Engineer {i}", allowed_codes=["NG"])
        for i in range(6)
    ]
    closed_job = _make_job("greenhouse:paystack:sm_closed", title="Closed Role", allowed_codes=["NG"])
    registry = _seed_registry(tmp_path, [*active_jobs, closed_job])
    with registry._get_connection() as conn:
        conn.execute(
            "UPDATE monitored_jobs SET status = 'inactive' WHERE job_id = ?", (closed_job.id,)
        )
        conn.commit()
    monkeypatch.setattr(api_main, "board_registry", registry)

    # 1. /sitemap.xml is a dynamic <sitemapindex>
    idx_res = client.get("/sitemap.xml")
    assert idx_res.status_code == 200
    assert "<sitemapindex" in idx_res.text
    assert "/sitemaps/pages.xml" in idx_res.text
    assert "/sitemaps/hubs.xml" in idx_res.text
    assert "/sitemaps/jobs-1.xml" in idx_res.text

    # 2. /sitemaps/pages.xml has all 7 public pages
    pages_res = client.get("/sitemaps/pages.xml")
    assert pages_res.status_code == 200
    assert "<urlset" in pages_res.text
    assert "/product</loc>" in pages_res.text
    assert "/about</loc>" in pages_res.text

    # 3. /sitemaps/hubs.xml includes qualifying hubs (>= 5 jobs) only
    hubs_res = client.get("/sitemaps/hubs.xml")
    assert hubs_res.status_code == 200
    assert "/companies/paystack</loc>" in hubs_res.text
    assert "<lastmod>" in hubs_res.text

    # 4. /sitemaps/jobs-1.xml includes active jobs only, never closed jobs
    jobs_res = client.get("/sitemaps/jobs-1.xml")
    assert jobs_res.status_code == 200
    assert build_leaf_job_path(active_jobs[0]) in jobs_res.text
    assert build_leaf_job_path(closed_job) not in jobs_res.text
    assert "<lastmod>" in jobs_res.text

    # 5. /robots.txt explicitly allows AI discovery bots and documents training crawler policy
    robots_res = client.get("/robots.txt")
    assert robots_res.status_code == 200
    for bot in (
        "Googlebot",
        "Bingbot",
        "OAI-SearchBot",
        "ChatGPT-User",
        "PerplexityBot",
        "Claude-SearchBot",
        "Claude-User",
    ):
        assert bot in robots_res.text
    assert "Disallow: /admin" in robots_res.text
    assert "Sitemap:" in robots_res.text

    # 6. Homepage JSON-LD includes Organization + WebSite (SearchAction)
    home_bot = client.get("/", headers={"User-Agent": "OAI-SearchBot/1.0"})
    assert home_bot.status_code == 200
    blocks = re.findall(
        r'<script type="application/ld\+json">(.*?)</script>', home_bot.text, flags=re.DOTALL
    )
    graph = json.loads(blocks[0])["@graph"]
    types = {item.get("@type") for item in graph}
    assert {"Organization", "WebSite", "WebApplication"} <= types
    website = next(item for item in graph if item.get("@type") == "WebSite")
    assert website["potentialAction"]["@type"] == "SearchAction"

    # 7. vercel.json routes /jobs/*, /roles/*, /companies/*, /sitemap.xml, /sitemaps/*, /robots.txt to FastAPI
    vercel_cfg = json.loads((REPO_ROOT / "vercel.json").read_text(encoding="utf-8"))
    sources = {r["source"] for r in vercel_cfg["rewrites"] if r["destination"] == "/api/index.py"}
    for required in ("/jobs/(.*)", "/roles/(.*)", "/companies/(.*)", "/sitemap.xml", "/sitemaps/(.*)", "/robots.txt"):
        assert required in sources, f"Missing vercel.json FastAPI rewrite for {required}"


def test_push_indexing_google_indexing_api_and_indexnow_offline(monkeypatch):
    captured: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((str(request.url), json.loads(request.content.decode("utf-8"))))
        return httpx.Response(200, json={"ok": True})

    transport = httpx.MockTransport(handler)
    google = GoogleIndexingClient(access_token="test-oauth-token", daily_limit=2, transport=transport)
    indexnow = IndexNowClient(
        host="bottompot.example",
        api_key="a1b2c3d4e5f6g7h8",
        key_location="https://bottompot.example/a1b2c3d4e5f6g7h8.txt",
        transport=transport,
    )
    dispatcher = PushIndexingDispatcher(google=google, indexnow=indexnow)

    urls = [
        "https://bottompot.example/jobs/paystack/role-1",
        "https://bottompot.example/jobs/paystack/role-2",
        "https://bottompot.example/jobs/paystack/role-3",
    ]
    pub_res = asyncio.run(dispatcher.notify_published(urls))
    # Google daily limit=2 stops at 2 notifications; IndexNow batches all 3 in one free call
    assert pub_res["google"]["submitted"] == 2
    assert pub_res["google"]["skipped_quota"] == 1
    assert pub_res["indexnow"]["submitted"] == 3

    del_res = asyncio.run(
        GoogleIndexingClient(access_token="test-oauth-token", daily_limit=5, transport=transport).notify(
            [urls[0]], notification_type="URL_DELETED"
        )
    )
    assert del_res["submitted"] == 1
    assert any(body.get("type") == "URL_DELETED" for _, body in captured)
    assert any("api.indexnow.org" in url for url, _ in captured)

    # IndexNow key verification file endpoint works when INDEXNOW_KEY is configured
    monkeypatch.setattr(settings, "indexnow_key", "indexnowtestkey123456")
    key_res = client.get("/indexnowtestkey123456.txt")
    assert key_res.status_code == 200
    assert key_res.text.strip() == "indexnowtestkey123456"
