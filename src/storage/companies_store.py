"""First-class ``companies`` table normalizing employers out of flat jobs.

Provides:
- Deduplicated employer metadata (``slug``, ``canonical_name``, ``domain``, ``logo_url``,
  ``ats_provider``, ``ats_slug``)
- Computed hiring rates (``sponsor_rate``, ``remote_rate``, ``ghost_rate``, ``active_job_count``)
  powering ``/companies/{slug}`` SEO/GEO hub pages automatically
- Instant employer kill-switch (``is_blocked``) if an employer requests removal
"""

from __future__ import annotations

import re
import time
from typing import Any, Iterable

from src.core.exceptions import SafetyError
from src.core.models import JobListing
from src.storage.db_conn import DB_ERRORS

_CREATE_COMPANIES_SQL = (
    "CREATE TABLE IF NOT EXISTS companies ("
    "slug TEXT PRIMARY KEY, "
    "canonical_name TEXT NOT NULL, "
    "domain TEXT, "
    "logo_url TEXT, "
    "ats_provider TEXT, "
    "ats_slug TEXT, "
    "sponsor_rate DOUBLE PRECISION NOT NULL DEFAULT 0.0, "
    "remote_rate DOUBLE PRECISION NOT NULL DEFAULT 0.0, "
    "ghost_rate DOUBLE PRECISION NOT NULL DEFAULT 0.0, "
    "active_job_count INTEGER NOT NULL DEFAULT 0, "
    "is_blocked INTEGER NOT NULL DEFAULT 0, "
    "updated_at DOUBLE PRECISION NOT NULL)"
)


def normalize_company_slug(slug_or_name: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (slug_or_name or "").lower()).strip("-")[:80]


def ensure_companies_table(conn: Any) -> None:
    conn.execute(_CREATE_COMPANIES_SQL)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_companies_blocked ON companies(is_blocked, active_job_count)")
    conn.commit()


def _recompute_rates_for_slug(conn: Any, slug: str, *, now: float) -> tuple[float, float, int]:
    """Compute company remote/visa-sponsor rates in PostgreSQL without streaming canonical_json."""
    row = conn.execute(
        """
        SELECT
            COUNT(*),
            COUNT(*) FILTER (WHERE LOWER(TRIM(COALESCE(work_model, ''))) = 'remote'),
            COUNT(*) FILTER (
                WHERE canonical_json IS NOT NULL
                  AND canonical_json LIKE '%"visa_sponsorship_status"%'
                  AND pg_input_is_valid(canonical_json, 'jsonb')
                  AND (canonical_json::jsonb -> 'eligibility' ->> 'visa_sponsorship_status') = 'available'
            )
        FROM monitored_jobs
        WHERE status = 'active' AND LOWER(company_slug) = ?
        """,
        (slug,),
    ).fetchone()
    if not row or not row[0]:
        return 0.0, 0.0, 0
    total = int(row[0])
    remote_cnt = int(row[1] or 0)
    sponsor_cnt = int(row[2] or 0)
    return round(sponsor_cnt / total, 4), round(remote_cnt / total, 4), total


