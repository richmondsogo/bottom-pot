"""TDD tests for Ghost Job & Repost Detector, first-class companies table, and Daily Free FX normalization."""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from src.api import main as api_main
from src.api.seo_pages import build_leaf_job_path
from src.core.models import JobEligibility, JobListing, JobSalary
from src.extraction.fx_rates import (
    ensure_fx_table,
    fetch_daily_free_fx_rates,
    load_fx_rates,
    normalize_salary_usd_annual,
    parse_ecb_daily_xml,
    save_fx_rates,
)
from src.extraction.ghost_detector import (
    compute_ghost_signals,
    ensure_repost_table,
    get_ghost_signals_for_job,
    record_job_repost_fingerprints,
    repost_fingerprint,
)
from src.storage.companies_store import (
    ensure_companies_table,
    get_company_profile,
    is_company_blocked,
    list_active_companies,
    set_company_blocked,
    upsert_companies_from_jobs,
)
from src.storage.company_board_registry import CompanyBoardRegistry

client = TestClient(api_main.app)

SAMPLE_ECB_XML = """<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
  <Cube>
    <Cube time="2026-12-15">
      <Cube currency="USD" rate="1.1000"/>
      <Cube currency="GBP" rate="0.8500"/>
      <Cube currency="CAD" rate="1.5000"/>
      <Cube currency="ZAR" rate="20.0000"/>
    </Cube>
  </Cube>
</gesmes:Envelope>
"""

SAMPLE_ER_API_JSON = {
    "result": "success",
    "base_code": "USD",
    "rates": {
        "USD": 1.0,
        "EUR": 0.9091,
        "NGN": 1600.0,
        "CAD": 1.3636,
        "KES": 129.0,
    },
}


def _job(
    jid: str,
    *,
    company: str = "Paystack",
    company_slug: str = "paystack",
    title: str = "Senior Backend Engineer",
    location: str = "Lagos, Nigeria",
    work_model: str = "remote",
    salary: JobSalary | str | None = None,
    visa_status: str | None = "available",
) -> JobListing:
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
        salary=salary,
        description="Building payment rails across Africa and Europe. " * 12,
        posted_at=datetime.now(timezone.utc) - timedelta(days=2),
        scraped_at=datetime.now(timezone.utc),
        apply_url=f"https://boards.greenhouse.io/{company_slug}/jobs/{jid.split(':')[-1]}",
        source_url=f"https://boards.greenhouse.io/{company_slug}/jobs/{jid.split(':')[-1]}",
        query_used="backend",
        ats_source="greenhouse",
        eligibility=JobEligibility(
            classification="worldwide",
            global_remote_explicit=True,
            visa_sponsorship_status=visa_status,
        ),
    )


def test_ghost_job_and_repost_detector_tracks_first_seen_active_days_and_repost_badges():
    conn = sqlite3.connect(":memory:")
    ensure_repost_table(conn)

    t0 = 1_750_000_000.0
    j1 = _job("gh:paystack:1001", title="Senior Backend Engineer", location="Lagos, Nigeria")
    j2 = _job("gh:paystack:1002", title="Senior Backend Engineer", location="Lagos, Nigeria")
    j3 = _job("gh:paystack:1003", title="Senior Backend Engineer", location="Lagos, Nigeria")
    j4 = _job("gh:paystack:1004", title="Senior Backend Engineer", location="Lagos, Nigeria")

    assert repost_fingerprint(j1.company, j1.title, j1.location) == repost_fingerprint(
        "Paystack", "Senior Backend Engineer!", "lagos, nigeria"
    )

    # First appearance: original posting, repost_count=0
    record_job_repost_fingerprints(conn, [j1], now=t0)
    sig0 = get_ghost_signals_for_job(conn, j1, now=t0 + 5 * 86400)
    assert sig0["active_days"] == 5
    assert sig0["repost_count"] == 0
    assert sig0["badges"] == []

    # Same job_id re-polled does NOT inflate repost_count
    record_job_repost_fingerprints(conn, [j1], now=t0 + 10 * 86400)
    assert get_ghost_signals_for_job(conn, j1, now=t0 + 10 * 86400)["repost_count"] == 0

    # Three distinct new IDs over 78 days -> Open 75+ days AND Reposted 3x!
    record_job_repost_fingerprints(conn, [j2], now=t0 + 14 * 86400)
    record_job_repost_fingerprints(conn, [j3], now=t0 + 28 * 86400)
    record_job_repost_fingerprints(conn, [j4], now=t0 + 78 * 86400)

    sig_ghost = get_ghost_signals_for_job(conn, j4, now=t0 + 78 * 86400)
    assert sig_ghost["active_days"] == 78
    assert sig_ghost["repost_count"] == 3
    assert sig_ghost["is_ghost_risk"] is True
    assert "Open 75+ days" in sig_ghost["badges"]
    assert "Reposted 3x" in sig_ghost["badges"]

    direct = compute_ghost_signals(first_seen_at=t0, repost_count=2, now=t0 + 95 * 86400)
    assert "Open 90+ days" in direct["badges"]
    assert "Reposted 2x" in direct["badges"]


