"""Offline tests covering Stage 1 gaps, Stage 2 Nigerian RSS/Jobberman, Stage 3 Push Indexing, and Stage 4 Global Connectors."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from src.core.models import JobListing, SearchParams
from src.core.settings import settings
from src.discovery.nigerian_scrapers import JobbermanScraper
from src.discovery.simplify_jobs_connector import (
    SimplifyJobsConfig,
    detect_ats_provider_from_url,
)
from src.discovery.stapply_parquet_connector import (
    StapplyCohortConfig,
    filter_and_plan_stapply_cohort,
)
from src.discovery.universal_connectors import (
    GenericRssConnector,
    RssFeedConfig,
    SitemapJsonLdConfig,
    extract_closing_date,
    extract_job_posting_jsonld,
)
from src.extraction.llm_eligibility import (
    _thinking_config_for_model,
    build_single_job_request_body,
)
from src.monitoring.global_feeds_runner import run_global_feeds_sync
from src.storage.company_board_registry import CompanyBoardRegistry
from src.storage.eligibility_state_machine import ensure_state_tables, transition_job_state
from src.storage.monitored_search import execute_monitored_jobs_search
from src.storage.neon_retention import prune_neon_and_notify_deleted


def _make_registry(tmp_path: Path) -> CompanyBoardRegistry:
    return CompanyBoardRegistry(db_path=str(tmp_path / "stages.sqlite"))


def test_gemini_35_thinking_config_and_hard_publish_gate(tmp_path: Path, monkeypatch) -> None:
    # Gemini 3.x uses thinkingLevel="minimal"; Gemini 2.5 uses thinkingBudget=0
    assert _thinking_config_for_model("gemini-3.5-flash-lite") == {"thinkingLevel": "minimal"}
    assert _thinking_config_for_model("gemini-3.1-flash-lite") == {"thinkingLevel": "minimal"}
    assert _thinking_config_for_model("gemini-2.5-flash-lite") == {"thinkingBudget": 0}

    now_dt = datetime.now(timezone.utc)
    sample = JobListing(
        id="j1",
        title="Backend Engineer",
        company="Paystack",
        description="A" * 240,
        apply_url="https://paystack.com/jobs/1",
        source_url="https://paystack.com/jobs/1",
        query_used="backend",
        ats_source="greenhouse",
        provider="greenhouse",
        data_source="api",
        scraped_at=now_dt,
    )
    body_35 = build_single_job_request_body(sample, model="gemini-3.5-flash-lite")
    assert body_35["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "minimal"}
    body_31 = build_single_job_request_body(sample, model="gemini-3.1-flash-lite")
    assert body_31["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "minimal"}

    # Hard Publish Gate in monitored_search.py
    reg = _make_registry(tmp_path)
    good = JobListing(
        id="pub-1",
        title="Senior Backend Engineer",
        company="Acme",
        location="Remote",
        work_model="remote",
        description="Full verified job description for Senior Backend Engineer role building APIs. " * 4,
        apply_url="https://boards.greenhouse.io/acme/jobs/1",
        source_url="https://boards.greenhouse.io/acme/jobs/1",
        query_used="backend",
        ats_source="greenhouse",
        data_source="api",
        scraped_at=now_dt,
        provider="greenhouse",
    )
    stub = JobListing(
        id="stub-2",
        title="Backend Engineer Stub",
        company="Unknown Company",
        location="Remote",
        work_model="remote",
        description="Short stub",
        apply_url="https://boards.greenhouse.io/acme/jobs/2",
        source_url="https://boards.greenhouse.io/acme/jobs/2",
        query_used="backend",
        ats_source="greenhouse",
        data_source="api",
        scraped_at=now_dt,
        provider="greenhouse",
    )
    unverified = JobListing(
        id="unv-3",
        title="Backend Engineer Unverified",
        company="Acme",
        location="Remote",
        work_model="remote",
        description="Long enough description but still in hydrated state, not yet published. " * 4,
        apply_url="https://boards.greenhouse.io/acme/jobs/3",
        source_url="https://boards.greenhouse.io/acme/jobs/3",
        query_used="backend",
        ats_source="greenhouse",
        data_source="api",
        scraped_at=now_dt,
        provider="greenhouse",
    )
    for item in (good, stub, unverified):
        assert reg.upsert_monitored_job(item)
    with reg._get_connection() as conn:
        ensure_state_tables(conn)
        transition_job_state(conn, "pub-1", "published", content_hash="h1")
        transition_job_state(conn, "unv-3", "hydrated", content_hash="h3")

    monkeypatch.setattr(settings, "enforce_hard_publish_gate", False)
    all_hits = execute_monitored_jobs_search(reg, "Backend Engineer")
    assert {j.id for j in all_hits} >= {"pub-1", "stub-2", "unv-3"}

    monkeypatch.setattr(settings, "enforce_hard_publish_gate", True)
    gated_hits = execute_monitored_jobs_search(reg, "Backend Engineer")
    assert [j.id for j in gated_hits] == ["pub-1"]


def test_stage2_jobberman_graph_jsonld_and_kill_switch(monkeypatch) -> None:
    jobberman_html = """
    <html><head><script type="application/ld+json">
    {
      "@context": "https://schema.org",
      "@graph": [
        {
          "@type": "Organization",
          "@id": "https://www.jobberman.com/#/schema/Organization/agency-99",
          "name": "Kuda Bank",
          "sameAs": "https://kuda.com"
        },
        {
          "@type": "JobPosting",
          "title": "Video Editor & Motion Designer",
          "description": "<p>Edit engaging product videos across Nigeria and Africa. Application Closing Date: 30 December 2026.</p>",
          "datePosted": "2026-12-14T00:00:00Z",
          "validThrough": "2026-12-30T00:00:00Z",
          "employmentType": "FULL_TIME",
          "jobLocationType": "TELECOMMUTE",
          "applicantLocationRequirements": {"@type": "Country", "name": "Nigeria"},
          "hiringOrganization": {"@id": "https://www.jobberman.com/#/schema/Organization/agency-99"},
          "baseSalary": {
            "@type": "MonetaryAmount",
            "currency": "NGN",
            "value": {"@type": "QuantitativeValue", "minValue": 400000, "maxValue": 600000, "unitText": "MONTH"}
          }
        }
      ]
    }
    </script></head><body></body></html>
    """
    jld = extract_job_posting_jsonld(jobberman_html, page_url="https://www.jobberman.com/listings/vid-1")
    assert jld is not None
    assert jld["company"] == "Kuda Bank"
    assert jld["company_domain"] == "kuda.com"
    assert jld["work_model"] == "remote"
    assert jld["closing_date"] == "2026-12-30"
    assert jld["salary_obj"] is not None and jld["salary_obj"].currency == "NGN"
    assert extract_closing_date("Application Closing Date: 20 January 2027.") == "2027-01-20"

    # Jobberman kill-switch returns empty with zero HTTP calls
    called = False

    def _fail_handler(req: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500)

    monkeypatch.setattr(settings, "jobberman_enabled", False)

    async def _run() -> list[JobListing]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_fail_handler)) as client:
            return await JobbermanScraper().search(client, SearchParams(job_title="Python"))

    assert asyncio.run(_run()) == []
    assert called is False


def test_stage2_and_stage3_rss_hydration_expiry_and_push_indexing(tmp_path: Path, monkeypatch) -> None:
    rss_xml = b"""<?xml version="1.0" encoding="iso-8859-1"?>
    <rss version="2.0"><channel><title>MyJobMag</title>
      <item>
        <title>Backend Engineer at Moniepoint</title>
        <link>https://www.myjobmag.com/job/backend-engineer-moniepoint</link>
        <description>Build scalable fintech APIs in Lagos.</description>
        <pubDate>Mon, 14 Dec 2026 09:00:00 +0000</pubDate>
      </item>
    </channel></rss>
    """
    detail_html = """
    <html><body><h1>Backend Engineer at Moniepoint</h1>
    <p>Build reliable payment APIs for millions of merchants across Nigeria.
    Full-time role based in Lagos. Application Closing Date: 2025-01-01.</p></body></html>
    """
    pushed_requests: list[tuple[str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if u.endswith("jobsxml.xml"):
            return httpx.Response(200, content=rss_xml, headers={"content-type": "application/xml"})
        if "backend-engineer-moniepoint" in u:
            return httpx.Response(200, text=detail_html)
        if "indexing.googleapis.com" in u or "api.indexnow.org" in u:
            pushed_requests.append((u, req.content.decode("utf-8")))
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    cfg = RssFeedConfig(
        source_id="myjobmag_ng",
        feed_url="https://www.myjobmag.com/jobsxml.xml",
        provider_name="myjobmag",
        default_country="Nigeria",
        hydrate_detail=True,
    )
    jobs = asyncio.run(GenericRssConnector(cfg, transport=transport).fetch_jobs())
    assert len(jobs) == 1
    assert jobs[0].company == "Moniepoint"
    assert jobs[0].eligibility is not None
    assert jobs[0].eligibility.closing_date == "2025-01-01"

    # Persist and run retention -> expired closing_date is pruned AND URL_DELETED fires
    reg = _make_registry(tmp_path)
    for j in jobs:
        assert reg.upsert_monitored_job(j)

    monkeypatch.setattr(settings, "google_indexing_access_token", "test-google-token")
    monkeypatch.setattr(settings, "indexnow_key", "test-indexnow-key")
    with reg._get_connection() as conn:
        prune_res = asyncio.run(
            prune_neon_and_notify_deleted(
                conn,
                now=datetime(2026, 12, 15, tzinfo=timezone.utc).timestamp(),
                transport=transport,
            )
        )
    assert prune_res["pruned_rss_jobs"] == 1
    assert len(prune_res["deleted_urls"]) == 1
    assert any("indexing.googleapis.com" in u and "URL_DELETED" in body for u, body in pushed_requests)
    assert any("api.indexnow.org" in u for u, _ in pushed_requests)


def test_stage4_simplify_stapply_sitemap_and_global_runner(tmp_path: Path) -> None:
    now_ts = int(time.time())
    old_ts = int((datetime.now(timezone.utc) - timedelta(days=45)).timestamp())

    assert detect_ats_provider_from_url("https://boards.greenhouse.io/stripe/jobs/123") == "greenhouse"
    assert detect_ats_provider_from_url("https://jobs.ashbyhq.com/linear/abc") == "ashby"
    assert detect_ats_provider_from_url("https://careers.example.com/1") == "simplifyjobs"

    simplify_json = [
        {
            "company_name": "Stripe",
            "title": "Software Engineer Intern",
            "active": True,
            "is_visible": True,
            "url": "https://boards.greenhouse.io/stripe/jobs/999?utm_source=simplify",
            "locations": ["Remote", "Dublin, Ireland"],
            "date_posted": now_ts,
            "sponsorship": "Offers Sponsorship",
        },
        {
            "company_name": "ClosedCo",
            "title": "Old Role",
            "active": False,
            "is_visible": True,
            "url": "https://boards.greenhouse.io/closed/jobs/1",
            "date_posted": now_ts,
        },
        {
            "company_name": "StaleCo",
            "title": "Stale Role",
            "active": True,
            "is_visible": True,
            "url": "https://boards.greenhouse.io/stale/jobs/2",
            "date_posted": old_ts,
        },
    ]

    stripe_html = """
    <html><head><script type="application/ld+json">
    {"@context":"https://schema.org","@type":"JobPosting","title":"Software Engineer Intern",
     "hiringOrganization":{"@type":"Organization","name":"Stripe","sameAs":"https://stripe.com"},
     "jobLocationType":"TELECOMMUTE",
     "description":"<p>Join Stripe payments infrastructure team working remotely on distributed financial systems and high-throughput APIs.</p>"}
    </script></head></html>
    """

    # Stapply JSONL rows (in-RAM cohort filter & Bulk Lane batching)
    stapply_rows = [
        {
            "title": "Registered Nurse (ICU)",
            "company": "Hopital Saint-Louis",
            "url": "https://example.fr/offres/nurse-1",
            "location": "Paris, France",
            "country": "FR",
            "description": "Poste d'infirmier en soins intensifs a Paris avec contrat CDI temps plein et avantages sociaux complets. " * 3,
            "posted_at": datetime.now(timezone.utc).isoformat(),
            "ats_provider": "stapply",
        },
        {
            "title": "Duplicate Stripe Role",
            "company": "Stripe",
            "url": "https://boards.greenhouse.io/stripe/jobs/999",
            "location": "Remote",
            "description": "Duplicate of SimplifyJobs role should be deduped by canonical URL. " * 4,
            "posted_at": datetime.now(timezone.utc).isoformat(),
        },
    ]
    stapply_jsonl = "\n".join(json.dumps(r) for r in stapply_rows)

    # Sitemap + JobPosting JSON-LD (Canadian video editor board)
    sitemap_index_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <sitemap><loc>https://creative.example.ca/sitemap-jobs-1.xml</loc></sitemap>
    </sitemapindex>"""
    sitemap_urlset_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>https://creative.example.ca/jobs/video-editor-toronto</loc><lastmod>{datetime.now(timezone.utc).date().isoformat()}</lastmod></url>
      <url><loc>https://creative.example.ca/tag/blog</loc></url>
    </urlset>"""
    ca_job_html = """
    <html><head><script type="application/ld+json">
    {"@context":"https://schema.org","@type":"JobPosting","title":"Senior Video Editor",
     "hiringOrganization":{"@type":"Organization","name":"Maple Studios","sameAs":"https://maplestudios.ca"},
     "jobLocation":{"@type":"Place","address":{"@type":"PostalAddress","addressLocality":"Toronto","addressCountry":"CA"}},
     "description":"<p>Cut documentary and commercial films in Premiere Pro and DaVinci Resolve for Canadian broadcast clients.</p>"}
    </script></head></html>
    """

    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if u.endswith("listings.json"):
            return httpx.Response(200, json=simplify_json)
        if "boards.greenhouse.io/stripe/jobs/999" in u:
            return httpx.Response(200, text=stripe_html)
        if u.endswith("all.parquet"):
            return httpx.Response(200, text=stapply_jsonl)
        if u.endswith("sitemap-index.xml"):
            return httpx.Response(200, text=sitemap_index_xml)
        if u.endswith("sitemap-jobs-1.xml"):
            return httpx.Response(200, text=sitemap_urlset_xml)
        if u.endswith("video-editor-toronto"):
            return httpx.Response(200, text=ca_job_html)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)

    # Unit check Stapply cohort filter directly
    plan = filter_and_plan_stapply_cohort(
        stapply_rows,
        config=StapplyCohortConfig(target_countries=("fr", "france"), max_age_days=14),
    )
    assert len(plan.net_new_jobs) == 1
    assert plan.net_new_jobs[0].company == "Hopital Saint-Louis"
    assert len(plan.bulk_batches) == 1

    # End-to-end global_feeds_runner check (SimplifyJobs Fast Lane + Stapply Bulk Lane + Sitemap JSON-LD)
    reg = _make_registry(tmp_path)
    stats = asyncio.run(
        run_global_feeds_sync(
            reg,
            nigerian_rss_feeds=(),
            simplify_configs=(
                SimplifyJobsConfig(
                    source_id="simplify_test",
                    listings_json_url="https://raw.githubusercontent.com/test/listings.json",
                ),
            ),
            stapply_config=StapplyCohortConfig(
                parquet_url="https://huggingface.co/datasets/stapply/jobs/resolve/main/all.parquet",
                max_age_days=14,
            ),
            global_rss_feeds=(),
            global_sitemap_feeds=(
                SitemapJsonLdConfig(
                    source_id="ca_creative_test",
                    sitemap_url="https://creative.example.ca/sitemap-index.xml",
                    url_include_regex=r"/jobs/",
                    default_country="Canada",
                    category_hint="media_creative",
                    enabled=True,
                ),
            ),
            transport=transport,
        )
    )
    assert stats["simplify_fast_lane_ingested"] == 1
    assert stats["stapply_bulk_lane_ingested"] == 1  # Duplicate Stripe role was deduped!
    assert stats["universal_sitemap_ingested"] == 1
    assert stats["errors"] == []

    # Verify lanes were stored accurately in enrichment_job_states
    with reg._get_connection() as conn:
        rows = dict(conn.execute("SELECT job_id, lane FROM enrichment_job_states").fetchall())
    assert any(k.startswith("simplify:") and v == "fast" for k, v in rows.items())
    assert any(k.startswith("stapply:") and v == "bulk" for k, v in rows.items())
    assert any(k.startswith("ca_creative_test:") and v == "fast" for k, v in rows.items())
