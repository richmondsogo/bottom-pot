"""Slim, CDN-cacheable live job feed queries with deduplication and company diversity.

Zero description/requirements egress: list queries select only scalar SQL columns
plus ultra-slim ``canonical_json`` metadata. Uses SQL-side ``length()`` guards to
keep hollow stubs, roundup digests, and junk titles off candidate screens.
"""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from src.api.seo_pages import build_leaf_job_path, slugify
from src.core.countries import normalize_country_code
from src.core.exceptions import SafetyError
from src.core.models import JobListing
from src.extraction.category_classifier import classify_job_category_and_seniority
from src.extraction.eligibility_evaluator import evaluate_eligibility_for_country
from src.extraction.freshness import hydrate_listing_freshness
from src.extraction.fx_rates import load_fx_rates, normalize_salary_usd_annual
from src.extraction.ghost_detector import get_ghost_signals_batch
from src.extraction.relevance_classifier import filter_and_rank_by_relevance
from src.storage.companies_store import get_blocked_company_slugs
from src.storage.db_conn import DB_ERRORS
from src.storage.registry_schema import deserialize_monitored_job

_SLIM_FEED_COLS_ALIASED = (
    "m.job_id, m.ats_provider, m.company_slug, m.company_name, m.title, "
    "m.location, m.work_model, m.employment_type, m.salary, m.posted_at, "
    "m.first_discovered_at, m.last_checked_at, m.source_url, m.apply_url, "
    "m.confidence_score, m.category, m.seniority, m.canonical_json, "
    "COALESCE(length(m.description), 0) AS desc_len"
)

_DEDUP_COMPANY_EXPR = "LOWER(TRIM(COALESCE(m.company_name, '')))"
_DEDUP_TITLE_EXPR = r"regexp_replace(LOWER(TRIM(COALESCE(m.title, ''))), '\s+', ' ', 'g')"
_DEDUP_ORDER_BY = (
    f"{_DEDUP_COMPANY_EXPR}, {_DEDUP_TITLE_EXPR}, "
    "(CASE WHEN m.salary IS NOT NULL AND TRIM(m.salary) != '' THEN 1 ELSE 0 END) DESC, "
    "(CASE WHEN COALESCE(length(m.description), 0) >= 200 THEN 1 ELSE 0 END) DESC, "
    "COALESCE(NULLIF(m.posted_at, ''), '') DESC, "
    "m.first_discovered_at DESC"
)


def _deduped_feed_cte_sql(where_sql: str, *, cols: str = _SLIM_FEED_COLS_ALIASED) -> str:
    return (
        "WITH deduped AS ("
        f"SELECT DISTINCT ON ({_DEDUP_COMPANY_EXPR}, {_DEDUP_TITLE_EXPR}) {cols} "
        f"FROM monitored_jobs m WHERE {where_sql} "
        f"ORDER BY {_DEDUP_ORDER_BY}"
        ")"
    )

_CARD_FIELDS = (
    "id",
    "provider",
    "title",
    "company",
    "company_slug",
    "company_domain",
    "company_logo_url",
    "location",
    "is_remote",
    "work_model",
    "work_model_inferred",
    "employment_type",
    "department",
    "category",
    "seniority",
    "salary",
    "posted_at",
    "first_seen_at",
    "last_verified_at",
    "freshness",
    "apply_url",
    "listing_url",
    "ats_source",
)

_JUNK_TITLE_RE = re.compile(
    r"^(?:jobs?|vacanc(?:y|ies)|careers?|hiring|job\s+vacancies|latest\s+jobs|job\s+openings|"
    r"current\s+vacancies|open\s+vacancies|career\s+opportunities|job\s+opportunities|"
    r"job\s+recruitment|multiple\s+vacancies|various\s+positions|urgent\s+vacancies|"
    r"ongoing\s+recruitment|graduate\s+vacancies|recruitment)$|"
    r"(?:recruitment|vacancies|openings)\s*\(\s*\d+\s*positions?\s*\)",
    re.IGNORECASE,
)


