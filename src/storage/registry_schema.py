"""PostgreSQL DDL and shared batch-upsert helpers for CompanyBoardRegistry."""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from src.ats.ats_url_parser import is_valid_board_slug
from src.core.exceptions import SafetyError
from src.core.models import JobListing
from src.extraction.field_normalizer import humanize_slug
from src.storage.db_conn import DB_ERRORS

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


def serialize_slim_canonical_json(job: JobListing) -> str:
    """Serialize non-column JobListing metadata without duplicating description, requirements, or field_evidence."""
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
    """Reconstruct a full JobListing from slim (or legacy full) canonical_json + dedicated SQL columns."""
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


@dataclass
class BoardCandidateInput:
    """Candidate employer ATS board discovered during a search or scraper run."""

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

_MONITORED_JOB_COLS = (
    "job_id, board_id, ats_provider, company_slug, company_name, "
    "title, location, work_model, employment_type, salary, "
    "description, requirements, posted_at, first_discovered_at, "
    "last_checked_at, source_url, apply_url, confidence_score, "
    "source_evidence, status, content_fingerprint, canonical_json, "
    "detail_status, detail_last_hydrated_at, detail_retry_count, "
    "detail_next_retry_at, detail_last_error, widget_location_signature, "
    "listing_item_hash, missing_confirmation_count, missing_first_seen_at"
)

_COMMON_UPSERT_SET = (
    "board_id = COALESCE(excluded.board_id, monitored_jobs.board_id), "
    "ats_provider = excluded.ats_provider, "
    "company_slug = excluded.company_slug, "
    "company_name = excluded.company_name, "
    "title = excluded.title, "
    "location = excluded.location, "
    "work_model = excluded.work_model, "
    "employment_type = excluded.employment_type, "
    "salary = excluded.salary, "
    "description = excluded.description, "
    "requirements = excluded.requirements, "
    "posted_at = COALESCE(excluded.posted_at, monitored_jobs.posted_at), "
    "last_checked_at = excluded.last_checked_at, "
    "source_url = excluded.source_url, "
    "apply_url = excluded.apply_url, "
    "confidence_score = excluded.confidence_score, "
    "source_evidence = excluded.source_evidence, "
    "status = CASE WHEN monitored_jobs.status IN ('blocked', 'flagged_review', 'flagged_confirmed', 'rejected') THEN monitored_jobs.status ELSE excluded.status END, "
    "content_fingerprint = COALESCE(excluded.content_fingerprint, monitored_jobs.content_fingerprint), "
    "canonical_json = excluded.canonical_json, "
    "missing_confirmation_count = 0, "
    "missing_first_seen_at = NULL"
)

_DETAIL_UPSERT_SET = (
    f"{_COMMON_UPSERT_SET}, "
    "detail_status = excluded.detail_status, "
    "detail_last_hydrated_at = COALESCE(excluded.detail_last_hydrated_at, monitored_jobs.detail_last_hydrated_at), "
    "detail_retry_count = excluded.detail_retry_count, "
    "detail_next_retry_at = excluded.detail_next_retry_at, "
    "detail_last_error = excluded.detail_last_error, "
    "widget_location_signature = COALESCE(excluded.widget_location_signature, monitored_jobs.widget_location_signature), "
    "listing_item_hash = COALESCE(excluded.listing_item_hash, monitored_jobs.listing_item_hash)"
)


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


def _optional_text_md5(value: str | None) -> str | None:
    if value is None:
        return None
    return hashlib.md5(value.encode("utf-8")).hexdigest()  # noqa: S324


@dataclass(frozen=True)
class _ExistingMonitoredRow:
    first_discovered_at: float
    last_checked_at: float
    status: str
    missing_confirmation_count: int
    board_id: int | None
    posted_at: str | None
    detail_status: str | None
    detail_last_hydrated_at: float | None
    detail_retry_count: int
    detail_next_retry_at: float | None
    detail_last_error: str | None
    widget_location_signature: str | None
    listing_item_hash: str | None
    canonical_json_md5: str | None
    desc_md5: str | None
    req_md5: str | None


_PRESERVED_NON_ACTIVE_STATUSES: frozenset[str] = frozenset({
    "blocked",
    "flagged_review",
    "flagged_confirmed",
    "rejected",
})


