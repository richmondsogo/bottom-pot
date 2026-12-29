"""Search, job detail, eligibility evaluation, and subscription endpoints."""

from __future__ import annotations

import asyncio
import secrets
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from loguru import logger

from src.api.allowlist import USER_JOB_FIELDS, serialize_event_for_user
from src.api.auth import verify_admin_cookie
from src.api.rate_limit import limiter
from src.api.seo_pages import build_leaf_job_path, slugify
from src.api.seo_routes import check_company_blocked
from src.core.countries import normalize_country_code
from src.core.exceptions import SafetyError
from src.core.models import (
    EligibilityEvaluateRequest,
    EligibilityEvaluateResponse,
    ErrorEvent,
    SearchParams,
    SubscribeRequest,
)
from src.core.settings import settings
from src.discovery.search_pipeline import SearchOrchestrator
from src.discovery.search_resilience import (
    build_search_query_validation_error,
    call_storage_offload,
)
from src.extraction.eligibility_extractor import evaluate_eligibility_for_country
from src.extraction.extraction_outcome import sanitize_error_text
from src.extraction.fx_rates import load_fx_rates, normalize_salary_usd_annual
from src.extraction.ghost_detector import get_ghost_signals_batch
from src.extraction.relevance_classifier import filter_and_rank_by_relevance
from src.storage.companies_store import get_blocked_company_slugs
from src.storage.company_board_registry import company_board_registry
from src.storage.feed_query import (
    _serialize_feed_card,
    apply_company_diversity,
    deduplicate_jobs_by_company_title,
    query_job_feed,
)
from src.storage.subscriptions import save_subscription

router = APIRouter()
orchestrator = SearchOrchestrator()

_SLIM_CARD_FIELDS = (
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
    "employment_type",
    "department",
    "salary",
    "posted_at",
    "first_seen_at",
    "last_verified_at",
    "freshness",
    "apply_url",
    "listing_url",
    "ats_source",
)


def _load_runtime_fx_and_ghost(jobs: list) -> tuple[dict[str, float], dict[str, dict], set[str]]:
    with company_board_registry._get_connection() as conn:
        rates = load_fx_rates(conn)
        ghost = get_ghost_signals_batch(conn, jobs)
        blocked = get_blocked_company_slugs(conn)
    return rates, ghost, blocked


@router.post("/api/eligibility/evaluate", response_model=EligibilityEvaluateResponse)
@limiter.limit(settings.rate_limit_eligibility)
async def evaluate_eligibility(
    request: Request,
    body: EligibilityEvaluateRequest,
) -> EligibilityEvaluateResponse:
    """Stateless backend-authoritative eligibility assessment for an applicant country."""
    normalized_code = normalize_country_code(body.applicant_country)
    if not normalized_code:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported applicant_country code: {body.applicant_country!r}",
        )
    assessments = {
        item.id: evaluate_eligibility_for_country(
            item.eligibility,
            normalized_code,
            work_model=item.work_model,
            location=item.location,
            provider=item.provider,
        )
        for item in body.jobs
    }
    return EligibilityEvaluateResponse(applicant_country_code=normalized_code, assessments=assessments)


