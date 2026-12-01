"""Two-phase narrow candidate ranking and hydration for ``monitored_jobs`` searches."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from src.core.exceptions import SafetyError
from src.core.models import JobListing
from src.core.settings import settings
from src.extraction.freshness import (
    detect_evergreen_signal,
    hydrate_listing_freshness,
    parse_freshness_timestamp,
    sort_jobs_by_freshness,
)
from src.extraction.relevance_classifier import extract_query_units, filter_and_rank_by_relevance
from src.storage.db_conn import DB_ERRORS
from src.storage.registry_schema import build_monitored_search_plan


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


def _safe_rollback(conn: Any) -> None:
    rollback = getattr(conn, "rollback", None)
    if callable(rollback):
        try:
            rollback()
        except DB_ERRORS:
            pass


def execute_monitored_jobs_search(
    registry: Any,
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
    Query persistent ``monitored_jobs`` using two-phase narrow ranking and top-N hydration.

    Falls back to the legacy ``search_vector`` + compound ``ILIKE`` query when Postgres
    ``title_search_vector`` is missing or raises a column-lookup error.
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

    use_pg = registry._is_postgres()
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
        with registry._get_connection() as conn:
            use_title_vec = bool(
                use_pg and relevance_active and registry._has_pg_title_search_vector(conn)
            )
            fts_success = False
            if plan["has_terms"]:
                if use_pg and plan["pg_tsquery"]:
                    if use_title_vec:
                        try:
                            sql = (
                                f"SELECT {_NARROW_JOB_COLS} "
                                "FROM monitored_jobs m "
                                f"WHERE m.title_search_vector @@ to_tsquery('simple', ?) AND {where_sql}"
                                f" ORDER BY {title_order_sql} LIMIT ?"
                            )
                            _append_narrow_rows(
                                conn.execute(
                                    sql,
                                    tuple([plan["pg_tsquery"]] + params + title_order_params + [fetch_limit]),
                                ).fetchall()
                            )
                            if plan["pg_or_tsquery"] and len(candidates) < fetch_limit:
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
                        except DB_ERRORS as title_err:
                            logger.debug(
                                f"[registry] title_search_vector query failed, falling back to search_vector: {title_err}"
                            )
                            _safe_rollback(conn)
                            registry._pg_has_title_search_vector = False
                            use_title_vec = False
                            candidates.clear()
                            seen_ids.clear()

                    if not fts_success:
                        try:
                            sql = (
                                f"SELECT {_NARROW_JOB_COLS} "
                                "FROM monitored_jobs m "
                                f"WHERE m.search_vector @@ to_tsquery('simple', ?) AND {where_sql}"
                                f" ORDER BY {title_order_sql} LIMIT ?"
                            )
                            _append_narrow_rows(
                                conn.execute(
                                    sql,
                                    tuple([plan["pg_tsquery"]] + params + title_order_params + [fetch_limit]),
                                ).fetchall()
                            )
                            fts_success = True
                        except SafetyError:
                            raise
                        except DB_ERRORS as fts_err:
                            logger.debug(f"[registry] Postgres GIN search failed, falling back to ILIKE: {fts_err}")
                            _safe_rollback(conn)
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