def _is_clean_quality_listing(title: str, desc_len: int, *, require_description: bool = True) -> bool:
    clean_title = (title or "").strip()
    if len(clean_title) <= 5 or _JUNK_TITLE_RE.search(clean_title):
        return False
    if require_description and desc_len < 120:
        return False
    return True


def _richness_score(job: JobListing, desc_len: int) -> tuple[int, int, int, float]:
    has_sal = 1 if job.salary else 0
    elig_cls = getattr(job.eligibility, "classification", None) if job.eligibility else None
    has_elig = 1 if elig_cls not in (None, "", "unknown") else 0
    ts = job.posted_at.timestamp() if job.posted_at else (job.first_seen_at.timestamp() if job.first_seen_at else 0.0)
    return (has_sal, has_elig, 1 if desc_len >= 200 else 0, ts)


def deduplicate_jobs_by_company_title(
    items: list[tuple[JobListing, int]],
) -> list[tuple[JobListing, int]]:
    """Collapse duplicate ``(company, title)`` rows keeping the richest/freshest listing."""
    best: dict[tuple[str, str], tuple[JobListing, int]] = {}
    order: list[tuple[str, str]] = []
    for job, desc_len in items:
        key = (
            (job.company or "").strip().lower(),
            re.sub(r"\s+", " ", (job.title or "").strip().lower()),
        )
        prev = best.get(key)
        if prev is None:
            best[key] = (job, desc_len)
            order.append(key)
        elif _richness_score(job, desc_len) > _richness_score(prev[0], prev[1]):
            best[key] = (job, desc_len)
    return [best[k] for k in order]


def apply_company_diversity(
    jobs: list[JobListing],
    *,
    query: str | None = None,
    top_window: int = 10,
    max_in_top_window: int = 2,
    max_per_page: int = 4,
    page_size: int = 40,
) -> list[JobListing]:
    """Prevent one employer (e.g. 5 BAE Systems rows) from flooding the top of results.

    Skipped when the caller explicitly searches for that employer's name.
    """
    if len(jobs) <= max_in_top_window:
        return jobs

    q_low = (query or "").strip().lower()
    if q_low:
        # Check if the query directly targets the most frequent company in the top window.
        first_co = (jobs[0].company or "").strip().lower()
        if first_co and (q_low in first_co or first_co in q_low):
            return jobs

    primary: list[JobListing] = []
    overflow: list[JobListing] = []
    counts_all: dict[str, int] = {}
    counts_top: dict[str, int] = {}

    for job in jobs:
        co = (job.company or "").strip().lower() or job.id
        in_top = len(primary) < top_window
        cap = max_in_top_window if in_top else max_per_page
        current = counts_top.get(co, 0) if in_top else counts_all.get(co, 0)
        if current < cap and len(primary) < page_size:
            primary.append(job)
            counts_all[co] = counts_all.get(co, 0) + 1
            if in_top:
                counts_top[co] = counts_top.get(co, 0) + 1
        else:
            overflow.append(job)

    return primary + overflow


