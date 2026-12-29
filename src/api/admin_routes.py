"""Admin Operations Dashboard API, User QA Reports loop, Observability digest, Takedown, and Compliance routes."""

from __future__ import annotations

import secrets
from typing import Any, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from src.api.auth import verify_admin_cookie
from src.api.crawler_seo import resolve_site_origin
from src.api.rate_limit import _get_client_ip, limiter
from src.core.settings import settings
from src.discovery.search_resilience import call_storage_offload
from src.extraction.fx_rates import fetch_daily_free_fx_rates, save_fx_rates
from src.monitoring.observability_digest import (
    collect_health_summary,
    send_discord_or_telegram_alert,
)
from src.safety.url_safety import safe_http_url
from src.storage.admin_ops_store import (
    backfill_companies_from_monitored_jobs,
    batch_update_admin_jobs,
    get_admin_fx_rates,
    get_admin_job_detail,
    list_admin_audit_log,
    query_admin_boards,
    query_admin_jobs,
    record_admin_action,
    requeue_job_for_enrichment,
    update_admin_board_status,
    update_admin_job_status,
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


class BoardStatusActionRequest(BaseModel):
    action: str = Field(..., pattern="^(reset_failures|force_due|pause|resume)$")


class BoardCreateRequest(BaseModel):
    ats_provider: str = Field(..., min_length=2, max_length=40)
    board_token: str = Field(..., min_length=1, max_length=120)
    company_name: Optional[str] = Field(default=None, max_length=160)


class JobStatusUpdateRequest(BaseModel):
    status: str = Field(..., pattern="^(active|closed|flagged_review)$")


class JobBatchActionRequest(BaseModel):
    job_ids: list[str] = Field(..., min_length=1, max_length=100)
    action: str = Field(..., pattern="^(hide|restore|requeue)$")


class AdminRuntimeConfigPatch(BaseModel):
    enforce_hard_publish_gate: Optional[bool] = None
    gemini_free_tier_mode: Optional[bool] = None
    gemini_model: Optional[str] = Field(default=None, max_length=80, pattern="^[A-Za-z0-9._-]+$")
    gemini_fallback_models: Optional[str] = Field(default=None, max_length=200, pattern="^[A-Za-z0-9._,\\s-]*$")
    simplify_jobs_enabled: Optional[bool] = None
    stapply_parquet_enabled: Optional[bool] = None
    universal_feeds_enabled: Optional[bool] = None
    serper_mode: Optional[str] = Field(default=None, pattern="^(fallback|live|cache_only)$")
    relevance_mode: Optional[str] = Field(default=None, pattern="^(filter|off)$")
    block_ai_training_crawlers: Optional[bool] = None
    auto_discovery_max_boards: Optional[int] = Field(default=None, ge=0, le=10000)
    auto_discovery_max_db_usage_pct: Optional[float] = Field(default=None, ge=10.0, le=95.0)
    per_board_max_active_jobs: Optional[int] = Field(default=None, ge=0, le=5000)


class PushIndexRequest(BaseModel):
    url: str = Field(..., min_length=12, max_length=400)
    action: str = Field(default="URL_UPDATED", pattern="^(URL_UPDATED|URL_DELETED)$")


def _get_registry():
    from src.api import main as api_main

    return api_main.board_registry


def _allowed_admin_origins(request: Request) -> set[str]:
    allowed = {o.strip().rstrip("/").lower() for o in settings.cors_allow_origins.split(",") if o.strip()}
    allowed.add(resolve_site_origin(request).rstrip("/").lower())
    req_host = (request.headers.get("host") or "").strip().lower()
    if req_host:
        allowed.add(f"http://{req_host}")
        allowed.add(f"https://{req_host}")
    return allowed


def _require_admin(request: Request) -> None:
    if not verify_admin_cookie(request):
        raise HTTPException(status_code=401, detail="Not authenticated")
    if request.method.upper() in {"POST", "PATCH", "PUT", "DELETE"}:
        origin = (request.headers.get("origin") or "").strip().rstrip("/").lower()
        if origin and origin not in _allowed_admin_origins(request):
            raise HTTPException(status_code=403, detail="Cross-origin admin mutation rejected")


@router.get("/api/health")
async def api_health():
    """Public health & DB connectivity probe for Better Stack / UptimeRobot."""
    from fastapi.responses import JSONResponse

    from src.storage.db_conn import DB_ERRORS

    registry = _get_registry()

    def _probe() -> bool:
        try:
            with registry._get_connection() as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except DB_ERRORS:
            return False

    db_ok = await call_storage_offload(registry, _probe)
    if not db_ok:
        return JSONResponse(status_code=503, content={"status": "degraded", "db": "unavailable"})
    return {"status": "ok", "db": "ok"}


@router.post("/api/reports", status_code=201)
@limiter.limit(settings.rate_limit_reports)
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
@limiter.limit(settings.rate_limit_subscribe)
async def unsubscribe_alerts(request: Request, token: str = Query(..., min_length=6, max_length=128)):
    """One-click unsubscribe (NDPA / GDPR / PIPEDA compliant)."""
    deleted = delete_subscription(unsubscribe_token=token)
    return {"unsubscribed": True, "deleted": deleted}


@router.post("/api/subscriptions/delete")
@limiter.limit(settings.rate_limit_subscribe)
async def delete_subscription_data(request: Request, body: SubscriptionDeleteRequest):
    """Instant right-to-erasure delete by unsubscribe token (or email for authenticated admins)."""
    clean_token = (body.token or "").strip() or None
    clean_email = (body.email or "").strip() or None
    if not clean_token and not clean_email:
        raise HTTPException(status_code=422, detail="Provide unsubscribe token")
    if not clean_token and not verify_admin_cookie(request):
        raise HTTPException(
            status_code=403,
            detail="Unsubscribe token is required for self-service subscription deletion",
        )
    deleted = delete_subscription(
        email=clean_email if not clean_token else None,
        unsubscribe_token=clean_token,
    )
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
            return rows[:500]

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
            changed = set_company_blocked(conn, company_slug, blocked=body.blocked)
            if changed:
                record_admin_action(
                    conn,
                    action="company_block" if body.blocked else "company_unblock",
                    target=company_slug,
                    summary="Blocked domain (HTTP 410 Gone)" if body.blocked else "Restored employer listings",
                )
            return changed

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
            res = resolve_job_report(conn, job_id=job_id, action=body.action)
            record_admin_action(
                conn,
                action=f"report_{body.action}",
                target=job_id,
                summary=f"Resolved QA report ({body.action})",
            )
            return res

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
    from src.storage.db_conn import DB_ERRORS

    registry = _get_registry()
    holder_id = f"admin-enrich-{secrets.token_hex(4)}"
    try:
        acquired = registry.acquire_lease("eligibility_enricher", holder_id, ttl_seconds=240.0)
    except DB_ERRORS as exc:
        raise HTTPException(
            status_code=503, detail="Database unavailable while acquiring worker lease"
        ) from exc
    if not acquired:
        return {"ok": True, "skipped": "lease_busy"}
    try:
        stats = await run_enrichment(registry)
    finally:
        registry.release_lease("eligibility_enricher", holder_id)
    return {"ok": True, **stats}


@router.post("/api/admin/actions/monitor")
async def admin_trigger_monitor(request: Request, max_boards: int = Query(5, ge=1, le=20)):
    _require_admin(request)
    from src.monitoring.board_monitor import BoardMonitor

    registry = _get_registry()
    monitor = BoardMonitor()
    polled = await monitor.poll_due_boards(max_boards=max_boards, run_budget_seconds=60.0)
    await call_storage_offload(
        registry,
        lambda: _log_action(registry, "trigger_monitor", f"max_boards={max_boards}", f"Polled {len(polled)} listings"),
    )
    return {"ok": True, "polled_jobs": len(polled)}


def _log_action(registry: Any, action: str, target: str, summary: str) -> None:
    with registry._get_connection() as conn:
        record_admin_action(conn, action=action, target=target, summary=summary)


@router.post("/api/admin/actions/sync-feeds")
async def admin_trigger_sync_feeds(request: Request):
    _require_admin(request)
    from src.monitoring.global_feeds_runner import run_global_feeds_sync

    registry = _get_registry()
    res = await run_global_feeds_sync(registry)
    await call_storage_offload(
        registry,
        lambda: _log_action(
            registry,
            "sync_feeds",
            "global_feeds",
            f"ng={res.get('nigerian_rss_ingested', 0)} simplify={res.get('simplify_fast_lane_ingested', 0)} stapply={res.get('stapply_bulk_lane_ingested', 0)}",
        ),
    )
    return {"ok": True, **res}


@router.post("/api/admin/actions/sync-companies")
async def admin_sync_companies(request: Request):
    _require_admin(request)
    registry = _get_registry()

    def _run() -> int:
        with registry._get_connection() as conn:
            count = backfill_companies_from_monitored_jobs(conn)
            record_admin_action(
                conn,
                action="sync_companies",
                target="companies",
                summary=f"Backfilled {count} companies from active monitored jobs",
            )
            return count

    synced = await call_storage_offload(registry, _run)
    return {"ok": True, "companies_synced": synced}


@router.post("/api/admin/actions/discover-slugs")
async def admin_discover_slugs(
    request: Request,
    max_probes: int = Query(30, ge=1, le=200),
    max_register: int = Query(10, ge=1, le=75),
    sources: str = Query("harvest,crtsh,common_crawl", max_length=120),
):
    """Trigger bounded zero-credit ATS slug discovery from /admin."""
    _require_admin(request)
    from src.discovery.slug_indexer import run_slug_discovery

    registry = _get_registry()
    src_tuple = tuple(
        s.strip().lower()
        for s in sources.split(",")
        if s.strip().lower() in ("harvest", "common_crawl", "crtsh")
    ) or ("harvest",)
    result = await run_slug_discovery(
        registry,
        sources=src_tuple,
        max_probes=max_probes,
        max_register=max_register,
    )
    summary = (
        f"probed={result.candidates_probed} registered={result.boards_registered} "
        f"empty={result.rejected_empty} low_signal={result.rejected_low_signal}"
    )
    if result.paused_reason:
        summary = f"paused: {result.paused_reason}"
    await call_storage_offload(
        registry,
        lambda: _log_action(registry, "discover_slugs", ",".join(src_tuple), summary),
    )
    return {"ok": True, **result.__dict__}


@router.post("/api/admin/actions/cleanup-hygiene")
async def admin_cleanup_hygiene(
    request: Request,
    dry_run: bool = Query(False),
):
    """Prune hollow shells/junk titles and strip leaked navbar chrome from active RSS jobs."""
    _require_admin(request)
    from src.extraction.category_classifier import classify_job_category_and_seniority
    from src.extraction.field_normalizer import strip_leaked_board_chrome

    registry = _get_registry()

    def _run() -> dict[str, Any]:
        with registry._get_connection() as conn:
            hollow_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) FROM monitored_jobs WHERE status = 'active' "
                    "AND (description IS NULL OR length(TRIM(description)) < 120 "
                    "OR description LIKE 'Sponsorship metadata:%' "
                    "OR COALESCE(detail_status, 'hydrated') != 'hydrated')"
                ).fetchone()[0]
                or 0
            )
            leaked_rows = conn.execute(
                "SELECT job_id, ats_provider, description FROM monitored_jobs "
                "WHERE status = 'active' AND description IS NOT NULL "
                "AND ((description ILIKE '%Login%Signup%Abia%Abuja%') "
                "OR (description ILIKE '%Return to Homepage%Recruiter - Dashboard%')) "
                "LIMIT 500"
            ).fetchall()
            uncat_rows = conn.execute(
                "SELECT job_id, title, employment_type FROM monitored_jobs "
                "WHERE status = 'active' AND (category IS NULL OR TRIM(category) = '' "
                "OR seniority IS NULL OR TRIM(seniority) = '') LIMIT 1000"
            ).fetchall()

            if dry_run:
                return {
                    "dry_run": True,
                    "hollow_shells_found": hollow_cnt,
                    "leaked_chrome_found": len(leaked_rows),
                    "uncategorized_found": len(uncat_rows),
                }

            cleaned_chrome = 0
            for jid, prov, raw_desc in leaked_rows:
                cleaned = strip_leaked_board_chrome(str(raw_desc or ""), provider=str(prov or ""))
                if cleaned != str(raw_desc or ""):
                    conn.execute(
                        "UPDATE monitored_jobs SET description = ? WHERE job_id = ?",
                        (cleaned or None, str(jid)),
                    )
                    cleaned_chrome += 1

            categorized = 0
            for jid, ttl, emp in uncat_rows:
                cat, sen = classify_job_category_and_seniority(str(ttl or ""), employment_type=emp)
                conn.execute(
                    "UPDATE monitored_jobs SET category = ?, seniority = ? WHERE job_id = ?",
                    (cat, sen, str(jid)),
                )
                categorized += 1

            pruned = prune_neon_storage(
                conn,
                unseen_days=settings.neon_unseen_job_retention_days,
                rss_ttl_days=settings.neon_rss_ttl_days,
                hollow_shell_hours=0,
                stale_active_days=settings.neon_stale_active_days,
            )
            conn.commit()
            summary = (
                f"chrome_cleaned={cleaned_chrome} categorized={categorized} "
                f"hollow_pruned={pruned.get('pruned_hollow_shells', 0)} "
                f"junk_pruned={pruned.get('pruned_junk_titles', 0)}"
            )
            record_admin_action(conn, action="cleanup_hygiene", target="monitored_jobs", summary=summary)
            return {
                "dry_run": False,
                "chrome_cleaned": cleaned_chrome,
                "categorized": categorized,
                **{k: v for k, v in pruned.items() if k != "deleted_urls"},
            }

    res = await call_storage_offload(registry, _run)
    return {"ok": True, **res}


