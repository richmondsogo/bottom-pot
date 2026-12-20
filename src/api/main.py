"""
FastAPI application for Bottom Pot backend.

Provides:
- GET /search (Server-Sent Events streaming job search)
- GET /health (Health check endpoint)
- POST /subscribe (Email subscription logger)
"""

from __future__ import annotations

import asyncio
import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from loguru import logger
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from src.api.admin_routes import router as admin_ops_router
from src.api.allowlist import USER_JOB_FIELDS, serialize_event_for_user
from src.api.auth import AdminLoginRequest, create_session_token, verify_admin_cookie
from src.api.crawler_seo import (
    build_ai_robots_txt,
    extract_request_host,
    is_ai_crawler,
    is_vercel_app_host,
    render_crawler_markdown,
    render_crawler_page,
    render_llms_txt,
    resolve_site_origin,
)
from src.api.rate_limit import _get_client_ip as _get_client_ip
from src.api.rate_limit import limiter
from src.api.seo_pages import (
    MIN_HUB_INDEXABLE_JOBS,
    build_hubs_sitemap_xml,
    build_jobs_sitemap_xml,
    build_leaf_job_path,
    build_pages_sitemap_xml,
    build_sitemap_index_xml,
    find_similar_live_jobs,
    is_job_expired,
    parse_role_hub_slug,
    query_company_hub_jobs,
    query_role_hub_cohort_and_jobs,
    render_hub_page_html,
    render_hub_page_markdown,
    render_leaf_job_html,
    render_leaf_job_markdown,
    resolve_job_by_short_id,
    slugify,
)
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
from src.extraction.fx_rates import (
    fetch_daily_free_fx_rates,
    load_fx_rates,
    normalize_salary_usd_annual,
    save_fx_rates,
)
from src.extraction.ghost_detector import get_ghost_signals_batch, get_ghost_signals_for_job
from src.providers.board_adapters import BOARD_ADAPTERS
from src.safety.db_safety import (
    assert_safe_sqlite_db_path,
    assert_safe_subscriptions_path,
    authorize_operational_runtime,
    is_operational_env_enabled,
    is_test_or_disposable_context,
    revoke_operational_runtime,
)
from src.storage.companies_store import (
    get_blocked_company_slugs,
    is_company_blocked,
)
from src.storage.company_board_registry import company_board_registry
from src.storage.db_conn import is_postgres_enabled
from src.storage.subscriptions import save_subscription


@asynccontextmanager
async def lifespan(_app: FastAPI):
    monitor_task: asyncio.Task | None = None
    pg_enabled = is_postgres_enabled()
    if not pg_enabled and is_operational_env_enabled() and not is_test_or_disposable_context():
        authorize_operational_runtime("src.api.main:lifespan")
    try:
        if not pg_enabled:
            assert_safe_sqlite_db_path(settings.sqlite_db_path, operation="startup")
            assert_safe_subscriptions_path(settings.subscriptions_file)
        if not settings.admin_password:
            logger.warning("ADMIN_PASSWORD is not set. Admin login is disabled.")
        elif not settings.admin_session_secret:
            logger.error(
                "ADMIN_PASSWORD is set without ADMIN_SESSION_SECRET. Multi-worker or container restarts will invalidate admin sessions."
            )
        if (
            settings.monitoring_enabled
            and not is_test_or_disposable_context()
            and not os.environ.get("VERCEL")
        ):
            from src.monitoring.board_monitor import BoardMonitor
            logger.info("[monitor] Independent ATS board monitoring enabled; launching background daemon loop.")
            monitor = BoardMonitor()
            monitor_task = asyncio.create_task(monitor.run_loop(interval=settings.monitoring_interval_seconds))
        yield
    finally:
        if monitor_task is not None and not monitor_task.done():
            monitor_task.cancel()
        revoke_operational_runtime()


class SafeGZipMiddleware:
    """Compress non-streaming HTTP responses while bypassing SSE `/search` streams."""

    def __init__(self, app_asgi, minimum_size: int = 500) -> None:
        self._app = app_asgi
        self._gzip = GZipMiddleware(app_asgi, minimum_size=minimum_size)

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            path = scope.get("path", "")
            headers = dict(scope.get("headers") or [])
            accept = headers.get(b"accept", b"").decode("latin-1").lower()
            if path in ("/search", "/api/search") or "text/event-stream" in accept:
                await self._app(scope, receive, send)
                return
        await self._gzip(scope, receive, send)


