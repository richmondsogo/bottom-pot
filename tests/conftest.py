"""Real PostgreSQL test harness — zero SQLite, zero fake DB shims."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

os.environ["TESTING"] = "1"
os.environ.setdefault("ADMIN_PASSWORD", "test-admin-password-123")
os.environ.setdefault("ADMIN_SESSION_SECRET", "test-admin-session-secret-at-least-32-chars")
os.environ.setdefault("CRON_SECRET", "test-cron-secret-123")
os.environ.setdefault("SERPER_MODE", "cache_only")

from src.api.rate_limit import limiter  # noqa: E402
from src.core.http_resilience import resilience_manager  # noqa: E402
from src.core.settings import settings  # noqa: E402
from src.discovery.serper_enrichment import _cache  # noqa: E402
from src.storage.admin_ops_store import ensure_audit_log_table  # noqa: E402
from src.storage.cache_store import CacheStore, cache_store  # noqa: E402
from src.storage.companies_store import ensure_companies_table  # noqa: E402
from src.storage.company_board_registry import (  # noqa: E402
    CompanyBoardRegistry,
    company_board_registry,
)
from src.storage.db_conn import managed_postgres_connection, resolve_database_url  # noqa: E402
from src.storage.eligibility_budget import ensure_budget_tables  # noqa: E402
from src.storage.eligibility_llm_store import ensure_table as ensure_llm_cache_table  # noqa: E402
from src.storage.eligibility_state_machine import ensure_state_tables  # noqa: E402
from src.storage.job_reports_store import ensure_job_reports_table  # noqa: E402
from src.storage.subscriptions import ensure_subscriptions_table  # noqa: E402

_TRUNCATE_TABLES = (
    "monitored_jobs",
    "company_boards",
    "monitor_leases",
    "serper_cache",
    "serper_daily_budget",
    "url_cache",
    "subscriptions",
    "companies",
    "job_reports",
    "admin_audit_log",
    "eligibility_llm_cache",
    "eligibility_spend_ledger",
    "eligibility_budget_reservations",
    "enrichment_job_states",
    "enrichment_batches",
    "job_short_links",
    "job_repost_fingerprints",
    "fx_rates",
)


def _active_test_db_url() -> str | None:
    return resolve_database_url(os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL"))


@pytest.fixture(scope="session")
def pg_url() -> str:
    dsn = _active_test_db_url()
    if not dsn:
        pytest.skip("DATABASE_URL (PostgreSQL) is not set; skipping real-Postgres tests.")
    settings.database_url = dsn
    settings.serper_mode = "cache_only"
    settings.admin_password = os.environ["ADMIN_PASSWORD"]
    settings.admin_session_secret = os.environ["ADMIN_SESSION_SECRET"]
    settings.cron_secret = os.environ["CRON_SECRET"]

    reg = CompanyBoardRegistry(database_url=dsn, _defer_init=True)
    reg.ensure_schema()
    cs = CacheStore(database_url=dsn, _defer_init=True)
    cs.ensure_schema()
    with managed_postgres_connection(dsn) as conn:
        from src.api.seo_pages import ensure_short_link_table
        from src.extraction.fx_rates import ensure_fx_table
        from src.extraction.ghost_detector import ensure_repost_table

        ensure_subscriptions_table(conn)
        ensure_companies_table(conn)
        ensure_job_reports_table(conn)
        ensure_audit_log_table(conn)
        ensure_llm_cache_table(conn)
        ensure_budget_tables(conn)
        ensure_state_tables(conn)
        ensure_short_link_table(conn)
        ensure_repost_table(conn)
        ensure_fx_table(conn)
        conn.commit()
    return dsn


@pytest.fixture()
def clean_pg(pg_url: str) -> Iterator[str]:
    """Reset PostgreSQL tables and in-memory caches before every integration test."""
    _cache.clear()
    resilience_manager.reset()
    limiter.reset()
    company_board_registry._database_url = pg_url
    company_board_registry._initialized = True
    cache_store._database_url = pg_url
    cache_store._initialized = True

    with managed_postgres_connection(pg_url) as conn:
        for table in _TRUNCATE_TABLES:
            conn.execute(f"DELETE FROM {table}")
        conn.execute("UPDATE registry_meta SET value = 1 WHERE key = 'store_version'")
        conn.commit()
    yield pg_url
