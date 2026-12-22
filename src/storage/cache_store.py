"""PostgreSQL cache and daily budget store for Serper calls and enriched job URLs."""

from __future__ import annotations

import json
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

from loguru import logger

from src.core.exceptions import SafetyError
from src.core.models import JobListing
from src.core.settings import settings
from src.storage.db_conn import (
    DB_ERRORS,
    PostgresConnectionWrapper,
    managed_postgres_connection,
)
from src.storage.subscriptions import ensure_subscriptions_table

URL_CACHE_VERSION: str = "v3"
BOARD_PROBE_NEGATIVE_CACHE_PREFIX: str = "board-neg-v1:"


def _board_probe_neg_key(provider: str, slug: str) -> str:
    return f"{BOARD_PROBE_NEGATIVE_CACHE_PREFIX}{provider.strip().lower()}:{slug.strip().lower()}"


def _serialize_url_cache_listing(listing: JobListing) -> str:
    data = listing.model_dump(mode="json", exclude={"field_evidence"}, exclude_none=True)
    data["_url_cache_version"] = URL_CACHE_VERSION
    return json.dumps(data, separators=(",", ":"))


def _deserialize_url_cache_listing(raw_json: str) -> JobListing | None:
    try:
        data = json.loads(raw_json)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict) or data.get("_url_cache_version") != URL_CACHE_VERSION:
        return None
    data.pop("_url_cache_version", None)
    try:
        return JobListing.model_validate(data)
    except (ValueError, TypeError):
        return None


