"""PostgreSQL batch upserts for ``monitored_jobs`` and ``company_boards``."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from src.ats.ats_url_parser import is_valid_board_slug
from src.core.exceptions import SafetyError
from src.core.models import JobListing
from src.extraction.field_normalizer import humanize_slug
from src.storage.db_conn import DB_ERRORS
from src.storage.registry_schema import BoardCandidateInput, extract_monitored_job_fields

_MONITORED_JOB_COLS = (
    "job_id, board_id, ats_provider, company_slug, company_name, "
    "title, location, work_model, employment_type, salary, "
    "description, requirements, posted_at, first_discovered_at, "
    "last_checked_at, source_url, apply_url, confidence_score, "
    "source_evidence, status, content_fingerprint, canonical_json, "
    "category, seniority, "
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
    "category = COALESCE(excluded.category, monitored_jobs.category), "
    "seniority = COALESCE(excluded.seniority, monitored_jobs.seniority), "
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

_PRESERVED_NON_ACTIVE_STATUSES: frozenset[str] = frozenset(
    {"blocked", "flagged_review", "flagged_confirmed", "rejected"}
)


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
    category: str | None = None
    seniority: str | None = None
    work_model: str | None = None
    salary_str: str | None = None
    title: str | None = None
    location: str | None = None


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
    if fields.get("category") != existing.category or fields.get("seniority") != existing.seniority:
        return False
    if fields.get("work_model") != existing.work_model or fields.get("salary_str") != existing.salary_str:
        return False
    if fields.get("title") != existing.title or fields.get("location") != existing.location:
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
    """Execute one transactional PostgreSQL batch upsert and bump ``store_version``."""
    from src.storage.eligibility_llm_store import merge_cached_into_jobs

    merge_cached_into_jobs(conn, deduped_jobs)
    job_ids = list(deduped_jobs.keys())
    existing_rows: dict[str, _ExistingMonitoredRow] = {}
    for start in range(0, len(job_ids), 200):
        chunk = job_ids[start : start + 200]
        placeholders = ",".join("?" for _ in chunk)
        select_sql = (
            "SELECT job_id, first_discovered_at, last_checked_at, "
            "status, missing_confirmation_count, board_id, posted_at, "
            "detail_status, detail_last_hydrated_at, detail_retry_count, "
            "detail_next_retry_at, detail_last_error, "
            "widget_location_signature, listing_item_hash, "
            "CASE WHEN canonical_json IS NULL THEN NULL ELSE md5(canonical_json) END, "
            "CASE WHEN description IS NULL THEN NULL ELSE md5(description) END, "
            "CASE WHEN requirements IS NULL THEN NULL ELSE md5(requirements) END, "
            "category, seniority, work_model, salary, title, location "
            f"FROM monitored_jobs WHERE job_id IN ({placeholders})"
        )
        for row in conn.execute(select_sql, tuple(chunk)).fetchall():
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
                canonical_json_md5=str(row[14]) if row[14] is not None else None,
                desc_md5=str(row[15]) if row[15] is not None else None,
                req_md5=str(row[16]) if row[16] is not None else None,
                category=str(row[17]) if row[17] is not None else None,
                seniority=str(row[18]) if row[18] is not None else None,
                work_model=str(row[19]) if row[19] is not None else None,
                salary_str=str(row[20]) if row[20] is not None else None,
                title=str(row[21]) if row[21] is not None else None,
                location=str(row[22]) if row[22] is not None else None,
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
            f["category"],
            f["seniority"],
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
        if batch_rows:
            conn.execute_values(
                f"INSERT INTO monitored_jobs ({_MONITORED_JOB_COLS}) VALUES %s ON CONFLICT(job_id) DO UPDATE SET {update_clause}",
                batch_rows,
            )

    if touch_checked_rows:
        conn.execute_values(
            "UPDATE monitored_jobs AS m "
            "SET last_checked_at = v.ts::double precision "
            "FROM (VALUES %s) AS v(ts, jid) "
            "WHERE m.job_id = v.jid",
            touch_checked_rows,
        )

    if content_mutated:
        conn.execute("UPDATE registry_meta SET value = value + 1 WHERE key = 'store_version'")
        from src.extraction.ghost_detector import record_job_repost_fingerprints
        from src.storage.companies_store import upsert_companies_from_jobs

        record_job_repost_fingerprints(conn, deduped_jobs.values(), now=now, use_savepoint=True)
        upsert_companies_from_jobs(conn, deduped_jobs.values(), now=now, use_savepoint=True)

        try:
            conn.execute("SAVEPOINT short_links_upsert")
            from src.api.seo_pages import ensure_short_link_table, job_short_id, slugify

            ensure_short_link_table(conn, commit=False)
            short_rows = [
                (
                    job_short_id(sl_jid),
                    sl_jid,
                    slugify(sl_job.company_slug or sl_job.company, "company"),
                    slugify(sl_job.title, "role"),
                    now,
                )
                for sl_jid, sl_job in deduped_jobs.items()
            ]
            conn.execute_values(
                "INSERT INTO job_short_links (short_id, job_id, company_slug, title_slug, updated_at) "
                "VALUES %s "
                "ON CONFLICT(short_id) DO UPDATE SET "
                "company_slug = excluded.company_slug, title_slug = excluded.title_slug, updated_at = excluded.updated_at",
                short_rows,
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
                pub_rows = [(pub_jid, "published", "fast", 2, 0, now) for pub_jid in deterministic_published_ids]
                conn.execute_values(
                    "INSERT INTO enrichment_job_states "
                    "(job_id, state, lane, priority_tier, attempts, updated_at) "
                    "VALUES %s "
                    "ON CONFLICT(job_id) DO UPDATE SET state = 'published', updated_at = excluded.updated_at "
                    "WHERE enrichment_job_states.state NOT IN ('dead_letter')",
                    pub_rows,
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
    default_name = humanize_slug(existing.board_token)
    if incoming.company_name and (not existing.company_name or existing.company_name == default_name):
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
    if incoming.verified_active_job_count is not None and (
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
    """Validate, dedupe, bound, and batch-upsert discovered ``company_boards`` in PostgreSQL."""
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
        elif len(deduped) < cap:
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
        # Keep next_check immediate so newly registered verified boards get their listings ingested right away.
        next_check = ts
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

    conn.execute_values(
        f"INSERT INTO company_boards ({_COMPANY_BOARD_BATCH_COLS}) VALUES %s "
        f"ON CONFLICT(ats_provider, board_token) DO UPDATE SET {_COMPANY_BOARD_BATCH_UPDATE}",
        rows,
    )
    conn.commit()
    return len(rows)
