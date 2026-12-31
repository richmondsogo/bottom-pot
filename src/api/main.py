"""FastAPI application assembly, middleware, health check, and static SPA mounting."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.api.admin_routes import router as admin_ops_router
from src.api.analytics_routes import router as analytics_router
from src.api.crawler_seo import extract_request_host, is_ai_crawler, is_vercel_app_host
from src.api.cron_and_auth_routes import is_https_request
from src.api.cron_and_auth_routes import router as cron_and_auth_router
from src.api.rate_limit import limiter
from src.api.search_routes import orchestrator
from src.api.search_routes import router as search_router
from src.api.seo_routes import (
    PUBLIC_HTML_PATHS,
    dist_dir,
    serve_app,
)
from src.api.seo_routes import router as seo_router
from src.core.exceptions import SafetyError
from src.core.settings import settings
from src.discovery.search_resilience import build_search_query_validation_error
from src.extraction.extraction_outcome import sanitize_error_text
from src.providers.board_adapters import BOARD_ADAPTERS
from src.storage.company_board_registry import company_board_registry

board_registry = company_board_registry

__all__ = ["app", "board_registry", "limiter", "orchestrator"]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    monitor_task: asyncio.Task | None = None
    try:
        if not settings.admin_password:
            logger.warning("ADMIN_PASSWORD is not set. Admin login is disabled.")
        elif not settings.admin_session_secret:
            logger.error(
                "ADMIN_PASSWORD is set without ADMIN_SESSION_SECRET. Restarts will invalidate admin sessions."
            )
        if (
            settings.monitoring_enabled
            and not os.environ.get("VERCEL")
            and not os.environ.get("TESTING")
        ):
            from src.monitoring.board_monitor import BoardMonitor

            logger.info("[monitor] Launching background ATS board monitor loop.")
            monitor = BoardMonitor()
            monitor_task = asyncio.create_task(
                monitor.run_loop(interval=settings.monitoring_interval_seconds)
            )
        yield
    finally:
        if monitor_task is not None and not monitor_task.done():
            monitor_task.cancel()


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


@app.exception_handler(StarletteHTTPException)
async def _safe_http_exception_handler(request: Request, exc: StarletteHTTPException):
    path = request.url.path or ""
    accept = request.headers.get("accept", "").lower()
    if (
        exc.status_code == 404
        and "text/html" in accept
        and not path.startswith(("/api/", "/assets/"))
    ):
        for candidate in (dist_dir / "404.html", dist_dir / "_spa" / "not-found.html"):
            if candidate.is_file():
                return HTMLResponse(
                    content=candidate.read_text(encoding="utf-8"),
                    status_code=404,
                    headers={
                        "X-Robots-Tag": "noindex, nofollow",
                        "Cache-Control": "no-cache, no-store, must-revalidate",
                    },
                )
        return HTMLResponse(
            content="<!doctype html><html><head><title>Page not found · Bottom Pot</title></head><body><h1>Page not found</h1><p>This link does not exist on Bottom Pot.</p><a href=\"/\">Back to home</a></body></html>",
            status_code=404,
            headers={
                "X-Robots-Tag": "noindex, nofollow",
                "Cache-Control": "no-cache, no-store, must-revalidate",
            },
        )
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=exc.headers,
    )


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


@app.middleware("http")
async def handle_search_page_navigation(request: Request, call_next):
    if request.url.path == "/search" and request.method == "GET":
        accept = request.headers.get("accept", "")
        if "text/html" in accept and "text/event-stream" not in accept:
            response = await serve_app()
            response.headers["Vary"] = "Accept"
            return response

    response = await call_next(request)
    if request.url.path == "/search":
        response.headers["Vary"] = "Accept"
    return response


@app.middleware("http")
async def add_security_and_cache_headers(request: Request, call_next):
    response = await call_next(request)
    is_crawler = is_ai_crawler(request.headers.get("user-agent"))
    if request.url.path in PUBLIC_HTML_PATHS:
        existing_vary = response.headers.get("Vary", "")
        if "user-agent" not in existing_vary.lower():
            response.headers["Vary"] = (
                f"{existing_vary}, User-Agent".lstrip(", ") if existing_vary else "User-Agent"
            )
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
        if not (is_crawler and request.url.path in PUBLIC_HTML_PATHS):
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
    elif response.status_code == 404 and "text/html" in response.headers.get("content-type", "").lower():
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    if is_vercel_app_host(extract_request_host(request)):
        response.headers["X-Robots-Tag"] = "noindex, nofollow"

    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if is_https_request(request):
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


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
        "storage_backend": "postgres",
        "frontend_built": (
            (dist_dir / "index.html").exists() or (dist_dir / "_spa" / "home.html").exists()
        ),
    }


app.include_router(admin_ops_router)
app.include_router(analytics_router)
app.include_router(cron_and_auth_router)
app.include_router(search_router)
app.include_router(seo_router)


@app.api_route(
    "/api/{_missing_path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
)
async def _api_not_found(_missing_path: str):
    """Ensure unknown /api/* routes return JSON 404 instead of StaticFiles 404.html."""
    raise StarletteHTTPException(status_code=404, detail="Not Found")


if dist_dir.is_dir():
    app.mount("/", StaticFiles(directory=dist_dir, html=True), name="frontend")
