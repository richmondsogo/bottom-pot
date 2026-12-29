"""Tests for zero-credit ATS slug indexer, MyJobMag/HNJ chrome stripping, SimplifyJobs hollow-shell rejection, Ashby salary raw_text, and Pinpoint posted_at."""

from __future__ import annotations

import json
from types import SimpleNamespace

from src.discovery.slug_indexer import (
    SlugCandidate,
    SlugDiscoveryResult,
    _interleave_candidates,
    parse_cdx_url_to_slug,
    parse_crtsh_entries,
    score_board_quality,
)
from src.extraction.category_classifier import classify_category
from src.extraction.field_normalizer import (
    extract_detail_content_markdown,
    extract_myjobmag_detail_markdown,
    is_junk_or_roundup_title,
    strip_leaked_board_chrome,
)
from src.extraction.salary_parser import (
    _format_clean_salary_raw_text,
    _parse_structured_salary_internal,
)
from src.providers.pinpoint import parse_pinpoint_postings_json


def test_cdx_and_crtsh_slug_parsing_and_quality_scoring() -> None:
    assert parse_cdx_url_to_slug("greenhouse", "https://boards.greenhouse.io/paystack/jobs/12345") == "paystack"
    assert parse_cdx_url_to_slug("greenhouse", "https://boards.greenhouse.io/embed/job_board") is None
    assert parse_cdx_url_to_slug("ashby", "https://jobs.ashbyhq.com/supabase/abc-123") == "supabase"
    assert parse_cdx_url_to_slug("lever", "https://jobs.lever.co/netlify/xyz") == "netlify"
    assert parse_cdx_url_to_slug("recruitee", "https://acme.recruitee.com/o/engineer") == "acme"
    assert parse_cdx_url_to_slug("teamtailor", "https://www.teamtailor.com/about") is None

    crt_payload = json.dumps(
        [
            {"name_value": "*.moniepoint.pinpointhq.com\nwww.pinpointhq.com"},
            {"name_value": "indrive.pinpointhq.com"},
        ]
    ).encode("utf-8")
    parsed = parse_crtsh_entries("pinpointhq", crt_payload)
    assert {c.board_token for c in parsed} == {"moniepoint", "indrive"}

    good_board = [
        SimpleNamespace(title="Senior Software Engineer", location="Remote", work_model="remote", department="Engineering"),
        SimpleNamespace(title="Data Scientist", location="Lagos", work_model="hybrid", department="Data"),
    ]
    ok, ratio, reason = score_board_quality(good_board)
    assert ok is True and ratio >= 0.5 and reason == "ok"

    bloat_board = [
        SimpleNamespace(title="Lab Sample Technician", location="Lima", work_model="in_person", department="Mining")
        for _ in range(400)
    ]
    ok_b, _ratio_b, reason_b = score_board_quality(bloat_board)
    assert ok_b is False and reason_b == "mega_non_tech_bloat"


def test_myjobmag_and_hnj_chrome_stripping_removes_navbars_and_state_lists() -> None:
    leaked_mjm = (
        "Login\nSignup\nJobs by State\nAbia\nAbuja\nAdamawa\nAkwa Ibom\nLagos\n"
        "About the Role\nWe are hiring a Projects Manager to oversee power distribution upgrades across Lagos and Ogun. "
        "Responsibilities include contractor scheduling, safety audits, budget tracking, and stakeholder reporting."
    )
    cleaned_mjm = strip_leaked_board_chrome(leaked_mjm, provider="myjobmag")
    assert "Login" not in cleaned_mjm
    assert "Abia" not in cleaned_mjm
    assert "Projects Manager" in cleaned_mjm

    mjm_html = (
        "<html><body><nav>Login Signup Abia Abuja</nav>"
        "<div class='job-details'><h2>Job Description</h2>"
        "<p>Lead distributed backend payment services in Python and PostgreSQL for merchant settlement across West Africa.</p>"
        "</div><footer>Copyright MyJobMag</footer></body></html>"
    )
    extracted_mjm = extract_myjobmag_detail_markdown(mjm_html)
    assert extracted_mjm is not None
    assert "Login" not in extracted_mjm
    assert "distributed backend payment services" in extracted_mjm

    hnj_html = (
        "<html><body><header>Return to Homepage Recruiter - Dashboard Signup</header>"
        "<div id='job-description'><p>We are seeking an experienced QA Engineer to automate API and end-to-end browser testing pipelines "
        "for our Lagos fintech engineering team using Playwright and Python.</p></div></body></html>"
    )
    extracted_hnj = extract_detail_content_markdown(hnj_html, provider="hotnigerianjobs")
    assert extracted_hnj is not None
    assert "Return to Homepage" not in extracted_hnj
    assert "QA Engineer" in extracted_hnj


