"""First-party zero-cookie analytics ingestion and /admin Growth & Analytics endpoints."""

from __future__ import annotations

import csv
import io
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from src.api.admin_routes import _get_registry, _require_admin
from src.api.auth import verify_admin_cookie
from src.api.crawler_seo import is_ai_crawler
from src.api.rate_limit import limiter
from src.core.exceptions import SafetyError
from src.discovery.search_resilience import call_storage_offload
from src.storage.analytics_store import (
    ALLOWED_ANALYTICS_EVENTS,
    list_subscribers_for_export,
    query_growth_dashboard,
    record_analytics_event,
)
from src.storage.db_conn import DB_ERRORS

router = APIRouter()

_BOT_UA_RE = re.compile(
    r"(?:bot|crawl|spider|slurp|lighthouse|headlesschrome|playwright|puppeteer|curl|wget|python-requests|httpx|monitor|uptime)",
    re.IGNORECASE,
)


class AnalyticsEventRequest(BaseModel):
    event: str = Field(..., min_length=1, max_length=48)
    dimensions: dict[str, str] = Field(default_factory=dict)


def _csv_safe(value: str) -> str:
    if value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{value}"
    return value


@router.post("/api/analytics/event", status_code=204)
@limiter.limit("120/minute")
async def ingest_analytics_event(request: Request, body: AnalyticsEventRequest):
    """Record one anonymous daily-rollup event; drops bots, admins, and invalid fields."""
    event_name = body.event.strip().lower()
    if event_name not in ALLOWED_ANALYTICS_EVENTS:
        raise HTTPException(status_code=422, detail=f"Unsupported analytics event: {event_name!r}")

    ua = request.headers.get("user-agent") or ""
    if is_ai_crawler(ua) or (ua and _BOT_UA_RE.search(ua)):
        return Response(status_code=204)

    if verify_admin_cookie(request):
        return Response(status_code=204)

    dims: dict[str, str | None] = {
        str(k): str(v) for k, v in list(body.dimensions.items())[:6] if isinstance(k, str)
    }
    if event_name == "page_view":
        edge_cc = (
            request.headers.get("x-vercel-ip-country")
            or request.headers.get("cf-ipcountry")
            or ""
        ).strip()
        if len(edge_cc) == 2 and edge_cc.isalpha() and edge_cc.upper() != "XX":
            dims["visitor_country"] = edge_cc.upper()

    registry = _get_registry()

    def _write() -> None:
        try:
            with registry._get_connection() as conn:
                record_analytics_event(conn, event_name, dims)
        except SafetyError:
            raise
        except DB_ERRORS:
            return

    await call_storage_offload(registry, _write)
    return Response(status_code=204)


@router.get("/api/admin/growth")
async def admin_growth_dashboard(
    request: Request,
    days: int = Query(30),
):
    """Return Vercel-style traffic, funnel, supply, and growth tool metrics for /admin."""
    _require_admin(request)
    if days not in (7, 30, 90):
        raise HTTPException(status_code=422, detail="days must be one of 7, 30, or 90")

    registry = _get_registry()

    def _load() -> dict[str, Any]:
        with registry._get_connection() as conn:
            return query_growth_dashboard(conn, days=days)

    payload = await call_storage_offload(registry, _load)
    return JSONResponse(
        content=payload,
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/api/admin/growth/subscribers.csv")
async def admin_export_subscribers_csv(request: Request):
    """Export job-alert subscribers as formula-safe CSV (admin-only)."""
    _require_admin(request)
    registry = _get_registry()

    def _load() -> list[tuple[str, str, str]]:
        with registry._get_connection() as conn:
            return list_subscribers_for_export(conn)

    rows = await call_storage_offload(registry, _load)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["email", "search_query", "subscribed_at"])
    for email, search_query, sub_at in rows:
        writer.writerow([_csv_safe(email), _csv_safe(search_query), _csv_safe(sub_at)])

    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="bottom-pot-subscribers.csv"',
            "Cache-Control": "private, no-store",
        },
    )