def test_first_class_companies_table_rates_and_instant_employer_kill_switch(monkeypatch, tmp_path):
    db_path = tmp_path / "companies_test.sqlite"
    registry = CompanyBoardRegistry(db_path=str(db_path))
    jobs = [
        _job(f"gh:paystack:{i}", work_model="remote" if i < 4 else "onsite", visa_status="available" if i < 2 else "not_available")
        for i in range(5)
    ]
    for j in jobs:
        assert registry.upsert_monitored_job(j)

    with registry._get_connection() as conn:
        ensure_companies_table(conn)
        upsert_companies_from_jobs(conn, jobs)
        profile = get_company_profile(conn, "paystack")
        assert profile is not None
        assert profile["canonical_name"] == "Paystack"
        assert profile["domain"] == "paystack.com"
        assert profile["logo_url"] == "https://cdn.paystack.com/logo.png"
        assert profile["ats_provider"] == "greenhouse"
        assert profile["ats_slug"] == "paystack"
        assert profile["remote_rate"] == pytest.approx(0.8, abs=0.01)
        assert profile["sponsor_rate"] == pytest.approx(0.4, abs=0.01)
        assert profile["is_blocked"] is False
        assert any(c["slug"] == "paystack" for c in list_active_companies(conn, min_jobs=5))

        # Trigger instant employer removal kill-switch!
        set_company_blocked(conn, "paystack", blocked=True)
        assert is_company_blocked(conn, "paystack") is True
        assert not any(c["slug"] == "paystack" for c in list_active_companies(conn, min_jobs=1))

    # Blocked company returns 410 Gone on /companies/{slug} and /jobs/* and disappears from search cards
    monkeypatch.setattr(api_main, "board_registry", registry)
    co_res = client.get("/companies/paystack")
    assert co_res.status_code == 410
    leaf_res = client.get(build_leaf_job_path(jobs[0]))
    assert leaf_res.status_code == 410
    cards_res = client.get("/api/search/cards?q=Backend")
    assert cards_res.status_code == 200
    assert cards_res.json()["count"] == 0


def test_daily_free_fx_ecb_and_er_api_normalization_and_sorting_across_currencies(
    monkeypatch, tmp_path
):
    # 1. Parse ECB daily XML -> exact USD-per-unit rates
    ecb_rates = parse_ecb_daily_xml(SAMPLE_ECB_XML)
    assert ecb_rates["EUR"] == pytest.approx(1.10, rel=1e-4)
    assert ecb_rates["GBP"] == pytest.approx(1.10 / 0.85, rel=1e-4)
    assert ecb_rates["CAD"] == pytest.approx(1.10 / 1.50, rel=1e-4)

    # 2. Fetch combined ECB + free ER-API offline with MockTransport
    def fx_handler(request: httpx.Request) -> httpx.Response:
        if "ecb.europa.eu" in str(request.url):
            return httpx.Response(200, text=SAMPLE_ECB_XML, headers={"content-type": "application/xml"})
        return httpx.Response(200, json=SAMPLE_ER_API_JSON)

    fetched = asyncio.run(fetch_daily_free_fx_rates(transport=httpx.MockTransport(fx_handler)))
    assert fetched["USD"] == pytest.approx(1.0)
    assert fetched["EUR"] == pytest.approx(1.10, rel=1e-4)
    assert fetched["NGN"] == pytest.approx(1.0 / 1600.0, rel=1e-4)

    conn = sqlite3.connect(":memory:")
    ensure_fx_table(conn)
    save_fx_rates(conn, fetched, source="ecb+er-api")
    loaded = load_fx_rates(conn)
    assert loaded["NGN"] == pytest.approx(1.0 / 1600.0, rel=1e-4)

    # 3. Accurately normalize NGN 400k/mo, EUR 2,700/mo, CAD 181k/yr, and $200/hr
    ngn_min, ngn_max = normalize_salary_usd_annual("NGN 400k/mo", rates=loaded)
    assert ngn_min == pytest.approx(400_000 * 12 / 1600.0, rel=1e-2)
    assert ngn_max == ngn_min

    eur_min, eur_max = normalize_salary_usd_annual("EUR 2,700/mo", rates=loaded)
    assert eur_min == pytest.approx(2_700 * 12 * 1.10, rel=1e-2)

    cad_min, cad_max = normalize_salary_usd_annual("CAD 181k/yr", rates=loaded)
    assert cad_min == pytest.approx(181_000 * (1.10 / 1.50), rel=1e-2)

    hr_min, hr_max = normalize_salary_usd_annual("$200/hr", rates=loaded)
    assert hr_min == pytest.approx(200 * 2080, rel=1e-2)

    # 4. /api/search/cards returns salary_usd_annual_min/max + preserves exact original salary + supports sort=salary
    registry = CompanyBoardRegistry(db_path=str(tmp_path / "fx_cards.sqlite"))
    j_ngn = _job("gh:acme:ngn", company="Acme", company_slug="acme", title="Backend Engineer NG", salary="NGN 400k/mo")
    j_eur = _job("gh:acme:eur", company="Acme", company_slug="acme", title="Backend Engineer EU", salary="EUR 2,700/mo")
    j_hr = _job("gh:acme:hr", company="Acme", company_slug="acme", title="Backend Engineer US", salary="$200/hr")
    for j in (j_ngn, j_eur, j_hr):
        assert registry.upsert_monitored_job(j)
    monkeypatch.setattr(api_main, "board_registry", registry)

    res = client.get("/api/search/cards?q=Backend&sort=salary&min_salary_usd=20000")
    assert res.status_code == 200
    cards = res.json()["jobs"]
    assert [c["id"] for c in cards] == [j_hr.id, j_eur.id]  # NGN 400k/mo (~$3k/yr) filtered out by min_salary_usd=20000!
    assert cards[0]["salary"] == "$200/hr"  # exact original employer salary preserved!
    assert cards[0]["salary_usd_annual_min"] == pytest.approx(416_000.0, rel=0.05)
    assert cards[1]["salary"] == "EUR 2,700/mo"
