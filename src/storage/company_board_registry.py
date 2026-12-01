"""
Persistent Company-Board Registry.

Automatically discovers, verifies, and indexes company ATS boards
(Greenhouse, Lever, Ashby, etc.) in SQLite (data/cache.sqlite).

Rules:
- Strictly adheres to ADR 0001 ("Unknown beats wrong").
- Never treats generic stopwords or placeholders ("personio", "icims", "apply", "careers") as valid boards.
- Deduplicates on (ats_provider, board_token) so a company's board is only registered once.
- Tracks verification status, monitoring capabilities, and scheduling timestamps.
- Survives application restarts with WAL mode and atomic transactions.
"""

from __future__ import annotations

import random
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterator

from loguru import logger

from src.ats.ats_url_parser import is_valid_board_slug
from src.core.exceptions import SafetyError
from src.core.models import JobListing
from src.core.settings import settings
from src.extraction.field_normalizer import humanize_slug
from src.extraction.freshness import (
    detect_evergreen_signal,
    hydrate_listing_freshness,
    parse_freshness_timestamp,
    sort_jobs_by_freshness,
)
from src.extraction.relevance_classifier import extract_query_units, filter_and_rank_by_relevance
from src.monitoring.monitor_scheduler import select_fair_due_boards
from src.safety.db_safety import assert_safe_sqlite_db_path
from src.storage.db_conn import DB_ERRORS, managed_postgres_connection, resolve_database_url
from src.storage.registry_schema import (
    build_monitored_search_plan,
    ensure_postgres_registry_schema,
    execute_monitored_jobs_batch_upsert,
)
from src.storage.sqlite_conn import managed_sqlite_connection


@dataclass
class CompanyBoard:
    id: int
    company_name: str
    company_slug: str
    ats_provider: str
    board_token: str
    board_url: str
    discovery_source: str
    source_posting_url: str | None
    first_discovered_at: float
    last_discovered_at: float
    verification_status: str  # 'candidate' | 'verified' | 'rejected'
    monitoring_capability: str  # 'supported' | 'unsupported' | 'provisional'
    last_successful_check: float | None = None
    next_scheduled_check: float | None = None
    failure_count: int = 0
    polling_priority: int = 1
    etag: str | None = None
    last_modified: str | None = None
    content_fingerprint: str | None = None
    active_job_count: int = 0
    company_logo_url: str | None = None
    company_logo_source: str | None = None
    company_logo_verified: bool = False
    company_logo_updated_at: float | None = None
    company_logo_checked_at: float | None = None


@dataclass
class MonitoredJobDetailState:
    detail_status: str = "hydrated"  # 'hydrated' | 'widget_fallback' | 'pending_hydration' | 'transient_error' | 'invalid_detail' | 'detail_404'
    detail_last_hydrated_at: float | None = None
    detail_retry_count: int = 0
    detail_next_retry_at: float | None = None
    detail_last_error: str | None = None
    widget_location_signature: str | None = None
    listing_item_hash: str | None = None
    missing_confirmation_count: int = 0
    missing_first_seen_at: float | None = None


@dataclass
class _MonitoredCandidate:
    """Narrow candidate row for two-phase ranking prior to ``canonical_json`` hydration."""

    id: str
    title: str
    company: str | None
    posted_at: datetime | None
    first_seen_at: datetime | None
    evergreen_signal: str | None = None
    freshness: Any = None
    first_discovered_at: float | None = None
    last_checked_at: float | None = None


_NARROW_JOB_COLS = (
    "m.job_id, m.title, m.company_name, m.posted_at, m.first_discovered_at, m.last_checked_at"
)


_BOARD_SELECT_COLS = """
    id, company_name, company_slug, ats_provider, board_token,
    board_url, discovery_source, source_posting_url, first_discovered_at,
    last_discovered_at, verification_status, monitoring_capability,
    last_successful_check, next_scheduled_check, failure_count,
    polling_priority, etag, last_modified, content_fingerprint, active_job_count,
    company_logo_url, company_logo_source, company_logo_verified, company_logo_updated_at,
    company_logo_checked_at
"""


def _row_to_board(row: tuple) -> CompanyBoard:
    return CompanyBoard(
        id=row[0],
        company_name=row[1],
        company_slug=row[2],
        ats_provider=row[3],
        board_token=row[4],
        board_url=row[5],
        discovery_source=row[6],
        source_posting_url=row[7],
        first_discovered_at=row[8],
        last_discovered_at=row[9],
        verification_status=row[10],
        monitoring_capability=row[11],
        last_successful_check=row[12],
        next_scheduled_check=row[13],
        failure_count=row[14],
        polling_priority=row[15],
        etag=row[16],
        last_modified=row[17],
        content_fingerprint=row[18],
        active_job_count=row[19],
        company_logo_url=row[20] if len(row) > 20 else None,
        company_logo_source=row[21] if len(row) > 21 else None,
        company_logo_verified=bool(row[22]) if len(row) > 22 else False,
        company_logo_updated_at=row[23] if len(row) > 23 else None,
        company_logo_checked_at=row[24] if len(row) > 24 else None,
    )


# Providers with verified public listing endpoints eligible for independent monitoring
MONITORABLE_PROVIDERS: frozenset[str] = frozenset({
    "greenhouse",
    "lever",
    "ashby",
    "workable",
    "recruitee",
    "smartrecruiters",
    "teamtailor",
    "personio",
    "pinpointhq",
})

PROVISIONAL_PROVIDERS: frozenset[str] = frozenset({
    "bamboohr",
})


