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
from src.discovery.query_location import (
    ParsedQueryLocation,
    ambiguous_place_sql_clause,
    filter_and_rank_with_location_reading,
)
from src.extraction.freshness import (
    detect_evergreen_signal,
    hydrate_listing_freshness,
    parse_freshness_timestamp,
    sort_jobs_by_freshness,
)
from src.extraction.multilingual_search import weighted_multilingual_score
from src.extraction.relevance_classifier import extract_query_units, filter_and_rank_by_relevance
from src.storage.db_conn import DB_ERRORS
from src.storage.registry_schema import build_monitored_search_plan, deserialize_monitored_job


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
    location: str | None = None


_NARROW_JOB_COLS = (
    "m.job_id, m.title, m.company_name, m.posted_at, m.first_discovered_at, m.last_checked_at, m.location"
)


def _safe_rollback(conn: Any) -> None:
    rollback = getattr(conn, "rollback", None)
    if callable(rollback):
        try:
            rollback()
        except DB_ERRORS:
            pass


def _filter_query_units(query: str, relevance_active: bool) -> list[tuple[str, tuple[str, ...]]]:
    if not relevance_active:
        return []
    raw_units = extract_query_units(query)
    units = [
        (collapsed, parts)
        for collapsed, parts in raw_units
        if len(collapsed) > 1 and not collapsed.isdigit()
    ]
    if not units and raw_units:
        units = [
            (collapsed, parts)
            for collapsed, parts in raw_units
            if collapsed and not collapsed.isdigit()
        ]
    return units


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
    parsed_location: ParsedQueryLocation | None = None,
    include_description: bool = True,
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
    query_units = _filter_query_units(query, relevance_active)

    use_pg = registry._is_postgres()
    like_op = "ILIKE" if use_pg else "LIKE"
    where_clauses = ["m.status = 'active'"]
    params: list[Any] = []

    if settings.enforce_hard_publish_gate:
        where_clauses.append("m.description IS NOT NULL AND length(m.description) >= 120")
        where_clauses.append(
            "m.company_name IS NOT NULL AND TRIM(m.company_name) != '' "
            "AND LOWER(TRIM(m.company_name)) NOT IN ('unknown', 'unknown company', 'confidential')"
        )
        where_clauses.append(
            "EXISTS (SELECT 1 FROM enrichment_job_states e "
            "WHERE e.job_id = m.job_id AND e.state = 'published')"
        )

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
            loc_raw = row[6] if len(row) > 6 else None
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
                    location=str(loc_raw) if loc_raw is not None else None,
                )
            )

    def _run_plan_fetch(
        conn: Any,
        plan: dict[str, Any],
        branch_clauses: list[str],
        branch_params: list[Any],
        use_title_vec: bool,
    ) -> bool:
        title_order_sql = plan["title_order_sql"]
        title_order_params = plan["title_order_params"]
        branch_where_sql = " AND ".join(branch_clauses)
        fts_success = False
        if plan["has_terms"]:
            if use_pg and plan["pg_tsquery"]:
                if use_title_vec:
                    try:
                        sql = (
                            f"SELECT {_NARROW_JOB_COLS} "
                            "FROM monitored_jobs m "
                            f"WHERE m.title_search_vector @@ to_tsquery('simple', ?) AND {branch_where_sql}"
                            f" ORDER BY {title_order_sql} LIMIT ?"
                        )
                        _append_narrow_rows(
                            conn.execute(
                                sql,
                                tuple([plan["pg_tsquery"]] + branch_params + title_order_params + [fetch_limit]),
                            ).fetchall()
                        )
                        if plan["pg_or_tsquery"] and len(candidates) < fetch_limit:
                            or_ts_sql = (
                                f"SELECT {_NARROW_JOB_COLS} "
                                "FROM monitored_jobs m "
                                f"WHERE m.title_search_vector @@ to_tsquery('simple', ?) AND {branch_where_sql}"
                                f" ORDER BY {title_order_sql} LIMIT ?"
                            )
                            _append_narrow_rows(
                                conn.execute(
                                    or_ts_sql,
                                    tuple([plan["pg_or_tsquery"]] + branch_params + title_order_params + [fetch_limit]),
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
                            f"WHERE m.search_vector @@ to_tsquery('simple', ?) AND {branch_where_sql}"
                            f" ORDER BY {title_order_sql} LIMIT ?"
                        )
                        _append_narrow_rows(
                            conn.execute(
                                sql,
                                tuple([plan["pg_tsquery"]] + branch_params + title_order_params + [fetch_limit]),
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
                        f"WHERE monitored_jobs_fts MATCH ? AND {branch_where_sql}"
                        f" ORDER BY {title_order_sql} LIMIT ?"
                    )
                    _append_narrow_rows(
                        conn.execute(
                            sql,
                            tuple([plan["fts_query_str"]] + branch_params + title_order_params + [fetch_limit]),
                        ).fetchall()
                    )
                    if plan.get("fts_or_query_str") and len(candidates) < fetch_limit:
                        or_fts_sql = (
                            f"SELECT {_NARROW_JOB_COLS} "
                            "FROM monitored_jobs m JOIN monitored_jobs_fts f ON m.job_id = f.job_id "
                            f"WHERE monitored_jobs_fts MATCH ? AND {branch_where_sql}"
                            f" ORDER BY {title_order_sql} LIMIT ?"
                        )
                        _append_narrow_rows(
                            conn.execute(
                                or_fts_sql,
                                tuple([plan["fts_or_query_str"]] + branch_params + title_order_params + [fetch_limit]),
                            ).fetchall()
                        )
                    fts_success = True
                except SafetyError:
                    raise
                except DB_ERRORS as fts_err:
                    logger.debug(f"[registry] FTS5 search failed, falling back to LIKE: {fts_err}")
                    fts_success = False

        if not fts_success:
            like_clauses = branch_clauses + plan["like_clauses"]
            like_params = branch_params + plan["like_params"]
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
            comp_clauses = branch_clauses + plan["compound_clauses"]
            comp_params = branch_params + plan["compound_params"]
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
                        + " AND ".join(branch_clauses + [or_clause])
                        + f" ORDER BY {title_order_sql} LIMIT ?"
                    )
                    _append_narrow_rows(
                        conn.execute(
                            or_sql,
                            tuple(branch_params + plan["compound_params"] + title_order_params + [fetch_limit]),
                        ).fetchall()
                    )
            except SafetyError:
                raise
            except DB_ERRORS as comp_err:
                logger.debug(f"[registry] Compound title search failed: {comp_err}")
                if raise_on_error:
                    raise
        return use_title_vec

    plan = build_monitored_search_plan(
        query,
        query_units,
        relevance_active=relevance_active,
        like_op=like_op,
    )
    alt = parsed_location.ambiguous_place_reading if parsed_location is not None else None

    results: list[JobListing] = []
    try:
        with registry._get_connection() as conn:
            from src.storage.companies_store import (
                get_blocked_company_slugs,
                normalize_company_slug,
            )

            blocked_slugs = get_blocked_company_slugs(conn)
            use_title_vec = bool(
                use_pg and relevance_active and registry._has_pg_title_search_vector(conn)
            )
            use_title_vec = _run_plan_fetch(conn, plan, where_clauses, params, use_title_vec)

            if alt is not None:
                place_sql, place_params = ambiguous_place_sql_clause(alt.location, use_pg=use_pg)
                alt_clauses = [*where_clauses, place_sql]
                alt_params = [*params, *place_params]
                if alt.is_location_only:
                    try:
                        loc_sql = (
                            f"SELECT {_NARROW_JOB_COLS} "
                            f"FROM monitored_jobs m WHERE {' AND '.join(alt_clauses)}"
                            " ORDER BY m.first_discovered_at DESC LIMIT ?"
                        )
                        _append_narrow_rows(
                            conn.execute(loc_sql, tuple([*alt_params, fetch_limit])).fetchall()
                        )
                    except SafetyError:
                        raise
                    except DB_ERRORS as loc_err:
                        logger.debug(f"[registry] Ambiguous-place location search failed: {loc_err}")
                        if raise_on_error:
                            raise
                else:
                    alt_units = _filter_query_units(alt.role_query, relevance_active)
                    alt_plan = build_monitored_search_plan(
                        alt.role_query,
                        alt_units,
                        relevance_active=relevance_active,
                        like_op=like_op,
                    )
                    _run_plan_fetch(conn, alt_plan, alt_clauses, alt_params, use_title_vec)

            fuzzy_fallback_used = False
            if not candidates and query and query.strip():
                narrow_where = " AND ".join(where_clauses)
                # On Postgres, query Migration 003's weighted_search_vector + gin_trgm_ops (%) indexes
                # matching exact index expression nesting: lower(bp_unaccent(coalesce(..., ''))).
                if use_pg:
                    try:
                        conn.execute("SAVEPOINT pg_trgm_unaccent_search")
                        pg_trgm_sql = (
                            f"SELECT {_NARROW_JOB_COLS} FROM monitored_jobs m "
                            f"WHERE {narrow_where} AND ("
                            "m.weighted_search_vector @@ plainto_tsquery('simple', bp_unaccent(?)) "
                            "OR lower(bp_unaccent(coalesce(m.title, ''))) % lower(bp_unaccent(?)) "
                            "OR lower(bp_unaccent(coalesce(m.company_name, ''))) % lower(bp_unaccent(?))"
                            ") ORDER BY GREATEST("
                            "similarity(lower(bp_unaccent(coalesce(m.title, ''))), lower(bp_unaccent(?))), "
                            "similarity(lower(bp_unaccent(coalesce(m.company_name, ''))), lower(bp_unaccent(?)))"
                            ") DESC, m.first_discovered_at DESC LIMIT ?"
                        )
                        q_clean = query.strip()
                        pg_rows = conn.execute(
                            pg_trgm_sql,
                            tuple([*params, q_clean, q_clean, q_clean, q_clean, q_clean, fetch_limit]),
                        ).fetchall()
                        conn.execute("RELEASE SAVEPOINT pg_trgm_unaccent_search")
                        if pg_rows:
                            _append_narrow_rows(pg_rows)
                            fuzzy_fallback_used = True
                    except SafetyError:
                        raise
                    except DB_ERRORS:
                        try:
                            conn.execute("ROLLBACK TO SAVEPOINT pg_trgm_unaccent_search")
                            conn.execute("RELEASE SAVEPOINT pg_trgm_unaccent_search")
                        except SafetyError:
                            raise
                        except DB_ERRORS:
                            pass

                if not candidates:
                    # Multilingual (unaccent) & typo-tolerant (trigram) fallback for SQLite or non-migrated Postgres
                    fallback_cols = f"{_NARROW_JOB_COLS}, m.requirements" if include_description else _NARROW_JOB_COLS
                    fallback_limit = 500 if include_description else 400
                    fallback_rows = conn.execute(
                        f"SELECT {fallback_cols} FROM monitored_jobs m "
                        f"WHERE {narrow_where} ORDER BY m.first_discovered_at DESC LIMIT {fallback_limit}",
                        tuple(params),
                    ).fetchall()
                    scored: list[tuple[float, _MonitoredCandidate]] = []
                    for row in fallback_rows:
                        jid = str(row[0]).strip()
                        if not jid or jid in seen_ids:
                            continue
                        score = weighted_multilingual_score(
                            query,
                            title=row[1],
                            company=row[2],
                            requirements=row[7] if len(row) > 7 else None,
                        )
                        if score >= 1.5:
                            seen_ids.add(jid)
                            posted_dt = parse_freshness_timestamp(row[3])
                            first_dt = (
                                datetime.fromtimestamp(float(row[4]), tz=timezone.utc)
                                if row[4] is not None and float(row[4]) > 0
                                else None
                            )
                            scored.append(
                                (
                                    score,
                                    _MonitoredCandidate(
                                        id=jid,
                                        title=row[1] or "",
                                        company=row[2],
                                        posted_at=posted_dt,
                                        first_seen_at=first_dt,
                                        first_discovered_at=float(row[4]) if row[4] is not None else None,
                                        last_checked_at=float(row[5]) if row[5] is not None else None,
                                        location=row[6],
                                    ),
                                )
                            )
                    if scored:
                        scored.sort(key=lambda item: item[0], reverse=True)
                        candidates = [cand for _, cand in scored[:fetch_limit]]
                        fuzzy_fallback_used = True

            if blocked_slugs and candidates:
                candidates = [
                    c for c in candidates if normalize_company_slug(c.company) not in blocked_slugs
                ]

            if not candidates:
                return []

            if relevance_active and not fuzzy_fallback_used:
                ranked_candidates = (
                    filter_and_rank_with_location_reading(
                        parsed_location, candidates, mode=settings.relevance_mode
                    )
                    if alt is not None and parsed_location is not None
                    else filter_and_rank_by_relevance(query, candidates, mode=settings.relevance_mode)
                )
                if not ranked_candidates and query and query.strip():
                    rescored = [
                        (
                            weighted_multilingual_score(
                                query, title=c.title, company=c.company, requirements=None
                            ),
                            c,
                        )
                        for c in candidates
                    ]
                    rescored = [(s, c) for s, c in rescored if s >= 1.5]
                    if rescored:
                        rescored.sort(key=lambda item: item[0], reverse=True)
                        ranked_candidates = [c for _, c in rescored]
                        fuzzy_fallback_used = True
            elif fuzzy_fallback_used:
                ranked_candidates = candidates
            else:
                ranked_candidates = sort_jobs_by_freshness(candidates)
            if not ranked_candidates:
                return []

            selected_candidates = ranked_candidates if exclude_keywords else ranked_candidates[:limit]
            selected_ids = [c.id for c in selected_candidates]
            hydrated_by_id: dict[str, JobListing] = {}
            try:
                for start in range(0, len(selected_ids), 200):
                    chunk = selected_ids[start : start + 200]
                    placeholders = ",".join("?" for _ in chunk)
                    hydrate_cols = (
                        "m.job_id, m.canonical_json, m.first_discovered_at, m.last_checked_at, "
                        "m.description, m.requirements"
                        if include_description
                        else "m.job_id, m.canonical_json, m.first_discovered_at, m.last_checked_at"
                    )
                    rows = conn.execute(
                        f"SELECT {hydrate_cols} "
                        f"FROM monitored_jobs m WHERE m.job_id IN ({placeholders})",
                        tuple(chunk),
                    ).fetchall()
                    for row in rows:
                        job_id_raw, json_data, first_ts, checked_ts = row[0], row[1], row[2], row[3]
                        desc_val = row[4] if len(row) > 4 else None
                        req_val = row[5] if len(row) > 5 else None
                        try:
                            job = deserialize_monitored_job(
                                json_data,
                                description=desc_val,
                                requirements=req_val,
                                first_discovered_at=first_ts,
                                last_checked_at=checked_ts,
                            )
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
                if hydrated is None:
                    continue
                if blocked_slugs and (
                    normalize_company_slug(hydrated.company_slug or hydrated.company) in blocked_slugs
                    or normalize_company_slug(hydrated.company) in blocked_slugs
                ):
                    continue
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

    if relevance_active and not fuzzy_fallback_used:
        results = (
            filter_and_rank_with_location_reading(
                parsed_location,
                results,
                mode=settings.relevance_mode,
            )
            if alt is not None and parsed_location is not None
            else filter_and_rank_by_relevance(
                query,
                results,
                mode=settings.relevance_mode,
            )
        )
        return results[:limit]

    if fuzzy_fallback_used:
        return results[:limit]

    return sort_jobs_by_freshness(results)[:limit]
