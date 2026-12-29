"""PostgreSQL registry of employer ATS boards, monitored jobs, and cross-worker leases."""

from __future__ import annotations

import random
import time
from collections.abc import Sequence
from contextlib import contextmanager
from typing import Any, Iterator

from loguru import logger

from src.ats.ats_url_parser import is_valid_board_slug
from src.core.exceptions import SafetyError
from src.core.models import JobListing
from src.core.settings import settings
from src.extraction.field_normalizer import humanize_slug
from src.monitoring.monitor_scheduler import select_fair_due_boards
from src.storage.board_models import (
    BOARD_SELECT_COLS,
    MONITORABLE_PROVIDERS,
    PROVISIONAL_PROVIDERS,
    CompanyBoard,
    MonitoredJobDetailState,
    MonitoredJobSummary,
    build_canonical_board_url,
    row_to_board,
)
from src.storage.db_conn import (
    DB_ERRORS,
    PostgresConnectionWrapper,
    managed_postgres_connection,
)
from src.storage.monitored_search import execute_monitored_jobs_search
from src.storage.registry_schema import (
    BoardCandidateInput,
    deserialize_monitored_job,
    ensure_postgres_registry_schema,
)
from src.storage.registry_upserts import (
    execute_company_boards_batch_upsert,
    execute_monitored_jobs_batch_upsert,
)

__all__ = [
    "BoardCandidateInput",
    "CompanyBoard",
    "CompanyBoardRegistry",
    "MONITORABLE_PROVIDERS",
    "MonitoredJobDetailState",
    "MonitoredJobSummary",
    "PROVISIONAL_PROVIDERS",
    "build_canonical_board_url",
    "company_board_registry",
    "evaluate_auto_discovery_guard",
]


def evaluate_auto_discovery_guard(
    *,
    active_supported_boards: int,
    db_size_bytes: int,
    board_cap: int | None = None,
    db_pct_cap: float | None = None,
    db_limit_mb: int = 1024,
) -> dict[str, Any]:
    """Determine whether search-driven board auto-discovery should pause under high load."""
    eff_board_cap = max(
        0, int(settings.auto_discovery_max_boards if board_cap is None else board_cap)
    )
    eff_db_pct_cap = max(
        0.0, float(settings.auto_discovery_max_db_usage_pct if db_pct_cap is None else db_pct_cap)
    )
    db_size_mb = round(max(0, int(db_size_bytes)) / (1024 * 1024), 1)
    db_usage_pct = round((db_size_mb / db_limit_mb) * 100.0, 1) if db_limit_mb > 0 else 0.0

    reasons: list[str] = []
    if eff_board_cap > 0 and active_supported_boards >= eff_board_cap:
        reasons.append(
            f"tracked boards reached {active_supported_boards}/{eff_board_cap} cap"
        )
    if eff_db_pct_cap > 0.0 and db_usage_pct >= eff_db_pct_cap:
        reasons.append(
            f"database storage reached {db_usage_pct}% ({eff_db_pct_cap:.0f}% cap)"
        )
    paused = bool(reasons)
    return {
        "paused": paused,
        "reason": "; ".join(reasons) if reasons else None,
        "active_supported_boards": int(active_supported_boards),
        "board_cap": eff_board_cap,
        "db_usage_pct": db_usage_pct,
        "db_pct_cap": eff_db_pct_cap,
    }