def _parse_cors_origins() -> list[str]:
    origins = [o.strip() for o in settings.cors_allow_origins.split(",") if o.strip()]
    return origins or [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ]


def _safe_rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    retry_after = "60"
    try:
        base_resp = _rate_limit_exceeded_handler(request, exc)
        if "Retry-After" in base_resp.headers:
            retry_after = base_resp.headers["Retry-After"]
    except Exception:
        pass
    return JSONResponse(
        status_code=429,
        content={
            "detail": "Too many requests right now. Please wait a moment and try again.",
            "code": "RATE_LIMITED",
        },
        headers={"Retry-After": retry_after},
    )


app = FastAPI(title="Bottom Pot API", version="2.0.0", lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _safe_rate_limit_handler)
app.include_router(admin_ops_router)


@app.exception_handler(RequestValidationError)
async def _safe_validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    msg = "Please check your request parameters and try again."
    first = exc.errors()[0] if exc.errors() else None
    if isinstance(first, dict):
        loc = first.get("loc") or ()
        if "q" in loc:
            raw_q = first.get("input")
            _, custom_msg = build_search_query_validation_error(raw_q if isinstance(raw_q, str) else None)
            msg = custom_msg or msg
        elif first.get("msg"):
            msg = str(first["msg"]).removeprefix("Value error, ")
    headers = {"Vary": "Accept"} if request.url.path in ("/search", "/api/search") else {}
    return JSONResponse(
        status_code=422,
        content={"detail": msg, "code": "VALIDATION_ERROR"},
        headers=headers,
    )


@app.exception_handler(Exception)
async def _safe_unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, SafetyError):
        raise exc
    logger.error(f"Unhandled API error on {request.url.path}: {sanitize_error_text(str(exc))}")
    return JSONResponse(
        status_code=500,
        content={
            "detail": "Something went wrong on our side. Please try again in a moment.",
            "code": "INTERNAL_ERROR",
        },
    )

app.add_middleware(SafeGZipMiddleware, minimum_size=500)
_cors_origins = _parse_cors_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials="*" not in _cors_origins,
    allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
    allow_headers=["Content-Type", "Accept"],
)


# Serve the browser client: prefer compiled frontend/dist, fall back to frontend source directory
dist_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"
frontend_dir = dist_dir if dist_dir.is_dir() else Path(__file__).resolve().parents[2] / "frontend"


def _spa_index_response(route_slug: str | None = None) -> FileResponse:
    if route_slug:
        for candidate in (
            frontend_dir / "_spa" / f"{route_slug}.html",
            frontend_dir / route_slug / "index.html",
        ):
            if candidate.is_file():
                return FileResponse(candidate)
    for candidate in (frontend_dir / "_spa" / "home.html", frontend_dir / "index.html"):
        if candidate.is_file():
            return FileResponse(candidate)
    if route_slug:
        for candidate in (
            dist_dir / "_spa" / f"{route_slug}.html",
            dist_dir / route_slug / "index.html",
        ):
            if candidate.is_file():
                return FileResponse(candidate)
    spa_home = dist_dir / "_spa" / "home.html"
    if spa_home.is_file():
        return FileResponse(spa_home)
    return FileResponse(dist_dir / "index.html")


_SAFE_TXT_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _public_static_file_response(filename: str) -> FileResponse:
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=404, detail="Not found")
    for base in (frontend_dir, frontend_dir / "public", dist_dir):
        try:
            base_resolved = base.resolve()
            candidate = (base_resolved / filename).resolve()
        except OSError:
            continue
        if candidate.is_relative_to(base_resolved) and candidate.is_file():
            return FileResponse(candidate)
    raise HTTPException(status_code=404, detail="Not found")


def _public_route_response(request: Request, route_slug: str | None = None) -> Response:
    if _wants_markdown(request):
        md_doc = render_crawler_markdown(route_slug or "", resolve_site_origin(request))
        return PlainTextResponse(
            content=md_doc,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Vary": "Accept, User-Agent",
                "Cache-Control": "public, max-age=300, s-maxage=3600",
            },
        )
    if is_ai_crawler(request.headers.get("user-agent")):
        html_doc = render_crawler_page(route_slug or "", resolve_site_origin(request))
        return HTMLResponse(
            content=html_doc,
            headers={
                "Vary": "Accept, User-Agent",
                "Cache-Control": "public, max-age=300, s-maxage=3600",
            },
        )
    return _spa_index_response(route_slug)