@router.post("/api/admin/actions/clear-cache")
async def admin_clear_search_cache(request: Request):
    _require_admin(request)
    from src.discovery import search_pipeline

    registry = _get_registry()
    cleared = 0
    cache_obj = getattr(search_pipeline, "_cache", None)
    if cache_obj is not None:
        cleared = len(cache_obj)
        cache_obj.clear()
    await call_storage_offload(
        registry,
        lambda: _log_action(registry, "clear_cache", "search_cache", f"Flushed {cleared} cached search entries"),
    )
    return {"ok": True, "cleared_entries": cleared}


@router.post("/api/admin/actions/send-digest")
async def admin_send_health_digest(request: Request):
    _require_admin(request)
    registry = _get_registry()
    summary = await call_storage_offload(registry, collect_health_summary, registry)
    webhooks = await send_discord_or_telegram_alert(summary)
    await call_storage_offload(
        registry,
        lambda: _log_action(registry, "send_digest", "webhooks", f"discord={webhooks.get('discord')} telegram={webhooks.get('telegram')}"),
    )
    return {"ok": True, "webhooks": webhooks}


@router.post("/api/admin/actions/push-index")
async def admin_push_index_url(request: Request, body: PushIndexRequest):
    _require_admin(request)
    from src.api.push_indexing import notify_job_urls

    target_url = safe_http_url(body.url)
    site_host = (urlsplit(resolve_site_origin(request)).hostname or "").lower()
    target_host = (urlsplit(target_url).hostname or "").lower() if target_url else ""
    if not target_url or not target_url.startswith("https://") or (site_host and target_host != site_host):
        raise HTTPException(
            status_code=422,
            detail="Push-index URL must be an https:// URL on this site's canonical origin",
        )

    registry = _get_registry()
    res = await notify_job_urls([target_url], action=body.action)
    await call_storage_offload(
        registry,
        lambda: _log_action(registry, f"push_index_{body.action.lower()}", target_url, str(res)[:200]),
    )
    return {"ok": True, "result": res}