class CacheStore:
    """PostgreSQL-backed cache for Serper responses, daily budgets, URL enrichment, and probe negatives."""

    def __init__(
        self,
        *,
        database_url: str | None = None,
        _defer_init: bool = False,
        auto_migrate_postgres: bool = False,
    ) -> None:
        self._database_url = database_url
        self._budget_lock = threading.Lock()
        self._initialized = False
        self._auto_migrate_postgres = auto_migrate_postgres
        if not _defer_init:
            self._ensure_db()

    def ensure_schema(self) -> None:
        """Create cache tables idempotently in PostgreSQL."""
        self._ensure_db(allow_ddl=True)

    @contextmanager
    def _get_connection(self, *, operation: str = "connect") -> Iterator[PostgresConnectionWrapper]:
        if not self._initialized and operation != "migrate":
            self._ensure_db()
        with managed_postgres_connection(self._database_url) as conn:
            yield conn

    def _ensure_db(self, *, allow_ddl: bool = False) -> None:
        if not allow_ddl and not self._auto_migrate_postgres:
            self._initialized = True
            return
        try:
            with self._get_connection(operation="migrate") as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS serper_cache (
                        key TEXT PRIMARY KEY,
                        response_json TEXT NOT NULL,
                        created_at DOUBLE PRECISION NOT NULL,
                        expires_at DOUBLE PRECISION NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS serper_daily_budget (
                        day_utc TEXT PRIMARY KEY,
                        call_count INTEGER NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS url_cache (
                        url TEXT PRIMARY KEY,
                        listing_json TEXT NOT NULL,
                        created_at DOUBLE PRECISION NOT NULL,
                        expires_at DOUBLE PRECISION NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_url_cache_expires_at ON url_cache(expires_at)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_serper_cache_expires_at ON serper_cache(expires_at)"
                )
                ensure_subscriptions_table(conn)
                conn.commit()
            self._initialized = True
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.warning(f"Failed to initialize PostgreSQL cache tables: {exc}")

    # ── Serper Cache ────────────────────────────────────────────────────────

    def get_serper_cache(self, key: str) -> dict | None:
        try:
            now = time.time()
            with self._get_connection() as conn:
                row = conn.execute(
                    "SELECT response_json FROM serper_cache WHERE key = ? AND expires_at > ?",
                    (key, now),
                ).fetchone()
                if row:
                    return json.loads(row[0])
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"Serper cache lookup failed for {key}: {exc}")
        return None

    def get_serper_cache_batch(self, keys: list[str] | tuple[str, ...]) -> dict[str, dict]:
        ordered_keys = list(dict.fromkeys(k for k in keys if k))
        if not ordered_keys:
            return {}
        hits: dict[str, dict] = {}
        try:
            now = time.time()
            with self._get_connection() as conn:
                for start in range(0, len(ordered_keys), 200):
                    chunk = ordered_keys[start : start + 200]
                    placeholders = ",".join("?" for _ in chunk)
                    rows = conn.execute(
                        f"SELECT key, response_json FROM serper_cache WHERE key IN ({placeholders}) AND expires_at > ?",
                        tuple(chunk + [now]),
                    ).fetchall()
                    for stored_key, raw_json in rows:
                        try:
                            hits[str(stored_key)] = json.loads(raw_json)
                        except (ValueError, TypeError):
                            continue
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"Batch Serper cache lookup failed: {exc}")
        return hits

    def set_serper_cache(
        self,
        key: str,
        data: dict,
        ttl_hours: float | None = None,
    ) -> None:
        try:
            ttl = ttl_hours if ttl_hours is not None else settings.serper_cache_ttl_hours
            now = time.time()
            expires_at = now + (ttl * 3600)
            payload = json.dumps(data)
            with self._get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO serper_cache (key, response_json, created_at, expires_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        response_json = excluded.response_json,
                        created_at = excluded.created_at,
                        expires_at = excluded.expires_at
                    """,
                    (key, payload, now, expires_at),
                )
                conn.commit()
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"Serper cache set failed for {key}: {exc}")

    # ── Daily Budget ────────────────────────────────────────────────────────

    def get_daily_budget_count(self, day_utc: str | None = None) -> int:
        day = day_utc or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        try:
            with self._get_connection() as conn:
                row = conn.execute(
                    "SELECT call_count FROM serper_daily_budget WHERE day_utc = ?",
                    (day,),
                ).fetchone()
                return int(row[0]) if row else 0
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"Failed to get daily budget count: {exc}")
            return 0

    def reserve_daily_budget(
        self,
        requested: int = 1,
        budget_limit: int | None = None,
        day_utc: str | None = None,
    ) -> tuple[int, int]:
        """Atomically reserve up to ``requested`` Serper slots for ``day_utc``."""
        if requested <= 0:
            return (0, 0)
        limit = budget_limit if budget_limit is not None else settings.serper_daily_budget
        day = day_utc or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        try:
            with self._budget_lock:
                with self._get_connection() as conn:
                    conn.execute(
                        """
                        INSERT INTO serper_daily_budget (day_utc, call_count)
                        VALUES (?, 0)
                        ON CONFLICT(day_utc) DO NOTHING
                        """,
                        (day,),
                    )
                    row = conn.execute(
                        """
                        UPDATE serper_daily_budget AS b
                        SET call_count = b.call_count + LEAST(?, GREATEST(0, ? - b.call_count))
                        FROM (
                            SELECT day_utc, call_count AS prev_count
                            FROM serper_daily_budget
                            WHERE day_utc = ?
                            FOR UPDATE
                        ) AS old
                        WHERE b.day_utc = old.day_utc
                        RETURNING (b.call_count - old.prev_count) AS granted, b.call_count AS new_count
                        """,
                        (requested, limit, day),
                    ).fetchone()
                    conn.commit()
                    if row:
                        return (int(row[0]), int(row[1]))
                    return (0, 0)
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.warning(f"Failed to reserve daily budget: {exc}")
            return (requested, 0)

    def release_daily_budget(self, count: int, day_utc: str | None = None) -> int:
        """Refund unused reserved Serper slots, clamping call_count at 0."""
        if count <= 0:
            return 0
        day = day_utc or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        try:
            with self._budget_lock:
                with self._get_connection() as conn:
                    row = conn.execute(
                        """
                        UPDATE serper_daily_budget
                        SET call_count = GREATEST(0, call_count - ?)
                        WHERE day_utc = ?
                        RETURNING call_count
                        """,
                        (count, day),
                    ).fetchone()
                    conn.commit()
                    return int(row[0]) if row else 0
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.warning(f"Failed to release daily budget: {exc}")
            return 0

    def check_and_increment_daily_budget(
        self,
        budget_limit: int | None = None,
        day_utc: str | None = None,
    ) -> tuple[bool, int]:
        granted, count = self.reserve_daily_budget(1, budget_limit=budget_limit, day_utc=day_utc)
        return (granted > 0, count)

    # ── Per-URL Cache ───────────────────────────────────────────────────────

    @staticmethod
    def _is_plain_subset_of_richer_description(incoming_desc: str, existing_desc: str) -> bool:
        norm_in = re.sub(r"\s+", " ", incoming_desc.strip()).lower()
        norm_ex = re.sub(r"\s+", " ", existing_desc.strip()).lower()
        if not norm_in or len(norm_in) >= len(norm_ex):
            return False
        has_richer_structure = (
            "\n- " in existing_desc or "\n### " in existing_desc or "\n**" in existing_desc
        ) and (len(existing_desc) - len(incoming_desc) >= 120)
        if not has_richer_structure:
            return False
        prefix_probe = norm_in[: min(len(norm_in), 160)]
        return (
            len(prefix_probe) >= 60
            and norm_ex.startswith(prefix_probe)
            and (norm_in in norm_ex or norm_ex[: len(norm_in)] == norm_in)
        )

    @staticmethod
    def _merge_preserving_completeness(
        incoming: JobListing,
        existing: JobListing,
        *,
        preserve_omitted_optional_fields: bool = False,
    ) -> JobListing:
        from src.extraction.deduplicator import merge_listings
        from src.extraction.field_normalizer import humanize_slug

        inc_desc = (incoming.description or "").strip()
        ex_desc = (existing.description or "").strip()
        is_degraded = bool(
            (incoming.data_source == "snippet" and existing.data_source in ("api", "scrape"))
            or getattr(incoming, "extraction_outcome", None)
            or (not inc_desc and bool(ex_desc))
            or (not incoming.description_ok and existing.description_ok)
            or (
                inc_desc
                and ex_desc
                and CacheStore._is_plain_subset_of_richer_description(inc_desc, ex_desc)
            )
        )

        if is_degraded:
            merged = merge_listings(incoming, existing)
            if ex_desc and (
                not inc_desc
                or (not incoming.description_ok and existing.description_ok)
                or CacheStore._is_plain_subset_of_richer_description(inc_desc, ex_desc)
            ):
                merged.description = existing.description
                merged.description_ok = existing.description_ok
        else:
            merged = incoming.model_copy(deep=True)
            combined_aliases = set(merged.aliases) | set(existing.aliases)
            if existing.id and existing.id != merged.id:
                combined_aliases.add(existing.id)
            combined_aliases.discard(merged.id)
            merged.aliases = sorted(combined_aliases)

            slug_guess = humanize_slug(incoming.company_slug) if incoming.company_slug else None
            if (
                existing.company
                and existing.company != "Unknown"
                and "%" not in existing.company
                and (
                    not merged.company
                    or merged.company == "Unknown"
                    or (slug_guess and merged.company == slug_guess and existing.company != slug_guess)
                )
            ):
                merged.company = existing.company

            if preserve_omitted_optional_fields:
                if merged.salary is None and existing.salary is not None:
                    merged.salary = existing.salary
                if not merged.requirements and existing.requirements:
                    merged.requirements = existing.requirements
                if merged.eligibility is None and existing.eligibility is not None:
                    merged.eligibility = existing.eligibility

        if existing.company_logo_verified and existing.company_logo_url:
            if not merged.company_logo_verified or not merged.company_logo_url:
                merged.company_logo_url = existing.company_logo_url
                merged.company_logo_source = existing.company_logo_source
                merged.company_logo_verified = True
        return merged

    def get_url_cache(self, url: str, provider: str | None = None) -> JobListing | None:
        from src.extraction.url_normalizer import normalize_job_url

        norm_url = normalize_job_url(url, provider) or url
        try:
            now = time.time()
            with self._get_connection() as conn:
                row = conn.execute(
                    "SELECT listing_json FROM url_cache WHERE (url = ? OR url = ?) AND expires_at > ?",
                    (norm_url, url, now),
                ).fetchone()
                if row:
                    return _deserialize_url_cache_listing(row[0])
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"URL cache lookup failed for {url}: {exc}")
        return None

    def set_url_cache(
        self,
        url: str,
        listing: JobListing,
        ttl_hours: float | None = None,
        provider: str | None = None,
    ) -> None:
        self.set_url_cache_batch([(url, listing)], ttl_hours=ttl_hours)

    def get_url_cache_batch(
        self,
        urls: list[str],
        provider: str | None = None,
    ) -> dict[str, JobListing]:
        from src.extraction.url_normalizer import normalize_job_url

        results: dict[str, JobListing] = {}
        if not urls:
            return results

        raw_to_norm: dict[str, str] = {}
        lookup_set: dict[str, None] = {}
        for raw in urls:
            if not raw:
                continue
            norm = normalize_job_url(raw, provider) or raw
            raw_to_norm[raw] = norm
            lookup_set[norm] = None
            lookup_set[raw] = None
        lookup_list = list(lookup_set.keys())
        if not lookup_list:
            return results

        try:
            now = time.time()
            with self._get_connection() as conn:
                for start in range(0, len(lookup_list), 200):
                    chunk = lookup_list[start : start + 200]
                    placeholders = ",".join("?" for _ in chunk)
                    rows = conn.execute(
                        f"SELECT url, listing_json FROM url_cache WHERE url IN ({placeholders}) AND expires_at > ?",
                        tuple(chunk + [now]),
                    ).fetchall()
                    for stored_url, listing_json in rows:
                        parsed = _deserialize_url_cache_listing(listing_json)
                        if parsed is None:
                            continue
                        key = str(stored_url)
                        results[key] = parsed
                        results.setdefault(
                            normalize_job_url(key, getattr(parsed, "provider", None)) or key,
                            parsed,
                        )
                for raw, norm in raw_to_norm.items():
                    if raw not in results and norm in results:
                        results[raw] = results[norm]
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"Batch URL cache lookup failed: {exc}")
        return results

    def set_url_cache_batch(
        self,
        items: list[tuple[str, JobListing]],
        ttl_hours: float | None = None,
    ) -> None:
        from src.extraction.url_normalizer import normalize_job_url

        if not items:
            return
        by_norm_url: dict[str, JobListing] = {}
        raw_candidates: list[str] = []
        for raw_url, listing in items:
            if not raw_url:
                continue
            norm_url = normalize_job_url(raw_url, getattr(listing, "provider", None)) or raw_url
            raw_candidates.append(raw_url)
            if norm_url in by_norm_url:
                by_norm_url[norm_url] = self._merge_preserving_completeness(listing, by_norm_url[norm_url])
            else:
                by_norm_url[norm_url] = listing
        if not by_norm_url:
            return

        lookup_list = list(dict.fromkeys([*by_norm_url.keys(), *raw_candidates]))
        try:
            ttl = ttl_hours if ttl_hours is not None else settings.url_cache_ttl_hours
            now = time.time()
            expires_at = now + (ttl * 3600)
            with self._get_connection() as conn:
                existing_by_url: dict[str, JobListing] = {}
                for start in range(0, len(lookup_list), 200):
                    chunk = lookup_list[start : start + 200]
                    placeholders = ",".join("?" for _ in chunk)
                    rows_existing = conn.execute(
                        f"SELECT url, listing_json FROM url_cache WHERE url IN ({placeholders}) AND expires_at > ?",
                        tuple(chunk + [now]),
                    ).fetchall()
                    for stored_url, listing_json in rows_existing:
                        parsed = _deserialize_url_cache_listing(listing_json)
                        if parsed is None:
                            continue
                        key = str(stored_url)
                        existing_by_url[key] = parsed
                        existing_by_url.setdefault(
                            normalize_job_url(key, getattr(parsed, "provider", None)) or key,
                            parsed,
                        )

                rows_to_write: list[tuple[str, str, float, float]] = []
                for norm_url, listing in by_norm_url.items():
                    existing = existing_by_url.get(norm_url)
                    final_listing = (
                        self._merge_preserving_completeness(listing, existing)
                        if existing is not None
                        else listing
                    )
                    rows_to_write.append(
                        (norm_url, _serialize_url_cache_listing(final_listing), now, expires_at)
                    )

                conn.execute_values(
                    """
                    INSERT INTO url_cache (url, listing_json, created_at, expires_at)
                    VALUES %s
                    ON CONFLICT(url) DO UPDATE SET
                        listing_json = excluded.listing_json,
                        created_at = excluded.created_at,
                        expires_at = excluded.expires_at
                    """,
                    rows_to_write,
                )
                conn.commit()
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"Batch URL cache set failed: {exc}")

    def prune_expired_url_cache(self, *, now: float | None = None) -> int:
        cutoff = float(now) if now is not None else time.time()
        try:
            with self._get_connection() as conn:
                url_cur = conn.execute("DELETE FROM url_cache WHERE expires_at <= ?", (cutoff,))
                deleted_urls = max(0, int(url_cur.rowcount or 0))
                conn.execute("DELETE FROM serper_cache WHERE expires_at <= ?", (cutoff,))
                conn.commit()
                return deleted_urls
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"Failed to prune expired url_cache rows: {exc}")
            return 0

    # ── Direct-Board Negative Probe Cache ───────────────────────────────────

    def get_board_probe_negative_cache(
        self,
        provider: str,
        slug: str,
        *,
        now: float | None = None,
    ) -> str | None:
        clean_p = (provider or "").strip().lower()
        clean_s = (slug or "").strip().lower()
        if not clean_p or not clean_s:
            return None
        key = _board_probe_neg_key(clean_p, clean_s)
        ts = time.time() if now is None else float(now)
        try:
            with self._get_connection() as conn:
                row = conn.execute(
                    "SELECT response_json FROM serper_cache WHERE key = ? AND expires_at > ?",
                    (key, ts),
                ).fetchone()
                if row:
                    data = json.loads(row[0])
                    if isinstance(data, dict):
                        return str(data.get("reason") or "") or "miss"
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"Board probe negative cache get failed for {key}: {exc}")
        return None

    def get_board_probe_negative_cache_batch(
        self,
        pairs: list[tuple[str, str]] | tuple[tuple[str, str], ...],
        *,
        now: float | None = None,
    ) -> set[tuple[str, str]]:
        key_to_pair: dict[str, tuple[str, str]] = {}
        for provider, slug in pairs:
            clean_p = (provider or "").strip().lower()
            clean_s = (slug or "").strip().lower()
            if not clean_p or not clean_s:
                continue
            key_to_pair.setdefault(_board_probe_neg_key(clean_p, clean_s), (clean_p, clean_s))
        if not key_to_pair:
            return set()

        ts = time.time() if now is None else float(now)
        hits: set[tuple[str, str]] = set()
        keys = list(key_to_pair.keys())
        try:
            with self._get_connection() as conn:
                for start in range(0, len(keys), 200):
                    chunk = keys[start : start + 200]
                    placeholders = ",".join("?" for _ in chunk)
                    rows = conn.execute(
                        f"SELECT key FROM serper_cache WHERE key IN ({placeholders}) AND expires_at > ?",
                        tuple(chunk + [ts]),
                    ).fetchall()
                    for (stored_key,) in rows:
                        pair = key_to_pair.get(str(stored_key))
                        if pair is not None:
                            hits.add(pair)
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"Batch board probe negative cache lookup failed: {exc}")
        return hits

    def set_board_probe_negative_cache(
        self,
        provider: str,
        slug: str,
        reason: str,
        *,
        ttl_seconds: float | None = None,
        now: float | None = None,
    ) -> None:
        self.set_board_probe_negative_cache_batch(
            [(provider, slug, reason)],
            ttl_seconds=ttl_seconds,
            now=now,
        )

    def set_board_probe_negative_cache_batch(
        self,
        entries: list[tuple[str, str, str]] | tuple[tuple[str, str, str], ...],
        *,
        ttl_seconds: float | None = None,
        now: float | None = None,
    ) -> None:
        deduped: dict[str, tuple[str, str, str]] = {}
        for provider, slug, reason in entries:
            clean_p = (provider or "").strip().lower()
            clean_s = (slug or "").strip().lower()
            if not clean_p or not clean_s or not reason:
                continue
            deduped[_board_probe_neg_key(clean_p, clean_s)] = (clean_p, clean_s, reason)
        if not deduped:
            return

        ttl = (
            float(ttl_seconds)
            if ttl_seconds is not None
            else float(settings.direct_board_negative_cache_ttl_days) * 86400.0
        )
        if ttl <= 0:
            return
        ts = time.time() if now is None else float(now)
        expires_at = ts + ttl
        rows = [
            (
                key,
                json.dumps({"provider": prov, "slug": slg, "reason": rsn}),
                ts,
                expires_at,
            )
            for key, (prov, slg, rsn) in deduped.items()
        ]
        try:
            with self._get_connection() as conn:
                conn.execute_values(
                    """
                    INSERT INTO serper_cache (key, response_json, created_at, expires_at)
                    VALUES %s
                    ON CONFLICT(key) DO UPDATE SET
                        response_json = excluded.response_json,
                        created_at = excluded.created_at,
                        expires_at = excluded.expires_at
                    """,
                    rows,
                )
                conn.commit()
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"Batch board probe negative cache set failed: {exc}")

    def clear(self) -> None:
        """Clear cache tables (for disposable test databases)."""
        try:
            with self._get_connection() as conn:
                conn.execute("DELETE FROM serper_cache")
                conn.execute("DELETE FROM serper_daily_budget")
                conn.execute("DELETE FROM url_cache")
                conn.commit()
        except SafetyError:
            raise
        except DB_ERRORS as exc:
            logger.debug(f"Failed to clear cache: {exc}")


cache_store = CacheStore(_defer_init=True)