@app.get("/")
async def serve_home(request: Request):
    return _public_route_response(request, None)


@app.get("/llms.txt")
async def serve_llms_txt(request: Request):
    return PlainTextResponse(
        content=render_llms_txt(resolve_site_origin(request)),
        media_type="text/markdown; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300, s-maxage=3600"},
    )


def _read_vite_shell_template() -> str | None:
    for candidate in (
        frontend_dir / "_spa" / "home.html",
        frontend_dir / "index.html",
        dist_dir / "_spa" / "home.html",
        dist_dir / "index.html",
    ):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")
    return None


def _wants_markdown(request: Request) -> bool:
    accept = request.headers.get("accept", "").lower()
    return "text/markdown" in accept


@app.get("/robots.txt")
async def serve_robots(request: Request):
    return PlainTextResponse(
        content=build_ai_robots_txt(resolve_site_origin(request)),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300, s-maxage=3600"},
    )


@app.get("/sitemap.xml")
@limiter.limit("60/minute")
async def serve_sitemap(request: Request):
    xml = await call_storage_offload(
        board_registry, build_sitemap_index_xml, board_registry, resolve_site_origin(request)
    )
    return Response(
        content=xml,
        media_type="application/xml; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300, s-maxage=3600"},
    )


@app.get("/sitemaps/pages.xml")
async def serve_pages_sitemap(request: Request):
    return Response(
        content=build_pages_sitemap_xml(resolve_site_origin(request)),
        media_type="application/xml; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300, s-maxage=3600"},
    )


@app.get("/sitemaps/hubs.xml")
@limiter.limit("60/minute")
async def serve_hubs_sitemap(request: Request):
    xml = await call_storage_offload(
        board_registry, build_hubs_sitemap_xml, board_registry, resolve_site_origin(request)
    )
    return Response(
        content=xml,
        media_type="application/xml; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300, s-maxage=3600"},
    )


@app.get("/sitemaps/jobs-{page}.xml")
@limiter.limit("60/minute")
async def serve_jobs_sitemap_shard(request: Request, page: int):
    if page < 1:
        raise HTTPException(status_code=404, detail="Not found")
    xml = await call_storage_offload(
        board_registry,
        build_jobs_sitemap_xml,
        board_registry,
        resolve_site_origin(request),
        page,
    )
    return Response(
        content=xml,
        media_type="application/xml; charset=utf-8",
        headers={"Cache-Control": "public, max-age=300, s-maxage=3600"},
    )


def _check_company_blocked(slug: str | None, name: str | None = None) -> bool:
    candidates = [c for c in (slug, name) if c]
    if not candidates:
        return False
    with board_registry._get_connection() as conn:
        return any(is_company_blocked(conn, c) for c in candidates)


def _load_fx_rates_safe() -> dict[str, float]:
    with board_registry._get_connection() as conn:
        return load_fx_rates(conn)


def _load_runtime_fx_and_ghost(jobs: list) -> tuple[dict[str, float], dict[str, dict], set[str]]:
    with board_registry._get_connection() as conn:
        rates = load_fx_rates(conn)
        ghost = get_ghost_signals_batch(conn, jobs)
        blocked = get_blocked_company_slugs(conn)
    return rates, ghost, blocked