def _is_monitored_row_unchanged(
    existing: _ExistingMonitoredRow,
    fields: dict[str, Any],
    *,
    board_id: int | None,
    ds: Any | None,
) -> bool:
    if (
        existing.status != "active" and existing.status not in _PRESERVED_NON_ACTIVE_STATUSES
    ) or existing.missing_confirmation_count != 0:
        return False
    effective_board_id = board_id if board_id is not None else existing.board_id
    if effective_board_id != existing.board_id:
        return False
    effective_posted_at = (
        fields["posted_at_iso"] if fields["posted_at_iso"] is not None else existing.posted_at
    )
    if effective_posted_at != existing.posted_at:
        return False
    if _optional_text_md5(fields["canonical_json"]) != existing.canonical_json_md5:
        return False
    if _optional_text_md5(fields["desc"]) != existing.desc_md5:
        return False
    if _optional_text_md5(fields["reqs_str"]) != existing.req_md5:
        return False
    if ds is not None:
        eff_hydrated = (
            ds.detail_last_hydrated_at
            if ds.detail_last_hydrated_at is not None
            else existing.detail_last_hydrated_at
        )
        eff_widget_sig = (
            ds.widget_location_signature
            if ds.widget_location_signature is not None
            else existing.widget_location_signature
        )
        eff_item_hash = (
            ds.listing_item_hash
            if ds.listing_item_hash is not None
            else existing.listing_item_hash
        )
        if (
            ds.detail_status != existing.detail_status
            or eff_hydrated != existing.detail_last_hydrated_at
            or int(ds.detail_retry_count) != existing.detail_retry_count
            or ds.detail_next_retry_at != existing.detail_next_retry_at
            or ds.detail_last_error != existing.detail_last_error
            or eff_widget_sig != existing.widget_location_signature
            or eff_item_hash != existing.listing_item_hash
        ):
            return False
    return True