@router.get("/api/admin/boards")
async def admin_get_boards(
    request: Request,
    q: Optional[str] = Query(None, max_length=120),
    status: Optional[str] = Query(None, max_length=24),
    provider: Optional[str] = Query(None, max_length=40),
    sort: Optional[str] = Query("failures", max_length=24),
    limit: int = Query(100, ge=1, le=300),
    offset: int = Query(0, ge=0, le=50000),
):
    _require_admin(request)
    registry = _get_registry()

    def _load():
        with registry._get_connection() as conn:
            return query_admin_boards(
                conn,
                q=q,
                status=status,
                provider=provider,
                sort=sort,
                limit=limit,
                offset=offset,
            )

    res = await call_storage_offload(registry, _load)
    return {
        "count": len(res["boards"]),
        "total_count": res["total_count"],
        "counts": res["counts"],
        "boards": res["boards"],
    }


@router.post("/api/admin/boards", status_code=201)
async def admin_add_board(request: Request, body: BoardCreateRequest):
    _require_admin(request)
    from src.storage.company_board_registry import MONITORABLE_PROVIDERS, build_canonical_board_url

    prov = body.ats_provider.strip().lower()
    token = body.board_token.strip()
    if prov not in MONITORABLE_PROVIDERS:
        raise HTTPException(status_code=422, detail=f"Unsupported provider: {prov}")
    board_url = build_canonical_board_url(prov, token) or f"https://{prov}.com/{token}"
    registry = _get_registry()

    def _create():
        board = registry.register_candidate(
            company_name=(body.company_name or token).strip(),
            ats_provider=prov,
            board_token=token,
            board_url=board_url,
            discovery_source="admin_manual",
        )
        if board is None:
            raise HTTPException(status_code=422, detail=f"Invalid or placeholder board token: {token}")
        with registry._get_connection() as conn:
            record_admin_action(conn, action="board_add", target=f"{prov}:{token}", summary=f"Registered board {board_url}")
        return {
            "id": board.id,
            "company_name": board.company_name,
            "ats_provider": board.ats_provider,
            "board_token": board.board_token,
            "board_url": board.board_url,
        }

    return await call_storage_offload(registry, _create)