@app.get("/jobs/{short_id}.md")
@limiter.limit("60/minute")
async def serve_job_markdown(request: Request, short_id: str):
    job, db_status = await call_storage_offload(
        board_registry, resolve_job_by_short_id, board_registry, short_id
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if db_status == "blocked" or await call_storage_offload(
        board_registry, _check_company_blocked, job.company_slug, job.company
    ):
        raise HTTPException(status_code=410, detail="Listing removed at employer request")
    if db_status in ("flagged_review", "flagged_confirmed", "rejected"):
        raise HTTPException(status_code=404, detail="Job not found")
    expired = is_job_expired(job, db_status=db_status)
    similar_jobs = (
        await call_storage_offload(board_registry, find_similar_live_jobs, board_registry, job, limit=5)
        if expired
        else []
    )
    md_headers = {"Cache-Control": "public, s-maxage=3600, stale-while-revalidate=86400"}
    if expired:
        md_headers["X-Robots-Tag"] = "noindex, follow"
    return PlainTextResponse(
        content=render_leaf_job_markdown(
            job,
            site_origin=resolve_site_origin(request),
            is_expired=expired,
            similar_jobs=similar_jobs,
        ),
        media_type="text/markdown; charset=utf-8",
        headers=md_headers,
    )


@app.get("/jobs/{company_slug}/{title_and_short_id}")
@limiter.limit("60/minute")
async def serve_leaf_job_page(request: Request, company_slug: str, title_and_short_id: str):
    short_id = (
        title_and_short_id.rsplit("-", 1)[-1]
        if "-" in title_and_short_id
        else title_and_short_id
    )
    job, db_status = await call_storage_offload(
        board_registry, resolve_job_by_short_id, board_registry, short_id
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if db_status == "blocked" or await call_storage_offload(
        board_registry, _check_company_blocked, job.company_slug, job.company
    ):
        raise HTTPException(status_code=410, detail="Listing removed at employer request")
    if db_status in ("flagged_review", "flagged_confirmed", "rejected"):
        raise HTTPException(status_code=404, detail="Job not found")

    canonical_path = build_leaf_job_path(job)
    requested_path = f"/jobs/{company_slug}/{title_and_short_id}"
    if requested_path != canonical_path:
        return RedirectResponse(url=canonical_path, status_code=301)

    origin = resolve_site_origin(request)
    expired = is_job_expired(job, db_status=db_status)
    similar_jobs = (
        await call_storage_offload(board_registry, find_similar_live_jobs, board_registry, job, limit=5)
        if expired
        else []
    )
    if _wants_markdown(request):
        md_headers = {
            "Vary": "Accept",
            "Cache-Control": "public, s-maxage=3600, stale-while-revalidate=86400",
        }
        if expired:
            md_headers["X-Robots-Tag"] = "noindex, follow"
        return PlainTextResponse(
            content=render_leaf_job_markdown(
                job,
                site_origin=origin,
                is_expired=expired,
                similar_jobs=similar_jobs,
            ),
            media_type="text/markdown; charset=utf-8",
            headers=md_headers,
        )

    def _fetch_single_ghost():
        with board_registry._get_connection() as conn:
            return get_ghost_signals_for_job(conn, job)

    ghost_signals = await call_storage_offload(board_registry, _fetch_single_ghost)
    rendered = render_leaf_job_html(
        job,
        template_html=_read_vite_shell_template(),
        site_origin=origin,
        is_expired=expired,
        similar_jobs=similar_jobs,
        ghost_signals=ghost_signals,
    )
    headers = {
        "Vary": "Accept",
        "Cache-Control": "public, s-maxage=3600, stale-while-revalidate=86400",
    }
    if expired:
        headers["X-Robots-Tag"] = "noindex, follow"
    return HTMLResponse(content=rendered, headers=headers)


@app.get("/roles/{hub_slug}")
@limiter.limit("60/minute")
async def serve_role_hub_page(request: Request, hub_slug: str):
    parsed = parse_role_hub_slug(hub_slug)
    if parsed is None:
        raise HTTPException(status_code=404, detail="Hub not found")
    cohort_jobs, jobs = await call_storage_offload(
        board_registry, query_role_hub_cohort_and_jobs, board_registry, parsed
    )
    prefix = "Remote " if parsed.remote_only else ""
    visa = "Visa-Sponsored " if parsed.visa_only else ""
    heading = f"{visa}{prefix}{parsed.category_label} Jobs in {parsed.geo_label}"
    subject = f"{visa.lower()}{prefix.lower()}{parsed.category_label.lower()} roles"
    canonical_path = f"/roles/{parsed.slug}"
    origin = resolve_site_origin(request)
    fx_rates = await call_storage_offload(board_registry, _load_fx_rates_safe)

    if _wants_markdown(request):
        md_headers = {
            "Vary": "Accept",
            "Cache-Control": "public, s-maxage=3600, stale-while-revalidate=86400",
        }
        if len(jobs) < MIN_HUB_INDEXABLE_JOBS:
            md_headers["X-Robots-Tag"] = "noindex, follow"
        return PlainTextResponse(
            content=render_hub_page_markdown(
                heading=heading,
                subject=subject,
                canonical_path=canonical_path,
                jobs=jobs,
                target_country=parsed.country_code,
                site_origin=origin,
                cohort_jobs=cohort_jobs,
                fx_rates=fx_rates,
            ),
            media_type="text/markdown; charset=utf-8",
            headers=md_headers,
        )

    rendered, is_thin = render_hub_page_html(
        heading=heading,
        subject=subject,
        canonical_path=canonical_path,
        jobs=jobs,
        target_country=parsed.country_code,
        template_html=_read_vite_shell_template(),
        site_origin=origin,
        cohort_jobs=cohort_jobs,
        fx_rates=fx_rates,
    )
    headers = {
        "Vary": "Accept",
        "Cache-Control": "public, s-maxage=3600, stale-while-revalidate=86400",
    }
    if is_thin:
        headers["X-Robots-Tag"] = "noindex, follow"
    return HTMLResponse(content=rendered, headers=headers)


@app.get("/companies/{company_slug}")
@limiter.limit("60/minute")
async def serve_company_hub_page(request: Request, company_slug: str):
    clean_slug = slugify(company_slug, fallback="")
    if not clean_slug:
        raise HTTPException(status_code=404, detail="Company not found")
    if await call_storage_offload(board_registry, _check_company_blocked, clean_slug):
        raise HTTPException(status_code=410, detail="Company listings removed at employer request")
    jobs = await call_storage_offload(
        board_registry, query_company_hub_jobs, board_registry, clean_slug
    )
    company_name = jobs[0].company if jobs else clean_slug.replace("-", " ").title()
    heading = f"{company_name} Jobs"
    subject = f"open roles at {company_name}"
    canonical_path = f"/companies/{clean_slug}"
    origin = resolve_site_origin(request)
    fx_rates = await call_storage_offload(board_registry, _load_fx_rates_safe)

    if _wants_markdown(request):
        md_headers = {
            "Vary": "Accept",
            "Cache-Control": "public, s-maxage=3600, stale-while-revalidate=86400",
        }
        if len(jobs) < MIN_HUB_INDEXABLE_JOBS:
            md_headers["X-Robots-Tag"] = "noindex, follow"
        return PlainTextResponse(
            content=render_hub_page_markdown(
                heading=heading,
                subject=subject,
                canonical_path=canonical_path,
                jobs=jobs,
                target_country=None,
                site_origin=origin,
                fx_rates=fx_rates,
            ),
            media_type="text/markdown; charset=utf-8",
            headers=md_headers,
        )

    rendered, is_thin = render_hub_page_html(
        heading=heading,
        subject=subject,
        canonical_path=canonical_path,
        jobs=jobs,
        target_country=None,
        template_html=_read_vite_shell_template(),
        site_origin=origin,
        fx_rates=fx_rates,
    )
    headers = {
        "Vary": "Accept",
        "Cache-Control": "public, s-maxage=3600, stale-while-revalidate=86400",
    }
    if is_thin:
        headers["X-Robots-Tag"] = "noindex, follow"
    return HTMLResponse(content=rendered, headers=headers)


@app.get("/{key_candidate}.txt")
async def serve_indexnow_key_or_static_txt(key_candidate: str):
    if not _SAFE_TXT_KEY_RE.match(key_candidate):
        raise HTTPException(status_code=404, detail="Not found")
    configured = settings.indexnow_key.strip()
    if configured and secrets.compare_digest(key_candidate, configured):
        return PlainTextResponse(
            content=f"{configured}\n",
            media_type="text/plain; charset=utf-8",
            headers={"Cache-Control": "public, max-age=3600"},
        )
    return _public_static_file_response(f"{key_candidate}.txt")


@app.get("/app")
async def serve_app():
    return _spa_index_response("app")


@app.get("/product")
async def serve_product(request: Request):
    return _public_route_response(request, "product")


@app.get("/sources")
async def serve_sources(request: Request):
    return _public_route_response(request, "sources")


@app.get("/about")
async def serve_about(request: Request):
    return _public_route_response(request, "about")


@app.get("/changelog")
async def serve_changelog(request: Request):
    return _public_route_response(request, "changelog")


@app.get("/takedown")
async def serve_takedown(request: Request):
    return _public_route_response(request, "takedown")


@app.get("/contact")
async def serve_contact(request: Request):
    return _public_route_response(request, "contact")


@app.get("/privacy")
async def serve_privacy(request: Request):
    return _public_route_response(request, "privacy")


@app.get("/terms")
async def serve_terms(request: Request):
    return _public_route_response(request, "terms")


@app.get("/admin")
async def serve_admin():
    return _spa_index_response("admin")


@app.middleware("http")
async def handle_search_page_navigation(request: Request, call_next):
    if request.url.path == "/search" and request.method == "GET":
        accept = request.headers.get("accept", "")
        # A request is a browser page navigation when Accept contains text/html
        # and does NOT contain text/event-stream. If both are present, the stream wins.
        if "text/html" in accept and "text/event-stream" not in accept:
            response = await serve_app()
            response.headers["Vary"] = "Accept"
            return response

    response = await call_next(request)
    if request.url.path == "/search":
        response.headers["Vary"] = "Accept"
    return response


_PUBLIC_HTML_PATHS = frozenset(
    {"/", "/product", "/sources", "/about", "/changelog", "/takedown", "/contact", "/privacy", "/terms"}
)


def _is_https_request(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    if settings.trust_proxy_headers or os.environ.get("VERCEL") == "1":
        return (
            request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower()
            == "https"
        )
    return False


@app.middleware("http")
async def add_no_cache_headers(request: Request, call_next):
    response = await call_next(request)
    is_crawler = is_ai_crawler(request.headers.get("user-agent"))
    if request.url.path in _PUBLIC_HTML_PATHS:
        existing_vary = response.headers.get("Vary", "")
        if "user-agent" not in existing_vary.lower():
            response.headers["Vary"] = f"{existing_vary}, User-Agent".lstrip(", ") if existing_vary else "User-Agent"
    if request.url.path in (
        "/",
        "/index.html",
        "/app",
        "/product",
        "/sources",
        "/about",
        "/changelog",
        "/takedown",
        "/contact",
        "/privacy",
        "/terms",
        "/admin",
    ):
        if not (is_crawler and request.url.path in _PUBLIC_HTML_PATHS):
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
    elif request.url.path.startswith("/assets/") and response.status_code == 200:
        response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    if request.url.path in ("/app", "/app/index.html"):
        response.headers["X-Robots-Tag"] = "noindex, follow"
    elif request.url.path == "/" and request.query_params.get("q"):
        response.headers["X-Robots-Tag"] = "noindex, follow"
    elif request.url.path == "/search" and "text/html" in response.headers.get("content-type", "").lower():
        response.headers["X-Robots-Tag"] = "noindex, follow"
    elif request.url.path in ("/admin", "/admin/index.html"):
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
    if is_vercel_app_host(extract_request_host(request)):
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if _is_https_request(request):
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


orchestrator = SearchOrchestrator()
board_registry = company_board_registry


@app.get("/health")
async def health():
    """Read-only health and capability endpoint."""
    return {
        "status": "ok",
        "version": "2.0.0",
        "monitored_providers": sorted(BOARD_ADAPTERS.keys()),
        "monitored_provider_count": len(BOARD_ADAPTERS),
        "monitoring_enabled": settings.monitoring_enabled,
        "serper_mode": settings.serper_mode,
        "storage_backend": "postgres" if is_postgres_enabled() else "sqlite",
        "frontend_built": (
            (dist_dir / "index.html").exists() or (dist_dir / "_spa" / "home.html").exists()
        ),
    }


@app.post("/api/eligibility/evaluate", response_model=EligibilityEvaluateResponse)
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
    return EligibilityEvaluateResponse(
        applicant_country_code=normalized_code,
        assessments=assessments,
    )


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


@app.get("/api/search/cards")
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
    """CDN-cacheable slim search card payload (~450B/job, gzipped) backed by the monitored index."""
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

    from src.extraction.relevance_classifier import filter_and_rank_by_relevance

    pool_limit = min(800, max(250, offset + limit * 2))
    jobs = await call_storage_offload(
        board_registry,
        board_registry.search_monitored_jobs,
        cleaned_q,
        location=location,
        is_remote=remote,
        platforms=target_platforms,
        posted_within_days=days_back,
        limit=pool_limit,
        include_description=False,
    )
    ranked = filter_and_rank_by_relevance(cleaned_q, jobs)
    # Preserve multilingual/typo fallback matches already scored by search_monitored_jobs
    if not ranked and jobs and cleaned_q:
        ranked = jobs
    fx_rates, ghost_map, blocked_slugs = await call_storage_offload(
        board_registry, _load_runtime_fx_and_ghost, ranked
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
    has_more = (offset + len(page_cards)) < total_count

    return JSONResponse(
        content={
            "query": cleaned_q,
            "count": len(page_cards),
            "total_count": total_count,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "jobs": page_cards,
        },
        headers={"Cache-Control": "public, max-age=60, s-maxage=300, stale-while-revalidate=60"},
    )


@app.get("/api/jobs/{job_id:path}")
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
        board_registry,
        board_registry.get_monitored_job_with_status,
        job_id,
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if db_status == "blocked" or await call_storage_offload(
        board_registry, _check_company_blocked, job.company_slug, job.company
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
        board_registry, _load_runtime_fx_and_ghost, [job]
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


@app.get("/search")
@app.get("/api/search")
@limiter.limit(settings.rate_limit_search)
async def search(
    request: Request,
    q: Optional[str] = Query(
        None,
        description="Job title, e.g. 'Data Analyst'",
    ),
    location: Optional[str] = Query(None, max_length=100),
    remote: Optional[bool] = Query(None),
    days_back: int = Query(7, ge=1, le=90),
    platforms: Optional[str] = Query(
        None,
        description="Comma-separated: greenhouse,lever,ashby,hotnigerianjobs,...",
    ),
    include_nigerian: bool = Query(
        True,
        description="Include Nigerian job boards (can also be specified via platforms)",
    ),
    applicant_country: Optional[str] = Query(
        None,
        min_length=2,
        max_length=2,
        description="ISO 3166-1 alpha-2 applicant country code (e.g. NG, DE, US)",
    ),
    live_discovery: Optional[bool] = Query(
        None,
        description="Force Phase 2 Serper live discovery even when SERPER_MODE=fallback",
    ),
):
    """
    Streams job search results progressively using Server-Sent Events (SSE).
    """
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
        # Flush SSE response headers immediately so Vercel Edge / browsers never reset idle streams
        yield ": connected\n\n"
        try:
            async for event_name, event_data in orchestrator.run(
                search_params, target_platforms, is_disconnected=request.is_disconnected
            ):
                if is_admin:
                    payload = event_data.model_dump_json()
                    yield f"event: {event_name}\ndata: {payload}\n\n"
                else:
                    payload = serialize_event_for_user(event_name, event_data)
                    if payload is not None:
                        yield f"event: {event_name}\ndata: {payload}\n\n"
        except (asyncio.CancelledError, SafetyError):
            raise
        except Exception as exc:
            safe_err = sanitize_error_text(str(exc)) or type(exc).__name__
            logger.error(f"[/search] Stream aborted cleanly: {safe_err}")
            # Admin callers receive sanitized diagnostic text (with DB/HTTP credentials redacted);
            # anonymous callers always receive allowlist.py's generic message.
            err = ErrorEvent(
                message=f"Search provider error: {safe_err}",
                code="PROVIDER_ERROR",
            )
            if is_admin:
                yield f"event: error\ndata: {err.model_dump_json()}\n\n"
            else:
                payload = serialize_event_for_user("error", err)
                if payload is not None:
                    yield f"event: error\ndata: {payload}\n\n"

    headers = {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",  # prevents proxies from buffering SSE
    }

    return StreamingResponse(event_generator(), headers=headers)


@app.post("/subscribe", status_code=201)
@limiter.limit(settings.rate_limit_subscribe)
async def subscribe(request: Request, body: SubscribeRequest):
    """
    Persists email and optional search query to PostgreSQL or subscriptions.csv
    with NDPA/GDPR/PIPEDA explicit consent and one-click unsubscribe token.
    """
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


@app.api_route("/api/cron/monitor", methods=["GET", "POST"])
async def cron_monitor(
    request: Request,
    max_boards: int = Query(20, ge=1, le=50),
    seed: bool = Query(True),
):
    """Trigger one lease-coordinated BoardMonitor pass (secured by CRON_SECRET)."""
    expected_secret = settings.cron_secret.strip()
    if not expected_secret:
        raise HTTPException(
            status_code=503,
            detail="Cron monitor disabled: CRON_SECRET is not configured",
        )
    auth_header = request.headers.get("authorization", "")
    if not secrets.compare_digest(auth_header, f"Bearer {expected_secret}"):
        raise HTTPException(status_code=401, detail="Unauthorized")

    from src.monitoring.board_monitor import BoardMonitor

    monitor = BoardMonitor()
    holder_id = f"cron-{secrets.token_hex(4)}"
    has_lease = monitor.registry.acquire_lease(
        "board_monitor",
        holder_id,
        ttl_seconds=settings.cron_lease_ttl_seconds,
    )
    backend = "postgres" if is_postgres_enabled() else "sqlite"
    if not has_lease:
        return {
            "ok": True,
            "skipped": "lease_busy",
            "storage_backend": backend,
        }

    seeded_count = 0
    polled_jobs = []
    try:
        if seed:
            seeded_boards = await call_storage_offload(
                monitor.registry, monitor.seed_curated_boards
            )
            seeded_count = len(seeded_boards)
        polled_jobs = await monitor.poll_due_boards(
            max_boards=max_boards,
            run_budget_seconds=settings.cron_run_budget_seconds,
        )
        status = await call_storage_offload(
            monitor.registry, monitor.registry.get_monitoring_status
        )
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
        "storage_backend": backend,
    }


@app.api_route("/api/cron/enrich-eligibility", methods=["GET", "POST"])
async def cron_enrich_eligibility(request: Request):
    """Resolve ``unknown`` eligibility with Gemini. Separate lease and budget; never touches board polling."""
    expected_secret = settings.cron_secret.strip()
    if not expected_secret:
        raise HTTPException(status_code=503, detail="Cron disabled: CRON_SECRET is not configured")
    auth_header = request.headers.get("authorization", "")
    if not secrets.compare_digest(auth_header, f"Bearer {expected_secret}"):
        raise HTTPException(status_code=401, detail="Unauthorized")
    if not settings.gemini_api_key.strip():
        return {"ok": True, "skipped": "gemini_not_configured"}

    from src.monitoring.eligibility_enricher import run_enrichment
    from src.storage.company_board_registry import CompanyBoardRegistry

    registry = CompanyBoardRegistry()
    holder_id = f"enrich-{secrets.token_hex(4)}"
    if not registry.acquire_lease("eligibility_enricher", holder_id, ttl_seconds=240.0):
        return {"ok": True, "skipped": "lease_busy"}
    try:
        stats = await run_enrichment(registry)
    except Exception as exc:  # never fail the workflow on enrichment problems
        logger.warning(f"[enrich-eligibility] run failed: {type(exc).__name__}: {sanitize_error_text(str(exc))}")
        return {"ok": False, "error": type(exc).__name__}
    finally:
        registry.release_lease("eligibility_enricher", holder_id)
    return {"ok": True, **stats}


@app.api_route("/api/cron/sync-fx", methods=["GET", "POST"])
async def cron_sync_fx(request: Request):
    """Pull free daily FX rates (ECB XML + open.er-api.com USD) and persist to fx_rates."""
    expected_secret = settings.cron_secret.strip()
    if not expected_secret:
        raise HTTPException(status_code=503, detail="Cron disabled: CRON_SECRET is not configured")
    auth_header = request.headers.get("authorization", "")
    if not secrets.compare_digest(auth_header, f"Bearer {expected_secret}"):
        raise HTTPException(status_code=401, detail="Unauthorized")

    rates = await fetch_daily_free_fx_rates()

    def _persist_fx() -> int:
        with board_registry._get_connection() as conn:
            return save_fx_rates(conn, rates, source="ecb+er-api")

    saved = await call_storage_offload(board_registry, _persist_fx)
    return {"ok": True, "currencies_updated": saved}


# ── Admin Authentication Endpoints ──────────────────────────────────────────


@app.post("/api/admin/login")
@limiter.limit(settings.rate_limit_admin_login)
async def admin_login(request: Request, body: AdminLoginRequest):
    """
    Authenticates administrator password and issues a signed 7-day httpOnly session cookie.
    If ADMIN_PASSWORD is unset, returns HTTP 503.
    """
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
    is_secure = _is_https_request(request) or samesite == "none"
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


@app.post("/api/admin/logout")
async def admin_logout(request: Request, response: Response):
    """Clears the admin session cookie."""
    samesite = (settings.admin_cookie_samesite or "lax").strip().lower()
    if samesite not in {"lax", "strict", "none"}:
        samesite = "lax"
    is_secure = _is_https_request(request) or samesite == "none"
    response.delete_cookie(
        key=settings.admin_cookie_name,
        path="/",
        httponly=True,
        samesite=samesite,  # type: ignore[arg-type]
        secure=is_secure,
    )
    return {"authenticated": False}


@app.get("/api/admin/verify")
async def admin_verify(request: Request):
    """Verifies that the caller has a valid, signed admin session cookie."""
    if not verify_admin_cookie(request):
        raise HTTPException(status_code=401, detail="Not authenticated")
    return {"authenticated": True}


if dist_dir.is_dir():
    app.mount("/", StaticFiles(directory=dist_dir, html=True), name="frontend")