def execute_monitored_jobs_batch_upsert(
    conn: Any,
    deduped_jobs: dict[str, JobListing],
    *,
    board_id: int | None,
    content_fingerprint: str | None,
    refreshed_job_ids: set[str] | None,
    detail_states: dict[str, Any] | None,
    now: float,
) -> int:
    """Execute one transactional batch upsert against SQLite or PostgreSQL and bump ``store_version``."""
    is_pg = getattr(conn, "is_postgres", False)
    # Re-apply cached Gemini eligibility answers so re-polls neither undo them nor churn canonical_json.
    from src.storage.eligibility_llm_store import merge_cached_into_jobs

    merge_cached_into_jobs(conn, deduped_jobs)
    job_ids = list(deduped_jobs.keys())
    existing_rows: dict[str, _ExistingMonitoredRow] = {}
    for start in range(0, len(job_ids), 200):
        chunk = job_ids[start : start + 200]
        placeholders = ",".join("?" for _ in chunk)
        if is_pg:
            select_sql = (
                "SELECT job_id, first_discovered_at, last_checked_at, "
                "status, missing_confirmation_count, board_id, posted_at, "
                "detail_status, detail_last_hydrated_at, detail_retry_count, "
                "detail_next_retry_at, detail_last_error, "
                "widget_location_signature, listing_item_hash, "
                "CASE WHEN canonical_json IS NULL THEN NULL ELSE md5(canonical_json) END, "
                "CASE WHEN description IS NULL THEN NULL ELSE md5(description) END, "
                "CASE WHEN requirements IS NULL THEN NULL ELSE md5(requirements) END "
                f"FROM monitored_jobs WHERE job_id IN ({placeholders})"
            )
        else:
            select_sql = (
                "SELECT job_id, first_discovered_at, last_checked_at, "
                "status, missing_confirmation_count, board_id, posted_at, "
                "detail_status, detail_last_hydrated_at, detail_retry_count, "
                "detail_next_retry_at, detail_last_error, "
                "widget_location_signature, listing_item_hash, "
                "canonical_json, description, requirements "
                f"FROM monitored_jobs WHERE job_id IN ({placeholders})"
            )
        for row in conn.execute(select_sql, tuple(chunk)).fetchall():
            cj_md5 = row[14] if is_pg else _optional_text_md5(row[14])
            desc_md5 = row[15] if is_pg else _optional_text_md5(row[15])
            req_md5 = row[16] if is_pg else _optional_text_md5(row[16])
            existing_rows[str(row[0])] = _ExistingMonitoredRow(
                first_discovered_at=float(row[1]) if row[1] is not None else now,
                last_checked_at=float(row[2]) if row[2] is not None else 0.0,
                status=str(row[3] or "active"),
                missing_confirmation_count=int(row[4] or 0),
                board_id=int(row[5]) if row[5] is not None else None,
                posted_at=str(row[6]) if row[6] is not None else None,
                detail_status=str(row[7]) if row[7] is not None else None,
                detail_last_hydrated_at=float(row[8]) if row[8] is not None else None,
                detail_retry_count=int(row[9] or 0),
                detail_next_retry_at=float(row[10]) if row[10] is not None else None,
                detail_last_error=str(row[11]) if row[11] is not None else None,
                widget_location_signature=str(row[12]) if row[12] is not None else None,
                listing_item_hash=str(row[13]) if row[13] is not None else None,
                canonical_json_md5=str(cj_md5) if cj_md5 is not None else None,
                desc_md5=str(desc_md5) if desc_md5 is not None else None,
                req_md5=str(req_md5) if req_md5 is not None else None,
            )

    from src.storage.companies_store import get_blocked_company_slugs, normalize_company_slug

    blocked_slugs = get_blocked_company_slugs(conn)
    rows_with_detail: list[tuple[Any, ...]] = []
    rows_without_detail: list[tuple[Any, ...]] = []
    touch_checked_rows: list[tuple[float, str]] = []
    deterministic_published_ids: list[str] = []

    for job_id, job in deduped_jobs.items():
        f = extract_monitored_job_fields(job)
        preserve = refreshed_job_ids is not None and job_id not in refreshed_job_ids
        existing = existing_rows.get(job_id)
        ds = detail_states.get(job_id) if detail_states is not None else None
        norm_slug = normalize_company_slug(f["company_slug"] or f["company_name"])
        norm_name = normalize_company_slug(f["company_name"])
        is_blocked_co = bool(
            (norm_slug and norm_slug in blocked_slugs)
            or (norm_name and norm_name in blocked_slugs)
        )
        row_status = "blocked" if is_blocked_co else "active"
        if existing is not None:
            first_ts = existing.first_discovered_at
            checked_ts = existing.last_checked_at if preserve else now
            if existing.status in _PRESERVED_NON_ACTIVE_STATUSES:
                row_status = existing.status
            if _is_monitored_row_unchanged(existing, f, board_id=board_id, ds=ds) and existing.status == row_status:
                if checked_ts != existing.last_checked_at:
                    touch_checked_rows.append((checked_ts, job_id))
                continue
        else:
            first_ts = now
            checked_ts = 0.0 if preserve else now

        # Track deterministically classified full-description ATS jobs so enabling
        # enforce_hard_publish_gate never black-holes clean ATS listings.
        elig_cls = getattr(job.eligibility, "classification", None) if job.eligibility else None
        if (
            row_status == "active"
            and elig_cls not in (None, "", "unknown")
            and f["desc"]
            and len(f["desc"].strip()) >= 120
            and f["company_name"]
            and f["company_name"].strip().lower() not in ("unknown", "unknown company", "confidential")
        ):
            deterministic_published_ids.append(job_id)

        base_tuple = (
            f["job_id"],
            board_id,
            f["provider"],
            f["company_slug"],
            f["company_name"],
            f["title"],
            f["location"],
            f["work_model"],
            f["emp_type"],
            f["salary_str"],
            f["desc"],
            f["reqs_str"],
            f["posted_at_iso"],
            first_ts,
            checked_ts,
            f["source_url"],
            f["apply_url"],
            f["confidence"],
            f["evidence_str"],
            row_status,
            content_fingerprint,
            f["canonical_json"],
        )
        if ds is not None:
            rows_with_detail.append(
                base_tuple
                + (
                    ds.detail_status,
                    ds.detail_last_hydrated_at,
                    int(ds.detail_retry_count),
                    ds.detail_next_retry_at,
                    ds.detail_last_error,
                    ds.widget_location_signature,
                    ds.listing_item_hash,
                    0,
                    None,
                )
            )
        else:
            rows_without_detail.append(
                base_tuple + ("hydrated", now, 0, None, None, None, None, 0, None)
            )

    content_mutated = bool(rows_with_detail or rows_without_detail)
    for batch_rows, update_clause in (
        (rows_with_detail, _DETAIL_UPSERT_SET),
        (rows_without_detail, _COMMON_UPSERT_SET),
    ):
        if not batch_rows:
            continue
        if is_pg:
            conn.execute_values(
                f"INSERT INTO monitored_jobs ({_MONITORED_JOB_COLS}) VALUES %s ON CONFLICT(job_id) DO UPDATE SET {update_clause}",
                batch_rows,
            )
        else:
            q_marks = ", ".join("?" for _ in range(31))
            conn.executemany(
                f"INSERT INTO monitored_jobs ({_MONITORED_JOB_COLS}) VALUES ({q_marks}) ON CONFLICT(job_id) DO UPDATE SET {update_clause}",
                batch_rows,
            )

    if touch_checked_rows:
        if is_pg:
            conn.execute_values(
                "UPDATE monitored_jobs AS m "
                "SET last_checked_at = v.ts::double precision "
                "FROM (VALUES %s) AS v(ts, jid) "
                "WHERE m.job_id = v.jid",
                touch_checked_rows,
            )
        else:
            conn.executemany(
                "UPDATE monitored_jobs SET last_checked_at = ? WHERE job_id = ?",
                touch_checked_rows,
            )

    if content_mutated:
        conn.execute("UPDATE registry_meta SET value = value + 1 WHERE key = 'store_version'")
    if content_mutated:
        from src.extraction.ghost_detector import record_job_repost_fingerprints
        from src.storage.companies_store import upsert_companies_from_jobs

        record_job_repost_fingerprints(conn, deduped_jobs.values(), now=now, use_savepoint=True)
        upsert_companies_from_jobs(conn, deduped_jobs.values(), now=now, use_savepoint=True)
        # Keep job_short_links populated at ingest time so /jobs/* lookups never scan monitored_jobs.
        try:
            conn.execute("SAVEPOINT short_links_upsert")
            from src.api.seo_pages import ensure_short_link_table, job_short_id, slugify

            ensure_short_link_table(conn, commit=False)
            for sl_jid, sl_job in deduped_jobs.items():
                conn.execute(
                    "INSERT INTO job_short_links (short_id, job_id, company_slug, title_slug, updated_at) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(short_id) DO UPDATE SET "
                    "company_slug = excluded.company_slug, title_slug = excluded.title_slug, updated_at = excluded.updated_at",
                    (
                        job_short_id(sl_jid),
                        sl_jid,
                        slugify(sl_job.company_slug or sl_job.company, "company"),
                        slugify(sl_job.title, "role"),
                        now,
                    ),
                )
            conn.execute("RELEASE SAVEPOINT short_links_upsert")
        except SafetyError:
            raise
        except DB_ERRORS:
            try:
                conn.execute("ROLLBACK TO SAVEPOINT short_links_upsert")
                conn.execute("RELEASE SAVEPOINT short_links_upsert")
            except SafetyError:
                raise
            except DB_ERRORS:
                pass
        if deterministic_published_ids:
            try:
                conn.execute("SAVEPOINT det_publish_states")
                from src.storage.eligibility_state_machine import ensure_state_tables

                ensure_state_tables(conn, commit=False)
                for pub_jid in deterministic_published_ids:
                    conn.execute(
                        "INSERT INTO enrichment_job_states "
                        "(job_id, state, lane, priority_tier, attempts, updated_at) "
                        "VALUES (?, 'published', 'fast', 2, 0, ?) "
                        "ON CONFLICT(job_id) DO UPDATE SET state = 'published', updated_at = excluded.updated_at "
                        "WHERE enrichment_job_states.state NOT IN ('dead_letter')",
                        (pub_jid, now),
                    )
                conn.execute("RELEASE SAVEPOINT det_publish_states")
            except SafetyError:
                raise
            except DB_ERRORS:
                try:
                    conn.execute("ROLLBACK TO SAVEPOINT det_publish_states")
                    conn.execute("RELEASE SAVEPOINT det_publish_states")
                except SafetyError:
                    raise
                except DB_ERRORS:
                    pass
    if content_mutated or touch_checked_rows:
        conn.commit()
    return len(deduped_jobs)