def upsert_companies_from_jobs(
    conn: Any,
    jobs: Iterable[JobListing],
    *,
    now: float | None = None,
    use_savepoint: bool = False,
) -> int:
    """Normalize employers from jobs into ``companies`` and update sponsor/remote rates."""
    by_slug: dict[str, list[JobListing]] = {}
    for job in jobs:
        if not job or not job.company:
            continue
        slug = normalize_company_slug(job.company_slug or job.company)
        if not slug:
            continue
        by_slug.setdefault(slug, []).append(job)
    if not by_slug:
        return 0
    ts = time.time() if now is None else float(now)

    def _run() -> int:
        conn.execute(_CREATE_COMPANIES_SQL)
        touched = 0
        for slug, group in by_slug.items():
            sample = group[0]
            domain = next((j.company_domain for j in group if j.company_domain), None)
            logo_url = next((j.company_logo_url for j in group if j.company_logo_url), None)
            ats_provider = sample.provider
            ats_slug = sample.company_slug or slug

            # Compute rates from monitored_jobs if rows exist, else from incoming group
            sponsor_rate, remote_rate, active_cnt = _recompute_rates_for_slug(conn, slug, now=ts)
            if active_cnt == 0:
                total = len(group)
                remote_cnt = sum(1 for j in group if (j.work_model or "").lower() == "remote")
                sponsor_cnt = sum(
                    1
                    for j in group
                    if j.eligibility and j.eligibility.visa_sponsorship_status == "available"
                )
                sponsor_rate = round(sponsor_cnt / total, 4)
                remote_rate = round(remote_cnt / total, 4)
                active_cnt = total

            conn.execute(
                "INSERT INTO companies "
                "(slug, canonical_name, domain, logo_url, ats_provider, ats_slug, "
                "sponsor_rate, remote_rate, ghost_rate, active_job_count, is_blocked, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0.0, ?, 0, ?) "
                "ON CONFLICT(slug) DO UPDATE SET "
                "canonical_name = excluded.canonical_name, "
                "domain = COALESCE(excluded.domain, companies.domain), "
                "logo_url = COALESCE(excluded.logo_url, companies.logo_url), "
                "ats_provider = COALESCE(excluded.ats_provider, companies.ats_provider), "
                "ats_slug = COALESCE(excluded.ats_slug, companies.ats_slug), "
                "sponsor_rate = excluded.sponsor_rate, "
                "remote_rate = excluded.remote_rate, "
                "active_job_count = excluded.active_job_count, "
                "updated_at = excluded.updated_at",
                (
                    slug,
                    sample.company,
                    domain,
                    logo_url,
                    ats_provider,
                    ats_slug,
                    sponsor_rate,
                    remote_rate,
                    active_cnt,
                    ts,
                ),
            )
            touched += 1
        return touched

    if not use_savepoint:
        count = _run()
        conn.commit()
        return count

    try:
        conn.execute("SAVEPOINT companies_upsert")
        count = _run()
        conn.execute("RELEASE SAVEPOINT companies_upsert")
        return count
    except SafetyError:
        raise
    except DB_ERRORS:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT companies_upsert")
            conn.execute("RELEASE SAVEPOINT companies_upsert")
        except SafetyError:
            raise
        except DB_ERRORS:
            pass
        return 0


def get_company_profile(conn: Any, slug: str) -> dict[str, Any] | None:
    clean = normalize_company_slug(slug)
    if not clean:
        return None
    try:
        conn.execute("SAVEPOINT companies_get")
        row = conn.execute(
            "SELECT slug, canonical_name, domain, logo_url, ats_provider, ats_slug, "
            "sponsor_rate, remote_rate, ghost_rate, active_job_count, is_blocked, updated_at "
            "FROM companies WHERE slug = ?",
            (clean,),
        ).fetchone()
        conn.execute("RELEASE SAVEPOINT companies_get")
    except SafetyError:
        raise
    except DB_ERRORS:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT companies_get")
            conn.execute("RELEASE SAVEPOINT companies_get")
        except SafetyError:
            raise
        except DB_ERRORS:
            pass
        return None
    if row is None:
        return None
    return {
        "slug": row[0],
        "canonical_name": row[1],
        "domain": row[2],
        "logo_url": row[3],
        "ats_provider": row[4],
        "ats_slug": row[5],
        "sponsor_rate": float(row[6] or 0.0),
        "remote_rate": float(row[7] or 0.0),
        "ghost_rate": float(row[8] or 0.0),
        "active_job_count": int(row[9] or 0),
        "is_blocked": bool(row[10]),
        "updated_at": float(row[11] or 0.0),
    }