@router.post("/api/admin/boards/{board_id}/status")
async def admin_update_board_status(request: Request, board_id: int, body: BoardStatusActionRequest):
    _require_admin(request)
    registry = _get_registry()

    def _mutate():
        with registry._get_connection() as conn:
            updated = update_admin_board_status(conn, board_id, action=body.action)
            if updated:
                record_admin_action(
                    conn,
                    action=f"board_{body.action}",
                    target=f"{updated['ats_provider']}:{updated['board_token']}",
                    summary=f"Applied {body.action} to board #{board_id}",
                )
            return updated

    res = await call_storage_offload(registry, _mutate)
    if res is None:
        raise HTTPException(status_code=404, detail="Board not found")
    return {"ok": True, **res}


@router.get("/api/admin/jobs")
async def admin_get_jobs(
    request: Request,
    q: Optional[str] = Query(None, max_length=160),
    company: Optional[str] = Query(None, max_length=120),
    status: Optional[str] = Query("all", max_length=32),
    provider: Optional[str] = Query(None, max_length=40),
    work_model: Optional[str] = Query(None, max_length=24),
    enrichment_state: Optional[str] = Query(None, max_length=24),
    category: Optional[str] = Query(None, max_length=32),
    eligibility: Optional[str] = Query(None, max_length=32),
    sort: Optional[str] = Query("checked", max_length=24),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0, le=500000),
):
    _require_admin(request)
    registry = _get_registry()

    def _load():
        with registry._get_connection() as conn:
            return query_admin_jobs(
                conn,
                q=q,
                company=company,
                status=status,
                provider=provider,
                work_model=work_model,
                enrichment_state=enrichment_state,
                category=category,
                eligibility_filter=eligibility,
                sort=sort,
                limit=limit,
                offset=offset,
            )

    res = await call_storage_offload(registry, _load)
    return {
        "count": len(res["jobs"]),
        "total_count": res["total_count"],
        "limit": limit,
        "offset": offset,
        "jobs": res["jobs"],
    }