def _serialize_feed_card(
    job: JobListing,
    *,
    fx_rates: dict[str, float],
    ghost_map: dict[str, dict[str, Any]],
    norm_country: str | None,
) -> dict[str, Any]:
    usd_min, usd_max = normalize_salary_usd_annual(job.salary, rates=fx_rates)
    dumped = job.model_dump(mode="json", include=set(_CARD_FIELDS), exclude_none=True)
    dumped["canonical_path"] = build_leaf_job_path(job)
    if job.work_model_source == "location_inferred":
        dumped["work_model_inferred"] = True
    if not dumped.get("category") or not dumped.get("seniority"):
        cat, sen = classify_job_category_and_seniority(
            job.title, department=job.department, employment_type=job.employment_type
        )
        dumped.setdefault("category", cat)
        dumped.setdefault("seniority", sen)
    if usd_min is not None:
        dumped["salary_usd_annual_min"] = usd_min
    if usd_max is not None:
        dumped["salary_usd_annual_max"] = usd_max
    ghost_sig = ghost_map.get(job.id)
    if ghost_sig is not None:
        dumped["ghost_signals"] = ghost_sig

    elig_dict: dict[str, Any] | None = None
    if job.eligibility is not None:
        elig_dict = {
            "classification": job.eligibility.classification,
            "objective_scope_label": job.eligibility.objective_scope_label,
            "allowed_country_codes": job.eligibility.allowed_country_codes,
            "excluded_country_codes": job.eligibility.excluded_country_codes,
            "allowed_regions": job.eligibility.allowed_regions,
            "physical_location_country": job.eligibility.physical_location_country,
            "physical_location_country_code": job.eligibility.physical_location_country_code,
            "global_remote_explicit": job.eligibility.global_remote_explicit,
            "residence_restriction_confirmed": job.eligibility.residence_restriction_confirmed,
            "hybrid_attendance_confirmed": job.eligibility.hybrid_attendance_confirmed,
            "nigeria_eligible": job.eligibility.nigeria_eligible,
            "us_benefits_clues": job.eligibility.us_benefits_clues,
            "local_currency_code": job.eligibility.local_currency_code,
            "global_friendly_clues": job.eligibility.global_friendly_clues,
            "likely_country_lock": job.eligibility.likely_country_lock,
        }
    if norm_country:
        assessment = evaluate_eligibility_for_country(
            job.eligibility,
            norm_country,
            work_model=job.work_model,
            location=job.location,
            provider=job.provider,
        )
        assessment_dump = assessment.model_dump(mode="json")
        dumped["applicant_assessment"] = assessment_dump
        if elig_dict is None:
            elig_dict = {}
        elig_dict["applicant_assessment"] = assessment_dump
    if elig_dict is not None:
        dumped["eligibility"] = elig_dict
    return dumped


def _query_facets(
    conn: Any,
    base_where_sql: str,
    base_params: Sequence[Any],
) -> dict[str, Any]:
    """Compute live feed facet counts scoped to active non-category filters."""
    categories: dict[str, int] = {}
    work_models: dict[str, int] = {}
    total_active_jobs = 0
    total_active_boards = 0

    try:
        cte = _deduped_feed_cte_sql(base_where_sql, cols="m.category, m.seniority, m.work_model")
        cat_rows = conn.execute(
            f"{cte} SELECT COALESCE(LOWER(category), 'other'), COUNT(*) FROM deduped GROUP BY 1",
            tuple(base_params),
        ).fetchall()
        for cat, cnt in cat_rows:
            c = str(cat or "other")
            n = int(cnt or 0)
            categories[c] = n
            total_active_jobs += n

        categories["ops_growth"] = categories.get("operations", 0) + categories.get(
            "marketing_sales", 0
        )
        ij_row = conn.execute(
            f"{cte} SELECT COUNT(*) FROM deduped WHERE LOWER(COALESCE(seniority, '')) IN ('intern', 'junior')",
            tuple(base_params),
        ).fetchone()
        categories["intern_junior"] = int(ij_row[0] or 0) if ij_row else 0

        wm_rows = conn.execute(
            f"{cte} SELECT LOWER(COALESCE(work_model, 'unknown')), COUNT(*) FROM deduped GROUP BY 1",
            tuple(base_params),
        ).fetchall()
        for wm, cnt in wm_rows:
            w = "in_person" if wm in ("in_person", "onsite", "on_site") else str(wm or "unknown")
            work_models[w] = work_models.get(w, 0) + int(cnt or 0)

        board_row = conn.execute(
            "SELECT COUNT(*) FROM company_boards "
            "WHERE monitoring_capability = 'supported' AND verification_status != 'rejected'"
        ).fetchone()
        total_active_boards = int(board_row[0] or 0) if board_row else 0
    except SafetyError:
        raise
    except DB_ERRORS as exc:
        logger.debug(f"[feed] facet query failed: {exc}")

    return {
        "categories": categories,
        "work_models": work_models,
        "total_active_jobs": total_active_jobs,
        "total_active_boards": total_active_boards,
    }