_COMPANY_BOARD_BATCH_COLS = (
    "company_name, company_slug, ats_provider, board_token, board_url, "
    "discovery_source, source_posting_url, first_discovered_at, last_discovered_at, "
    "verification_status, monitoring_capability, last_successful_check, next_scheduled_check, "
    "failure_count, polling_priority, active_job_count, company_logo_url, "
    "company_logo_source, company_logo_verified, company_logo_updated_at"
)

_COMPANY_BOARD_BATCH_UPDATE = (
    "last_discovered_at = excluded.last_discovered_at, "
    "company_name = CASE "
    "    WHEN company_boards.company_name = '' "
    "      OR LOWER(REPLACE(company_boards.company_name, '-', ' ')) = LOWER(REPLACE(excluded.company_slug, '-', ' ')) "
    "        THEN excluded.company_name "
    "    ELSE company_boards.company_name "
    "END, "
    "source_posting_url = COALESCE(company_boards.source_posting_url, excluded.source_posting_url), "
    "monitoring_capability = CASE "
    "    WHEN excluded.verification_status = 'verified' THEN 'supported' "
    "    WHEN company_boards.monitoring_capability = 'unsupported' AND excluded.monitoring_capability = 'supported' "
    "        THEN 'supported' "
    "    ELSE company_boards.monitoring_capability "
    "END, "
    "verification_status = CASE "
    "    WHEN excluded.verification_status = 'verified' THEN 'verified' "
    "    ELSE company_boards.verification_status "
    "END, "
    "last_successful_check = COALESCE(excluded.last_successful_check, company_boards.last_successful_check), "
    "next_scheduled_check = CASE "
    "    WHEN excluded.verification_status = 'verified' THEN excluded.next_scheduled_check "
    "    ELSE company_boards.next_scheduled_check "
    "END, "
    "failure_count = CASE "
    "    WHEN excluded.verification_status = 'verified' THEN 0 "
    "    ELSE company_boards.failure_count "
    "END, "
    "active_job_count = CASE "
    "    WHEN excluded.verification_status = 'verified' THEN excluded.active_job_count "
    "    ELSE company_boards.active_job_count "
    "END, "
    "company_logo_url = CASE "
    "    WHEN company_boards.company_logo_verified = 1 AND excluded.company_logo_verified = 0 "
    "        THEN company_boards.company_logo_url "
    "    ELSE COALESCE(excluded.company_logo_url, company_boards.company_logo_url) "
    "END, "
    "company_logo_source = CASE "
    "    WHEN company_boards.company_logo_verified = 1 AND excluded.company_logo_verified = 0 "
    "        THEN company_boards.company_logo_source "
    "    WHEN excluded.company_logo_url IS NOT NULL THEN excluded.company_logo_source "
    "    ELSE company_boards.company_logo_source "
    "END, "
    "company_logo_verified = CASE "
    "    WHEN company_boards.company_logo_verified = 1 AND excluded.company_logo_verified = 0 THEN 1 "
    "    WHEN excluded.company_logo_url IS NOT NULL THEN excluded.company_logo_verified "
    "    ELSE company_boards.company_logo_verified "
    "END, "
    "company_logo_updated_at = CASE "
    "    WHEN company_boards.company_logo_verified = 1 AND excluded.company_logo_verified = 0 "
    "        THEN company_boards.company_logo_updated_at "
    "    WHEN excluded.company_logo_url IS NOT NULL THEN excluded.company_logo_updated_at "
    "    ELSE company_boards.company_logo_updated_at "
    "END"
)