@router.post("/api/admin/jobs/batch")
async def admin_batch_jobs(request: Request, body: JobBatchActionRequest):
    _require_admin(request)
    registry = _get_registry()

    def _mutate():
        with registry._get_connection() as conn:
            updated = batch_update_admin_jobs(conn, body.job_ids, action=body.action)
            record_admin_action(
                conn,
                action=f"job_batch_{body.action}",
                target=f"{len(body.job_ids)} jobs",
                summary=f"Applied {body.action} to {updated} listings",
            )
            return updated

    updated = await call_storage_offload(registry, _mutate)
    return {"ok": True, "action": body.action, "updated": updated}


@router.get("/api/admin/jobs/{job_id:path}/detail")
async def admin_get_job_detail(request: Request, job_id: str):
    _require_admin(request)
    registry = _get_registry()

    def _load():
        with registry._get_connection() as conn:
            return get_admin_job_detail(conn, job_id)

    detail = await call_storage_offload(registry, _load)
    if detail is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return detail


@router.post("/api/admin/jobs/{job_id:path}/status")
async def admin_set_job_status(request: Request, job_id: str, body: JobStatusUpdateRequest):
    _require_admin(request)
    registry = _get_registry()

    def _mutate():
        with registry._get_connection() as conn:
            ok = update_admin_job_status(conn, job_id, status=body.status)
            if ok:
                record_admin_action(conn, action="job_status", target=job_id, summary=f"Set job status to {body.status}")
            return ok

    if not await call_storage_offload(registry, _mutate):
        raise HTTPException(status_code=404, detail="Job not found")
    return {"ok": True, "job_id": job_id, "status": body.status}