class CompanyBoardRegistry:
    """PostgreSQL registry of employer ATS boards, monitored jobs, and distributed leases."""

    _PERMANENT_FAILURE_KINDS: frozenset[str] = frozenset({"not_found", "gone", "unsafe_url"})

    def __init__(
        self,
        *,
        database_url: str | None = None,
        _defer_init: bool = False,
        auto_migrate_postgres: bool = False,
    ) -> None:
        self._database_url = database_url
        self._initialized: bool = False
        self._auto_migrate_postgres: bool = auto_migrate_postgres
        self._pg_has_title_search_vector: bool | None = None
        if not _defer_init:
            self._ensure_db()

    def ensure_schema(self) -> None:
        """Explicitly create PostgreSQL registry tables and indexes (idempotent)."""
        self._ensure_postgres_db()

    @contextmanager
    def _get_connection(self, *, operation: str = "connect") -> Iterator[PostgresConnectionWrapper]:
        if not self._initialized and operation != "migrate":
            self._ensure_db()
        with managed_postgres_connection(self._database_url) as conn:
            yield conn

    def _ensure_postgres_db(self) -> None:
        try:
            with self._get_connection(operation="migrate") as conn:
                ensure_postgres_registry_schema(conn, MONITORABLE_PROVIDERS)
            self._pg_has_title_search_vector = None
            self._initialized = True
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.warning(f"Failed to initialize PostgreSQL company_boards table: {exc}")

    def _ensure_db(self) -> None:
        if not self._auto_migrate_postgres:
            self._initialized = True
            return
        self._ensure_postgres_db()

    def get_monitored_store_version(self) -> int:
        """Return the durable cross-process revision counter stored in PostgreSQL."""
        try:
            with self._get_connection() as conn:
                row = conn.execute(
                    "SELECT value FROM registry_meta WHERE key = 'store_version'"
                ).fetchone()
                if row:
                    return int(row[0])
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] Error reading store_version from DB: {exc}")
        return 1

    # ── Board Registration & Identity ───────────────────────────────────────

    def register_candidate(
        self,
        *,
        company_name: str | None = None,
        ats_provider: str,
        board_token: str,
        source_url: str | None = None,
        board_url: str | None = None,
        discovery_source: str = "search",
        company_logo_url: str | None = None,
        company_logo_source: str | None = None,
        company_logo_verified: bool = False,
    ) -> CompanyBoard | None:
        """Register or update a discovered company board candidate."""
        if not ats_provider or not board_token:
            return None

        clean_provider = ats_provider.strip().lower()
        clean_token = board_token.strip().lower()
        if not is_valid_board_slug(clean_provider, clean_token):
            return None

        clean_name = (
            company_name.strip() if company_name and company_name.strip() else humanize_slug(clean_token)
        )
        company_slug = clean_token
        resolved_board_url = (
            board_url.strip()
            if isinstance(board_url, str) and board_url.strip().startswith("https://")
            else build_canonical_board_url(clean_provider, clean_token)
        )
        if not resolved_board_url:
            return None

        now = time.time()
        if clean_provider in MONITORABLE_PROVIDERS:
            monitoring_capability = "supported"
        elif clean_provider in PROVISIONAL_PROVIDERS:
            monitoring_capability = "provisional"
        else:
            monitoring_capability = "unsupported"

        clean_logo_url = (
            company_logo_url.strip()
            if isinstance(company_logo_url, str) and company_logo_url.strip()
            else None
        )
        clean_logo_src = company_logo_source if clean_logo_url else None
        clean_logo_ver = bool(company_logo_verified) if clean_logo_url else False

        try:
            with self._get_connection() as conn:
                row = conn.execute(
                    f"SELECT {BOARD_SELECT_COLS} FROM company_boards WHERE ats_provider = ? AND board_token = ?",
                    (clean_provider, clean_token),
                ).fetchone()
                if row:
                    board = row_to_board(row)
                    clean_source_url = (
                        source_url.strip()
                        if isinstance(source_url, str) and source_url.strip()
                        else None
                    )
                    updated_source_url = board.source_posting_url or clean_source_url
                    updated_company_name = board.company_name
                    if (
                        isinstance(company_name, str)
                        and company_name.strip()
                        and board.company_name == humanize_slug(clean_token)
                    ):
                        updated_company_name = clean_name
                    should_update_logo = bool(
                        clean_logo_url and (not board.company_logo_verified or clean_logo_ver)
                    )
                    promoted_capability = (
                        monitoring_capability
                        if (board.monitoring_capability == "unsupported" and monitoring_capability == "supported")
                        else board.monitoring_capability
                    )
                    if should_update_logo:
                        conn.execute(
                            """
                            UPDATE company_boards
                            SET last_discovered_at = ?, company_name = ?, source_posting_url = ?,
                                monitoring_capability = ?, company_logo_url = ?, company_logo_source = ?,
                                company_logo_verified = ?, company_logo_updated_at = ?
                            WHERE id = ?
                            """,
                            (
                                now,
                                updated_company_name,
                                updated_source_url,
                                promoted_capability,
                                clean_logo_url,
                                clean_logo_src,
                                1 if clean_logo_ver else 0,
                                now,
                                board.id,
                            ),
                        )
                        board.company_logo_url = clean_logo_url
                        board.company_logo_source = clean_logo_src
                        board.company_logo_verified = clean_logo_ver
                        board.company_logo_updated_at = now
                    else:
                        conn.execute(
                            """
                            UPDATE company_boards
                            SET last_discovered_at = ?, company_name = ?,
                                source_posting_url = ?, monitoring_capability = ?
                            WHERE id = ?
                            """,
                            (now, updated_company_name, updated_source_url, promoted_capability, board.id),
                        )
                    conn.commit()
                    board.company_name = updated_company_name
                    board.source_posting_url = updated_source_url
                    board.monitoring_capability = promoted_capability
                    board.last_discovered_at = now
                    return board

                cur = conn.execute(
                    """
                    INSERT INTO company_boards (
                        company_name, company_slug, ats_provider, board_token,
                        board_url, discovery_source, source_posting_url,
                        first_discovered_at, last_discovered_at, verification_status,
                        monitoring_capability, next_scheduled_check, failure_count, polling_priority,
                        company_logo_url, company_logo_source, company_logo_verified, company_logo_updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'candidate', ?, ?, 0, 1, ?, ?, ?, ?)
                    RETURNING id
                    """,
                    (
                        clean_name,
                        company_slug,
                        clean_provider,
                        clean_token,
                        resolved_board_url,
                        discovery_source,
                        source_url,
                        now,
                        now,
                        monitoring_capability,
                        now,
                        clean_logo_url,
                        clean_logo_src,
                        1 if clean_logo_ver else 0,
                        now if clean_logo_url else None,
                    ),
                )
                new_id = int(cur.fetchone()[0])
                conn.commit()
                return CompanyBoard(
                    id=new_id,
                    company_name=clean_name,
                    company_slug=company_slug,
                    ats_provider=clean_provider,
                    board_token=clean_token,
                    board_url=resolved_board_url,
                    discovery_source=discovery_source,
                    source_posting_url=source_url,
                    first_discovered_at=now,
                    last_discovered_at=now,
                    verification_status="candidate",
                    monitoring_capability=monitoring_capability,
                    next_scheduled_check=now,
                    failure_count=0,
                    polling_priority=1,
                    company_logo_url=clean_logo_url,
                    company_logo_source=clean_logo_src,
                    company_logo_verified=clean_logo_ver,
                    company_logo_updated_at=now if clean_logo_url else None,
                )
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.error(f"[registry] Failed to register candidate ({clean_provider}:{clean_token}): {exc}")
            return None

    def register_candidates_batch(
        self,
        candidates: list[BoardCandidateInput | dict[str, Any]] | tuple[BoardCandidateInput | dict[str, Any], ...],
        *,
        max_per_request: int | None = None,
    ) -> int:
        if not candidates:
            return 0
        cap = (
            max(0, int(max_per_request))
            if max_per_request is not None
            else int(settings.max_board_registrations_per_search)
        )
        if cap == 0:
            return 0
        try:
            with self._get_connection() as conn:
                board_row = conn.execute(
                    "SELECT COUNT(*) FROM company_boards "
                    "WHERE monitoring_capability = 'supported' AND verification_status != 'rejected'"
                ).fetchone()
                size_row = conn.execute("SELECT pg_database_size(current_database())").fetchone()
                guard = evaluate_auto_discovery_guard(
                    active_supported_boards=int(board_row[0] or 0) if board_row else 0,
                    db_size_bytes=int(size_row[0] or 0) if size_row else 0,
                )
                if guard["paused"]:
                    logger.info(
                        f"[registry] Search board auto-discovery paused ({guard['reason']}); "
                        f"skipping {len(candidates)} candidates"
                    )
                    return 0
                eff_cap = cap
                if guard["board_cap"] > 0:
                    remaining = max(0, guard["board_cap"] - guard["active_supported_boards"])
                    eff_cap = min(cap, remaining)
                if eff_cap == 0:
                    return 0
                return execute_company_boards_batch_upsert(
                    conn,
                    candidates,
                    monitorable_providers=MONITORABLE_PROVIDERS,
                    provisional_providers=PROVISIONAL_PROVIDERS,
                    board_url_builder=build_canonical_board_url,
                    board_interval_seconds=settings.monitoring_board_interval_seconds,
                    max_per_request=eff_cap,
                )
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.error(f"[registry] Failed batched board registration ({len(candidates)} candidates): {exc}")
            return 0

    def upsert_company_logo(
        self,
        *,
        ats_provider: str,
        board_token: str,
        logo_url: str | None,
        source: str | None = None,
        verified: bool = False,
    ) -> bool:
        clean_logo = logo_url.strip() if isinstance(logo_url, str) and logo_url.strip() else None
        if not clean_logo:
            return False
        now = time.time()
        try:
            with self._get_connection() as conn:
                row = conn.execute(
                    "SELECT id, company_logo_verified FROM company_boards WHERE ats_provider = ? AND board_token = ?",
                    (ats_provider.strip().lower(), board_token.strip().lower()),
                ).fetchone()
                if not row:
                    return False
                board_id, existing_verified = row[0], bool(row[1])
                if existing_verified and not verified:
                    return False
                conn.execute(
                    """
                    UPDATE company_boards
                    SET company_logo_url = ?, company_logo_source = ?, company_logo_verified = ?,
                        company_logo_updated_at = ?, company_logo_checked_at = ?
                    WHERE id = ?
                    """,
                    (clean_logo, source, 1 if verified else 0, now, now, board_id),
                )
                conn.commit()
            return True
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] Failed to upsert company logo for {ats_provider}:{board_token}: {exc}")
            return False

    def set_board_identity(
        self,
        *,
        ats_provider: str,
        board_token: str,
        company_name: str | None = None,
        logo_url: str | None = None,
        logo_source: str | None = None,
        logo_verified: bool = False,
        board_url: str | None = None,
    ) -> CompanyBoard | None:
        clean_provider = ats_provider.strip().lower()
        clean_token = board_token.strip().lower()
        clean_name = company_name.strip() if isinstance(company_name, str) and company_name.strip() else None
        clean_logo = logo_url.strip() if isinstance(logo_url, str) and logo_url.strip() else None

        board = self.get_board(clean_provider, clean_token)
        if board is None:
            board = self.register_candidate(
                company_name=clean_name,
                ats_provider=clean_provider,
                board_token=clean_token,
                board_url=board_url,
                company_logo_url=clean_logo,
                company_logo_source=logo_source,
                company_logo_verified=bool(logo_verified and clean_logo),
            )
            if board is None:
                return None

        now = time.time()
        try:
            with self._get_connection() as conn:
                new_name = board.company_name
                if clean_name and not (clean_name == clean_token and clean_name.islower()):
                    if not board.company_name or clean_name != board.company_name:
                        new_name = clean_name
                should_update_logo = bool(clean_logo and (not board.company_logo_verified or logo_verified))
                if should_update_logo:
                    conn.execute(
                        """
                        UPDATE company_boards
                        SET company_name = ?, company_logo_url = ?, company_logo_source = ?,
                            company_logo_verified = ?, company_logo_updated_at = ?, company_logo_checked_at = ?
                        WHERE id = ?
                        """,
                        (new_name, clean_logo, logo_source, 1 if logo_verified else 0, now, now, board.id),
                    )
                else:
                    conn.execute(
                        "UPDATE company_boards SET company_name = ?, company_logo_checked_at = ? WHERE id = ?",
                        (new_name, now, board.id),
                    )
                conn.commit()
            return self.get_board(clean_provider, clean_token)
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] Failed to set board identity for {clean_provider}:{clean_token}: {exc}")
            return board

    def get_board(self, ats_provider: str, board_token: str) -> CompanyBoard | None:
        try:
            with self._get_connection() as conn:
                row = conn.execute(
                    f"SELECT {BOARD_SELECT_COLS} FROM company_boards WHERE ats_provider = ? AND board_token = ?",
                    (ats_provider.lower().strip(), board_token.lower().strip()),
                ).fetchone()
                return row_to_board(row) if row else None
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] Lookup failed: {exc}")
            return None

    def get_known_boards_for_slugs(
        self,
        slugs: list[str] | tuple[str, ...],
        *,
        providers: list[str] | tuple[str, ...] | None = None,
    ) -> set[tuple[str, str]]:
        clean_slugs = list(dict.fromkeys(s.strip().lower() for s in slugs if s and s.strip()))
        if not clean_slugs:
            return set()
        clean_providers = (
            list(dict.fromkeys(p.strip().lower() for p in providers if p and p.strip()))
            if providers is not None
            else None
        )
        if clean_providers is not None and not clean_providers:
            return set()

        known: set[tuple[str, str]] = set()
        try:
            with self._get_connection() as conn:
                for start in range(0, len(clean_slugs), 100):
                    s_chunk = clean_slugs[start : start + 100]
                    s_ph = ",".join("?" for _ in s_chunk)
                    sql = (
                        "SELECT ats_provider, board_token FROM company_boards "
                        f"WHERE board_token IN ({s_ph}) AND verification_status != 'rejected'"
                    )
                    q_params: list[Any] = list(s_chunk)
                    if clean_providers is not None:
                        p_ph = ",".join("?" for _ in clean_providers)
                        sql += f" AND ats_provider IN ({p_ph})"
                        q_params.extend(clean_providers)
                    for prov_raw, tok_raw in conn.execute(sql, tuple(q_params)).fetchall():
                        if prov_raw and tok_raw:
                            known.add((str(prov_raw).strip().lower(), str(tok_raw).strip().lower()))
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] Known-board batch lookup failed: {exc}")
        return known

    def list_boards(
        self,
        *,
        status: str | None = None,
        monitoring_capability: str | None = None,
        limit: int = 100,
    ) -> list[CompanyBoard]:
        boards: list[CompanyBoard] = []
        try:
            with self._get_connection() as conn:
                query = f"SELECT {BOARD_SELECT_COLS} FROM company_boards"
                params: list[Any] = []
                clauses: list[str] = []
                if status:
                    clauses.append("verification_status = ?")
                    params.append(status)
                if monitoring_capability:
                    clauses.append("monitoring_capability = ?")
                    params.append(monitoring_capability)
                if clauses:
                    query += " WHERE " + " AND ".join(clauses)
                query += " ORDER BY last_discovered_at DESC LIMIT ?"
                params.append(limit)
                for row in conn.execute(query, tuple(params)).fetchall():
                    boards.append(row_to_board(row))
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] list_boards failed: {exc}")
        return boards

    # ── Scheduling & Board Check Outcomes ───────────────────────────────────

    def get_due_monitoring_boards(self, limit: int = 20) -> list[CompanyBoard]:
        now = time.time()
        fetch_cap = max(limit * 3, 60)
        due_verified: list[CompanyBoard] = []
        due_candidates: list[CompanyBoard] = []
        try:
            with self._get_connection() as conn:
                v_rows = conn.execute(
                    f"""
                    SELECT {BOARD_SELECT_COLS}
                    FROM company_boards
                    WHERE monitoring_capability = 'supported'
                      AND verification_status IN ('candidate', 'verified')
                      AND (verification_status = 'verified' OR last_successful_check IS NOT NULL)
                      AND (next_scheduled_check IS NULL OR next_scheduled_check <= ?)
                      AND failure_count < 5
                      AND polling_priority > 0
                    ORDER BY CASE WHEN next_scheduled_check IS NULL THEN 0 ELSE 1 END,
                             next_scheduled_check ASC,
                             polling_priority DESC
                    LIMIT ?
                    """,
                    (now, fetch_cap),
                ).fetchall()
                due_verified = [row_to_board(row) for row in v_rows]

                c_rows = conn.execute(
                    f"""
                    SELECT {BOARD_SELECT_COLS}
                    FROM company_boards
                    WHERE monitoring_capability = 'supported'
                      AND verification_status = 'candidate'
                      AND last_successful_check IS NULL
                      AND (next_scheduled_check IS NULL OR next_scheduled_check <= ?)
                      AND failure_count < 5
                      AND polling_priority > 0
                    ORDER BY first_discovered_at ASC
                    LIMIT ?
                    """,
                    (now, fetch_cap),
                ).fetchall()
                due_candidates = [row_to_board(row) for row in c_rows]
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] get_due_monitoring_boards failed: {exc}")
        return select_fair_due_boards(due_verified, due_candidates, limit)

    def record_check_success(
        self,
        board_id: int,
        *,
        active_job_count: int,
        content_fingerprint: str | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
        interval_seconds: int = 1800,
    ) -> None:
        now = time.time()
        jitter_range = max(30, interval_seconds // 10)
        next_check = now + max(300, interval_seconds + random.randint(-jitter_range, jitter_range))
        try:
            with self._get_connection() as conn:
                conn.execute(
                    """
                    UPDATE company_boards
                    SET verification_status = 'verified',
                        monitoring_capability = 'supported',
                        last_successful_check = ?,
                        next_scheduled_check = ?,
                        failure_count = 0,
                        active_job_count = ?,
                        content_fingerprint = COALESCE(?, content_fingerprint),
                        etag = COALESCE(?, etag),
                        last_modified = COALESCE(?, last_modified)
                    WHERE id = ?
                    """,
                    (now, next_check, active_job_count, content_fingerprint, etag, last_modified, board_id),
                )
                conn.commit()
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.warning(f"[registry] Failed to record check success for board {board_id}: {exc}")

    def record_check_failure(
        self,
        board_id: int,
        *,
        error: str,
        failure_kind: str | None = None,
        base_backoff_seconds: int = 900,
    ) -> None:
        now = time.time()
        norm_kind = (failure_kind or "").strip().lower()
        reject_threshold = 2 if norm_kind in self._PERMANENT_FAILURE_KINDS else 5
        try:
            with self._get_connection() as conn:
                row = conn.execute("SELECT failure_count FROM company_boards WHERE id = ?", (board_id,)).fetchone()
                new_failures = (row[0] if row else 0) + 1
                backoff = min(86400, base_backoff_seconds * (2 ** min(new_failures, 6)))
                next_check = now + backoff
                new_status = "rejected" if new_failures >= reject_threshold else "candidate"
                conn.execute(
                    """
                    UPDATE company_boards
                    SET failure_count = ?,
                        verification_status = CASE WHEN ? = 'rejected' THEN 'rejected' ELSE verification_status END,
                        next_scheduled_check = ?
                    WHERE id = ?
                    """,
                    (new_failures, new_status, next_check, board_id),
                )
                conn.commit()
                logger.debug(
                    f"[registry] Board {board_id} failed check ({error}). Failures={new_failures}, backoff={backoff}s"
                )
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.warning(f"[registry] Failed to record check failure for board {board_id}: {exc}")

    # ── Monitored Jobs CRUD & Search ────────────────────────────────────────

    def upsert_monitored_jobs_batch(
        self,
        jobs: list[JobListing],
        board_id: int | None = None,
        content_fingerprint: str | None = None,
        *,
        refreshed_job_ids: set[str] | None = None,
        detail_states: dict[str, MonitoredJobDetailState] | None = None,
    ) -> int:
        deduped_jobs = {job.id.strip(): job for job in jobs if job and job.id}
        if not deduped_jobs:
            return 0
        now = time.time()
        try:
            with self._get_connection() as conn:
                return execute_monitored_jobs_batch_upsert(
                    conn,
                    deduped_jobs,
                    board_id=board_id,
                    content_fingerprint=content_fingerprint,
                    refreshed_job_ids=refreshed_job_ids,
                    detail_states=detail_states,
                    now=now,
                )
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.error(f"[registry] Failed to batch upsert {len(deduped_jobs)} monitored jobs: {exc}")
            return 0

    def upsert_monitored_job(
        self,
        job: JobListing,
        board_id: int | None = None,
        content_fingerprint: str | None = None,
        *,
        preserve_last_checked_at: bool = False,
        detail_state: MonitoredJobDetailState | None = None,
    ) -> bool:
        if not job or not job.id:
            return False
        job_id = job.id.strip()
        refreshed = set() if preserve_last_checked_at else None
        states = {job_id: detail_state} if detail_state is not None else None
        return (
            self.upsert_monitored_jobs_batch(
                [job],
                board_id=board_id,
                content_fingerprint=content_fingerprint,
                refreshed_job_ids=refreshed,
                detail_states=states,
            )
            == 1
        )

    def get_monitored_job_with_status(self, job_id: str) -> tuple[JobListing | None, str]:
        try:
            with self._get_connection() as conn:
                row = conn.execute(
                    "SELECT canonical_json, description, requirements, first_discovered_at, last_checked_at, status, "
                    "job_id, ats_provider, company_slug, company_name, title, location, work_model, "
                    "employment_type, salary, posted_at, source_url, apply_url, confidence_score, category, seniority "
                    "FROM monitored_jobs WHERE job_id = ?",
                    (job_id,),
                ).fetchone()
                if row and row[0]:
                    job = deserialize_monitored_job(
                        row[0],
                        description=row[1],
                        requirements=row[2],
                        first_discovered_at=row[3],
                        last_checked_at=row[4],
                        job_id=row[6],
                        ats_provider=row[7],
                        company_slug=row[8],
                        company_name=row[9],
                        title=row[10],
                        location=row[11],
                        work_model=row[12],
                        employment_type=row[13],
                        salary=row[14],
                        posted_at=row[15],
                        source_url=row[16],
                        apply_url=row[17],
                        confidence_score=row[18],
                        category=row[19],
                        seniority=row[20],
                    )
                    return job, str(row[5] or "active")
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] Failed to get monitored job {job_id}: {exc}")
        return None, "missing"

    def get_monitored_job(self, job_id: str) -> JobListing | None:
        job, _ = self.get_monitored_job_with_status(job_id)
        return job

    def get_known_publication_dates(self, board_id: int) -> dict[str, str]:
        dates: dict[str, str] = {}
        try:
            with self._get_connection() as conn:
                rows = conn.execute(
                    "SELECT job_id, posted_at FROM monitored_jobs WHERE board_id = ? AND posted_at IS NOT NULL",
                    (board_id,),
                ).fetchall()
                for job_id, posted_at in rows:
                    if posted_at:
                        dates[job_id] = str(posted_at)
                        parts = job_id.split(":")
                        if len(parts) >= 3:
                            dates[parts[-1]] = str(posted_at)
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] get_known_publication_dates failed: {exc}")
        return dates

    def get_monitored_jobs_for_board(self, board_id: int) -> dict[str, tuple[JobListing, float]]:
        jobs: dict[str, tuple[JobListing, float]] = {}
        try:
            with self._get_connection() as conn:
                rows = conn.execute(
                    """
                    SELECT job_id, canonical_json, last_checked_at, description, requirements, first_discovered_at,
                           ats_provider, company_slug, company_name, title, location, work_model,
                           employment_type, salary, posted_at, source_url, apply_url, confidence_score,
                           category, seniority
                    FROM monitored_jobs
                    WHERE board_id = ? AND status = 'active'
                    """,
                    (board_id,),
                ).fetchall()
                for row in rows:
                    job_id_val, raw_json, last_checked_val = row[0], row[1], row[2]
                    if not raw_json:
                        continue
                    try:
                        listing = deserialize_monitored_job(
                            raw_json,
                            description=row[3],
                            requirements=row[4],
                            first_discovered_at=row[5],
                            last_checked_at=last_checked_val,
                            job_id=job_id_val,
                            ats_provider=row[6],
                            company_slug=row[7],
                            company_name=row[8],
                            title=row[9],
                            location=row[10],
                            work_model=row[11],
                            employment_type=row[12],
                            salary=row[13],
                            posted_at=row[14],
                            source_url=row[15],
                            apply_url=row[16],
                            confidence_score=row[17],
                            category=row[18],
                            seniority=row[19],
                        )
                    except (ValueError, TypeError):
                        continue
                    jobs[str(job_id_val)] = (listing, float(last_checked_val or 0.0))
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] get_monitored_jobs_for_board failed: {exc}")
        return jobs

    def get_monitored_job_summaries_for_board(self, board_id: int) -> dict[str, MonitoredJobSummary]:
        """Load lightweight active-job metadata for a board (zero description/canonical_json egress)."""
        summaries: dict[str, MonitoredJobSummary] = {}
        try:
            with self._get_connection() as conn:
                rows = conn.execute(
                    """
                    SELECT job_id, source_url, apply_url, title, location,
                           work_model, employment_type, posted_at, last_checked_at,
                           CASE WHEN description IS NOT NULL AND length(description) >= 40 THEN 1 ELSE 0 END
                    FROM monitored_jobs
                    WHERE board_id = ? AND status = 'active'
                    """,
                    (board_id,),
                ).fetchall()
                for row in rows:
                    jid = str(row[0])
                    summaries[jid] = MonitoredJobSummary(
                        id=jid,
                        source_url=str(row[1] or ""),
                        apply_url=(str(row[2]) if row[2] is not None else None),
                        title=str(row[3] or ""),
                        location=(str(row[4]) if row[4] is not None else None),
                        work_model=(str(row[5]) if row[5] is not None else None),
                        employment_type=(str(row[6]) if row[6] is not None else None),
                        posted_at=(str(row[7]) if row[7] is not None else None),
                        last_checked_at=float(row[8] or 0.0),
                        has_description=bool(row[9]),
                    )
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] get_monitored_job_summaries_for_board failed: {exc}")
        return summaries

    def get_monitored_jobs_by_ids(self, job_ids: Sequence[str]) -> dict[str, tuple[JobListing, float]]:
        """Selectively load full monitored jobs only for specific IDs that need fallback/preservation."""
        unique_ids = list(dict.fromkeys(str(j).strip() for j in job_ids if str(j).strip()))
        if not unique_ids:
            return {}
        jobs: dict[str, tuple[JobListing, float]] = {}
        try:
            with self._get_connection() as conn:
                for start in range(0, len(unique_ids), 200):
                    chunk = unique_ids[start : start + 200]
                    placeholders = ",".join("?" for _ in chunk)
                    rows = conn.execute(
                        f"""
                        SELECT job_id, canonical_json, last_checked_at, description, requirements, first_discovered_at,
                               ats_provider, company_slug, company_name, title, location, work_model,
                               employment_type, salary, posted_at, source_url, apply_url, confidence_score,
                               category, seniority
                        FROM monitored_jobs
                        WHERE job_id IN ({placeholders})
                        """,
                        tuple(chunk),
                    ).fetchall()
                    for row in rows:
                        job_id_val, raw_json, last_checked_val = row[0], row[1], row[2]
                        if not raw_json:
                            continue
                        try:
                            listing = deserialize_monitored_job(
                                raw_json,
                                description=row[3],
                                requirements=row[4],
                                first_discovered_at=row[5],
                                last_checked_at=last_checked_val,
                                job_id=job_id_val,
                                ats_provider=row[6],
                                company_slug=row[7],
                                company_name=row[8],
                                title=row[9],
                                location=row[10],
                                work_model=row[11],
                                employment_type=row[12],
                                salary=row[13],
                                posted_at=row[14],
                                source_url=row[15],
                                apply_url=row[16],
                                confidence_score=row[17],
                                category=row[18],
                                seniority=row[19],
                            )
                        except (ValueError, TypeError):
                            continue
                        jobs[str(job_id_val)] = (listing, float(last_checked_val or 0.0))
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] get_monitored_jobs_by_ids failed: {exc}")
        return jobs

    def get_monitored_job_detail_states(self, board_id: int) -> dict[str, MonitoredJobDetailState]:
        states: dict[str, MonitoredJobDetailState] = {}
        try:
            with self._get_connection() as conn:
                rows = conn.execute(
                    """
                    SELECT job_id, detail_status, detail_last_hydrated_at,
                           detail_retry_count, detail_next_retry_at,
                           detail_last_error, widget_location_signature,
                           listing_item_hash, missing_confirmation_count,
                           missing_first_seen_at
                    FROM monitored_jobs
                    WHERE board_id = ? AND status = 'active'
                    """,
                    (board_id,),
                ).fetchall()
                for row in rows:
                    states[str(row[0])] = MonitoredJobDetailState(
                        detail_status=str(row[1] or "hydrated"),
                        detail_last_hydrated_at=(float(row[2]) if row[2] is not None else None),
                        detail_retry_count=int(row[3] or 0),
                        detail_next_retry_at=(float(row[4]) if row[4] is not None else None),
                        detail_last_error=(str(row[5]) if row[5] is not None else None),
                        widget_location_signature=(str(row[6]) if row[6] is not None else None),
                        listing_item_hash=(str(row[7]) if row[7] is not None else None),
                        missing_confirmation_count=int(row[8] or 0),
                        missing_first_seen_at=(float(row[9]) if row[9] is not None else None),
                    )
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] get_monitored_job_detail_states failed: {exc}")
        return states

    def _has_pg_title_search_vector(self, conn: Any) -> bool:
        if self._pg_has_title_search_vector is not None:
            return self._pg_has_title_search_vector
        try:
            row = conn.execute(
                """
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = 'monitored_jobs'
                  AND column_name = 'title_search_vector'
                LIMIT 1
                """
            ).fetchone()
            present = bool(row)
        except SafetyError:
            raise
        except DB_ERRORS:
            return False
        self._pg_has_title_search_vector = present
        return present

    def search_monitored_jobs(
        self,
        query: str,
        location: str | None = None,
        is_remote: bool | None = None,
        platforms: list[str] | None = None,
        posted_within_days: int | None = None,
        exclude_keywords: list[str] | None = None,
        limit: int = 50,
        raise_on_error: bool = False,
        parsed_location: Any = None,
        include_description: bool = True,
    ) -> list[JobListing]:
        return execute_monitored_jobs_search(
            self,
            query,
            location=location,
            is_remote=is_remote,
            platforms=platforms,
            posted_within_days=posted_within_days,
            exclude_keywords=exclude_keywords,
            limit=limit,
            raise_on_error=raise_on_error,
            parsed_location=parsed_location,
            include_description=include_description,
        )

    # ── Job Lifecycle & Closing ─────────────────────────────────────────────

    def reconcile_missing_jobs(
        self,
        board_id: int,
        active_job_ids: set[str],
        *,
        confirm_threshold: int = 1,
    ) -> tuple[int, int]:
        threshold = max(1, int(confirm_threshold))
        if threshold <= 1:
            return self.mark_missing_jobs_closed(board_id, active_job_ids), 0

        now = time.time()
        try:
            with self._get_connection() as conn:
                if active_job_ids:
                    placeholders = ",".join("?" for _ in active_job_ids)
                    conn.execute(
                        f"""
                        UPDATE monitored_jobs
                        SET missing_confirmation_count = 0, missing_first_seen_at = NULL
                        WHERE board_id = ? AND status = 'active'
                          AND job_id IN ({placeholders})
                          AND (missing_confirmation_count != 0 OR missing_first_seen_at IS NOT NULL)
                        """,
                        (board_id, *active_job_ids),
                    )
                    missing_filter = f"AND job_id NOT IN ({placeholders})"
                    missing_params: tuple[Any, ...] = (now, now, board_id, *active_job_ids)
                else:
                    missing_filter = ""
                    missing_params = (now, now, board_id)

                conn.execute(
                    f"""
                    UPDATE monitored_jobs
                    SET missing_confirmation_count = missing_confirmation_count + 1,
                        missing_first_seen_at = COALESCE(missing_first_seen_at, ?),
                        last_checked_at = ?
                    WHERE board_id = ? AND status = 'active' {missing_filter}
                    """,
                    missing_params,
                )
                cur_close = conn.execute(
                    """
                    UPDATE monitored_jobs
                    SET status = 'closed', last_checked_at = ?
                    WHERE board_id = ? AND status = 'active' AND missing_confirmation_count >= ?
                    """,
                    (now, board_id, threshold),
                )
                closed_count = max(0, cur_close.rowcount or 0)
                if closed_count > 0:
                    conn.execute("UPDATE registry_meta SET value = value + 1 WHERE key = 'store_version'")

                cand_row = conn.execute(
                    "SELECT COUNT(*) FROM monitored_jobs WHERE board_id = ? AND status = 'active' AND missing_confirmation_count > 0",
                    (board_id,),
                ).fetchone()
                candidate_count = int(cand_row[0] or 0) if cand_row else 0
                conn.commit()
            if closed_count > 0:
                logger.info(
                    f"[registry] Confirmed and marked {closed_count} jobs closed for board {board_id} (threshold={threshold})"
                )
            return closed_count, candidate_count
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.warning(f"[registry] Failed to reconcile missing jobs for board {board_id}: {exc}")
            raise

    def mark_missing_jobs_closed(self, board_id: int, active_job_ids: set[str]) -> int:
        now = time.time()
        try:
            with self._get_connection() as conn:
                if not active_job_ids:
                    cur = conn.execute(
                        "UPDATE monitored_jobs SET status = 'closed', last_checked_at = ? WHERE board_id = ? AND status = 'active'",
                        (now, board_id),
                    )
                else:
                    placeholders = ",".join("?" for _ in active_job_ids)
                    cur = conn.execute(
                        f"UPDATE monitored_jobs SET status = 'closed', last_checked_at = ? WHERE board_id = ? AND status = 'active' AND job_id NOT IN ({placeholders})",
                        (now, board_id, *active_job_ids),
                    )
                closed_count = max(0, cur.rowcount or 0)
                if closed_count > 0:
                    conn.execute("UPDATE registry_meta SET value = value + 1 WHERE key = 'store_version'")
                conn.commit()
            if closed_count > 0:
                logger.info(f"[registry] Marked {closed_count} jobs closed for board {board_id}")
            return closed_count
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.warning(f"[registry] Failed to mark missing jobs closed for board {board_id}: {exc}")
            return 0

    def mark_monitored_job_closed(
        self,
        ats_provider: str,
        *,
        job_id: str | None = None,
        url: str | None = None,
    ) -> int:
        now = time.time()
        provider = ats_provider.strip().lower()
        closed_count = 0
        try:
            with self._get_connection() as conn:
                if job_id:
                    cur = conn.execute(
                        "UPDATE monitored_jobs SET status = 'closed', last_checked_at = ? "
                        "WHERE job_id = ? AND ats_provider = ? AND status = 'active'",
                        (now, job_id.strip(), provider),
                    )
                    closed_count += max(0, cur.rowcount or 0)
                if closed_count == 0 and url:
                    clean_url = url.strip()
                    cur = conn.execute(
                        "UPDATE monitored_jobs SET status = 'closed', last_checked_at = ? "
                        "WHERE (source_url = ? OR apply_url = ?) AND ats_provider = ? AND status = 'active'",
                        (now, clean_url, clean_url, provider),
                    )
                    closed_count += max(0, cur.rowcount or 0)
                if closed_count > 0:
                    conn.execute("UPDATE registry_meta SET value = value + 1 WHERE key = 'store_version'")
                    conn.commit()
            return closed_count
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.warning(f"[registry] Failed to mark monitored job closed ({provider}): {exc}")
            return 0

    # ── Distributed Leases & Status ─────────────────────────────────────────

    def acquire_lease(self, lease_name: str, holder_id: str, ttl_seconds: float = 60.0) -> bool:
        now = time.time()
        expires_at = now + ttl_seconds
        try:
            with self._get_connection() as conn:
                conn.execute("DELETE FROM monitor_leases WHERE expires_at < ?", (now,))
                conn.execute(
                    "INSERT INTO monitor_leases (lease_name, holder_id, acquired_at, expires_at) "
                    "VALUES (?, ?, ?, ?) ON CONFLICT (lease_name) DO NOTHING",
                    (lease_name, holder_id, now, expires_at),
                )
                conn.execute(
                    "UPDATE monitor_leases SET expires_at = ? WHERE lease_name = ? AND holder_id = ?",
                    (expires_at, lease_name, holder_id),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT holder_id FROM monitor_leases WHERE lease_name = ?",
                    (lease_name,),
                ).fetchone()
                return bool(row and row[0] == holder_id)
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.error(f"[registry] Database error acquiring lease '{lease_name}' for '{holder_id}': {exc}")
            raise

    def renew_lease(self, lease_name: str, holder_id: str, ttl_seconds: float = 60.0) -> bool:
        now = time.time()
        expires_at = now + ttl_seconds
        try:
            with self._get_connection() as conn:
                cur = conn.execute(
                    "UPDATE monitor_leases SET expires_at = ? WHERE lease_name = ? AND holder_id = ?",
                    (expires_at, lease_name, holder_id),
                )
                conn.commit()
                return (cur.rowcount or 0) > 0
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.warning(f"[registry] Error renewing lease '{lease_name}' for '{holder_id}': {exc}")
            return False

    def release_lease(self, lease_name: str, holder_id: str) -> None:
        try:
            with self._get_connection() as conn:
                conn.execute(
                    "DELETE FROM monitor_leases WHERE lease_name = ? AND holder_id = ?",
                    (lease_name, holder_id),
                )
                conn.commit()
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] Error releasing lease '{lease_name}': {exc}")

    def get_monitoring_status(self) -> dict[str, Any]:
        now = time.time()
        hourly_capacity = int((3600 / max(1, settings.monitoring_interval_seconds)) * settings.monitoring_batch_size)
        checks_per_board_hour = 3600.0 / max(1, settings.monitoring_board_interval_seconds)
        sustainable_boards = int(hourly_capacity / max(0.01, checks_per_board_hour))

        stats: dict[str, Any] = {
            "total_boards": 0,
            "verified_boards": 0,
            "candidate_boards": 0,
            "due_boards": 0,
            "overdue_boards": 0,
            "unpolled_supported_candidates": 0,
            "provisional_boards": 0,
            "oldest_overdue_seconds": 0.0,
            "batch_size": settings.monitoring_batch_size,
            "poll_interval_seconds": settings.monitoring_interval_seconds,
            "board_interval_seconds": settings.monitoring_board_interval_seconds,
            "concurrency_limit": settings.monitoring_concurrency_limit,
            "hourly_check_capacity": hourly_capacity,
            "sustainable_board_count": sustainable_boards,
            "active_monitored_jobs": 0,
            "closed_monitored_jobs": 0,
            "store_version": self.get_monitored_store_version(),
        }
        try:
            with self._get_connection() as conn:
                row = conn.execute(
                    """
                    SELECT
                        COUNT(*),
                        SUM(CASE WHEN verification_status = 'verified' THEN 1 ELSE 0 END),
                        SUM(CASE WHEN verification_status = 'candidate' THEN 1 ELSE 0 END),
                        SUM(CASE WHEN monitoring_capability = 'supported' AND verification_status IN ('candidate', 'verified') AND (next_scheduled_check IS NULL OR next_scheduled_check <= ?) AND failure_count < 5 AND polling_priority > 0 THEN 1 ELSE 0 END),
                        SUM(CASE WHEN monitoring_capability = 'supported' AND verification_status IN ('candidate', 'verified') AND next_scheduled_check IS NOT NULL AND next_scheduled_check < ? AND failure_count < 5 AND polling_priority > 0 THEN 1 ELSE 0 END),
                        SUM(CASE WHEN monitoring_capability = 'supported' AND verification_status = 'candidate' AND last_successful_check IS NULL AND failure_count < 5 AND polling_priority > 0 THEN 1 ELSE 0 END),
                        SUM(CASE WHEN monitoring_capability = 'provisional' THEN 1 ELSE 0 END)
                    FROM company_boards
                    """,
                    (now, now),
                ).fetchone()
                if row:
                    stats["total_boards"] = row[0] or 0
                    stats["verified_boards"] = row[1] or 0
                    stats["candidate_boards"] = row[2] or 0
                    stats["due_boards"] = row[3] or 0
                    stats["overdue_boards"] = row[4] or 0
                    stats["unpolled_supported_candidates"] = row[5] or 0
                    stats["provisional_boards"] = row[6] or 0

                min_row = conn.execute(
                    """
                    SELECT MIN(next_scheduled_check)
                    FROM company_boards
                    WHERE monitoring_capability = 'supported'
                      AND verification_status IN ('candidate', 'verified')
                      AND next_scheduled_check IS NOT NULL
                      AND next_scheduled_check <= ?
                      AND failure_count < 5
                      AND polling_priority > 0
                    """,
                    (now,),
                ).fetchone()
                if min_row and min_row[0] is not None:
                    stats["oldest_overdue_seconds"] = round(max(0.0, now - float(min_row[0])), 1)

                j_row = conn.execute(
                    """
                    SELECT
                        SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END),
                        SUM(CASE WHEN status = 'closed' THEN 1 ELSE 0 END)
                    FROM monitored_jobs
                    """
                ).fetchone()
                if j_row:
                    stats["active_monitored_jobs"] = j_row[0] or 0
                    stats["closed_monitored_jobs"] = j_row[1] or 0
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] Error getting monitoring status: {exc}")
        return stats

    def clear(self) -> None:
        """Clear registry tables (for disposable test databases)."""
        try:
            with self._get_connection() as conn:
                conn.execute("DELETE FROM monitored_jobs")
                conn.execute("DELETE FROM company_boards")
                conn.execute("DELETE FROM monitor_leases")
                conn.execute("UPDATE registry_meta SET value = value + 1 WHERE key = 'store_version'")
                conn.commit()
            self._pg_has_title_search_vector = None
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] Clear failed: {exc}")


company_board_registry = CompanyBoardRegistry(_defer_init=True)