def _merge_board_candidate(existing: BoardCandidateInput, incoming: BoardCandidateInput) -> None:
    """Merge duplicate in-memory candidate attributes for the same ``(provider, token)``."""
    default_name = humanize_slug(existing.board_token)
    if (
        incoming.company_name
        and (not existing.company_name or existing.company_name == default_name)
    ):
        existing.company_name = incoming.company_name
    if not existing.source_url and incoming.source_url:
        existing.source_url = incoming.source_url
    if not existing.board_url and incoming.board_url:
        existing.board_url = incoming.board_url
    if incoming.company_logo_url and (
        not existing.company_logo_url
        or (not existing.company_logo_verified and incoming.company_logo_verified)
    ):
        existing.company_logo_url = incoming.company_logo_url
        existing.company_logo_source = incoming.company_logo_source
        existing.company_logo_verified = incoming.company_logo_verified
    if incoming.verified_active_job_count is not None:
        if (
            existing.verified_active_job_count is None
            or incoming.verified_active_job_count > existing.verified_active_job_count
        ):
            existing.verified_active_job_count = incoming.verified_active_job_count


def execute_company_boards_batch_upsert(
    conn: Any,
    candidates: Sequence[BoardCandidateInput | dict[str, Any]],
    *,
    monitorable_providers: frozenset[str],
    provisional_providers: frozenset[str],
    board_url_builder: Callable[[str, str], str | None],
    board_interval_seconds: int = 1800,
    now: float | None = None,
    max_per_request: int = 25,
) -> int:
    """
    Validate slugs, dedupe in memory, enforce *max_per_request*, and execute one batched
    ``company_boards`` upsert against SQLite or PostgreSQL.
    """
    cap = max(0, int(max_per_request))
    if not candidates or cap == 0:
        return 0

    deduped: dict[tuple[str, str], BoardCandidateInput] = {}
    for item in candidates:
        cand = item if isinstance(item, BoardCandidateInput) else BoardCandidateInput(**item)
        if not cand.ats_provider or not cand.board_token:
            continue
        clean_provider = cand.ats_provider.strip().lower()
        clean_token = cand.board_token.strip().lower()
        if not is_valid_board_slug(clean_provider, clean_token):
            continue

        explicit_board_url = (
            cand.board_url.strip()
            if isinstance(cand.board_url, str) and cand.board_url.strip().startswith("https://")
            else None
        )
        resolved_board_url = explicit_board_url or board_url_builder(clean_provider, clean_token)
        if not resolved_board_url:
            continue

        clean_logo_url = (
            cand.company_logo_url.strip()
            if isinstance(cand.company_logo_url, str) and cand.company_logo_url.strip()
            else None
        )
        normalized = BoardCandidateInput(
            ats_provider=clean_provider,
            board_token=clean_token,
            company_name=(
                cand.company_name.strip()
                if isinstance(cand.company_name, str) and cand.company_name.strip()
                else humanize_slug(clean_token)
            ),
            source_url=(
                cand.source_url.strip()
                if isinstance(cand.source_url, str) and cand.source_url.strip()
                else None
            ),
            board_url=resolved_board_url,
            discovery_source=(cand.discovery_source or "search").strip() or "search",
            company_logo_url=clean_logo_url,
            company_logo_source=cand.company_logo_source if clean_logo_url else None,
            company_logo_verified=bool(cand.company_logo_verified) if clean_logo_url else False,
            verified_active_job_count=(
                int(cand.verified_active_job_count)
                if cand.verified_active_job_count is not None
                else None
            ),
        )
        key = (clean_provider, clean_token)
        if key in deduped:
            _merge_board_candidate(deduped[key], normalized)
        else:
            if len(deduped) >= cap:
                continue
            deduped[key] = normalized

    if not deduped:
        return 0

    ts = time.time() if now is None else float(now)
    rows: list[tuple[Any, ...]] = []
    for cand in deduped.values():
        if cand.ats_provider in monitorable_providers or cand.verified_active_job_count is not None:
            monitoring_capability = "supported"
        elif cand.ats_provider in provisional_providers:
            monitoring_capability = "provisional"
        else:
            monitoring_capability = "unsupported"

        is_verified = cand.verified_active_job_count is not None
        ver_status = "verified" if is_verified else "candidate"
        last_check = ts if is_verified else None
        next_check = (ts + max(300, int(board_interval_seconds))) if is_verified else ts
        active_cnt = int(cand.verified_active_job_count or 0)

        rows.append(
            (
                cand.company_name or humanize_slug(cand.board_token),
                cand.board_token,
                cand.ats_provider,
                cand.board_token,
                cand.board_url,
                cand.discovery_source,
                cand.source_url,
                ts,
                ts,
                ver_status,
                monitoring_capability,
                last_check,
                next_check,
                0,
                1,
                active_cnt,
                cand.company_logo_url,
                cand.company_logo_source,
                1 if cand.company_logo_verified else 0,
                ts if cand.company_logo_url else None,
            )
        )

    if getattr(conn, "is_postgres", False):
        conn.execute_values(
            f"INSERT INTO company_boards ({_COMPANY_BOARD_BATCH_COLS}) VALUES %s "
            f"ON CONFLICT(ats_provider, board_token) DO UPDATE SET {_COMPANY_BOARD_BATCH_UPDATE}",
            rows,
        )
    else:
        q_marks = ", ".join("?" for _ in range(20))
        conn.executemany(
            f"INSERT INTO company_boards ({_COMPANY_BOARD_BATCH_COLS}) VALUES ({q_marks}) "
            f"ON CONFLICT(ats_provider, board_token) DO UPDATE SET {_COMPANY_BOARD_BATCH_UPDATE}",
            rows,
        )
    conn.commit()
    return len(rows)