@router.post("/api/admin/jobs/{job_id:path}/requeue")
async def admin_requeue_job(request: Request, job_id: str):
    _require_admin(request)
    registry = _get_registry()

    def _mutate():
        with registry._get_connection() as conn:
            ok = requeue_job_for_enrichment(conn, job_id)
            if ok:
                record_admin_action(conn, action="job_requeue", target=job_id, summary="Re-queued job for Gemini enrichment")
            return ok

    if not await call_storage_offload(registry, _mutate):
        raise HTTPException(status_code=404, detail="Job not found")
    return {"ok": True, "job_id": job_id, "enrichment_state": "hydrated"}


def _snapshot_runtime_config() -> dict[str, Any]:
    return {
        "enforce_hard_publish_gate": bool(settings.enforce_hard_publish_gate),
        "gemini_free_tier_mode": bool(settings.gemini_free_tier_mode),
        "gemini_model": settings.gemini_model,
        "gemini_fallback_models": settings.gemini_fallback_models,
        "gemini_free_call_interval_seconds": settings.gemini_free_call_interval_seconds,
        "gemini_free_max_calls_per_run": settings.gemini_free_max_calls_per_run,
        "gemini_monthly_budget_usd": settings.gemini_monthly_budget_usd,
        "gemini_daily_budget_usd": settings.gemini_daily_budget_usd,
        "simplify_jobs_enabled": bool(settings.simplify_jobs_enabled),
        "stapply_parquet_enabled": bool(settings.stapply_parquet_enabled),
        "universal_feeds_enabled": bool(settings.universal_feeds_enabled),
        "serper_mode": settings.serper_mode,
        "relevance_mode": settings.relevance_mode,
        "block_ai_training_crawlers": bool(settings.block_ai_training_crawlers),
        "auto_discovery_max_boards": int(settings.auto_discovery_max_boards),
        "auto_discovery_max_db_usage_pct": float(settings.auto_discovery_max_db_usage_pct),
        "per_board_max_active_jobs": int(settings.per_board_max_active_jobs),
        "gemini_configured": bool(settings.gemini_api_key.strip()),
        "google_indexing_configured": bool(settings.google_indexing_access_token.strip()),
        "indexnow_configured": bool(settings.indexnow_key.strip()),
        "discord_configured": bool(settings.discord_webhook_url.strip()),
        "telegram_configured": bool(settings.telegram_bot_token.strip() and settings.telegram_chat_id.strip()),
    }