def set_company_blocked(conn: Any, slug: str, *, blocked: bool = True, now: float | None = None) -> bool:
    """Instant employer removal kill-switch: blocks company and suppresses its monitored_jobs."""
    clean = normalize_company_slug(slug)
    if not clean:
        return False
    ts = time.time() if now is None else float(now)
    ensure_companies_table(conn)
    flag = 1 if blocked else 0
    existing = get_company_profile(conn, clean)
    if existing is None:
        conn.execute(
            "INSERT INTO companies (slug, canonical_name, is_blocked, updated_at) VALUES (?, ?, ?, ?)",
            (clean, clean.replace("-", " ").title(), flag, ts),
        )
    else:
        conn.execute(
            "UPDATE companies SET is_blocked = ?, updated_at = ? WHERE slug = ?",
            (flag, ts, clean),
        )
    # Match both exact company_slug and normalized company_name variants (e.g. underscore/space vs hyphen)
    rows = conn.execute(
        "SELECT job_id, company_slug, company_name FROM monitored_jobs WHERE status = ?",
        ("active" if blocked else "blocked",),
    ).fetchall()
    matching_ids = [
        str(r[0])
        for r in rows
        if normalize_company_slug(r[1] or r[2]) == clean or normalize_company_slug(r[2]) == clean
    ]
    new_status = "blocked" if blocked else "active"
    for start in range(0, len(matching_ids), 200):
        chunk = matching_ids[start : start + 200]
        marks = ",".join("?" for _ in chunk)
        conn.execute(
            f"UPDATE monitored_jobs SET status = ? WHERE job_id IN ({marks})",
            (new_status, *chunk),
        )
    # Invalidate in-memory search caches immediately on employer takedown/unblock
    try:
        conn.execute("SAVEPOINT companies_bump_ver")
        conn.execute("UPDATE registry_meta SET value = value + 1 WHERE key = 'store_version'")
        conn.execute("RELEASE SAVEPOINT companies_bump_ver")
    except SafetyError:
        raise
    except DB_ERRORS:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT companies_bump_ver")
            conn.execute("RELEASE SAVEPOINT companies_bump_ver")
        except SafetyError:
            raise
        except DB_ERRORS:
            pass
    conn.commit()
    return True


def is_company_blocked(conn: Any, slug: str | None) -> bool:
    clean = normalize_company_slug(slug)
    if not clean:
        return False
    profile = get_company_profile(conn, clean)
    return bool(profile and profile["is_blocked"])


def get_blocked_company_slugs(conn: Any) -> set[str]:
    try:
        conn.execute("SAVEPOINT companies_blocked_set")
        rows = conn.execute("SELECT slug FROM companies WHERE is_blocked = 1").fetchall()
        conn.execute("RELEASE SAVEPOINT companies_blocked_set")
        return {str(r[0]).lower() for r in rows if r and r[0]}
    except SafetyError:
        raise
    except DB_ERRORS:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT companies_blocked_set")
            conn.execute("RELEASE SAVEPOINT companies_blocked_set")
        except SafetyError:
            raise
        except DB_ERRORS:
            pass
        return set()


def list_active_companies(conn: Any, *, min_jobs: int = 5) -> list[dict[str, Any]]:
    try:
        conn.execute("SAVEPOINT companies_list")
        rows = conn.execute(
            "SELECT slug, canonical_name, domain, logo_url, ats_provider, ats_slug, "
            "sponsor_rate, remote_rate, ghost_rate, active_job_count, updated_at "
            "FROM companies WHERE is_blocked = 0 AND active_job_count >= ? "
            "ORDER BY active_job_count DESC, slug ASC",
            (max(0, int(min_jobs)),),
        ).fetchall()
        conn.execute("RELEASE SAVEPOINT companies_list")
    except SafetyError:
        raise
    except DB_ERRORS:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT companies_list")
            conn.execute("RELEASE SAVEPOINT companies_list")
        except SafetyError:
            raise
        except DB_ERRORS:
            pass
        return []
    return [
        {
            "slug": r[0],
            "canonical_name": r[1],
            "domain": r[2],
            "logo_url": r[3],
            "ats_provider": r[4],
            "ats_slug": r[5],
            "sponsor_rate": float(r[6] or 0.0),
            "remote_rate": float(r[7] or 0.0),
            "ghost_rate": float(r[8] or 0.0),
            "active_job_count": int(r[9] or 0),
            "is_blocked": False,
            "updated_at": float(r[10] or 0.0),
        }
        for r in rows
    ]