def _esc_fts_token(tok: str) -> str:
    return tok.replace('"', "").replace("*", "")


def _esc_pg_token(tok: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]", "", tok)


def _token_sql_variants(tok: str) -> list[str]:
    """Return surface variants for stemmed tokens (e.g. 'security' -> ['security', 'securities'])."""
    variants = [tok]
    if len(tok) > 3 and tok.endswith("y") and tok[-2] not in "aeiou":
        variants.append(tok[:-1] + "ies")
    return variants


def _related_role_pg_clauses(query: str) -> list[str]:
    """Return Postgres tsquery clauses mirroring Tier 2d title-only specialization clusters."""
    norm = re.sub(r"[^\w\s]", " ", query.lower()).strip()
    norm = re.sub(r"\s+", " ", norm)
    if not norm:
        return []

    def _has_phrase(phrase: str) -> bool:
        return bool(re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", norm))

    clauses: list[str] = []
    if any(_has_phrase(q) for q in ("full stack", "fullstack", "software", "web developer", "developer")):
        clauses.extend([
            "frontend:*",
            "(front:* & end:*)",
            "backend:*",
            "(back:* & end:*)",
            "developer:*",
            "android:*",
            "ios:*",
            "(platform:* & engineer:*)",
            "(systems:* & engineer:*)",
        ])
    if any(_has_phrase(q) for q in ("machine learning", "ml", "ai", "artificial intelligence")):
        clauses.extend([
            "(computer:* & vision:*)",
            "nlp:*",
            "(data:* & scientist:*)",
            "(deep:* & learning:*)",
            "(ai:* & engineer:*)",
            "(ai:* & systems:*)",
            "(machine:* & learning:*)",
        ])
    if any(
        _has_phrase(q)
        for q in ("devops", "sre", "site reliability", "infrastructure", "platform engineer", "cloud engineer")
    ):
        clauses.extend([
            "devops:*",
            "sre:*",
            "(site:* & reliability:*)",
            "infrastructure:*",
            "(platform:* & engineer:*)",
            "(cloud:* & engineer:*)",
            "kubernetes:*",
        ])
    return list(dict.fromkeys(clauses))


def build_monitored_search_plan(
    query: str,
    query_units: list[tuple[str, tuple[str, ...]]],
    *,
    relevance_active: bool,
    like_op: str,
) -> dict[str, Any]:
    """Build SQL ordering, FTS5/GIN queries, LIKE fallback clauses, and title-compound clauses."""
    clean_words = (
        []
        if relevance_active
        else [
            w for w in re.sub(r"[^\w\s-]", " ", query).split()
            if len(w) > 1 and not w.isdigit()
        ]
    )

    title_order_sql = "m.first_discovered_at DESC"
    title_order_params: list[Any] = []
    if relevance_active and query_units:
        score_terms: list[str] = []
        idx_u = 0
        while idx_u < len(query_units):
            collapsed, parts = query_units[idx_u]
            unit_pats: list[str] = []
            for base_tok in [collapsed] + [p for p in parts if len(p) > 1]:
                for var in _token_sql_variants(base_tok):
                    if var not in unit_pats:
                        unit_pats.append(var)
            if idx_u + 1 < len(query_units) and len(parts) == 1 and len(query_units[idx_u + 1][1]) == 1:
                joined = f"{collapsed}{query_units[idx_u + 1][0]}"
                for var in _token_sql_variants(joined):
                    if var not in unit_pats:
                        unit_pats.append(var)
            conds = []
            for pat_tok in unit_pats:
                conds.append(
                    f"REPLACE(REPLACE(m.title, '-', ''), ' ', '') {like_op} ? "
                    f"OR REPLACE(REPLACE(m.company_name, '-', ''), ' ', '') {like_op} ?"
                )
                pat = f"%{pat_tok}%"
                title_order_params.extend([pat, pat])
            score_terms.append(f"(CASE WHEN ({' OR '.join(conds)}) THEN 1 ELSE 0 END)")
            idx_u += 1
        if score_terms:
            title_order_sql = f"({' + '.join(score_terms)}) DESC, m.first_discovered_at DESC"

    def _pg_or_variants(tok: str) -> str:
        vars_pg = [_esc_pg_token(v) for v in _token_sql_variants(tok) if _esc_pg_token(v)]
        if not vars_pg:
            return ""
        if len(vars_pg) == 1:
            return f"{vars_pg[0]}:*"
        return "(" + " | ".join(f"{v}:*" for v in vars_pg) + ")"

    def _fts_or_variants(tok: str) -> str:
        vars_fts = [_esc_fts_token(v) for v in _token_sql_variants(tok) if _esc_fts_token(v)]
        if not vars_fts:
            return ""
        if len(vars_fts) == 1:
            return f'"{vars_fts[0]}"*'
        return "(" + " OR ".join(f'"{v}"*' for v in vars_fts) + ")"

    pg_tsquery = ""
    pg_or_tsquery = ""
    fts_query_str = ""
    fts_or_query_str = ""
    if relevance_active and query_units:
        pg_clauses: list[str] = []
        pg_unit_clauses: list[str] = []
        fts_clauses: list[str] = []
        fts_unit_clauses: list[str] = []
        for u_collapsed, u_parts in query_units:
            u_c_pg = _pg_or_variants(u_collapsed)
            u_c_fts = _fts_or_variants(u_collapsed)
            if len(u_parts) > 1:
                u_p_pg = [_pg_or_variants(p) for p in u_parts if _pg_or_variants(p)]
                u_p_fts = [_fts_or_variants(p) for p in u_parts if _fts_or_variants(p)]
                if u_c_pg and len(u_p_pg) > 1:
                    pg_unit_clauses.append(f"({u_c_pg} | ({' & '.join(u_p_pg)}))")
                elif u_c_pg:
                    pg_unit_clauses.append(u_c_pg)
                if u_c_fts and len(u_p_fts) > 1:
                    fts_unit_clauses.append(f"({u_c_fts} OR ({' AND '.join(u_p_fts)}))")
                elif u_c_fts:
                    fts_unit_clauses.append(u_c_fts)
            elif u_c_pg or u_c_fts:
                if u_c_pg:
                    pg_unit_clauses.append(u_c_pg)
                if u_c_fts:
                    fts_unit_clauses.append(u_c_fts)
        if len(pg_unit_clauses) >= 2:
            related_clauses = _related_role_pg_clauses(query)
            combined_or = list(dict.fromkeys([*pg_unit_clauses, *related_clauses]))
            pg_or_tsquery = " | ".join(combined_or)
        if len(fts_unit_clauses) >= 2:
            related_fts = [
                c.replace(":*", "").replace(" & ", " AND ")
                for c in _related_role_pg_clauses(query)
            ]
            # Convert simple pg token form (`word`) to `"word"*` FTS5 prefix terms.
            formatted_fts: list[str] = []
            for expr in related_fts:
                if expr.startswith("(") and " AND " in expr:
                    inner = expr[1:-1].split(" AND ")
                    formatted_fts.append("(" + " AND ".join(f'"{t.strip()}"*' for t in inner) + ")")
                else:
                    formatted_fts.append(f'"{expr.strip()}"*')
            combined_fts_or = list(dict.fromkeys([*fts_unit_clauses, *formatted_fts]))
            fts_or_query_str = " OR ".join(combined_fts_or)

        idx_u = 0
        while idx_u < len(query_units):
            collapsed, parts = query_units[idx_u]
            c_pg, c_fts = _pg_or_variants(collapsed), _fts_or_variants(collapsed)
            if len(parts) > 1:
                p_pg = [_pg_or_variants(p) for p in parts if _pg_or_variants(p)]
                p_fts = [_fts_or_variants(p) for p in parts if _fts_or_variants(p)]
                if c_pg and len(p_pg) > 1:
                    pg_clauses.append(f"({c_pg} | ({' & '.join(p_pg)}))")
                elif c_pg:
                    pg_clauses.append(c_pg)
                if c_fts and len(p_fts) > 1:
                    fts_clauses.append(f"({c_fts} OR ({' AND '.join(p_fts)}))")
                elif c_fts:
                    fts_clauses.append(c_fts)
                idx_u += 1
            elif idx_u + 1 < len(query_units) and len(query_units[idx_u + 1][1]) == 1:
                nxt = query_units[idx_u + 1][0]
                n_pg, n_fts = _pg_or_variants(nxt), _fts_or_variants(nxt)
                j_pg, j_fts = _pg_or_variants(f"{collapsed}{nxt}"), _fts_or_variants(f"{collapsed}{nxt}")
                if c_pg and n_pg and j_pg:
                    pg_clauses.append(f"(({c_pg} & {n_pg}) | {j_pg})")
                elif c_pg:
                    pg_clauses.append(c_pg)
                if c_fts and n_fts and j_fts:
                    fts_clauses.append(f"(({c_fts} AND {n_fts}) OR {j_fts})")
                elif c_fts:
                    fts_clauses.append(c_fts)
                idx_u += 2 if (c_pg and n_pg and j_pg) or (c_fts and n_fts and j_fts) else 1
            else:
                if c_pg:
                    pg_clauses.append(c_pg)
                if c_fts:
                    fts_clauses.append(c_fts)
                idx_u += 1
        pg_tsquery = " & ".join(pg_clauses)
        fts_query_str = " AND ".join(fts_clauses)
    elif clean_words:
        pg_tokens = [tok for w in clean_words if (tok := _esc_pg_token(w))]
        pg_tsquery = " & ".join(f"{tok}:*" for tok in pg_tokens)
        fts_query_str = " AND ".join(f'"{_esc_fts_token(w)}"*' for w in clean_words)

    def _word_like(word: str) -> tuple[str, list[str]]:
        exprs: list[str] = []
        w_params: list[str] = []
        for var in _token_sql_variants(word):
            pat = f"%{var}%"
            exprs.append(f"(m.title {like_op} ? OR m.company_name {like_op} ? OR m.description {like_op} ?)")
            w_params.extend([pat, pat, pat])
        if len(exprs) == 1:
            return exprs[0], w_params
        return "(" + " OR ".join(exprs) + ")", w_params

    like_clauses: list[str] = []
    like_params: list[str] = []
    compound_clauses: list[str] = []
    compound_params: list[str] = []
    if relevance_active:
        idx_u = 0
        while idx_u < len(query_units):
            collapsed, parts = query_units[idx_u]
            comp_exprs: list[str] = []
            for var in _token_sql_variants(collapsed):
                c_pat = f"%{var}%"
                comp_exprs.append(
                    f"REPLACE(REPLACE(m.title, '-', ''), ' ', '') {like_op} ? "
                    f"OR REPLACE(REPLACE(m.company_name, '-', ''), ' ', '') {like_op} ?"
                )
                compound_params.extend([c_pat, c_pat])
            compound_clauses.append("(" + " OR ".join(comp_exprs) + ")")
            if len(parts) > 1:
                c_expr, c_p = _word_like(collapsed)
                p_exprs, p_params = [], []
                for part in parts:
                    pe, pp = _word_like(part)
                    p_exprs.append(pe)
                    p_params.extend(pp)
                like_clauses.append(f"({c_expr} OR ({' AND '.join(p_exprs)}))")
                like_params.extend(c_p + p_params)
                idx_u += 1
            elif idx_u + 1 < len(query_units) and len(query_units[idx_u + 1][1]) == 1:
                e1, p1 = _word_like(collapsed)
                e2, p2 = _word_like(query_units[idx_u + 1][0])
                ej, pj = _word_like(f"{collapsed}{query_units[idx_u + 1][0]}")
                like_clauses.append(f"(({e1} AND {e2}) OR {ej})")
                like_params.extend(p1 + p2 + pj)
                idx_u += 2
            else:
                e1, p1 = _word_like(collapsed)
                like_clauses.append(e1)
                like_params.extend(p1)
                idx_u += 1
    else:
        for w in clean_words:
            e1, p1 = _word_like(w)
            like_clauses.append(e1)
            like_params.extend(p1)

    return {
        "has_terms": bool(query_units) if relevance_active else bool(clean_words),
        "title_order_sql": title_order_sql,
        "title_order_params": title_order_params,
        "pg_tsquery": pg_tsquery,
        "pg_or_tsquery": pg_or_tsquery,
        "fts_query_str": fts_query_str,
        "fts_or_query_str": fts_or_query_str,
        "like_clauses": like_clauses,
        "like_params": like_params,
        "compound_clauses": compound_clauses,
        "compound_params": compound_params,
    }
