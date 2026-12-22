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
from src.api.seo_pages import slugify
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


@router.get("/api/search/cards")
@limiter.limit(settings.rate_limit_search)
async def search_cards(
    request: Request,
    q: str = Query(..., min_length=1, max_length=120),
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
    cleaned_q, q_error = build_search_query_validation_error(q)
    if q_error or not cleaned_q:
        raise HTTPException(status_code=422, detail=q_error or "Invalid query")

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
        include_description=False,
    )
    ranked = filter_and_rank_by_relevance(cleaned_q, jobs)
    if not ranked and jobs and cleaned_q:
        ranked = jobs
    fx_rates, ghost_map, blocked_slugs = await call_storage_offload(
        company_board_registry, _load_runtime_fx_and_ghost, ranked
    )

    cards: list[dict[str, object]] = []
    for job in ranked:
        if (
            slugify(job.company_slug or "", "") in blocked_slugs
            or slugify(job.company or "", "") in blocked_slugs
        ):
            continue
        usd_min, usd_max = normalize_salary_usd_annual(job.salary, rates=fx_rates)
        if min_salary_usd is not None:
            effective_max = usd_max if usd_max is not None else usd_min
            if effective_max is None or effective_max < min_salary_usd:
                continue
        dumped = job.model_dump(mode="json", include=set(_SLIM_CARD_FIELDS), exclude_none=True)
        if usd_min is not None:
            dumped["salary_usd_annual_min"] = usd_min
        if usd_max is not None:
            dumped["salary_usd_annual_max"] = usd_max
        ghost_sig = ghost_map.get(job.id)
        if ghost_sig is not None:
            dumped["ghost_signals"] = ghost_sig
        elig_dict: dict[str, object] | None = None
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
        cards.append(dumped)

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
            else "public, max-age=300, s-maxage=3600, stale-while-revalidate=300"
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
