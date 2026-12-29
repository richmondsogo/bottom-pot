"""PostgreSQL connection pooling and transaction management."""

from __future__ import annotations

import atexit
import os
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator

import psycopg2
import psycopg2.extras
from psycopg2.pool import ThreadedConnectionPool

from src.core.exceptions import SafetyError
from src.core.settings import settings

DB_ERRORS: tuple[type[BaseException], ...] = (
    psycopg2.Error,
    OSError,
    ValueError,
    TypeError,
)

_PG_POOLS_LOCK = threading.RLock()
_PG_POOLS: dict[str, ThreadedConnectionPool] = {}
_PG_LAST_OK: dict[int, float] = {}
_PG_HEALTHCHECK_INTERVAL_S = 15.0


def _is_pg_dsn(value: str | None) -> bool:
    if not isinstance(value, str):
        return False
    lowered = value.strip().lower()
    return lowered.startswith("postgres://") or lowered.startswith("postgresql://")


def resolve_database_url(explicit_url: str | None = None) -> str | None:
    """Resolve the active PostgreSQL DSN from explicit arg, settings, or environment."""
    if isinstance(explicit_url, str) and explicit_url.strip():
        return explicit_url.strip() if _is_pg_dsn(explicit_url) else None

    for candidate in (
        settings.database_url,
        os.environ.get("DATABASE_URL", ""),
        os.environ.get("POSTGRES_URL", ""),
    ):
        if _is_pg_dsn(candidate):
            return candidate.strip()
    return None


def require_database_url(explicit_url: str | None = None) -> str:
    """Return a valid PostgreSQL DSN or fail fast with a clear configuration error."""
    dsn = resolve_database_url(explicit_url)
    if not dsn:
        raise RuntimeError(
            "DATABASE_URL (PostgreSQL) is required. Set DATABASE_URL in your environment or .env."
        )
    return dsn


def is_postgres_enabled(explicit_url: str | None = None) -> bool:
    """Return True when a PostgreSQL DSN is configured."""
    return resolve_database_url(explicit_url) is not None


def qmark_to_pyformat(sql: str, *, has_params: bool = True) -> str:
    """Translate ``?`` placeholders into psycopg2 ``%s`` placeholders safely."""
    out: list[str] = []
    in_quote = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_quote and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_quote = not in_quote
            i += 1
            continue
        if ch == "?" and not in_quote:
            out.append("%s")
        elif ch == "%" and has_params:
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class PostgresConnectionWrapper:
    """Thin psycopg2 connection wrapper with cursor tracking and ``execute_values``."""

    is_postgres: bool = True

    def __init__(self, raw_conn: Any) -> None:
        self._conn = raw_conn
        self._cursors: list[Any] = []

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] | None = None) -> Any:
        param_tuple = tuple(params) if params else None
        pg_sql = qmark_to_pyformat(sql, has_params=bool(param_tuple))
        cur = self._conn.cursor()
        self._cursors.append(cur)
        if param_tuple:
            cur.execute(pg_sql, param_tuple)
        else:
            cur.execute(pg_sql)
        return cur

    def execute_values(
        self,
        sql: str,
        rows: list[tuple[Any, ...]],
        *,
        page_size: int = 200,
    ) -> None:
        if not rows:
            return
        cur = self._conn.cursor()
        self._cursors.append(cur)
        psycopg2.extras.execute_values(cur, sql, rows, page_size=page_size)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close_cursors(self) -> None:
        for cur in self._cursors:
            try:
                cur.close()
            except DB_ERRORS:
                pass
        self._cursors.clear()


def _get_or_create_pool(db_url: str) -> ThreadedConnectionPool:
    with _PG_POOLS_LOCK:
        pool = _PG_POOLS.get(db_url)
        if pool is None or getattr(pool, "closed", False):
            pool = ThreadedConnectionPool(
                minconn=1,
                maxconn=10,
                dsn=db_url,
                connect_timeout=10,
                keepalives=1,
                keepalives_idle=20,
                keepalives_interval=5,
                keepalives_count=3,
            )
            _PG_POOLS[db_url] = pool
        return pool


def _acquire_healthy_pg_conn(pool: ThreadedConnectionPool) -> Any:
    """Borrow a live connection from the pool, draining stale sockets before returning."""
    now = time.monotonic()
    max_attempts = max(3, int(getattr(pool, "maxconn", 10)) + 1)
    for _ in range(max_attempts):
        conn = pool.getconn()
        if getattr(conn, "closed", 0) == 0:
            last_ok = _PG_LAST_OK.get(id(conn), 0.0)
            if (now - last_ok) < _PG_HEALTHCHECK_INTERVAL_S:
                return conn
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                conn.rollback()
                _PG_LAST_OK[id(conn)] = now
                return conn
            except DB_ERRORS:
                pass
        _PG_LAST_OK.pop(id(conn), None)
        try:
            pool.putconn(conn, close=True)
        except DB_ERRORS:
            pass
    conn = pool.getconn()
    try:
        if getattr(conn, "closed", 0) != 0:
            raise psycopg2.OperationalError("PostgreSQL pool returned a closed connection")
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
        conn.rollback()
        _PG_LAST_OK[id(conn)] = time.monotonic()
        return conn
    except DB_ERRORS:
        _PG_LAST_OK.pop(id(conn), None)
        try:
            pool.putconn(conn, close=True)
        except DB_ERRORS:
            pass
        raise


@contextmanager
def managed_postgres_connection(db_url: str | None = None) -> Iterator[PostgresConnectionWrapper]:
    """Borrow a pooled psycopg2 connection, commit on success, and discard broken sockets."""
    resolved = require_database_url(db_url)
    pool = _get_or_create_pool(resolved)
    raw_conn = _acquire_healthy_pg_conn(pool)
    wrapper = PostgresConnectionWrapper(raw_conn)
    committed = False
    broken = False
    try:
        yield wrapper
        if getattr(raw_conn, "closed", 0) == 0:
            raw_conn.commit()
        committed = True
    except SafetyError:
        raise
    except DB_ERRORS:
        broken = True
        raise
    finally:
        if not committed and getattr(raw_conn, "closed", 0) == 0:
            try:
                raw_conn.rollback()
            except DB_ERRORS:
                broken = True
        wrapper.close_cursors()
        is_closed = broken or getattr(raw_conn, "closed", 0) != 0
        if is_closed:
            _PG_LAST_OK.pop(id(raw_conn), None)
        elif committed:
            _PG_LAST_OK[id(raw_conn)] = time.monotonic()
        try:
            pool.putconn(raw_conn, close=is_closed)
        except DB_ERRORS:
            pass


def close_postgres_pools() -> None:
    """Close all pooled PostgreSQL connections cleanly."""
    with _PG_POOLS_LOCK:
        for pool in _PG_POOLS.values():
            try:
                pool.closeall()
            except DB_ERRORS:
                pass
        _PG_POOLS.clear()


atexit.register(close_postgres_pools)
