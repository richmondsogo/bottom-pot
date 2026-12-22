"""PostgreSQL schema DDL and job serialization helpers for CompanyBoardRegistry."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from src.core.models import JobListing
from src.extraction.field_normalizer import humanize_slug

_SLIM_CANONICAL_EXCLUDE_FIELDS: frozenset[str] = frozenset(
    {
        "description",
        "requirements",
        "field_evidence",
        "scraped_at",
        "first_seen_at",
        "last_verified_at",
        "freshness",
    }
)


@dataclass
class BoardCandidateInput:
    """Candidate employer ATS board discovered during a search or background feed run."""

    ats_provider: str
    board_token: str
    company_name: str | None = None
    source_url: str | None = None
    board_url: str | None = None
    discovery_source: str = "search"
    company_logo_url: str | None = None
    company_logo_source: str | None = None
    company_logo_verified: bool = False
    verified_active_job_count: int | None = None


def serialize_slim_canonical_json(job: JobListing) -> str:
    """Serialize non-column JobListing metadata without duplicating large text columns."""
    payload = job.model_dump(
        mode="json",
        exclude=_SLIM_CANONICAL_EXCLUDE_FIELDS,
        exclude_none=True,
    )
    return json.dumps(payload, separators=(",", ":"), sort_keys=True)


def deserialize_monitored_job(
    raw_json: str,
    *,
    description: str | None = None,
    requirements: str | None = None,
    first_discovered_at: float | None = None,
    last_checked_at: float | None = None,
) -> JobListing:
    """Reconstruct a full JobListing from slim canonical_json + dedicated SQL columns."""
    data = json.loads(raw_json)
    if not isinstance(data, dict):
        raise ValueError("monitored_jobs.canonical_json must be a JSON object")
    if "description" not in data and description is not None:
        data["description"] = description
    if "requirements" not in data and requirements is not None:
        data["requirements"] = requirements
    if "scraped_at" not in data:
        ts = (
            float(last_checked_at)
            if last_checked_at is not None and float(last_checked_at) > 0
            else (
                float(first_discovered_at)
                if first_discovered_at is not None and float(first_discovered_at) > 0
                else time.time()
            )
        )
        data["scraped_at"] = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
    return JobListing.model_validate(data)


def extract_monitored_job_fields(job: JobListing) -> dict[str, Any]:
    """Extract normalized column values for ``monitored_jobs`` upserts."""
    job_id = job.id.strip()
    provider = (job.ats_source or job.provider or "unknown").strip().lower()
    company_slug = job.company_slug or (job.id.split(":")[1] if ":" in job.id else "")
    company_name = job.company or humanize_slug(company_slug)
    title = job.title.strip()
    location = job.location.strip() if job.location else None

    salary_str: str | None = None
    if job.salary:
        if hasattr(job.salary, "model_dump_json"):
            salary_str = job.salary.model_dump_json()
        else:
            salary_str = str(job.salary)

    reqs_str: str | None = None
    if job.requirements:
        reqs_str = (
            json.dumps(job.requirements)
            if isinstance(job.requirements, list)
            else str(job.requirements)
        )

    posted_at_iso = job.posted_at.isoformat() if job.posted_at else None
    source_url = job.source_url or job.apply_url or ""
    apply_url = job.apply_url or job.source_url or ""
    confidence = float(job.extraction_confidence) if job.extraction_confidence is not None else None

    return {
        "job_id": job_id,
        "provider": provider,
        "company_slug": company_slug,
        "company_name": company_name,
        "title": title,
        "location": location,
        "work_model": job.work_model,
        "emp_type": job.employment_type,
        "salary_str": salary_str,
        "desc": job.description,
        "reqs_str": reqs_str,
        "posted_at_iso": posted_at_iso,
        "source_url": source_url,
        "apply_url": apply_url,
        "confidence": confidence,
        "evidence_str": None,
        "canonical_json": serialize_slim_canonical_json(job),
    }


def ensure_postgres_registry_schema(conn: Any, monitorable_providers: frozenset[str]) -> None:
    """Create CompanyBoardRegistry tables and GIN full-text index in PostgreSQL."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS company_boards (
            id SERIAL PRIMARY KEY,
            company_name TEXT NOT NULL,
            company_slug TEXT NOT NULL,
            ats_provider TEXT NOT NULL,
            board_token TEXT NOT NULL,
            board_url TEXT NOT NULL,
            discovery_source TEXT NOT NULL,
            source_posting_url TEXT,
            first_discovered_at DOUBLE PRECISION NOT NULL,
            last_discovered_at DOUBLE PRECISION NOT NULL,
            verification_status TEXT NOT NULL DEFAULT 'candidate',
            monitoring_capability TEXT NOT NULL DEFAULT 'unsupported',
            last_successful_check DOUBLE PRECISION,
            next_scheduled_check DOUBLE PRECISION,
            failure_count INTEGER NOT NULL DEFAULT 0,
            polling_priority INTEGER NOT NULL DEFAULT 1,
            etag TEXT,
            last_modified TEXT,
            content_fingerprint TEXT,
            active_job_count INTEGER DEFAULT 0,
            company_logo_url TEXT,
            company_logo_source TEXT,
            company_logo_verified INTEGER NOT NULL DEFAULT 0,
            company_logo_updated_at DOUBLE PRECISION,
            company_logo_checked_at DOUBLE PRECISION,
            UNIQUE(ats_provider, board_token)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_boards_provider_token ON company_boards(ats_provider, board_token)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_boards_monitor ON company_boards(verification_status, monitoring_capability, next_scheduled_check)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_boards_company_slug ON company_boards(company_slug)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS monitored_jobs (
            job_id TEXT PRIMARY KEY,
            board_id INTEGER REFERENCES company_boards(id),
            ats_provider TEXT NOT NULL,
            company_slug TEXT NOT NULL,
            company_name TEXT NOT NULL,
            title TEXT NOT NULL,
            location TEXT,
            work_model TEXT,
            employment_type TEXT,
            salary TEXT,
            description TEXT,
            requirements TEXT,
            posted_at TEXT,
            first_discovered_at DOUBLE PRECISION NOT NULL,
            last_checked_at DOUBLE PRECISION NOT NULL,
            source_url TEXT NOT NULL,
            apply_url TEXT,
            confidence_score DOUBLE PRECISION,
            source_evidence TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            content_fingerprint TEXT,
            canonical_json TEXT,
            detail_status TEXT NOT NULL DEFAULT 'hydrated',
            detail_last_hydrated_at DOUBLE PRECISION,
            detail_retry_count INTEGER NOT NULL DEFAULT 0,
            detail_next_retry_at DOUBLE PRECISION,
            detail_last_error TEXT,
            widget_location_signature TEXT,
            listing_item_hash TEXT,
            missing_confirmation_count INTEGER NOT NULL DEFAULT 0,
            missing_first_seen_at DOUBLE PRECISION,
            title_search_vector tsvector GENERATED ALWAYS AS (
                to_tsvector(
                    'simple',
                    coalesce(title, '') || ' ' ||
                    coalesce(company_name, '') || ' ' ||
                    replace(coalesce(title, ''), '-', '') || ' ' ||
                    replace(coalesce(company_name, ''), '-', '')
                )
            ) STORED
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_monitored_jobs_board ON monitored_jobs(board_id, status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_monitored_jobs_provider ON monitored_jobs(ats_provider, status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_monitored_jobs_status ON monitored_jobs(status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_monitored_jobs_dates ON monitored_jobs(status, first_discovered_at DESC)"
    )
    has_title_vec = conn.execute(
        """
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'monitored_jobs'
          AND column_name = 'title_search_vector'
        LIMIT 1
        """
    ).fetchone()
    if has_title_vec:
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_monitored_jobs_title_search_vec "
            "ON monitored_jobs USING GIN (title_search_vector) WHERE status = 'active'"
        )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS monitor_leases (
            lease_name TEXT PRIMARY KEY,
            holder_id TEXT NOT NULL,
            acquired_at DOUBLE PRECISION NOT NULL,
            expires_at DOUBLE PRECISION NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS registry_meta (
            key TEXT PRIMARY KEY,
            value INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO registry_meta (key, value) VALUES ('store_version', 1) ON CONFLICT (key) DO NOTHING"
    )
    if monitorable_providers:
        placeholders = ",".join("?" for _ in monitorable_providers)
        conn.execute(
            f"""
            UPDATE company_boards
            SET monitoring_capability = 'supported',
                next_scheduled_check = COALESCE(next_scheduled_check, 0.0)
            WHERE ats_provider IN ({placeholders})
              AND monitoring_capability IN ('unsupported', 'provisional')
            """,
            tuple(sorted(monitorable_providers)),
        )
    conn.commit()
