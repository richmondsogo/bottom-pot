"""Tests for slimming Neon/SQLite storage bloat in monitored_jobs and url_cache."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from src.core.models import (
    CanonicalJobField,
    ExtractionMethod,
    FieldEvidence,
    JobEligibility,
    JobListing,
)
from src.storage.company_board_registry import CompanyBoardRegistry


def _rich_job(
    job_id: str = "greenhouse:acme:101",
    title: str = "Staff Backend Engineer",
    description: str = "Build distributed Python and PostgreSQL services. " * 20,
    requirements: str = "5+ years Python, PostgreSQL, distributed systems.",
    scraped_at: datetime | None = None,
) -> JobListing:
    ts = scraped_at or datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    return JobListing(
        id=job_id,
        provider="greenhouse",
        ats_source="greenhouse",
        data_source="api",
        title=title,
        company="Acme Corp",
        company_slug="acme",
        company_logo_url="https://acme.example/logo.png",
        company_logo_source="board_api",
        company_logo_verified=True,
        location="Remote - Europe",
        is_remote=True,
        work_model="remote",
        employment_type="full_time",
        salary="$160,000 - $190,000",
        description=description,
        description_ok=True,
        requirements=requirements,
        extraction_confidence=0.94,
        field_evidence=[
            FieldEvidence(
                field=CanonicalJobField.TITLE,
                method=ExtractionMethod.ATS_API,
                confidence=0.98,
                raw_value="Staff Backend Engineer",
            ),
            FieldEvidence(
                field=CanonicalJobField.LOCATION,
                method=ExtractionMethod.ATS_API,
                confidence=0.92,
                raw_value="Remote - Europe",
            ),
        ],
        eligibility=JobEligibility(
            scope="region_restricted",
            allowed_regions=["EU"],
            confidence=0.9,
        ),
        posted_at=datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc),
        scraped_at=ts,
        apply_url="https://boards.greenhouse.io/acme/jobs/101",
        source_url="https://boards.greenhouse.io/acme/jobs/101",
        query_used="backend engineer",
    )


def test_monitored_job_stores_slim_canonical_json_and_null_source_evidence(tmp_path: Path):
    reg = CompanyBoardRegistry(db_path=str(tmp_path / "slim.sqlite"))
    board = reg.register_candidate(
        company_name="Acme Corp",
        ats_provider="greenhouse",
        board_token="acme",
    )
    assert board is not None

    job = _rich_job()
    assert reg.upsert_monitored_jobs_batch([job], board_id=board.id) == 1

    with reg._get_connection() as conn:
        row = conn.execute(
            "SELECT canonical_json, source_evidence, description, requirements "
            "FROM monitored_jobs WHERE job_id = ?",
            (job.id,),
        ).fetchone()

    assert row is not None
    raw_json, source_evidence, desc_col, req_col = row
    assert source_evidence is None
    assert desc_col == job.description
    assert req_col == job.requirements

    parsed = json.loads(raw_json)
    assert "description" not in parsed
    assert "requirements" not in parsed
    assert "field_evidence" not in parsed
    assert "scraped_at" not in parsed

    # Round-trip via all three registry read paths restores full JobListing
    by_id = reg.get_monitored_job(job.id)
    by_board = reg.get_monitored_jobs_for_board(board.id)
    by_search = reg.search_monitored_jobs("Staff Backend Engineer")

    assert by_id is not None
    assert job.id in by_board
    assert len(by_search) == 1

    for loaded in (by_id, by_board[job.id][0], by_search[0]):
        assert loaded.id == job.id
        assert loaded.title == job.title
        assert loaded.company == job.company
        assert loaded.description == job.description
        assert loaded.requirements == job.requirements
        assert loaded.salary == job.salary
        assert loaded.company_logo_verified is True
        assert loaded.company_logo_url == job.company_logo_url
        assert loaded.eligibility is not None
        assert loaded.eligibility.allowed_regions == ["EU"]
        assert loaded.extraction_confidence == job.extraction_confidence
        assert loaded.field_evidence is None
        assert loaded.scraped_at.tzinfo is not None


def test_legacy_full_canonical_json_rows_still_deserialize(tmp_path: Path):
    reg = CompanyBoardRegistry(db_path=str(tmp_path / "legacy.sqlite"))
    job = _rich_job(job_id="greenhouse:acme:legacy-1", title="Legacy Platform Engineer")
    full_legacy_json = job.model_dump_json()

    with reg._get_connection() as conn:
        conn.execute(
            """
            INSERT INTO monitored_jobs (
                job_id, ats_provider, company_slug, company_name, title,
                description, requirements, first_discovered_at, last_checked_at,
                source_url, status, canonical_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
            """,
            (
                job.id,
                "greenhouse",
                "acme",
                "Acme Corp",
                job.title,
                None,
                None,
                1700000000.0,
                1700000000.0,
                job.source_url,
                full_legacy_json,
            ),
        )
        conn.commit()

    loaded = reg.get_monitored_job(job.id)
    assert loaded is not None
    assert loaded.description == job.description
    assert loaded.requirements == job.requirements