@router.get("/api/jobs/feed")
@limiter.limit(settings.rate_limit_search)
async def jobs_feed(
    request: Request,
    q: Optional[str] = Query(None, max_length=120),
    location: Optional[str] = Query(None, max_length=100),
    category: Optional[str] = Query(None, max_length=40),
    work_model: Optional[str] = Query(None, max_length=30),
    seniority: Optional[str] = Query(None, max_length=30),
    days_back: Optional[int] = Query(None, ge=1, le=90),
    platforms: Optional[str] = Query(None, max_length=400),
    applicant_country: Optional[str] = Query(None, min_length=2, max_length=2),
    eligibility_mode: Optional[str] = Query(None, max_length=30),
    min_salary_usd: Optional[float] = Query(None, ge=0),
    has_salary: bool = Query(False),
    sort: Optional[str] = Query("freshness", pattern="^(freshness|relevance|salary)$"),
    limit: int = Query(40, ge=1, le=100),
    offset: int = Query(0, ge=0, le=5000),
):
    """Instant CDN-cacheable live job feed (supports empty queries, categories & 5-state eligibility)."""
    norm_country: str | None = None
    if applicant_country and applicant_country.strip():
        norm_country = normalize_country_code(applicant_country)
        if not norm_country:
            raise HTTPException(
                status_code=422,
                detail=f"Unsupported applicant_country code: {applicant_country!r}",
            )

    cleaned_q: str | None = None
    if q and q.strip():
        cleaned_q, q_error = build_search_query_validation_error(q)
        if q_error:
            raise HTTPException(status_code=422, detail=q_error)

    target_platforms: list[str] | None = (
        [
            p.strip().lower()
            for p in platforms.split(",")
            if p.strip() and p.strip().lower() != "none"
        ]
        if platforms is not None
        else None
    )

    eff_sort = "salary" if sort == "salary" else "freshness"
    result = await call_storage_offload(
        company_board_registry,
        query_job_feed,
        company_board_registry,
        q=cleaned_q,
        location=location,
        category=category,
        work_model=work_model,
        seniority=seniority,
        platforms=target_platforms,
        posted_within_days=days_back,
        applicant_country=norm_country,
        eligibility_mode=eligibility_mode,
        min_salary_usd=min_salary_usd,
        has_salary=has_salary,
        sort=eff_sort,
        limit=limit,
        offset=offset,
    )
    return JSONResponse(
        content={
            "query": cleaned_q or "",
            "items": result["items"],
            "jobs": result["items"],
            "count": len(result["items"]),
            "total": result["total"],
            "total_count": result["total"],
            "offset": result["offset"],
            "limit": result["limit"],
            "has_more": result["has_more"],
            "facets": result["facets"],
        },
        headers={"Cache-Control": "public, max-age=60, s-maxage=300, stale-while-revalidate=600"},
    )


@router.get("/api/search/cards")
@limiter.limit(settings.rate_limit_search)
async def search_cards(
    request: Request,
    q: str = Query("", max_length=120),
    location: Optional[str] = Query(None, max_length=100),
    remote: Optional[bool] = Query(None),
    days_back: Optional[int] = Query(None, ge=1, le=90),
    platforms: Optional[str] = Query(None, max_length=400),
    applicant_country: Optional[str] = Query(None, min_length=2, max_length=2),
    min_salary_usd: Optional[float] = Query(None, ge=0),
    sort: Optional[str] = Query(None, pattern="^(relevance|salary)$"),
    limit: int = Query(50, ge=1, le=150),
    offset: int = Query(0, ge=0, le=5000),
):
    """CDN-cacheable slim search card payload backed by PostgreSQL ``monitored_jobs``."""
    norm_country: str | None = None
    if applicant_country and applicant_country.strip():
        norm_country = normalize_country_code(applicant_country)
        if not norm_country:
            raise HTTPException(
                status_code=422,
                detail=f"Unsupported applicant_country code: {applicant_country!r}",
            )

    target_platforms: list[str] | None = (
        [
            p.strip().lower()
            for p in platforms.split(",")
            if p.strip() and p.strip().lower() != "none"
        ]
        if platforms is not None
        else None
    )

    if not q or not q.strip():
        wm = "remote" if remote is True else None
        feed = await call_storage_offload(
            company_board_registry,
            query_job_feed,
            company_board_registry,
            location=location,
            work_model=wm,
            platforms=target_platforms,
            posted_within_days=days_back,
            applicant_country=norm_country,
            min_salary_usd=min_salary_usd,
            sort="salary" if sort == "salary" else "freshness",
            limit=min(100, limit),
            offset=offset,
        )
        return JSONResponse(
            content={
                "query": "",
                "count": len(feed["items"]),
                "total_count": feed["total"],
                "offset": feed["offset"],
                "limit": feed["limit"],
                "has_more": feed["has_more"],
                "jobs": feed["items"],
                "facets": feed["facets"],
            },
            headers={"Cache-Control": "public, max-age=60, s-maxage=300, stale-while-revalidate=600"},
        )

    cleaned_q, q_error = build_search_query_validation_error(q)
    if q_error or not cleaned_q:
        raise HTTPException(status_code=422, detail=q_error or "Invalid query")

    pool_limit = min(800, max(250, offset + limit * 2))
    jobs = await call_storage_offload(
        company_board_registry,
        company_board_registry.search_monitored_jobs,
        cleaned_q,
        location=location,
        is_remote=remote,
        platforms=target_platforms,
        posted_within_days=days_back,
        limit=pool_limit,
        include_description=True,
    )
    ranked = filter_and_rank_by_relevance(cleaned_q, jobs)
    if not ranked and jobs and cleaned_q:
        ranked = jobs
    fx_rates, ghost_map, blocked_slugs = await call_storage_offload(
        company_board_registry, _load_runtime_fx_and_ghost, ranked
    )

    cards: list[dict[str, object]] = []
    # Filter hollow shells, junk titles, blocked employers, and duplicate (company, title) spam.
    clean_pairs: list[tuple[object, int]] = []
    for job in ranked:
        if (
            slugify(job.company_slug or "", "") in blocked_slugs
            or slugify(job.company or "", "") in blocked_slugs
        ):
            continue
        desc_text = (job.description or "").strip()
        if desc_text.startswith("Sponsorship metadata:") or (desc_text and len(desc_text) < 120):
            continue
        if len((job.title or "").strip()) <= 5:
            continue
        clean_pairs.append((job, len(desc_text) if desc_text else 200))

    deduped_jobs = [j for j, _ in deduplicate_jobs_by_company_title(clean_pairs)]
    if sort != "salary":
        deduped_jobs = apply_company_diversity(deduped_jobs, query=cleaned_q, page_size=limit)

    for job in deduped_jobs:
        usd_min, usd_max = normalize_salary_usd_annual(job.salary, rates=fx_rates)
        if min_salary_usd is not None:
            effective_max = usd_max if usd_max is not None else usd_min
            if effective_max is None or effective_max < min_salary_usd:
                continue
        cards.append(
            _serialize_feed_card(
                job,
                fx_rates=fx_rates,
                ghost_map=ghost_map,
                norm_country=norm_country,
            )
        )

    if sort == "salary":
        cards.sort(
            key=lambda c: float(c.get("salary_usd_annual_max") or c.get("salary_usd_annual_min") or -1.0),
            reverse=True,
        )
    total_count = len(cards)
    page_cards = cards[offset : offset + limit]
    return JSONResponse(
        content={
            "query": cleaned_q,
            "count": len(page_cards),
            "total_count": total_count,
            "offset": offset,
            "limit": limit,
            "has_more": (offset + len(page_cards)) < total_count,
            "jobs": page_cards,
        },
        headers={"Cache-Control": "public, max-age=60, s-maxage=300, stale-while-revalidate=60"},
    )