def query_job_feed(
    registry: Any,
    *,
    q: str | None = None,
    location: str | None = None,
    category: str | None = None,
    work_model: str | None = None,
    seniority: str | None = None,
    platforms: list[str] | None = None,
    posted_within_days: int | None = None,
    applicant_country: str | None = None,
    eligibility_mode: str | None = None,
    min_salary_usd: float | None = None,
    has_salary: bool = False,
    sort: str = "freshness",
    limit: int = 40,
    offset: int = 0,
    require_description: bool = True,
) -> dict[str, Any]:
    """Return paginated slim job cards + facets for instant live browsing and search."""
    eff_limit = max(1, min(100, int(limit)))
    eff_offset = max(0, min(5000, int(offset)))
    cleaned_q = (q or "").strip()
    norm_country = normalize_country_code(applicant_country) if applicant_country else None

    base_clauses = ["m.status = 'active'"]
    base_params: list[Any] = []

    if require_description:
        base_clauses.append("m.description IS NOT NULL AND length(TRIM(m.description)) >= 120")
        base_clauses.append("m.description NOT LIKE 'Sponsorship metadata:%'")
        base_clauses.append("COALESCE(m.detail_status, 'hydrated') = 'hydrated'")

    base_clauses.append("length(TRIM(COALESCE(m.title, ''))) > 5")
    base_clauses.append(
        "LOWER(TRIM(COALESCE(m.title, ''))) NOT IN ("
        "'jobs', 'job', 'vacancy', 'vacancies', 'careers', 'hiring', "
        "'job vacancies', 'latest jobs', 'job openings', 'current vacancies', "
        "'open vacancies', 'career opportunities', 'job opportunities', "
        "'job recruitment', 'multiple vacancies', 'various positions', "
        "'urgent vacancies', 'ongoing recruitment', 'graduate vacancies', 'recruitment')"
    )
    base_clauses.append("m.title !~* '(?:recruitment|vacancies|openings)\\s*\\(\\s*\\d+\\s*positions?\\s*\\)'")

    if cleaned_q:
        like_q = f"%{cleaned_q}%"
        base_clauses.append("(m.title ILIKE ? OR m.company_name ILIKE ? OR m.location ILIKE ?)")
        base_params.extend([like_q, like_q, like_q])

    if location and location.strip():
        loc_like = f"%{location.strip()}%"
        base_clauses.append("m.location ILIKE ?")
        base_params.append(loc_like)

    if seniority and seniority.strip() and seniority.strip().lower() != "all":
        base_clauses.append("LOWER(COALESCE(m.seniority, '')) = ?")
        base_params.append(seniority.strip().lower())

    if work_model and work_model.strip() and work_model.strip().lower() not in ("any", "all"):
        wm_l = work_model.strip().lower()
        if wm_l in ("in_person", "onsite", "on_site"):
            base_clauses.append("LOWER(COALESCE(m.work_model, '')) IN ('in_person', 'onsite', 'on_site')")
        else:
            base_clauses.append("LOWER(COALESCE(m.work_model, '')) = ?")
            base_params.append(wm_l)

    if platforms is not None:
        clean_plats = [p.strip().lower() for p in platforms if p and p.strip()]
        if not clean_plats:
            return {
                "items": [],
                "total": 0,
                "offset": eff_offset,
                "limit": eff_limit,
                "has_more": False,
                "facets": {"categories": {}, "work_models": {}, "total_active_jobs": 0, "total_active_boards": 0},
            }
        local_boards = {"myjobmag", "hotnigerianjobs", "jobberman"}
        if any(p not in local_boards for p in clean_plats):
            for feed_prov in ("simplifyjobs", "stapply", "himalayas"):
                if feed_prov not in clean_plats:
                    clean_plats.append(feed_prov)
        ph = ",".join("?" for _ in clean_plats)
        base_clauses.append(f"LOWER(m.ats_provider) IN ({ph})")
        base_params.extend(clean_plats)

    if posted_within_days and posted_within_days > 0:
        cutoff_ts = time.time() - posted_within_days * 86400.0
        cutoff_iso = datetime.fromtimestamp(cutoff_ts, tz=timezone.utc).isoformat()
        base_clauses.append("(m.posted_at >= ? OR (m.posted_at IS NULL AND m.first_discovered_at >= ?))")
        base_params.extend([cutoff_iso, cutoff_ts])

    if has_salary:
        base_clauses.append("m.salary IS NOT NULL AND TRIM(m.salary) != ''")

    elig_mode = (eligibility_mode or "").strip().lower()
    needs_python_filter = bool(min_salary_usd is not None or (norm_country and elig_mode and elig_mode != "all"))
    use_direct_sql_paging = not needs_python_filter and not cleaned_q and sort != "salary"
    exact_sql_total: int | None = None
    pool_limit = min(2000, max(400, (eff_offset + eff_limit) * 5))

    with registry._get_connection() as conn:
        blocked_slugs = get_blocked_company_slugs(conn)
        blocked_list = sorted(s for s in blocked_slugs if s)
        if blocked_list:
            b_ph = ",".join("?" for _ in blocked_list)
            base_clauses.append(
                f"TRIM(BOTH '-' FROM regexp_replace(LOWER(TRIM(COALESCE(m.company_slug, ''))), '[^a-z0-9]+', '-', 'g')) NOT IN ({b_ph})"
            )
            base_clauses.append(
                f"TRIM(BOTH '-' FROM regexp_replace(LOWER(TRIM(COALESCE(m.company_name, ''))), '[^a-z0-9]+', '-', 'g')) NOT IN ({b_ph})"
            )
            base_params.extend(blocked_list)
            base_params.extend(blocked_list)

        outer_clauses: list[str] = []
        outer_params: list[Any] = []
        if category and category.strip() and category.strip().lower() != "all":
            cat_l = category.strip().lower()
            if cat_l == "intern_junior":
                outer_clauses.append("LOWER(COALESCE(seniority, '')) IN ('intern', 'junior')")
            elif cat_l == "ops_growth":
                outer_clauses.append(
                    "LOWER(COALESCE(category, '')) IN ('operations', 'marketing_sales')"
                )
            else:
                outer_clauses.append("LOWER(COALESCE(category, '')) = ?")
                outer_params.append(cat_l)

        base_where_sql = " AND ".join(base_clauses)
        outer_where_sql = f" WHERE {' AND '.join(outer_clauses)}" if outer_clauses else ""
        query_params = [*base_params, *outer_params]
        facets = _query_facets(conn, base_where_sql, base_params)

        dedup_cte = _deduped_feed_cte_sql(base_where_sql, cols=_SLIM_FEED_COLS_ALIASED)
        if not needs_python_filter and not cleaned_q:
            cnt_row = conn.execute(
                f"{_deduped_feed_cte_sql(base_where_sql, cols='m.job_id, m.category, m.seniority')} "
                f"SELECT COUNT(*) FROM deduped{outer_where_sql}",
                tuple(query_params),
            ).fetchone()
            exact_sql_total = int(cnt_row[0] or 0) if cnt_row else 0

        if use_direct_sql_paging:
            rows = conn.execute(
                f"{dedup_cte} SELECT * FROM deduped{outer_where_sql} "
                "ORDER BY COALESCE(NULLIF(posted_at, ''), '') DESC, first_discovered_at DESC "
                "LIMIT ? OFFSET ?",
                tuple([*query_params, eff_limit, eff_offset]),
            ).fetchall()
        else:
            rows = conn.execute(
                f"{dedup_cte} SELECT * FROM deduped{outer_where_sql} "
                "ORDER BY COALESCE(NULLIF(posted_at, ''), '') DESC, first_discovered_at DESC "
                "LIMIT ?",
                tuple([*query_params, pool_limit]),
            ).fetchall()

        decoded: list[tuple[JobListing, int]] = []
        for row in rows:
            try:
                job = deserialize_monitored_job(
                    row[17] or "{}",
                    description=None,
                    requirements=None,
                    first_discovered_at=row[10],
                    last_checked_at=row[11],
                    job_id=row[0],
                    ats_provider=row[1],
                    company_slug=row[2],
                    company_name=row[3],
                    title=row[4],
                    location=row[5],
                    work_model=row[6],
                    employment_type=row[7],
                    salary=row[8],
                    posted_at=row[9],
                    source_url=row[12],
                    apply_url=row[13],
                    confidence_score=row[14],
                    category=row[15],
                    seniority=row[16],
                )
            except (ValueError, TypeError):
                continue
            if (
                slugify(job.company_slug or "", "") in blocked_slugs
                or slugify(job.company or "", "") in blocked_slugs
            ):
                continue
            desc_len = int(row[18] or 0)
            if not _is_clean_quality_listing(job.title, desc_len, require_description=require_description):
                continue
            decoded.append(
                (
                    hydrate_listing_freshness(
                        job, first_discovered_at=row[10], last_checked_at=row[11]
                    ),
                    desc_len,
                )
            )

        deduped = deduplicate_jobs_by_company_title(decoded)
        jobs = [j for j, _ in deduped]
        if cleaned_q:
            ranked = filter_and_rank_by_relevance(cleaned_q, jobs)
            jobs = ranked if ranked else jobs

        fx_rates = load_fx_rates(conn)
        ghost_map = get_ghost_signals_batch(conn, jobs)

    # Filter by country eligibility mode & salary floor
    filtered_cards: list[dict[str, Any]] = []
    for job in jobs:
        usd_min, usd_max = normalize_salary_usd_annual(job.salary, rates=fx_rates)
        if min_salary_usd is not None:
            eff_max = usd_max if usd_max is not None else usd_min
            if eff_max is None or eff_max < min_salary_usd:
                continue
        card = _serialize_feed_card(
            job, fx_rates=fx_rates, ghost_map=ghost_map, norm_country=norm_country
        )
        if norm_country and elig_mode and elig_mode != "all":
            status = (card.get("applicant_assessment") or {}).get("status") or "unknown"
            if elig_mode == "eligible" and status != "eligible":
                continue
            if elig_mode == "eligible_or_likely" and status not in ("eligible", "likely_open"):
                continue
            if elig_mode == "restricted" and status not in ("restricted", "likely_restricted"):
                continue
            if elig_mode == "unknown" and status != "unknown":
                continue
        filtered_cards.append(card)

    if sort == "salary":
        filtered_cards.sort(
            key=lambda c: float(c.get("salary_usd_annual_max") or c.get("salary_usd_annual_min") or -1.0),
            reverse=True,
        )
    else:
        # Apply gentle company diversity on default freshness/relevance order.
        id_to_card = {str(c["id"]): c for c in filtered_cards}
        diverse_jobs = apply_company_diversity(
            [j for j in jobs if j.id in id_to_card],
            query=cleaned_q or None,
            top_window=10,
            max_in_top_window=2,
            max_per_page=4,
            page_size=eff_limit if use_direct_sql_paging else (eff_limit + eff_offset),
        )
        filtered_cards = [id_to_card[j.id] for j in diverse_jobs if j.id in id_to_card]

    if use_direct_sql_paging:
        total = exact_sql_total if exact_sql_total is not None else len(filtered_cards)
        page = filtered_cards
        has_more = (eff_offset + len(page)) < total and len(page) > 0
    else:
        total = exact_sql_total if exact_sql_total is not None else len(filtered_cards)
        if total < len(filtered_cards):
            total = len(filtered_cards)
        page = filtered_cards[eff_offset : eff_offset + eff_limit]
        has_more = (eff_offset + len(page)) < len(filtered_cards) and len(page) > 0

    return {
        "items": page,
        "total": total,
        "offset": eff_offset,
        "limit": eff_limit,
        "has_more": has_more,
        "facets": facets,
    }