@router.get("/api/admin/config")
async def admin_get_runtime_config(request: Request):
    _require_admin(request)
    return _snapshot_runtime_config()


@router.patch("/api/admin/config")
async def admin_patch_runtime_config(request: Request, body: AdminRuntimeConfigPatch):
    _require_admin(request)
    registry = _get_registry()
    updates = body.model_dump(exclude_none=True)
    for field_name, val in updates.items():
        setattr(settings, field_name, val)
    if updates:
        summary = ", ".join(f"{k}={v}" for k, v in updates.items())
        await call_storage_offload(
            registry,
            lambda: _log_action(registry, "config_update", "runtime_settings", summary),
        )
    return _snapshot_runtime_config()


@router.get("/api/admin/fx-rates")
async def admin_list_fx_rates(request: Request):
    _require_admin(request)
    registry = _get_registry()

    def _load():
        with registry._get_connection() as conn:
            return get_admin_fx_rates(conn)

    rates = await call_storage_offload(registry, _load)
    return {"count": len(rates), "rates": rates}


@router.get("/api/admin/audit-log")
async def admin_get_audit_log(request: Request, limit: int = Query(60, ge=1, le=200)):
    _require_admin(request)
    registry = _get_registry()

    def _load():
        with registry._get_connection() as conn:
            return list_admin_audit_log(conn, limit=limit)

    entries = await call_storage_offload(registry, _load)
    return {"count": len(entries), "entries": entries}


@router.api_route("/api/cron/health-digest", methods=["GET", "POST"])
async def cron_health_digest(
    request: Request,
    min_active_jobs: int = Query(0, ge=0),
    max_poll_stale_hours: int = Query(0, ge=0),
    strict: bool = Query(False),
):
    """Daily health digest & dead-man's switch (CRON_SECRET authorized)."""
    expected_secret = settings.cron_secret.strip()
    if not expected_secret:
        raise HTTPException(status_code=503, detail="Cron disabled: CRON_SECRET is not configured")
    auth_header = request.headers.get("authorization", "")
    if not secrets.compare_digest(auth_header, f"Bearer {expected_secret}"):
        raise HTTPException(status_code=401, detail="Unauthorized")

    registry = _get_registry()
    summary = await call_storage_offload(registry, collect_health_summary, registry)
    health_issues: list[str] = []
    if not summary["healthy"]:
        health_issues.append("base_health_failed")
    if min_active_jobs > 0 and int(summary.get("total_active_jobs", 0)) < min_active_jobs:
        health_issues.append(f"active_jobs_below_floor:{summary.get('total_active_jobs', 0)}<{min_active_jobs}")
    if max_poll_stale_hours > 0 and int(summary.get("total_boards", 0)) > 0:
        stale_h = summary.get("hours_since_last_board_poll")
        if stale_h is None or stale_h > max_poll_stale_hours:
            health_issues.append(f"board_monitor_stale:{stale_h}h>{max_poll_stale_hours}h")
    if int(summary.get("leaked_chrome_count", 0)) > 25:
        health_issues.append(f"leaked_chrome:{summary.get('leaked_chrome_count', 0)}")
    if float(summary.get("db_usage_pct", 0.0)) >= 90.0:
        health_issues.append(f"db_usage_high:{summary.get('db_usage_pct', 0.0)}%")

    summary["health_issues"] = health_issues
    summary["healthy"] = len(health_issues) == 0

    webhooks = await send_discord_or_telegram_alert(summary)
    if strict and not summary["healthy"]:
        return JSONResponse(status_code=503, content={"ok": False, "webhooks": webhooks, **summary})
    return {"ok": True, "webhooks": webhooks, **summary}