def build_canonical_board_url(ats_provider: str, board_token: str) -> str | None:
    """Build canonical public board URL for a given ATS and token. Returns None if provider lacks public board route."""
    provider = ats_provider.lower().strip()
    token = board_token.strip()
    if provider == "greenhouse":
        return f"https://boards.greenhouse.io/{token}"
    elif provider == "lever":
        return f"https://jobs.lever.co/{token}"
    elif provider == "ashby":
        return f"https://jobs.ashbyhq.com/{token}"
    elif provider == "workable":
        return f"https://apply.workable.com/{token}"
    elif provider == "smartrecruiters":
        return f"https://jobs.smartrecruiters.com/{token}"
    elif provider == "bamboohr":
        return f"https://{token}.bamboohr.com/careers"
    elif provider == "recruitee":
        return f"https://{token}.recruitee.com"
    elif provider == "jobvite":
        return f"https://jobs.jobvite.com/{token}"
    elif provider == "teamtailor":
        return f"https://{token}.teamtailor.com"
    elif provider == "personio":
        return f"https://{token}.jobs.personio.com"
    elif provider == "pinpointhq":
        return f"https://{token}.pinpointhq.com"
    elif provider == "jazzhr":
        return f"https://{token}.applytojob.com"
    # Unverified / non-standardized ATS formats without authentic public board routes:
    # (workday, taleo, sap, avature, jobadder, icims) - do NOT fabricate guessed URLs
    return None