@router.get("/api/jobs/{job_id:path}")
@limiter.limit(settings.rate_limit_eligibility)
async def get_job_detail(
    request: Request,
    job_id: str,
    applicant_country: Optional[str] = Query(None, min_length=2, max_length=2),
):
    """CDN-cacheable full job detail payload split from slim search cards."""
    norm_country: str | None = None
    if applicant_country and applicant_country.strip():
        norm_country = normalize_country_code(applicant_country)
        if not norm_country:
            raise HTTPException(
                status_code=422,
                detail=f"Unsupported applicant_country code: {applicant_country!r}",
            )

    job, db_status = await call_storage_offload(
        company_board_registry, company_board_registry.get_monitored_job_with_status, job_id
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if db_status == "blocked" or await call_storage_offload(
        company_board_registry, check_company_blocked, job.company_slug, job.company
    ):
        raise HTTPException(status_code=410, detail="Listing removed at employer request")

    is_admin = verify_admin_cookie(request)
    if not is_admin and db_status in (
        "closed",
        "inactive",
        "flagged_review",
        "flagged_confirmed",
        "rejected",
    ):
        raise HTTPException(status_code=404, detail="Job not found")

    fx_rates, ghost_map, _ = await call_storage_offload(
        company_board_registry, _load_runtime_fx_and_ghost, [job]
    )
    payload = (
        job.model_dump(mode="json")
        if is_admin
        else job.model_dump(mode="json", include=USER_JOB_FIELDS)
    )
    payload["canonical_path"] = build_leaf_job_path(job)
    usd_min, usd_max = normalize_salary_usd_annual(job.salary, rates=fx_rates)
    if usd_min is not None:
        payload["salary_usd_annual_min"] = usd_min
    if usd_max is not None:
        payload["salary_usd_annual_max"] = usd_max
    if job.id in ghost_map:
        payload["ghost_signals"] = ghost_map[job.id]
    if norm_country:
        assessment = evaluate_eligibility_for_country(
            job.eligibility,
            norm_country,
            work_model=job.work_model,
            location=job.location,
            provider=job.provider,
        )
        payload["applicant_assessment"] = assessment.model_dump(mode="json")

    return JSONResponse(
        content=payload,
        headers={
            "Cache-Control": "private, no-store"
            if is_admin
            else "public, max-age=300, s-maxage=3600, stale-while-revalidate=7200"
        },
    )


@router.get("/search")
@router.get("/api/search")
@limiter.limit(settings.rate_limit_search)
async def search(
    request: Request,
    q: Optional[str] = Query(None, description="Job title, e.g. 'Data Analyst'"),
    location: Optional[str] = Query(None, max_length=100),
    remote: Optional[bool] = Query(None),
    days_back: int = Query(7, ge=1, le=90),
    platforms: Optional[str] = Query(None, description="Comma-separated platforms"),
    include_nigerian: bool = Query(True),
    applicant_country: Optional[str] = Query(None, min_length=2, max_length=2),
    live_discovery: Optional[bool] = Query(None),
):
    """Stream index-first PostgreSQL job search results progressively via SSE."""
    cleaned_q, q_error = build_search_query_validation_error(q)
    if q_error or not cleaned_q:
        return JSONResponse(
            status_code=422,
            content={"detail": q_error, "code": "VALIDATION_ERROR"},
            headers={"Vary": "Accept"},
        )

    normalized_applicant_country: str | None = None
    if applicant_country is not None and applicant_country.strip():
        normalized_applicant_country = normalize_country_code(applicant_country)
        if not normalized_applicant_country:
            raise HTTPException(
                status_code=422,
                detail=f"Unsupported applicant_country code: {applicant_country!r}",
            )

    target_platforms: list[str] | None = (
        [
            p.strip().lower()
            for p in platforms.split(",")
            if p.strip() and p.strip().lower() != "none"
        ]
        if platforms is not None
        else None
    )

    search_params = SearchParams(
        job_title=cleaned_q,
        location=location,
        remote=remote,
        days_back=days_back,
        applicant_country=normalized_applicant_country,
        include_nigerian_sites=include_nigerian,
        live_discovery=live_discovery,
    )
    is_admin = verify_admin_cookie(request)

    async def event_generator():
        yield ": connected\n\n"
        try:
            async for event_name, event_data in orchestrator.run(
                search_params, target_platforms, is_disconnected=request.is_disconnected
            ):
                if is_admin:
                    yield f"event: {event_name}\ndata: {event_data.model_dump_json()}\n\n"
                else:
                    payload = serialize_event_for_user(event_name, event_data)
                    if payload is not None:
                        yield f"event: {event_name}\ndata: {payload}\n\n"
        except (asyncio.CancelledError, SafetyError):
            raise
        except Exception as exc:
            safe_err = sanitize_error_text(str(exc)) or type(exc).__name__
            logger.error(f"[/search] Stream aborted cleanly: {safe_err}")
            err = ErrorEvent(message=f"Search provider error: {safe_err}", code="PROVIDER_ERROR")
            if is_admin:
                yield f"event: error\ndata: {err.model_dump_json()}\n\n"
            else:
                payload = serialize_event_for_user("error", err)
                if payload is not None:
                    yield f"event: error\ndata: {payload}\n\n"

    return StreamingResponse(
        event_generator(),
        headers={
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/subscribe", status_code=201)
@limiter.limit(settings.rate_limit_subscribe)
async def subscribe(request: Request, body: SubscribeRequest):
    """Persist email alert subscription in PostgreSQL with one-click unsubscribe token."""
    if not body.consent:
        raise HTTPException(
            status_code=422,
            detail="Explicit opt-in consent is required to subscribe to job alerts.",
        )
    unsub_token = secrets.token_urlsafe(24)
    try:
        save_subscription(
            str(body.email),
            body.search_query or "",
            consent=body.consent,
            unsubscribe_token=unsub_token,
        )
    except SafetyError:
        raise
    except Exception as exc:
        logger.error(f"[/subscribe] Storage failure: {sanitize_error_text(str(exc))}")
        return JSONResponse(
            status_code=503,
            content={
                "detail": "Unable to save your job alert right now. Please try again shortly.",
                "code": "STORAGE_UNAVAILABLE",
            },
        )
    return {"subscribed": True, "unsubscribe_token": unsub_token}
