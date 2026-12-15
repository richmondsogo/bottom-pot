"""Admin Operations Dashboard API, User QA Reports loop, Observability digest, Takedown, and Compliance routes."""

from __future__ import annotations

import secrets
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from src.api.auth import verify_admin_cookie
from src.api.crawler_seo import DEFAULT_CONTACT_EMAIL, resolve_site_origin
from src.core.settings import settings
from src.discovery.search_resilience import call_storage_offload
from src.extraction.fx_rates import fetch_daily_free_fx_rates, save_fx_rates
from src.monitoring.observability_digest import (
    collect_health_summary,
    send_discord_or_telegram_alert,
)
from src.storage.companies_store import list_active_companies, set_company_blocked
from src.storage.eligibility_budget import reap_expired_reservations
from src.storage.eligibility_state_machine import reap_stale_batches
from src.storage.job_reports_store import (
    export_confirmed_eval_cases,
    list_job_reports,
    resolve_job_report,
    submit_job_report,
)
from src.storage.neon_retention import prune_neon_storage
from src.storage.subscriptions import delete_subscription

router = APIRouter()


class JobReportRequest(BaseModel):
    job_id: str = Field(..., min_length=1, max_length=200)
    reason: str = Field(default="other", max_length=64)
    details: str = Field(default="", max_length=500)


class ReportResolveRequest(BaseModel):
    action: str = Field(..., pattern="^(confirm|dismiss)$")


class CompanyBlockRequest(BaseModel):
    blocked: bool = True


class SubscriptionDeleteRequest(BaseModel):
    email: Optional[str] = None
    token: Optional[str] = None


def _get_registry():
    from src.api import main as api_main

    return api_main.board_registry


def _get_client_ip(request: Request) -> str:
    from src.api import main as api_main

    return api_main._get_client_ip(request)


def _require_admin(request: Request) -> None:
    if not verify_admin_cookie(request):
        raise HTTPException(status_code=401, detail="Not authenticated")


@router.get("/api/health")
async def api_health():
    """Lightweight public health endpoint for Better Stack / UptimeRobot."""
    from src.api import main as api_main

    return await api_main.health()


@router.get("/takedown")
async def serve_takedown_page(request: Request):
    """Public employer takedown & removal page (10-second opt-out via companies.is_blocked)."""
    origin = resolve_site_origin(request)
    html_doc = (
        "<!doctype html><html lang=\"en\"><head>"
        "<meta charset=\"UTF-8\" />"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\" />"
        "<title>Employer Takedown &amp; Listing Removal · Bottom Pot</title>"
        "<meta name=\"description\" content=\"Request immediate removal of your organization's job listings from Bottom Pot.\" />"
        f"<link rel=\"canonical\" href=\"{origin}/takedown\" />"
        "</head><body><main>"
        "<h1>Employer Takedown &amp; Listing Removal</h1>"
        "<p>Bottom Pot indexes public job postings directly from employer career pages and "
        "approved public hiring boards. Every listing links straight to the employer's original "
        "application page.</p>"
        "<h2>Request immediate removal</h2>"
        f"<p>If you represent an employer and want your listings removed or blocked from future "
        f"indexing, email <a href=\"mailto:{DEFAULT_CONTACT_EMAIL}?subject=Employer%20Takedown%20Request\">"
        f"{DEFAULT_CONTACT_EMAIL}</a> from your company domain with your organization name and "
        "career page URL. We honor verified opt-out requests immediately via our domain-level "
        "employer blocklist (HTTP 410 Gone).</p>"
        "<h2>Data rights (NDPA, GDPR &amp; PIPEDA)</h2>"
        "<p>If you subscribed to job alerts, you may unsubscribe with one click via the link in "
        "any alert or delete your email immediately via <code>POST /api/subscriptions/delete</code>.</p>"
        "</main></body></html>"
    )
    return HTMLResponse(
        content=html_doc,
        headers={"Cache-Control": "public, max-age=300, s-maxage=3600"},
    )


@router.post("/api/reports", status_code=201)
async def create_job_report(request: Request, body: JobReportRequest):
    """User-powered QA loop: record issue report and auto-hide listing at 2 independent reports."""
    registry = _get_registry()
    reporter_ip = _get_client_ip(request)

    def _write():
        with registry._get_connection() as conn:
            return submit_job_report(
                conn,
                job_id=body.job_id,
                reason=body.reason,
                details=body.details,
                reporter_id=reporter_ip,
                auto_hide_threshold=2,
            )

    return await call_storage_offload(registry, _write)


@router.api_route("/api/subscriptions/unsubscribe", methods=["GET", "POST"])
async def unsubscribe_alerts(token: str = Query(..., min_length=6, max_length=128)):
    """One-click unsubscribe (NDPA / GDPR / PIPEDA compliant)."""
    deleted = delete_subscription(unsubscribe_token=token)
    return {"unsubscribed": True, "deleted": deleted}


@router.post("/api/subscriptions/delete")
async def delete_subscription_data(body: SubscriptionDeleteRequest):
    """Instant right-to-erasure delete by email or token (NDPA / GDPR / PIPEDA)."""
    if not (body.email or body.token):
        raise HTTPException(status_code=422, detail="Provide either email or token")
    deleted = delete_subscription(email=body.email, unsubscribe_token=body.token)
    return {"deleted": deleted}


@router.get("/api/admin/health-summary")
async def admin_health_summary(request: Request):
    _require_admin(request)
    registry = _get_registry()
    return await call_storage_offload(registry, collect_health_summary, registry)


