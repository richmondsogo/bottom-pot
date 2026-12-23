"""Cron triggers (secured by CRON_SECRET) and admin session authentication endpoints."""

from __future__ import annotations

import os
import secrets

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from loguru import logger

from src.api.auth import AdminLoginRequest, create_session_token, verify_admin_cookie
from src.api.rate_limit import limiter
from src.core.settings import settings
from src.discovery.search_resilience import call_storage_offload
from src.extraction.extraction_outcome import sanitize_error_text
from src.extraction.fx_rates import fetch_daily_free_fx_rates, save_fx_rates
from src.storage.company_board_registry import CompanyBoardRegistry, company_board_registry
from src.storage.db_conn import DB_ERRORS

router = APIRouter()


def is_https_request(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    if settings.trust_proxy_headers or os.environ.get("VERCEL") == "1":
        return (
            request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower() == "https"
        )
    return False


def _verify_cron_secret(request: Request) -> None:
    expected_secret = settings.cron_secret.strip()
    if not expected_secret:
        raise HTTPException(status_code=503, detail="Cron disabled: CRON_SECRET is not configured")
    auth_header = request.headers.get("authorization", "")
    if not secrets.compare_digest(auth_header, f"Bearer {expected_secret}"):
        raise HTTPException(status_code=401, detail="Unauthorized")


@router.api_route("/api/cron/monitor", methods=["GET", "POST"])
async def cron_monitor(
    request: Request,
    max_boards: int = Query(20, ge=1, le=50),
    seed: bool = Query(True),
):
    """Trigger one lease-coordinated BoardMonitor pass (secured by CRON_SECRET)."""
    _verify_cron_secret(request)

    from src.monitoring.board_monitor import BoardMonitor

    monitor = BoardMonitor()
    holder_id = f"cron-{secrets.token_hex(4)}"
    try:
        acquired = monitor.registry.acquire_lease(
            "board_monitor", holder_id, ttl_seconds=settings.cron_lease_ttl_seconds
        )
    except DB_ERRORS as exc:
        logger.error(f"[cron-monitor] DB unavailable acquiring lease: {sanitize_error_text(str(exc))}")
        raise HTTPException(status_code=503, detail="Database unavailable while acquiring worker lease") from exc
    if not acquired:
        return {"ok": True, "skipped": "lease_busy", "storage_backend": "postgres"}

    seeded_count = 0
    polled_jobs = []
    try:
        if seed:
            seeded_boards = await call_storage_offload(monitor.registry, monitor.seed_curated_boards)
            seeded_count = len(seeded_boards)
        polled_jobs = await monitor.poll_due_boards(
            max_boards=max_boards,
            run_budget_seconds=settings.cron_run_budget_seconds,
        )
        status = await call_storage_offload(monitor.registry, monitor.registry.get_monitoring_status)
    finally:
        monitor.registry.release_lease("board_monitor", holder_id)

    summary = getattr(monitor, "last_run_summary", None)
    return {
        "ok": True,
        "seeded_boards": seeded_count,
        "polled_jobs": len(polled_jobs),
        "active_monitored_jobs": status.get("active_monitored_jobs", 0),
        "due_boards_remaining": status.get("due_boards", 0),
        "unpolled_supported_candidates": status.get("unpolled_supported_candidates", 0),
        "boards_attempted": summary.boards_attempted if summary else 0,
        "boards_succeeded": summary.boards_succeeded if summary else 0,
        "boards_failed": summary.boards_failed if summary else 0,
        "boards_timed_out": summary.boards_timed_out if summary else 0,
        "boards_deferred": summary.boards_deferred if summary else 0,
        "run_budget_exhausted": bool(summary.budget_exhausted) if summary else False,
        "duration_ms": summary.duration_ms if summary else 0,
        "failed_boards": list(summary.failed_boards) if summary else [],
        "storage_backend": "postgres",
    }


@router.api_route("/api/cron/enrich-eligibility", methods=["GET", "POST"])
async def cron_enrich_eligibility(request: Request):
    """Resolve ``unknown`` eligibility with Gemini. Separate lease and budget."""
    _verify_cron_secret(request)
    if not settings.gemini_api_key.strip():
        return {"ok": True, "skipped": "gemini_not_configured"}

    from src.monitoring.eligibility_enricher import run_enrichment

    registry = CompanyBoardRegistry()
    holder_id = f"enrich-{secrets.token_hex(4)}"
    try:
        acquired = registry.acquire_lease("eligibility_enricher", holder_id, ttl_seconds=240.0)
    except DB_ERRORS as exc:
        logger.error(f"[enrich-eligibility] DB unavailable acquiring lease: {sanitize_error_text(str(exc))}")
        raise HTTPException(status_code=503, detail="Database unavailable while acquiring worker lease") from exc
    if not acquired:
        return {"ok": True, "skipped": "lease_busy"}
    try:
        stats = await run_enrichment(registry)
    except Exception as exc:
        logger.warning(f"[enrich-eligibility] run failed: {type(exc).__name__}: {sanitize_error_text(str(exc))}")
        return {"ok": False, "error": type(exc).__name__}
    finally:
        registry.release_lease("eligibility_enricher", holder_id)
    return {"ok": True, **stats}


@router.api_route("/api/cron/sync-fx", methods=["GET", "POST"])
async def cron_sync_fx(request: Request):
    """Pull free daily FX rates and persist to ``fx_rates``."""
    _verify_cron_secret(request)
    rates = await fetch_daily_free_fx_rates()

    def _persist_fx() -> int:
        with company_board_registry._get_connection() as conn:
            return save_fx_rates(conn, rates, source="ecb+er-api")

    saved = await call_storage_offload(company_board_registry, _persist_fx)
    return {"ok": True, "currencies_updated": saved}


@router.post("/api/admin/login")
@limiter.limit(settings.rate_limit_admin_login)
async def admin_login(request: Request, body: AdminLoginRequest):
    """Authenticate admin password and issue a signed 7-day httpOnly session cookie."""
    if not settings.admin_password:
        raise HTTPException(
            status_code=503,
            detail="Admin access disabled: ADMIN_PASSWORD is not configured",
        )
    if not secrets.compare_digest(
        body.password.encode("utf-8"), settings.admin_password.encode("utf-8")
    ):
        raise HTTPException(status_code=401, detail="Invalid admin password")

    samesite = (settings.admin_cookie_samesite or "lax").strip().lower()
    if samesite not in {"lax", "strict", "none"}:
        samesite = "lax"
    token = create_session_token(settings.admin_cookie_max_age_seconds)
    is_secure = is_https_request(request) or samesite == "none"
    response = JSONResponse(content={"authenticated": True})
    response.set_cookie(
        key=settings.admin_cookie_name,
        value=token,
        max_age=settings.admin_cookie_max_age_seconds,
        httponly=True,
        samesite=samesite,  # type: ignore[arg-type]
        path="/",
        secure=is_secure,
    )
    return response


@router.post("/api/admin/logout")
async def admin_logout(request: Request, response: Response):
    samesite = (settings.admin_cookie_samesite or "lax").strip().lower()
    if samesite not in {"lax", "strict", "none"}:
        samesite = "lax"
    is_secure = is_https_request(request) or samesite == "none"
    response.delete_cookie(
        key=settings.admin_cookie_name,
        path="/",
        httponly=True,
        samesite=samesite,  # type: ignore[arg-type]
        secure=is_secure,
    )
    return {"authenticated": False}


@router.get("/api/admin/verify")
async def admin_verify(request: Request):
    if not verify_admin_cookie(request):
        raise HTTPException(status_code=401, detail="Not authenticated")
    return {"authenticated": True}