def test_ashby_salary_raw_text_never_dumps_python_dict_repr() -> None:
    formatted = _format_clean_salary_raw_text(120000, 150000, "USD", "year")
    assert formatted == "USD 120,000 – 150,000 / year"
    assert "{" not in formatted

    ashby_payload = {
        "compensation": {
            "compensationTierSummary": "$120K – $150K",
            "compensationTiers": [
                {
                    "id": "tier-1",
                    "components": [
                        {"id": "c-1", "compensationType": "Salary", "currencyCode": "USD", "minValue": 120000, "maxValue": 150000, "interval": "1 YEAR"}
                    ],
                }
            ],
        }
    }
    sal = _parse_structured_salary_internal(ashby_payload, provider="ashby")
    assert sal is not None and not isinstance(sal, str) and hasattr(sal, "raw_text")
    assert "{'id':" not in (sal.raw_text or "")
    assert "120" in (sal.raw_text or "")


def test_pinpoint_uses_published_or_created_at_never_deadline_at() -> None:
    payload = {
        "data": [
            {
                "id": "101",
                "title": "Senior Engineer",
                "url": "https://indrive.pinpointhq.com/postings/11111111-1111-1111-1111-111111111111",
                "published_at": "2026-12-01T10:00:00Z",
                "deadline_at": "2027-02-01T00:00:00Z",
            },
            {
                "id": "102",
                "title": "No Date Engineer",
                "url": "https://indrive.pinpointhq.com/postings/22222222-2222-2222-2222-222222222222",
                "deadline_at": "2027-03-01T00:00:00Z",
            },
        ]
    }
    items, err = parse_pinpoint_postings_json(
        json.dumps(payload).encode("utf-8"),
        expected_slug="indrive",
    )
    assert err is None
    assert len(items) == 2
    assert items[0]["published_at"] == "2026-12-01T10:00:00Z"
    assert items[1]["published_at"] is None


def test_real_data_catches_roundup_titles_sidebar_chrome_and_design_engineer() -> None:
    for junk in ("Job Vacancies", "Latest Jobs", "Job Openings", "Acme Recruitment (12 Positions)"):
        assert is_junk_or_roundup_title(junk), f"Expected junk/roundup rejection for {junk!r}"
    assert is_junk_or_roundup_title("Senior Backend Engineer") is False

    sidebar_only = "Related Companies Hiring Now\nPaystack Jobs\nLotus Capital Limited Jobs\nUBA Jobs"
    assert strip_leaked_board_chrome(sidebar_only, provider="myjobmag") == ""

    assert classify_category("Principal Data Center Design Engineer") == "engineering"
    assert classify_category("Staff Design Engineer") == "design"
    assert classify_category("Product Designer") == "design"


def test_unknown_routes_return_real_http_404() -> None:
    from fastapi.testclient import TestClient

    from src.api.main import app

    client = TestClient(app)
    html_res = client.get("/does-not-exist", headers={"Accept": "text/html"})
    assert html_res.status_code == 404
    assert "noindex, nofollow" in html_res.headers.get("x-robots-tag", "")

    api_res = client.get("/api/does-not-exist")
    assert api_res.status_code == 404
    assert api_res.json().get("detail") == "Not Found"


def test_interleave_candidates_prevents_provider_starvation_and_tracks_jobs_ingested() -> None:
    cands = [
        SlugCandidate("greenhouse", "gh1", "common_crawl"),
        SlugCandidate("greenhouse", "gh2", "common_crawl"),
        SlugCandidate("greenhouse", "gh3", "common_crawl"),
        SlugCandidate("lever", "lv1", "common_crawl"),
        SlugCandidate("recruitee", "rc1", "crtsh"),
        SlugCandidate("pinpointhq", "pp1", "db_harvest"),
        SlugCandidate("ashby", "ab1", "db_harvest"),
    ]
    ordered = _interleave_candidates(cands)
    # Interleave db_harvest and external sources 1:1 round-robin by provider
    assert [(c.ats_provider, c.board_token) for c in ordered[:6]] == [
        ("pinpointhq", "pp1"),
        ("greenhouse", "gh1"),
        ("ashby", "ab1"),
        ("lever", "lv1"),
        ("recruitee", "rc1"),
        ("greenhouse", "gh2"),
    ]
    res = SlugDiscoveryResult(jobs_ingested=42, rejected_persisted=3)
    assert res.jobs_ingested == 42
    assert res.rejected_persisted == 3