@router.get("/api/admin/companies")
async def admin_list_companies(
    request: Request,
    q: Optional[str] = Query(None, max_length=100),
    include_blocked: bool = Query(True),
):
    _require_admin(request)
    registry = _get_registry()

    def _load() -> list[dict[str, Any]]:
        with registry._get_connection() as conn:
            rows = list_active_companies(conn, min_jobs=0)
            if include_blocked:
                try:
                    blocked_rows = conn.execute(
                        "SELECT slug, canonical_name, domain, logo_url, ats_provider, ats_slug, "
                        "sponsor_rate, remote_rate, ghost_rate, active_job_count, updated_at "
                        "FROM companies WHERE is_blocked = 1 ORDER BY updated_at DESC"
                    ).fetchall()
                    for r in blocked_rows:
                        rows.append(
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
                                "is_blocked": True,
                                "updated_at": float(r[10] or 0.0),
                            }
                        )
                except Exception:
                    pass
            if q and q.strip():
                needle = q.strip().lower()
                rows = [
                    r
                    for r in rows
                    if needle in (r["slug"] or "").lower()
                    or needle in (r["canonical_name"] or "").lower()
                    or needle in (r.get("domain") or "").lower()
                ]
            return rows[:200]

    companies = await call_storage_offload(registry, _load)
    return {"count": len(companies), "companies": companies}


@router.post("/api/admin/companies/{company_slug}/block")
async def admin_toggle_company_block(
    request: Request, company_slug: str, body: CompanyBlockRequest
):
    _require_admin(request)
    registry = _get_registry()

    def _toggle() -> bool:
        with registry._get_connection() as conn:
            return set_company_blocked(conn, company_slug, blocked=body.blocked)

    ok = await call_storage_offload(registry, _toggle)
    if not ok:
        raise HTTPException(status_code=400, detail="Invalid company slug")
    return {"slug": company_slug, "is_blocked": body.blocked}


@router.get("/api/admin/reports")
async def admin_list_reports(
    request: Request,
    status: Optional[str] = Query(None, pattern="^(open|confirmed|dismissed)$"),
):
    _require_admin(request)
    registry = _get_registry()

    def _load():
        with registry._get_connection() as conn:
            return list_job_reports(conn, status=status)

    reports = await call_storage_offload(registry, _load)
    return {"count": len(reports), "reports": reports}


@router.get("/api/admin/reports/export-eval")
async def admin_export_confirmed_eval_reports(request: Request):
    _require_admin(request)
    registry = _get_registry()

    def _load():
        with registry._get_connection() as conn:
            return export_confirmed_eval_cases(conn)

    cases = await call_storage_offload(registry, _load)
    return {"count": len(cases), "cases": cases}


@router.post("/api/admin/reports/{job_id:path}/resolve")
async def admin_resolve_report(request: Request, job_id: str, body: ReportResolveRequest):
    _require_admin(request)
    registry = _get_registry()

    def _resolve():
        with registry._get_connection() as conn:
            return resolve_job_report(conn, job_id=job_id, action=body.action)

    return await call_storage_offload(registry, _resolve)


@router.post("/api/admin/actions/sync-fx")
async def admin_trigger_sync_fx(request: Request):
    _require_admin(request)
    registry = _get_registry()
    rates = await fetch_daily_free_fx_rates()

    def _save():
        with registry._get_connection() as conn:
            return save_fx_rates(conn, rates, source="ecb+er-api")

    saved = await call_storage_offload(registry, _save)
    return {"ok": True, "currencies_updated": saved}


@router.post("/api/admin/actions/reap-prune")
async def admin_trigger_reap_and_prune(request: Request):
    _require_admin(request)
    registry = _get_registry()

    def _run():
        with registry._get_connection() as conn:
            res_reaped = reap_expired_reservations(conn)
            batches = reap_stale_batches(
                conn, stale_after_seconds=float(settings.gemini_batch_stale_hours) * 3600.0
            )
            pruned = prune_neon_storage(
                conn,
                unseen_days=settings.neon_unseen_job_retention_days,
                rss_ttl_days=settings.neon_rss_ttl_days,
            )
            return {"reservations_reaped": res_reaped, "batches": batches, "pruned": pruned}

    return {"ok": True, **(await call_storage_offload(registry, _run))}


@router.post("/api/admin/actions/enrich")
async def admin_trigger_enrich(request: Request):
    _require_admin(request)
    from src.monitoring.eligibility_enricher import run_enrichment

    registry = _get_registry()
    stats = await run_enrichment(registry)
    return {"ok": True, **stats}


@router.post("/api/admin/actions/monitor")
async def admin_trigger_monitor(request: Request, max_boards: int = Query(5, ge=1, le=20)):
    _require_admin(request)
    from src.monitoring.board_monitor import BoardMonitor

    monitor = BoardMonitor()
    polled = await monitor.poll_due_boards(max_boards=max_boards, run_budget_seconds=60.0)
    return {"ok": True, "polled_jobs": len(polled)}


@router.api_route("/api/cron/health-digest", methods=["GET", "POST"])
async def cron_health_digest(request: Request):
    """Daily health digest & dead-man's switch (CRON_SECRET authorized)."""
    expected_secret = settings.cron_secret.strip()
    if not expected_secret:
        raise HTTPException(status_code=503, detail="Cron disabled: CRON_SECRET is not configured")
    auth_header = request.headers.get("authorization", "")
    if not secrets.compare_digest(auth_header, f"Bearer {expected_secret}"):
        raise HTTPException(status_code=401, detail="Unauthorized")

    registry = _get_registry()
    summary = await call_storage_offload(registry, collect_health_summary, registry)
    webhooks = await send_discord_or_telegram_alert(summary)
    return {"ok": True, "webhooks": webhooks, **summary}
