from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from src.core.models import JobEligibility, JobListing
from src.extraction.eligibility_extractor import evaluate_eligibility_for_country
from src.extraction.llm_eligibility import (
    apply_facts,
    build_slice,
    fingerprint_for_job,
    is_candidate,
    verify_answer,
)
from src.storage import eligibility_llm_store as store

DESC = (
    "We are building payments infrastructure for global teams. " * 4
    + "Candidates must be legally authorized to work in the United States without visa sponsorship. "
    + "Our perks include a home office stipend and flexible hours."
)
QUOTE = "legally authorized to work in the United States without visa sponsorship"


def _job(work_model: str | None = "remote", desc: str = DESC) -> JobListing:
    return JobListing(
        id="greenhouse:acme:1", provider="greenhouse", data_source="api", title="Engineer",
        company="Acme", location="Remote", work_model=work_model, description=desc,
        apply_url="https://x.test/1", source_url="https://x.test/1", scraped_at=datetime.now(timezone.utc),
        query_used="q", ats_source="greenhouse",
        eligibility=JobEligibility(classification="unknown"),
    )


def _answer(**kw):
    base = {"scope": "countries", "countries": ["US"], "regions": [], "excluded_countries": [],
            "evidence": QUOTE, "confidence": "high"}
    base.update(kw)
    return base


def test_verbatim_quote_resolves_country_scope_and_restricts_nigeria():
    job = _job()
    facts = verify_answer(_answer(), job)
    assert facts["scope"] == "countries" and facts["countries"] == ["US"]
    elig = apply_facts(job, facts, fingerprint_for_job(job))
    assert elig.classification == "country_restricted"
    assert evaluate_eligibility_for_country(elig, "NG", work_model="remote").status == "restricted"
    assert evaluate_eligibility_for_country(elig, "US", work_model="remote").status == "eligible"
    assert elig.source == "llm:gemini"


def test_hallucinated_or_low_confidence_answers_stay_unstated():
    job = _job()
    assert verify_answer(_answer(evidence="open to applicants anywhere in the world"), job) == {"scope": "unstated"}
    assert verify_answer(_answer(confidence="low"), job) == {"scope": "unstated"}
    assert verify_answer(_answer(countries=["Narnia"]), job) == {"scope": "unstated"}
    assert verify_answer(_answer(evidence="short"), job) == {"scope": "unstated"}


def test_worldwide_claim_rejected_for_hybrid_roles():
    job = _job(work_model="hybrid")
    assert verify_answer(_answer(scope="worldwide", countries=[]), job) == {"scope": "unstated"}


def test_unstated_only_marks_checked_and_keeps_unknown():
    job = _job()
    elig = apply_facts(job, {"scope": "unstated"}, "abc")
    assert elig.classification == "unknown"
    assert elig.model_dump()["llm_checked_fp"] == "abc"
    assert evaluate_eligibility_for_country(elig, "NG", work_model="remote").status == "unknown"


def test_soft_preferences_are_not_treated_as_rules():
    soft = (
        "We are remote-first and accept candidates from all over the world, "
        "while highly prioritizing hiring people in Europe for this role. " * 2
        + "The ideal candidate would be based in Sweden and enjoy flexible hours."
    )
    job = _job(desc=soft + " filler text " * 20)
    ev = "The ideal candidate would be based in Sweden"
    assert verify_answer(_answer(scope="countries", countries=["SE"], evidence=ev), job) == {"scope": "unstated"}
    ev2 = "while highly prioritizing hiring people in Europe for this role"
    assert verify_answer(_answer(scope="regions", regions=["Europe"], countries=[], evidence=ev2), job) == {
        "scope": "unstated"
    }


def test_candidate_gate_and_slice_are_bounded():
    assert is_candidate(_job())
    assert not is_candidate(_job(desc="short"))
    resolved = _job()
    resolved.eligibility = JobEligibility(classification="worldwide", global_remote_explicit=True)
    assert not is_candidate(resolved)
    assert len(build_slice(_job(desc=DESC * 40))) <= 2200


def test_cache_merge_is_safe_without_table_and_applies_when_present():
    conn = sqlite3.connect(":memory:")
    job = _job()
    assert store.merge_cached_into_jobs(conn, {job.id: job}) == 0
    assert job.eligibility.classification == "unknown"

    store.ensure_table(conn)
    fp = fingerprint_for_job(job)
    store.put_many(conn, {fp: verify_answer(_answer(), job)})
    assert store.merge_cached_into_jobs(conn, {job.id: job}) == 1
    assert job.eligibility.classification == "country_restricted"
