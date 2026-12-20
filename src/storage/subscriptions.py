"""Email subscription persistence with NDPA/GDPR/PIPEDA opt-in, unsubscribe, and instant delete."""

from __future__ import annotations

import csv
import os
import secrets
import threading
from datetime import datetime, timezone

from src.core.settings import settings
from src.safety.db_safety import assert_safe_subscriptions_path
from src.storage.db_conn import managed_postgres_connection, resolve_database_url

_SUBSCRIBE_LOCK = threading.Lock()
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_CSV_HEADER = ["email", "search_query", "subscribed_at", "consent", "unsubscribe_token"]


def sanitize_csv_cell(value: str) -> str:
    """Neutralize leading spreadsheet formula characters before writing CSV fields."""
    if value and value.startswith(_CSV_FORMULA_PREFIXES):
        return f"'{value}"
    return value


def ensure_subscriptions_table(conn) -> None:
    """Create and idempotently migrate PostgreSQL ``subscriptions`` compliance columns."""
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
    subscriptions_file: str | None = None,
) -> str:
    """Persist a subscription entry and return the backend used (``'postgres'`` or ``'csv'``)."""
    safe_query = (search_query or "").strip()
    token = (unsubscribe_token or secrets.token_urlsafe(24)).strip()
    if subscriptions_file is None:
        pg_url = resolve_database_url(database_url)
        if pg_url:
            subscribed_at = datetime.now(timezone.utc)
            with managed_postgres_connection(pg_url) as conn:
                ensure_subscriptions_table(conn)
                conn.execute(
                    """
                    INSERT INTO subscriptions (email, search_query, subscribed_at, consent, unsubscribe_token)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (str(email).strip(), safe_query, subscribed_at, bool(consent), token),
                )
            return "postgres"

    target_file = subscriptions_file or settings.subscriptions_file
    safe_subs_path = assert_safe_subscriptions_path(target_file)
    csv_email = sanitize_csv_cell(str(email).strip())
    csv_query = sanitize_csv_cell(safe_query)
    subscribed_at_iso = datetime.now(timezone.utc).isoformat()
    with _SUBSCRIBE_LOCK:
        parent = os.path.dirname(safe_subs_path)
        if parent and not os.path.exists(parent):
            os.makedirs(parent, exist_ok=True)
        file_exists = os.path.isfile(safe_subs_path)
        with open(safe_subs_path, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if not file_exists:
                writer.writerow(_CSV_HEADER)
            writer.writerow([csv_email, csv_query, subscribed_at_iso, "true" if consent else "false", token])
    return "csv"


def delete_subscription(
    *,
    email: str | None = None,
    unsubscribe_token: str | None = None,
    database_url: str | None = None,
    subscriptions_file: str | None = None,
) -> int:
    """One-click unsubscribe or instant right-to-erasure delete (NDPA / GDPR / PIPEDA)."""
    clean_email = (email or "").strip().lower()
    clean_token = (unsubscribe_token or "").strip()
    if not clean_email and not clean_token:
        return 0

    if subscriptions_file is None:
        pg_url = resolve_database_url(database_url)
        if pg_url:
            with managed_postgres_connection(pg_url) as conn:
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

    target_file = subscriptions_file or settings.subscriptions_file
    safe_subs_path = assert_safe_subscriptions_path(target_file)
    if not os.path.isfile(safe_subs_path):
        return 0

    deleted = 0
    with _SUBSCRIBE_LOCK:
        with open(safe_subs_path, "r", newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        if not rows:
            return 0
        header = rows[0]
        kept = [header]
        for row in rows[1:]:
            row_email = (row[0] if len(row) > 0 else "").lstrip("'").strip().lower()
            row_token = (row[4] if len(row) > 4 else "").strip()
            match_token = bool(clean_token and row_token and secrets.compare_digest(row_token, clean_token))
            match_email = bool(clean_email and row_email == clean_email)
            if match_token or match_email:
                deleted += 1
                continue
            kept.append(row)
        with open(safe_subs_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerows(kept)
    return deleted
