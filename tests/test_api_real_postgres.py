"""Real FastAPI end-to-end tests against PostgreSQL (no SQLite, no fake DB mocks)."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from src.api.main import app
from src.api.seo_pages import build_leaf_job_path
from src.core.models import JobEligibility, JobListing
from src.storage.companies_store import set_company_blocked
from src.storage.company_board_registry import CompanyBoardRegistry
from src.storage.db_conn import managed_postgres_connection

client = TestClient(app)


def _seed_jobs(pg_url: str) -> list[JobListing]:
    reg = CompanyBoardRegistry(database_url=pg_url, _defer_init=True)
    board = reg.register_candidate(company_name="Paystack", ats_provider="greenhouse", board_token="paystack")
    assert board is not None
    jobs = [
        JobListing(
            id="greenhouse:paystack:1",
            provider="greenhouse",
            ats_source="greenhouse",
            data_source="api",
            scraped_at=datetime.now(timezone.utc),
            query_used="board_monitor",
            title="Senior Backend Engineer",
            company="Paystack",
            company_slug="paystack",
            location="Remote (Worldwide)",
            work_model="remote",
            description="Own core payment APIs and PostgreSQL services across global remote teams." * 3,
            posted_at=datetime.now(timezone.utc),
            apply_url="https://boards.greenhouse.io/paystack/jobs/1",
            source_url="https://boards.greenhouse.io/paystack/jobs/1",
            eligibility=JobEligibility(
                classification="worldwide",
                global_remote_explicit=True,
                objective_scope_label="Worldwide",
            ),
        ),
        JobListing(
            id="greenhouse:uscorp:2",
            provider="greenhouse",
            ats_source="greenhouse",
            data_source="api",
            scraped_at=datetime.now(timezone.utc),
            query_used="board_monitor",
            title="Senior Backend Engineer",
            company="US Corp",
            company_slug="uscorp",
            location="Remote - US Only",
            work_model="remote",
            description="Must be authorized and residing in the United States for this engineering role." * 3,
            posted_at=datetime.now(timezone.utc),
            apply_url="https://boards.greenhouse.io/uscorp/jobs/2",
            source_url="https://boards.greenhouse.io/uscorp/jobs/2",
            eligibility=JobEligibility(
                classification="country_restricted",
                allowed_country_codes=["US"],
                allowed_residence_countries=["United States"],
                residence_restriction_confirmed=True,
                objective_scope_label="US only",
            ),
        ),
    ]
    reg.upsert_monitored_jobs_batch(jobs, board_id=board.id)
    return jobs


def test_health_cards_detail_sse_and_seo_routes(clean_pg: str) -> None:
    jobs = _seed_jobs(clean_pg)

    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["storage_backend"] == "postgres"

    # Slim search cards with Nigeria eligibility projection
    r_cards = client.get("/api/search/cards", params={"q": "Backend Engineer", "applicant_country": "NG"})
    assert r_cards.status_code == 200
    card_data = r_cards.json()
    assert card_data["count"] == 2
    by_id = {j["id"]: j for j in card_data["jobs"]}
    assert by_id["greenhouse:paystack:1"]["applicant_assessment"]["status"] == "eligible"
    assert by_id["greenhouse:uscorp:2"]["applicant_assessment"]["status"] == "restricted"

    # Full job detail endpoint
    r_detail = client.get("/api/jobs/greenhouse:paystack:1", params={"applicant_country": "NG"})
    assert r_detail.status_code == 200
    assert "payment APIs" in r_detail.json()["description"]

    # SSE /search runs index-first without any live HTML scraping
    r_sse = client.get(
        "/search",
        params={"q": "Backend Engineer", "applicant_country": "NG"},
        headers={"Accept": "text/event-stream"},
    )
    assert r_sse.status_code == 200
    assert "event: results" in r_sse.text
    assert "event: done" in r_sse.text
    done_line = [
        line[5:].strip()
        for line in r_sse.text.splitlines()
        if line.startswith("data:") and '"total"' in line
    ][-1]
    done_payload = json.loads(done_line)
    assert done_payload["total"] == 2
    assert done_payload["unavailable_source_count"] == 0

    # Leaf SEO job page + robots + llms + sitemap
    leaf_path = build_leaf_job_path(jobs[0])
    r_leaf = client.get(leaf_path)
    assert r_leaf.status_code == 200
    assert "Senior Backend Engineer" in r_leaf.text
    assert client.get("/robots.txt").status_code == 200
    assert client.get("/llms.txt").status_code == 200
    assert client.get("/sitemap.xml").status_code == 200

    # Blocked company immediately returns 410 Gone on detail + leaf page
    with managed_postgres_connection(clean_pg) as conn:
        set_company_blocked(conn, "paystack", blocked=True)
    assert client.get("/api/jobs/greenhouse:paystack:1").status_code == 410
    assert client.get(leaf_path).status_code == 410


def test_subscribe_eligibility_admin_and_cron_auth(clean_pg: str) -> None:
    # Subscribe requires consent=True and persists to Postgres
    r_bad = client.post("/subscribe", json={"email": "bob@example.com", "consent": False})
    assert r_bad.status_code == 422
    r_sub = client.post("/subscribe", json={"email": "bob@example.com", "search_query": "python", "consent": True})
    assert r_sub.status_code == 201
    assert r_sub.json()["subscribed"] is True

    # Stateless eligibility evaluate endpoint
    r_eval = client.post(
        "/api/eligibility/evaluate",
        json={
            "applicant_country": "NG",
            "jobs": [
                {
                    "id": "j1",
                    "work_model": "remote",
                    "location": "Remote",
                    "eligibility": {"classification": "worldwide", "global_remote_explicit": True},
                }
            ],
        },
    )
    assert r_eval.status_code == 200
    assert r_eval.json()["assessments"]["j1"]["status"] == "eligible"

    # Admin auth fail-closed + cookie login/verify/logout
    assert client.get("/api/admin/verify").status_code == 401
    assert client.post("/api/admin/login", json={"password": "wrong"}).status_code == 401
    r_login = client.post("/api/admin/login", json={"password": "test-admin-password-123"})
    assert r_login.status_code == 200
    assert client.get("/api/admin/verify").status_code == 200
    assert client.post("/api/admin/logout").status_code == 200
    assert client.get("/api/admin/verify").status_code == 401

    # Cron endpoint fails closed without valid CRON_SECRET
    assert client.post("/api/cron/monitor").status_code == 401
    assert client.post("/api/cron/monitor", headers={"Authorization": "Bearer wrong"}).status_code == 401
