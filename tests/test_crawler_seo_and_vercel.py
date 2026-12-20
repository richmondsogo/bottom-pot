"""Tests for .vercel.app noindex lockdown, AI crawler SSR, /llms.txt, and CDN-cached job APIs."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from src.api import main as api_main
from src.api.crawler_seo import (
    AI_CRAWLER_TOKENS,
    is_ai_crawler,
    is_vercel_app_host,
    render_crawler_page,
    render_llms_txt,
)
from src.core.models import JobEligibility, JobListing
from src.storage.company_board_registry import CompanyBoardRegistry

REPO_ROOT = Path(__file__).resolve().parents[1]
client = TestClient(api_main.app)


def test_ai_crawler_detection_matches_major_bots_and_ignores_browsers():
    for ua in (
        "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; OAI-SearchBot/1.0)",
        "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; GPTBot/1.2)",
        "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; ChatGPT-User/1.0)",
        "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; ClaudeBot/1.0)",
        "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; PerplexityBot/1.0)",
        "claudebot/1.0",
        "Google-Extended",
    ):
        assert is_ai_crawler(ua), f"Expected crawler UA match for {ua}"

    for ua in (
        "",
        None,
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        "curl/8.7.1",
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148",
    ):
        assert not is_ai_crawler(ua), f"Unexpected crawler UA match for {ua!r}"


def test_vercel_app_host_detection():
    assert is_vercel_app_host("bottom-pot-puce.vercel.app")
    assert is_vercel_app_host("bottom-pot-git-main-user.vercel.app:443")
    assert is_vercel_app_host("PREVIEW.VERCEL.APP")
    assert not is_vercel_app_host("bottompot.com")
    assert not is_vercel_app_host("localhost:8000")
    assert not is_vercel_app_host("127.0.0.1:8000")
    assert not is_vercel_app_host("vercel.app.evil.example")
    assert not is_vercel_app_host("")
    assert not is_vercel_app_host(None)


def test_vercel_json_blocks_vercel_app_indexing_and_routes_ai_crawlers_to_fastapi():
    config = json.loads((REPO_ROOT / "vercel.json").read_text(encoding="utf-8"))

    # ADR 0007 intact: Vite React SPA + FastAPI on single Vercel project
    assert config["framework"] is None
    assert config["outputDirectory"] == "frontend/dist"

    # 1. Host-scoped X-Robots-Tag: noindex, nofollow on *.vercel.app
    vercel_host_headers = [
        rule
        for rule in config.get("headers", [])
        if any(
            cond.get("type") == "host" and "vercel\\.app" in cond.get("value", "")
            for cond in rule.get("has", [])
        )
    ]
    assert vercel_host_headers, "Missing host-scoped *.vercel.app X-Robots-Tag rule in vercel.json"
    header_map = {
        h["key"].lower(): h["value"].lower()
        for rule in vercel_host_headers
        for h in rule.get("headers", [])
    }
    assert "x-robots-tag" in header_map
    assert "noindex" in header_map["x-robots-tag"]

    # 2. AI crawler rewrites precede static HTML rewrites and route to /api/index.py
    rewrites = config.get("rewrites", [])
    crawler_indices = []
    for idx, rule in enumerate(rewrites):
        if rule.get("destination") == "/api/index.py" and any(
            cond.get("type") == "header" and cond.get("key", "").lower() == "user-agent"
            for cond in rule.get("has", [])
        ):
            crawler_indices.append((idx, rule))
    assert crawler_indices, "Missing AI crawler User-Agent rewrites to /api/index.py"

    static_product_idx = next(
        idx for idx, rule in enumerate(rewrites) if rule.get("destination") == "/_spa/product.html"
    )
    assert all(idx < static_product_idx for idx, _ in crawler_indices)

    ua_patterns = " ".join(
        cond.get("value", "")
        for _, rule in crawler_indices
        for cond in rule.get("has", [])
        if cond.get("key", "").lower() == "user-agent"
    )
    for token in ("OAI-SearchBot", "GPTBot", "ChatGPT-User", "ClaudeBot", "PerplexityBot"):
        assert token in ua_patterns, f"AI crawler rewrite pattern missing {token}"

    # 3. /llms.txt routed to FastAPI and excluded from SPA fallback
    assert any(
        r.get("source") == "/llms.txt" and r.get("destination") == "/api/index.py" for r in rewrites
    )
    spa_fallback = next(r for r in rewrites if r.get("destination") == "/_spa/home.html" and "llms" in r.get("source", ""))
    assert "llms\\.txt" in spa_fallback["source"]


def test_crawler_html_pages_and_llms_txt_have_real_content_jsonld_and_no_github_links():
    origin = "https://bottompot.example"
    for slug in ("", "product", "sources", "about", "contact", "privacy", "terms"):
        html = render_crawler_page(slug, origin)
        assert "<!doctype html>" in html.lower()
        assert "<main" in html
        assert "<h1" in html
        assert '<script type="application/ld+json">' in html
        assert '<div id="root"></div>' not in html
        assert "github.com" not in html.lower()
        # Verify embedded JSON-LD parses cleanly
        blocks = re.findall(
            r'<script type="application/ld\+json">(.*?)</script>', html, flags=re.DOTALL
        )
        assert blocks
        for block in blocks:
            parsed = json.loads(block)
            assert parsed.get("@context") == "https://schema.org"

    llms = render_llms_txt(origin)
    assert "# Bottom Pot" in llms
    assert f"{origin}/product" in llms
    assert f"{origin}/sources" in llms
    assert "github.com" not in llms.lower()
    assert len(AI_CRAWLER_TOKENS) >= 5


def test_fastapi_serves_crawler_html_and_enforces_vercel_app_noindex(monkeypatch, tmp_path):
    fake_dist = tmp_path / "dist"
    fake_dist.mkdir()
    (fake_dist / "index.html").write_text(
        "<!doctype html><html><body><div id=\"root\"></div>SPA_HOME</body></html>",
        encoding="utf-8",
    )
    for slug in ("product", "about", "sources", "contact", "privacy", "terms"):
        d = fake_dist / slug
        d.mkdir()
        (d / "index.html").write_text(
            f"<!doctype html><html><body><div id=\"root\"></div>SPA_{slug}</body></html>",
            encoding="utf-8",
        )
    monkeypatch.setattr(api_main, "frontend_dir", fake_dist)

    # Normal browser gets SPA shell on localhost/custom domain without X-Robots-Tag
    browser_home = client.get("/", headers={"User-Agent": "Mozilla/5.0 Chrome/131.0"})
    assert browser_home.status_code == 200
    assert "SPA_HOME" in browser_home.text
    assert "x-robots-tag" not in browser_home.headers
    assert "user-agent" in browser_home.headers.get("vary", "").lower()

    # AI crawler gets full SSR HTML + JSON-LD on / and subpages
    for path in ("/", "/product", "/sources", "/about", "/contact", "/privacy", "/terms"):
        bot_res = client.get(
            path,
            headers={"User-Agent": "Mozilla/5.0 (compatible; OAI-SearchBot/1.0)"},
        )
        assert bot_res.status_code == 200
        assert "<main" in bot_res.text
        assert "application/ld+json" in bot_res.text
        assert "SPA_" not in bot_res.text
        assert "github.com" not in bot_res.text.lower()
        assert "user-agent" in bot_res.headers.get("vary", "").lower()

    # Any request on *.vercel.app host gets X-Robots-Tag: noindex, nofollow
    vercel_res = client.get(
        "/product",
        headers={
            "Host": "bottom-pot-puce.vercel.app",
            "User-Agent": "Mozilla/5.0 Chrome/131.0",
        },
    )
    assert vercel_res.status_code == 200
    assert vercel_res.headers.get("x-robots-tag") == "noindex, nofollow"

    # /llms.txt works and respects vercel.app noindex too
    llms_res = client.get("/llms.txt", headers={"Host": "bottom-pot-puce.vercel.app"})
    assert llms_res.status_code == 200
    assert "markdown" in llms_res.headers.get("content-type", "")
    assert "# Bottom Pot" in llms_res.text
    assert llms_res.headers.get("x-robots-tag") == "noindex, nofollow"


def test_cdn_cached_slim_search_cards_and_job_detail_endpoints(monkeypatch, tmp_path):
    db_path = tmp_path / "cdn_jobs.sqlite"
    registry = CompanyBoardRegistry(db_path=str(db_path))
    job = JobListing(
        id="greenhouse:paystack:123",
        provider="greenhouse",
        data_source="api",
        title="Senior Backend Engineer",
        company="Paystack",
        company_domain="paystack.com",
        location="Lagos, Nigeria",
        work_model="remote",
        salary="$90,000 - $120,000 / year",
        description="A" * 1200,
        requirements="Python, PostgreSQL, distributed systems.",
        apply_url="https://boards.greenhouse.io/paystack/jobs/123",
        source_url="https://boards.greenhouse.io/paystack/jobs/123",
        scraped_at=datetime.now(timezone.utc),
        query_used="backend",
        ats_source="greenhouse",
        eligibility=JobEligibility(
            classification="country_restricted",
            allowed_country_codes=["NG", "KE"],
            allowed_residence_countries=["Nigeria", "Kenya"],
            objective_scope_label="Nigeria and Kenya",
        ),
    )
    assert registry.upsert_monitored_job(job)
    monkeypatch.setattr(api_main, "board_registry", registry)

    # Slim search cards endpoint: s-maxage=300, omits description & requirements
    cards_res = client.get("/api/search/cards?q=Backend&applicant_country=NG&limit=10")
    assert cards_res.status_code == 200
    assert "s-maxage=300" in cards_res.headers.get("cache-control", "")
    cards_body = cards_res.json()
    assert cards_body["count"] == 1
    card = cards_body["jobs"][0]
    assert card["id"] == job.id
    assert card["title"] == "Senior Backend Engineer"
    assert "description" not in card
    assert "requirements" not in card
    assert card["applicant_assessment"]["status"] == "eligible"

    # Full detail endpoint: s-maxage=3600, includes full description & requirements
    detail_res = client.get(f"/api/jobs/{job.id}?applicant_country=NG")
    assert detail_res.status_code == 200
    assert "s-maxage=3600" in detail_res.headers.get("cache-control", "")
    detail_body = detail_res.json()
    assert detail_body["id"] == job.id
    assert detail_body["description"] == "A" * 1200
    assert detail_body["requirements"] == "Python, PostgreSQL, distributed systems."
    assert detail_body["applicant_assessment"]["status"] == "eligible"

    # Unknown job returns 404
    missing_res = client.get("/api/jobs/greenhouse:paystack:does-not-exist")
    assert missing_res.status_code == 404


def test_search_cards_pagination_offset_and_has_more(monkeypatch, tmp_path):
    db_path = tmp_path / "cards_pagination.sqlite"
    registry = CompanyBoardRegistry(db_path=str(db_path))
    for i in range(5):
        job = JobListing(
            id=f"greenhouse:acme:eng-{i}",
            provider="greenhouse",
            data_source="api",
            title=f"Software Engineer {i}",
            company="Acme Corp",
            company_domain="acme.com",
            location="Remote",
            work_model="remote",
            description="Full role details " * 40,
            apply_url=f"https://boards.greenhouse.io/acme/jobs/{100 + i}",
            source_url=f"https://boards.greenhouse.io/acme/jobs/{100 + i}",
            scraped_at=datetime.now(timezone.utc),
            query_used="software engineer",
            ats_source="greenhouse",
        )
        assert registry.upsert_monitored_job(job)
    monkeypatch.setattr(api_main, "board_registry", registry)

    page1 = client.get("/api/search/cards?q=Software+Engineer&limit=2&offset=0")
    assert page1.status_code == 200
    body1 = page1.json()
    assert body1["count"] == 2
    assert body1["total_count"] == 5
    assert body1["offset"] == 0
    assert body1["limit"] == 2
    assert body1["has_more"] is True

    page2 = client.get("/api/search/cards?q=Software+Engineer&limit=2&offset=2")
    assert page2.status_code == 200
    body2 = page2.json()
    assert body2["count"] == 2
    assert body2["total_count"] == 5
    assert body2["has_more"] is True
    assert {j["id"] for j in body1["jobs"]}.isdisjoint({j["id"] for j in body2["jobs"]})

    page3 = client.get("/api/search/cards?q=Software+Engineer&limit=2&offset=4")
    assert page3.status_code == 200
    body3 = page3.json()
    assert body3["count"] == 1
    assert body3["total_count"] == 5
    assert body3["has_more"] is False