class CompanyBoardRegistry:
    """Persistent SQLite/PostgreSQL registry of employer boards across all ATS platforms."""

    def __init__(
        self,
        db_path: str | None = None,
        *,
        database_url: str | None = None,
        _defer_init: bool = False,
    ):
        self._explicit_db_path = db_path is not None
        self._database_url = database_url
        self.db_path = db_path or settings.sqlite_db_path
        self._monitored_store_version: int = 1
        self._initialized: bool = False
        self._pg_has_title_search_vector: bool | None = None
        if not _defer_init:
            self._ensure_db()

    def _active_pg_url(self) -> str | None:
        if self._database_url:
            return resolve_database_url(self._database_url)
        if self._explicit_db_path:
            return None
        return resolve_database_url()

    def _is_postgres(self) -> bool:
        return self._active_pg_url() is not None

    def get_monitored_store_version(self) -> int:
        """Return the durable cross-process revision counter stored in SQLite/PostgreSQL."""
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

    @contextmanager
    def _get_connection(self, *, operation: str = "connect") -> Iterator[sqlite3.Connection]:
        if not self._initialized and operation != "migrate":
            self._ensure_db()
        pg_url = self._active_pg_url()
        if pg_url:
            with managed_postgres_connection(pg_url) as conn:
                yield conn  # type: ignore[misc]
            return
        safe_path = assert_safe_sqlite_db_path(self.db_path, operation=operation)  # type: ignore[arg-type]
        if safe_path == ":memory:":
            if getattr(self, "_mem_conn", None) is None:
                self._mem_conn = sqlite3.connect(":memory:", timeout=10.0)
            with self._mem_conn:
                yield self._mem_conn
            return
        with managed_sqlite_connection(safe_path, operation=operation) as conn:  # type: ignore[arg-type]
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
        if self._is_postgres():
            self._ensure_postgres_db()
            return
        assert_safe_sqlite_db_path(self.db_path, operation="migrate")
        try:
            with self._get_connection(operation="migrate") as conn:
                # 1. Company boards registry table
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS company_boards (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        company_name TEXT NOT NULL,
                        company_slug TEXT NOT NULL,
                        ats_provider TEXT NOT NULL,
                        board_token TEXT NOT NULL,
                        board_url TEXT NOT NULL,
                        discovery_source TEXT NOT NULL,
                        source_posting_url TEXT,
                        first_discovered_at REAL NOT NULL,
                        last_discovered_at REAL NOT NULL,
                        verification_status TEXT NOT NULL DEFAULT 'candidate',
                        monitoring_capability TEXT NOT NULL DEFAULT 'unsupported',
                        last_successful_check REAL,
                        next_scheduled_check REAL,
                        failure_count INTEGER NOT NULL DEFAULT 0,
                        polling_priority INTEGER NOT NULL DEFAULT 1,
                        etag TEXT,
                        last_modified TEXT,
                        content_fingerprint TEXT,
                        active_job_count INTEGER DEFAULT 0,
                        company_logo_url TEXT,
                        company_logo_source TEXT,
                        company_logo_verified INTEGER NOT NULL DEFAULT 0,
                        company_logo_updated_at REAL,
                        company_logo_checked_at REAL,
                        UNIQUE(ats_provider, board_token)
                    )
                    """
                )
                # Safe additive schema migration for pre-Step-35/36 SQLite DBs
                existing_cols = {
                    r[1] for r in conn.execute("PRAGMA table_info(company_boards)").fetchall()
                }
                for col_name, col_ddl in (
                    ("company_logo_url", "TEXT"),
                    ("company_logo_source", "TEXT"),
                    ("company_logo_verified", "INTEGER NOT NULL DEFAULT 0"),
                    ("company_logo_updated_at", "REAL"),
                    ("company_logo_checked_at", "REAL"),
                ):
                    if col_name not in existing_cols:
                        conn.execute(f"ALTER TABLE company_boards ADD COLUMN {col_name} {col_ddl}")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_boards_provider_token ON company_boards(ats_provider, board_token)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_boards_monitor ON company_boards(verification_status, monitoring_capability, next_scheduled_check)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_boards_company_slug ON company_boards(company_slug)"
                )

                # 2. Durable searchable monitored jobs store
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
                        first_discovered_at REAL NOT NULL,
                        last_checked_at REAL NOT NULL,
                        source_url TEXT NOT NULL,
                        apply_url TEXT,
                        confidence_score REAL,
                        source_evidence TEXT,
                        status TEXT NOT NULL DEFAULT 'active',
                        content_fingerprint TEXT,
                        canonical_json TEXT,
                        detail_status TEXT NOT NULL DEFAULT 'hydrated',
                        detail_last_hydrated_at REAL,
                        detail_retry_count INTEGER NOT NULL DEFAULT 0,
                        detail_next_retry_at REAL,
                        detail_last_error TEXT,
                        widget_location_signature TEXT,
                        listing_item_hash TEXT,
                        missing_confirmation_count INTEGER NOT NULL DEFAULT 0,
                        missing_first_seen_at REAL
                    )
                    """
                )
                existing_job_cols = {
                    r[1] for r in conn.execute("PRAGMA table_info(monitored_jobs)").fetchall()
                }
                for col_name, col_ddl in (
                    ("detail_status", "TEXT NOT NULL DEFAULT 'hydrated'"),
                    ("detail_last_hydrated_at", "REAL"),
                    ("detail_retry_count", "INTEGER NOT NULL DEFAULT 0"),
                    ("detail_next_retry_at", "REAL"),
                    ("detail_last_error", "TEXT"),
                    ("widget_location_signature", "TEXT"),
                    ("listing_item_hash", "TEXT"),
                    ("missing_confirmation_count", "INTEGER NOT NULL DEFAULT 0"),
                    ("missing_first_seen_at", "REAL"),
                ):
                    if col_name not in existing_job_cols:
                        conn.execute(f"ALTER TABLE monitored_jobs ADD COLUMN {col_name} {col_ddl}")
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

                # 3. FTS5 full-text keyword search index with synchronisation triggers
                try:
                    conn.execute(
                        """
                        CREATE VIRTUAL TABLE IF NOT EXISTS monitored_jobs_fts USING fts5(
                            job_id UNINDEXED,
                            title,
                            company_name,
                            location,
                            description,
                            requirements,
                            tokenize='unicode61 remove_diacritics 2'
                        )
                        """
                    )
                    conn.execute(
                        """
                        CREATE TRIGGER IF NOT EXISTS trg_monitored_jobs_ai AFTER INSERT ON monitored_jobs BEGIN
                            INSERT INTO monitored_jobs_fts(job_id, title, company_name, location, description, requirements)
                            VALUES (new.job_id, new.title, new.company_name, new.location, new.description, new.requirements);
                        END;
                        """
                    )
                    conn.execute(
                        """
                        CREATE TRIGGER IF NOT EXISTS trg_monitored_jobs_ad AFTER DELETE ON monitored_jobs BEGIN
                            DELETE FROM monitored_jobs_fts WHERE job_id = old.job_id;
                        END;
                        """
                    )
                    conn.execute(
                        """
                        CREATE TRIGGER IF NOT EXISTS trg_monitored_jobs_au AFTER UPDATE ON monitored_jobs BEGIN
                            DELETE FROM monitored_jobs_fts WHERE job_id = old.job_id;
                            INSERT INTO monitored_jobs_fts(job_id, title, company_name, location, description, requirements)
                            VALUES (new.job_id, new.title, new.company_name, new.location, new.description, new.requirements);
                        END;
                        """
                    )
                except sqlite3.Error as fts_exc:
                    logger.warning(f"Failed to create FTS5 index for monitored_jobs: {fts_exc}")

                # 4. Cross-process atomic leases for scheduler locking across Windows & Linux
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS monitor_leases (
                        lease_name TEXT PRIMARY KEY,
                        holder_id TEXT NOT NULL,
                        acquired_at REAL NOT NULL,
                        expires_at REAL NOT NULL
                    )
                    """
                )

                # 5. Cross-process durable revision metadata for whole-search cache invalidation
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS registry_meta (
                        key TEXT PRIMARY KEY,
                        value INTEGER NOT NULL
                    )
                    """
                )
                conn.execute(
                    "INSERT OR IGNORE INTO registry_meta (key, value) VALUES ('store_version', 1)"
                )
                # Promote pre-existing 'unsupported' or legacy 'provisional' boards whose provider is now monitorable.
                if MONITORABLE_PROVIDERS:
                    placeholders = ",".join("?" for _ in MONITORABLE_PROVIDERS)
                    conn.execute(
                        f"""
                        UPDATE company_boards
                        SET monitoring_capability = 'supported',
                            next_scheduled_check = COALESCE(next_scheduled_check, 0.0)
                        WHERE ats_provider IN ({placeholders})
                          AND monitoring_capability IN ('unsupported', 'provisional')
                        """,
                        tuple(sorted(MONITORABLE_PROVIDERS)),
                    )
                conn.commit()
            self._initialized = True
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.warning(f"Failed to initialize SQLite company_boards table: {exc}")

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
        """
        Registers or updates a discovered company board candidate.
        Returns CompanyBoard instance, or None if the board_token is an invalid placeholder.
        """
        if not ats_provider or not board_token:
            return None

        clean_provider = ats_provider.strip().lower()
        clean_token = board_token.strip().lower()

        # Reject generic stopwords, ATS names, or non-viable board slugs
        if not is_valid_board_slug(clean_provider, clean_token):
            logger.debug(
                f"[registry] Rejected invalid/placeholder board token '{clean_token}' for ATS {clean_provider}"
            )
            return None

        clean_name = company_name.strip() if company_name and company_name.strip() else humanize_slug(clean_token)
        company_slug = clean_token
        resolved_board_url = (
            board_url.strip()
            if isinstance(board_url, str) and board_url.strip().startswith("https://")
            else build_canonical_board_url(clean_provider, clean_token)
        )
        board_url = resolved_board_url
        if not board_url:
            return None
        now = time.time()

        # Determine monitoring capability
        if clean_provider in MONITORABLE_PROVIDERS:
            monitoring_capability = "supported"
        elif clean_provider in PROVISIONAL_PROVIDERS:
            monitoring_capability = "provisional"
        else:
            monitoring_capability = "unsupported"

        clean_logo_url = company_logo_url.strip() if isinstance(company_logo_url, str) and company_logo_url.strip() else None
        clean_logo_src = company_logo_source if clean_logo_url else None
        clean_logo_ver = bool(company_logo_verified) if clean_logo_url else False

        try:
            with self._get_connection() as conn:
                # Check if exists
                cursor = conn.execute(
                    f"""
                    SELECT {_BOARD_SELECT_COLS}
                    FROM company_boards
                    WHERE ats_provider = ? AND board_token = ?
                    """,
                    (clean_provider, clean_token),
                )
                row = cursor.fetchone()
                if row:
                    board = _row_to_board(row)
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
                        clean_logo_url
                        and (not board.company_logo_verified or clean_logo_ver)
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
                            SET last_discovered_at = ?,
                                company_name = ?,
                                source_posting_url = ?,
                                monitoring_capability = ?,
                                company_logo_url = ?,
                                company_logo_source = ?,
                                company_logo_verified = ?,
                                company_logo_updated_at = ?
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
                            SET last_discovered_at = ?,
                                company_name = ?,
                                source_posting_url = ?,
                                monitoring_capability = ?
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

                # New candidate: schedule initial verification check immediately
                insert_cols = """
                    INSERT INTO company_boards (
                        company_name, company_slug, ats_provider, board_token,
                        board_url, discovery_source, source_posting_url,
                        first_discovered_at, last_discovered_at, verification_status,
                        monitoring_capability, next_scheduled_check, failure_count, polling_priority,
                        company_logo_url, company_logo_source, company_logo_verified, company_logo_updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'candidate', ?, ?, 0, 1, ?, ?, ?, ?)
                """
                insert_params = (
                    clean_name,
                    company_slug,
                    clean_provider,
                    clean_token,
                    board_url,
                    discovery_source,
                    source_url,
                    now,
                    now,
                    monitoring_capability,
                    now,  # eligible for check immediately
                    clean_logo_url,
                    clean_logo_src,
                    1 if clean_logo_ver else 0,
                    now if clean_logo_url else None,
                )
                if getattr(conn, "is_postgres", False):
                    cursor = conn.execute(insert_cols + " RETURNING id", insert_params)
                    new_id = int(cursor.fetchone()[0])
                else:
                    cursor = conn.execute(insert_cols, insert_params)
                    new_id = cursor.lastrowid
                conn.commit()
                return CompanyBoard(
                    id=new_id,
                    company_name=clean_name,
                    company_slug=company_slug,
                    ats_provider=clean_provider,
                    board_token=clean_token,
                    board_url=board_url,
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

    def upsert_company_logo(
        self,
        *,
        ats_provider: str,
        board_token: str,
        logo_url: str | None,
        source: str | None = None,
        verified: bool = False,
    ) -> bool:
        """
        Safely update a board's company logo without ever overwriting an existing
        verified logo with an unverified or empty candidate.
        """
        clean_logo = logo_url.strip() if isinstance(logo_url, str) and logo_url.strip() else None
        if not clean_logo:
            return False
        now = time.time()
        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    "SELECT id, company_logo_verified FROM company_boards WHERE ats_provider = ? AND board_token = ?",
                    (ats_provider.strip().lower(), board_token.strip().lower()),
                )
                row = cursor.fetchone()
                if not row:
                    return False
                board_id, existing_verified = row[0], bool(row[1])
                if existing_verified and not verified:
                    return False
                conn.execute(
                    """
                    UPDATE company_boards
                    SET company_logo_url = ?,
                        company_logo_source = ?,
                        company_logo_verified = ?,
                        company_logo_updated_at = ?,
                        company_logo_checked_at = ?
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
        """
        Persist authoritative board name and checked logo state (supporting both verified
        logos and negative-cached empty logo checks without overwriting existing verified logos).
        """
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

                should_update_logo = bool(
                    clean_logo and (not board.company_logo_verified or logo_verified)
                )
                if should_update_logo:
                    conn.execute(
                        """
                        UPDATE company_boards
                        SET company_name = ?,
                            company_logo_url = ?,
                            company_logo_source = ?,
                            company_logo_verified = ?,
                            company_logo_updated_at = ?,
                            company_logo_checked_at = ?
                        WHERE id = ?
                        """,
                        (new_name, clean_logo, logo_source, 1 if logo_verified else 0, now, now, board.id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE company_boards
                        SET company_name = ?,
                            company_logo_checked_at = ?
                        WHERE id = ?
                        """,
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
        """Fetch a board record by provider and token."""
        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    f"""
                    SELECT {_BOARD_SELECT_COLS}
                    FROM company_boards
                    WHERE ats_provider = ? AND board_token = ?
                    """,
                    (ats_provider.lower().strip(), board_token.lower().strip()),
                )
                row = cursor.fetchone()
                if row:
                    return _row_to_board(row)
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] Lookup failed: {exc}")
        return None

    def list_boards(
        self,
        *,
        status: str | None = None,
        monitoring_capability: str | None = None,
        limit: int = 100,
    ) -> list[CompanyBoard]:
        """List registered boards with optional status filtering."""
        boards: list[CompanyBoard] = []
        try:
            with self._get_connection() as conn:
                query = f"SELECT {_BOARD_SELECT_COLS} FROM company_boards"
                params: list = []
                clauses = []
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

                cursor = conn.execute(query, tuple(params))
                for row in cursor.fetchall():
                    boards.append(_row_to_board(row))
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] list_boards failed: {exc}")
        return boards

    def get_due_monitoring_boards(self, limit: int = 20) -> list[CompanyBoard]:
        """
        Fetch supported due boards cleanly without starving unpolled candidates:
        - Verified or previously checked supported boards ordered oldest-due first
        - Unpolled supported candidate boards (last_successful_check IS NULL) interleaved evenly
        - Provisional and unsupported boards are never selected
        """
        now = time.time()
        fetch_cap = max(limit * 3, 60)
        due_verified: list[CompanyBoard] = []
        due_candidates: list[CompanyBoard] = []
        try:
            with self._get_connection() as conn:
                v_rows = conn.execute(
                    f"""
                    SELECT {_BOARD_SELECT_COLS}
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
                due_verified = [_row_to_board(row) for row in v_rows]

                c_rows = conn.execute(
                    f"""
                    SELECT {_BOARD_SELECT_COLS}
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
                due_candidates = [_row_to_board(row) for row in c_rows]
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
        interval_seconds: int = 1800,  # 30 min default
    ) -> None:
        """Records a successful board check, marks board verified, resets failures, and schedules next check with jitter."""
        now = time.time()
        # Apply +/- 10% jitter (min 30s) to avoid thundering herd polling spikes
        jitter_range = max(30, interval_seconds // 10)
        jitter = random.randint(-jitter_range, jitter_range)
        next_check = now + max(300, interval_seconds + jitter)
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
        base_backoff_seconds: int = 900,  # 15 mins base
    ) -> None:
        """Records a failed check, applies exponential backoff, and marks rejected after 5 consecutive failures."""
        now = time.time()
        try:
            with self._get_connection() as conn:
                cursor = conn.execute("SELECT failure_count FROM company_boards WHERE id = ?", (board_id,))
                row = cursor.fetchone()
                current_failures = row[0] if row else 0
                new_failures = current_failures + 1

                # Backoff: 15m * (2 ^ failures), capped at 24 hours (86400s)
                backoff = min(86400, base_backoff_seconds * (2 ** min(new_failures, 6)))
                next_check = now + backoff
                new_status = "rejected" if new_failures >= 5 else "candidate"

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

    def upsert_monitored_jobs_batch(
        self,
        jobs: list[JobListing],
        board_id: int | None = None,
        content_fingerprint: str | None = None,
        *,
        refreshed_job_ids: set[str] | None = None,
        detail_states: dict[str, MonitoredJobDetailState] | None = None,
    ) -> int:
        """
        Persist multiple canonical job listings in a single transaction, bumping
        ``registry_meta.store_version`` once per non-empty batch.
        """
        deduped_jobs: dict[str, JobListing] = {}
        for job in jobs:
            if job and job.id:
                deduped_jobs[job.id.strip()] = job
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
        """
        Inserts or updates a discovered canonical job listing in the persistent monitored store.
        Survives application restarts and tracks full provenance and lifecycle status.
        """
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

    def get_monitored_job(self, job_id: str) -> JobListing | None:
        """Fetch a single monitored job listing from the durable store by canonical ID."""
        try:
            with self._get_connection() as conn:
                cursor = conn.execute("SELECT canonical_json FROM monitored_jobs WHERE job_id = ?", (job_id,))
                row = cursor.fetchone()
                if row and row[0]:
                    return JobListing.model_validate_json(row[0])
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] Failed to get monitored job {job_id}: {exc}")
        return None

    def get_known_publication_dates(self, board_id: int) -> dict[str, str]:
        """Returns mapping of provider_job_id (and full job_id) to ISO posted_at string

        for monitored jobs on this board that have an authoritative publication date.
        """
        dates: dict[str, str] = {}
        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    "SELECT job_id, posted_at FROM monitored_jobs WHERE board_id = ? AND posted_at IS NOT NULL",
                    (board_id,),
                )
                for job_id, posted_at in cursor.fetchall():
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

    def get_monitored_jobs_for_board(
        self,
        board_id: int,
    ) -> dict[str, tuple[JobListing, float]]:
        """
        Return active monitored listings keyed by job_id along with their
        `last_checked_at` epoch timestamp for incremental/rotating revalidation.
        """
        jobs: dict[str, tuple[JobListing, float]] = {}
        try:
            with self._get_connection() as conn:
                rows = conn.execute(
                    """
                    SELECT job_id, canonical_json, last_checked_at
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
                        listing = JobListing.model_validate_json(raw_json)
                    except (ValueError, TypeError):
                        continue
                    jobs[str(job_id_val)] = (listing, float(last_checked_val or 0.0))
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] get_monitored_jobs_for_board failed: {exc}")
        return jobs

    def get_monitored_job_detail_states(
        self,
        board_id: int,
    ) -> dict[str, MonitoredJobDetailState]:
        """Return persisted per-job detail hydration & retry states for active jobs on a board."""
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
                        listing_item_hash=(str(row[7]) if len(row) > 7 and row[7] is not None else None),
                        missing_confirmation_count=int(row[8] or 0) if len(row) > 8 else 0,
                        missing_first_seen_at=(float(row[9]) if len(row) > 9 and row[9] is not None else None),
                    )
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] get_monitored_job_detail_states failed: {exc}")
        return states

    def _has_pg_title_search_vector(self, conn: Any) -> bool:
        """Return whether Postgres ``monitored_jobs`` exposes ``title_search_vector``."""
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
    ) -> list[JobListing]:
        """
        Queries persistent monitored jobs matching keyword, location, remote, platform,
        and date filters using two-phase narrow candidate ranking and top-N hydration.
        """
        candidates: list[_MonitoredCandidate] = []
        seen_ids: set[str] = set()
        relevance_active = settings.relevance_mode.strip().lower() != "off"
        fetch_limit = max(limit * 3, 1) if relevance_active else limit * 2

        query_units: list[tuple[str, tuple[str, ...]]] = []
        if relevance_active:
            raw_units = extract_query_units(query)
            query_units = [
                (collapsed, parts)
                for collapsed, parts in raw_units
                if len(collapsed) > 1 and not collapsed.isdigit()
            ]
            if not query_units and raw_units:
                query_units = [
                    (collapsed, parts)
                    for collapsed, parts in raw_units
                    if collapsed and not collapsed.isdigit()
                ]

        use_pg = self._is_postgres()
        like_op = "ILIKE" if use_pg else "LIKE"
        where_clauses = ["m.status = 'active'"]
        params: list[Any] = []

        if location and location.strip():
            where_clauses.append(f"(m.location {like_op} ? OR m.description {like_op} ?)")
            loc_param = f"%{location.strip()}%"
            params.extend([loc_param, loc_param])

        if is_remote is True:
            where_clauses.append(
                "("
                "m.work_model = 'remote' OR ("
                "(m.work_model IS NULL OR m.work_model NOT IN ('remote', 'hybrid', 'onsite')) "
                f"AND m.location {like_op} '%remote%' "
                f"AND m.location NOT {like_op} '%not remote%' "
                f"AND m.location NOT {like_op} '%hybrid%'"
                ")"
                ")"
            )
        elif is_remote is False:
            where_clauses.append(
                "("
                "m.work_model IN ('hybrid', 'onsite') OR ("
                "(m.work_model IS NULL OR m.work_model NOT IN ('remote', 'hybrid', 'onsite')) "
                f"AND (m.location IS NULL OR (m.location NOT {like_op} '%remote%' OR m.location {like_op} '%not remote%' OR m.location {like_op} '%hybrid%'))"
                ")"
                ")"
            )

        if platforms is not None:
            clean_plats = [p.strip().lower() for p in platforms if p and p.strip()]
            if not clean_plats:
                return []
            placeholders = ",".join("?" for _ in clean_plats)
            where_clauses.append(f"m.ats_provider IN ({placeholders})")
            params.extend(clean_plats)

        if posted_within_days and posted_within_days > 0:
            cutoff = time.time() - (posted_within_days * 86400)
            cutoff_iso = datetime.fromtimestamp(cutoff, tz=timezone.utc).isoformat()
            where_clauses.append("m.posted_at IS NOT NULL AND m.posted_at >= ?")
            params.append(cutoff_iso)

        def _append_narrow_rows(rows: list[Any]) -> None:
            for row in rows:
                job_id_raw, title_raw, comp_raw, posted_raw, first_ts, checked_ts = row[:6]
                job_id = str(job_id_raw or "").strip()
                if not job_id or job_id in seen_ids:
                    continue
                seen_ids.add(job_id)
                title_str = str(title_raw or "")
                candidates.append(
                    _MonitoredCandidate(
                        id=job_id,
                        title=title_str,
                        company=str(comp_raw) if comp_raw is not None else None,
                        posted_at=parse_freshness_timestamp(posted_raw),
                        first_seen_at=parse_freshness_timestamp(first_ts),
                        evergreen_signal=detect_evergreen_signal(title=title_str),
                        first_discovered_at=first_ts,
                        last_checked_at=checked_ts,
                    )
                )

        plan = build_monitored_search_plan(
            query,
            query_units,
            relevance_active=relevance_active,
            like_op=like_op,
        )
        title_order_sql = plan["title_order_sql"]
        title_order_params = plan["title_order_params"]
        where_sql = " AND ".join(where_clauses)

        results: list[JobListing] = []
        try:
            with self._get_connection() as conn:
                use_title_vec = bool(
                    use_pg and relevance_active and self._has_pg_title_search_vector(conn)
                )
                fts_success = False
                if plan["has_terms"]:
                    if use_pg and plan["pg_tsquery"]:
                        vec_col = "m.title_search_vector" if use_title_vec else "m.search_vector"
                        try:
                            sql = (
                                f"SELECT {_NARROW_JOB_COLS} "
                                "FROM monitored_jobs m "
                                f"WHERE {vec_col} @@ to_tsquery('simple', ?) AND {where_sql}"
                                f" ORDER BY {title_order_sql} LIMIT ?"
                            )
                            _append_narrow_rows(
                                conn.execute(
                                    sql,
                                    tuple([plan["pg_tsquery"]] + params + title_order_params + [fetch_limit]),
                                ).fetchall()
                            )
                            if use_title_vec and plan["pg_or_tsquery"] and len(candidates) < fetch_limit:
                                or_ts_sql = (
                                    f"SELECT {_NARROW_JOB_COLS} "
                                    "FROM monitored_jobs m "
                                    f"WHERE m.title_search_vector @@ to_tsquery('simple', ?) AND {where_sql}"
                                    f" ORDER BY {title_order_sql} LIMIT ?"
                                )
                                _append_narrow_rows(
                                    conn.execute(
                                        or_ts_sql,
                                        tuple([plan["pg_or_tsquery"]] + params + title_order_params + [fetch_limit]),
                                    ).fetchall()
                                )
                            fts_success = True
                        except SafetyError:
                            raise
                        except DB_ERRORS as fts_err:
                            logger.debug(f"[registry] Postgres GIN search failed, falling back to ILIKE: {fts_err}")
                            fts_success = False
                    elif not use_pg and plan["fts_query_str"]:
                        try:
                            sql = (
                                f"SELECT {_NARROW_JOB_COLS} "
                                "FROM monitored_jobs m JOIN monitored_jobs_fts f ON m.job_id = f.job_id "
                                f"WHERE monitored_jobs_fts MATCH ? AND {where_sql}"
                                f" ORDER BY {title_order_sql} LIMIT ?"
                            )
                            _append_narrow_rows(
                                conn.execute(
                                    sql,
                                    tuple([plan["fts_query_str"]] + params + title_order_params + [fetch_limit]),
                                ).fetchall()
                            )
                            fts_success = True
                        except SafetyError:
                            raise
                        except DB_ERRORS as fts_err:
                            logger.debug(f"[registry] FTS5 search failed, falling back to LIKE: {fts_err}")
                            fts_success = False

                if not fts_success:
                    like_clauses = where_clauses + plan["like_clauses"]
                    like_params = params + plan["like_params"]
                    try:
                        sql = (
                            f"SELECT {_NARROW_JOB_COLS} "
                            "FROM monitored_jobs m WHERE "
                            + " AND ".join(like_clauses)
                            + f" ORDER BY {title_order_sql} LIMIT ?"
                        )
                        _append_narrow_rows(
                            conn.execute(sql, tuple(like_params + title_order_params + [fetch_limit])).fetchall()
                        )
                    except SafetyError:
                        raise
                    except DB_ERRORS as sql_err:
                        logger.warning(f"[registry] Monitored jobs search failed: {sql_err}")
                        if raise_on_error:
                            raise

                # Catch hyphen/space-collapsed title/company compounds unless title_search_vector GIN handles them
                if relevance_active and plan["compound_clauses"] and not (use_pg and use_title_vec):
                    comp_clauses = where_clauses + plan["compound_clauses"]
                    comp_params = params + plan["compound_params"]
                    try:
                        sql = (
                            f"SELECT {_NARROW_JOB_COLS} "
                            "FROM monitored_jobs m WHERE "
                            + " AND ".join(comp_clauses)
                            + f" ORDER BY {title_order_sql} LIMIT ?"
                        )
                        _append_narrow_rows(
                            conn.execute(sql, tuple(comp_params + title_order_params + [fetch_limit])).fetchall()
                        )
                        if len(plan["compound_clauses"]) >= 2 and len(candidates) < fetch_limit:
                            or_clause = "(" + " OR ".join(plan["compound_clauses"]) + ")"
                            or_sql = (
                                f"SELECT {_NARROW_JOB_COLS} "
                                "FROM monitored_jobs m WHERE "
                                + " AND ".join(where_clauses + [or_clause])
                                + f" ORDER BY {title_order_sql} LIMIT ?"
                            )
                            _append_narrow_rows(
                                conn.execute(
                                    or_sql,
                                    tuple(params + plan["compound_params"] + title_order_params + [fetch_limit]),
                                ).fetchall()
                            )
                    except SafetyError:
                        raise
                    except DB_ERRORS as comp_err:
                        logger.debug(f"[registry] Compound title search failed: {comp_err}")
                        if raise_on_error:
                            raise

                if not candidates:
                    return []

                ranked_candidates = (
                    filter_and_rank_by_relevance(query, candidates, mode=settings.relevance_mode)
                    if relevance_active
                    else sort_jobs_by_freshness(candidates)
                )
                if not ranked_candidates:
                    return []

                selected_candidates = ranked_candidates if exclude_keywords else ranked_candidates[:limit]
                selected_ids = [c.id for c in selected_candidates]
                hydrated_by_id: dict[str, JobListing] = {}
                try:
                    for start in range(0, len(selected_ids), 200):
                        chunk = selected_ids[start : start + 200]
                        placeholders = ",".join("?" for _ in chunk)
                        rows = conn.execute(
                            "SELECT m.job_id, m.canonical_json, m.first_discovered_at, m.last_checked_at "
                            f"FROM monitored_jobs m WHERE m.job_id IN ({placeholders})",
                            tuple(chunk),
                        ).fetchall()
                        for job_id_raw, json_data, first_ts, checked_ts in rows:
                            try:
                                job = JobListing.model_validate_json(json_data)
                            except (ValueError, TypeError):
                                continue
                            hydrated_by_id[str(job_id_raw).strip()] = hydrate_listing_freshness(
                                job,
                                first_discovered_at=first_ts,
                                last_checked_at=checked_ts,
                            )
                except SafetyError:
                    raise
                except DB_ERRORS as hyd_err:
                    logger.warning(f"[registry] Monitored jobs hydration failed: {hyd_err}")
                    if raise_on_error:
                        raise

                for cand_id in selected_ids:
                    hydrated = hydrated_by_id.get(cand_id)
                    if hydrated is not None:
                        results.append(hydrated)
        except SafetyError:
            raise
        except DB_ERRORS as conn_err:
            logger.warning(f"[registry] Monitored jobs search failed: {conn_err}")
            if raise_on_error:
                raise
            return []

        if exclude_keywords:
            ex_low = [ek.strip().lower() for ek in exclude_keywords if ek and ek.strip()]
            filtered: list[JobListing] = []
            for j in results:
                t_low = (j.title or "").lower()
                d_low = (j.description or "").lower()
                if any(ek in t_low or ek in d_low for ek in ex_low):
                    continue
                filtered.append(j)
            results = filtered

        if relevance_active:
            results = filter_and_rank_by_relevance(
                query,
                results,
                mode=settings.relevance_mode,
            )
            return results[:limit]

        return sort_jobs_by_freshness(results)[:limit]

    def reconcile_missing_jobs(
        self,
        board_id: int,
        active_job_ids: set[str],
        *,
        confirm_threshold: int = 1,
    ) -> tuple[int, int]:
        """
        Reconcile active jobs on ``board_id`` against ``active_job_ids`` from a
        complete snapshot.

        When ``confirm_threshold <= 1`` (default for single-snapshot providers),
        missing jobs close immediately. When ``confirm_threshold > 1`` (e.g. 2 for
        SmartRecruiters offset-pagination safety), a job missing from one valid
        complete snapshot increments its durable ``missing_confirmation_count``
        while remaining ``active``; seeing it again resets the counter, and
        reaching ``confirm_threshold`` consecutive independent missing observations
        marks it ``closed``.

        Returns ``(closed_count, remaining_missing_candidates_count)``.
        Raises on persistence failure when ``confirm_threshold > 1`` so callers
        do not treat a failed lifecycle reconciliation as a successful poll.
        """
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
                        SET missing_confirmation_count = 0,
                            missing_first_seen_at = NULL
                        WHERE board_id = ?
                          AND status = 'active'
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
                    WHERE board_id = ?
                      AND status = 'active'
                      {missing_filter}
                    """,
                    missing_params,
                )

                cur_close = conn.execute(
                    """
                    UPDATE monitored_jobs
                    SET status = 'closed',
                        last_checked_at = ?
                    WHERE board_id = ?
                      AND status = 'active'
                      AND missing_confirmation_count >= ?
                    """,
                    (now, board_id, threshold),
                )
                closed_count = max(0, cur_close.rowcount or 0)
                if closed_count > 0:
                    conn.execute(
                        "UPDATE registry_meta SET value = value + 1 WHERE key = 'store_version'"
                    )

                cand_row = conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM monitored_jobs
                    WHERE board_id = ?
                      AND status = 'active'
                      AND missing_confirmation_count > 0
                    """,
                    (board_id,),
                ).fetchone()
                candidate_count = int(cand_row[0] or 0) if cand_row else 0
                conn.commit()
            if closed_count > 0:
                logger.info(
                    f"[registry] Confirmed and marked {closed_count} jobs closed for board {board_id} "
                    f"(threshold={threshold})"
                )
            return closed_count, candidate_count
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.warning(f"[registry] Failed to reconcile missing jobs for board {board_id}: {exc}")
            raise

    def mark_missing_jobs_closed(self, board_id: int, active_job_ids: set[str]) -> int:
        """
        Marks active jobs belonging to a board that are missing from the latest check as 'closed'.
        Preserves complete history without deleting rows (ADR 0001).
        """
        now = time.time()
        try:
            with self._get_connection() as conn:
                if not active_job_ids:
                    cursor = conn.execute(
                        "UPDATE monitored_jobs SET status = 'closed', last_checked_at = ? WHERE board_id = ? AND status = 'active'",
                        (now, board_id),
                    )
                else:
                    placeholders = ",".join("?" for _ in active_job_ids)
                    cursor = conn.execute(
                        f"UPDATE monitored_jobs SET status = 'closed', last_checked_at = ? WHERE board_id = ? AND status = 'active' AND job_id NOT IN ({placeholders})",
                        (now, board_id, *active_job_ids),
                    )
                closed_count = cursor.rowcount
                if closed_count > 0:
                    conn.execute(
                        "UPDATE registry_meta SET value = value + 1 WHERE key = 'store_version'"
                    )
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
        """Mark an active monitored job closed by canonical job_id or URL without deleting it."""
        now = time.time()
        provider = ats_provider.strip().lower()
        closed_count = 0
        try:
            with self._get_connection() as conn:
                if job_id:
                    cur = conn.execute(
                        """
                        UPDATE monitored_jobs
                        SET status = 'closed', last_checked_at = ?
                        WHERE job_id = ? AND ats_provider = ? AND status = 'active'
                        """,
                        (now, job_id.strip(), provider),
                    )
                    closed_count += max(0, cur.rowcount or 0)
                if closed_count == 0 and url:
                    clean_url = url.strip()
                    cur = conn.execute(
                        """
                        UPDATE monitored_jobs
                        SET status = 'closed', last_checked_at = ?
                        WHERE (source_url = ? OR apply_url = ?) AND ats_provider = ? AND status = 'active'
                        """,
                        (now, clean_url, clean_url, provider),
                    )
                    closed_count += max(0, cur.rowcount or 0)
                if closed_count > 0:
                    conn.execute(
                        "UPDATE registry_meta SET value = value + 1 WHERE key = 'store_version'"
                    )
                    conn.commit()
            return closed_count
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.warning(f"[registry] Failed to mark monitored job closed ({provider}): {exc}")
            return 0

    def acquire_lease(self, lease_name: str, holder_id: str, ttl_seconds: float = 60.0) -> bool:
        """
        Cross-process atomic lease acquisition in SQLite.
        Works across Windows, Linux, FastAPI workers, and CLI daemons without PID signals.
        """
        now = time.time()
        expires_at = now + ttl_seconds
        try:
            with self._get_connection() as conn:
                conn.execute("DELETE FROM monitor_leases WHERE expires_at < ?", (now,))
                conn.execute(
                    "INSERT INTO monitor_leases (lease_name, holder_id, acquired_at, expires_at) VALUES (?, ?, ?, ?) ON CONFLICT (lease_name) DO NOTHING",
                    (lease_name, holder_id, now, expires_at),
                )
                conn.execute(
                    "UPDATE monitor_leases SET expires_at = ? WHERE lease_name = ? AND holder_id = ?",
                    (expires_at, lease_name, holder_id),
                )
                conn.commit()

                cursor = conn.execute("SELECT holder_id FROM monitor_leases WHERE lease_name = ?", (lease_name,))
                row = cursor.fetchone()
                return bool(row and row[0] == holder_id)
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.warning(f"[registry] Error acquiring lease '{lease_name}' for '{holder_id}': {exc}")
            return False

    def renew_lease(self, lease_name: str, holder_id: str, ttl_seconds: float = 60.0) -> bool:
        """Heartbeat renewal for an active lease."""
        now = time.time()
        expires_at = now + ttl_seconds
        try:
            with self._get_connection() as conn:
                cursor = conn.execute(
                    "UPDATE monitor_leases SET expires_at = ? WHERE lease_name = ? AND holder_id = ?",
                    (expires_at, lease_name, holder_id),
                )
                conn.commit()
                return cursor.rowcount > 0
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.warning(f"[registry] Error renewing lease '{lease_name}' for '{holder_id}': {exc}")
            return False

    def release_lease(self, lease_name: str, holder_id: str) -> None:
        """Explicit graceful release of a lease."""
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
        """Provides status metrics on registered boards, scheduling latency, throughput limits, and monitored jobs."""
        now = time.time()
        hourly_capacity = int((3600 / max(1, settings.monitoring_interval_seconds)) * settings.monitoring_batch_size)
        checks_per_board_hour = 3600.0 / max(1, settings.monitoring_board_interval_seconds)
        sustainable_boards = int(hourly_capacity / max(0.01, checks_per_board_hour))

        stats = {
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
        """Clear registry table (used in tests)."""
        try:
            with self._get_connection() as conn:
                conn.execute("DELETE FROM monitored_jobs")
                conn.execute("DELETE FROM company_boards")
                if not getattr(conn, "is_postgres", False):
                    try:
                        conn.execute("DELETE FROM monitored_jobs_fts")
                    except sqlite3.Error:
                        pass
                conn.execute("DELETE FROM monitor_leases")
                conn.execute(
                    "UPDATE registry_meta SET value = value + 1 WHERE key = 'store_version'"
                )
                conn.commit()
            self._pg_has_title_search_vector = None
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"[registry] Clear failed: {exc}")


company_board_registry = CompanyBoardRegistry(_defer_init=True)
