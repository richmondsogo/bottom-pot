"""PostgreSQL email subscription store with opt-in, unsubscribe, and instant delete."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from src.storage.db_conn import managed_postgres_connection


def ensure_subscriptions_table(conn) -> None:
    """Create and idempotently migrate the PostgreSQL ``subscriptions`` table."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS subscriptions (
            id SERIAL PRIMARY KEY,
            email TEXT NOT NULL,
            search_query TEXT NOT NULL DEFAULT '',
            subscribed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            consent BOOLEAN NOT NULL DEFAULT TRUE,
            unsubscribe_token TEXT
        )
        """
    )
    conn.execute("ALTER TABLE subscriptions ADD COLUMN IF NOT EXISTS consent BOOLEAN NOT NULL DEFAULT TRUE")
    conn.execute("ALTER TABLE subscriptions ADD COLUMN IF NOT EXISTS unsubscribe_token TEXT")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_subscriptions_subscribed_at ON subscriptions(subscribed_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_subscriptions_unsubscribe_token ON subscriptions(unsubscribe_token)"
    )


def save_subscription(
    email: str,
    search_query: str = "",
    *,
    consent: bool = True,
    unsubscribe_token: str | None = None,
    database_url: str | None = None,
) -> str:
    """Persist a subscription entry to PostgreSQL."""
    safe_query = (search_query or "").strip()
    token = (unsubscribe_token or secrets.token_urlsafe(24)).strip()
    subscribed_at = datetime.now(timezone.utc)
    with managed_postgres_connection(database_url) as conn:
        ensure_subscriptions_table(conn)
        conn.execute(
            """
            INSERT INTO subscriptions (email, search_query, subscribed_at, consent, unsubscribe_token)
            VALUES (?, ?, ?, ?, ?)
            """,
            (str(email).strip(), safe_query, subscribed_at, bool(consent), token),
        )
    return "postgres"


def delete_subscription(
    *,
    email: str | None = None,
    unsubscribe_token: str | None = None,
    database_url: str | None = None,
) -> int:
    """One-click unsubscribe or instant right-to-erasure delete in PostgreSQL."""
    clean_email = (email or "").strip().lower()
    clean_token = (unsubscribe_token or "").strip()
    if not clean_email and not clean_token:
        return 0

    with managed_postgres_connection(database_url) as conn:
        ensure_subscriptions_table(conn)
        if clean_token:
            cur = conn.execute(
                "DELETE FROM subscriptions WHERE unsubscribe_token = ?",
                (clean_token,),
            )
        else:
            cur = conn.execute(
                "DELETE FROM subscriptions WHERE LOWER(email) = ?",
                (clean_email,),
            )
        return max(0, int(cur.rowcount or 0))
