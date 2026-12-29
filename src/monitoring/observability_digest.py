"""Observability health digest & free Discord/Telegram dead-man's switch alerts."""

from __future__ import annotations

import time
from typing import Any

import httpx
from loguru import logger

from src.core.exceptions import SafetyError
from src.core.settings import settings
from src.providers.board_adapters import BOARD_ADAPTERS
from src.storage.company_board_registry import evaluate_auto_discovery_guard
from src.storage.db_conn import DB_ERRORS
from src.storage.eligibility_budget import get_spend_summary


def _safe_scalar(conn: Any, savepoint: str, sql: str, params: tuple[Any, ...] = ()) -> int | float:
    try:
        conn.execute(f"SAVEPOINT {savepoint}")
        row = conn.execute(sql, params).fetchone()
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        return row[0] if row and row[0] is not None else 0
    except SafetyError:
        raise
    except DB_ERRORS:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        except SafetyError:
            raise
        except DB_ERRORS:
            pass
        return 0


def collect_health_summary(registry: Any) -> dict[str, Any]:
    """Collect real operational metrics from monitored_jobs, spend ledger, companies, FX, and reports."""
    jobs_by_source: dict[str, int] = {p: 0 for p in sorted(BOARD_ADAPTERS.keys())}
    boards_by_source: dict[str, int] = {p: 0 for p in sorted(BOARD_ADAPTERS.keys())}
    polled_boards_by_source: dict[str, int] = {p: 0 for p in sorted(BOARD_ADAPTERS.keys())}
    total_active = 0
    hydrated_count = 0
    total_boards = 0
    due_boards = 0
    failing_boards_count = 0
    db_size_bytes = 0
    eligibility_resolved_count = 0
    eligibility_unknown_count = 0
    llm_verified_count = 0
    work_model_filled_count = 0
    hollow_shells_count = 0
    leaked_chrome_count = 0
    avg_row_bytes = 0.0
    category_counts: dict[str, int] = {}
    slug_indexer_last_run = 0.0
    last_board_poll_at = 0.0
    last_job_discovered_at = 0.0
    publish_gate_rejections = 0
    ghost_risk_count = 0
    open_reports_count = 0
    blocked_companies_count = 0
    fx_currencies_count = 0
    fx_last_synced_at = 0.0
    spend = {
        "month_spent_usd": 0.0,
        "month_cap_usd": round(float(settings.gemini_monthly_budget_usd), 2),
        "day_spent_usd": 0.0,
        "day_cap_usd": round(float(settings.gemini_daily_budget_usd), 2),
    }

    with registry._get_connection() as conn:
        rows = conn.execute(
            "SELECT LOWER(ats_provider), COUNT(*) FROM monitored_jobs WHERE status = 'active' "
            "GROUP BY LOWER(ats_provider)"
        ).fetchall()
        for prov, cnt in rows:
            c = int(cnt or 0)
            jobs_by_source[str(prov or "unknown")] = c
            total_active += c

        try:
            conn.execute("SAVEPOINT obs_boards_by_src")
            b_rows = conn.execute(
                "SELECT LOWER(ats_provider), COUNT(*), "
                "COUNT(*) FILTER (WHERE last_successful_check IS NOT NULL OR failure_count > 0) "
                "FROM company_boards "
                "WHERE monitoring_capability = 'supported' AND verification_status != 'rejected' "
                "GROUP BY LOWER(ats_provider)"
            ).fetchall()
            conn.execute("RELEASE SAVEPOINT obs_boards_by_src")
            for b_prov, b_cnt, p_cnt in b_rows:
                key = str(b_prov or "unknown")
                boards_by_source[key] = int(b_cnt or 0)
                polled_boards_by_source[key] = int(p_cnt or 0)
        except SafetyError:
            raise
        except DB_ERRORS:
            try:
                conn.execute("ROLLBACK TO SAVEPOINT obs_boards_by_src")
                conn.execute("RELEASE SAVEPOINT obs_boards_by_src")
            except SafetyError:
                raise
            except DB_ERRORS:
                pass

        hydrated_count = int(
            _safe_scalar(
                conn,
                "obs_hydrated",
                "SELECT COUNT(*) FROM monitored_jobs WHERE status = 'active' "
                "AND description IS NOT NULL AND length(description) >= 200",
            )
        )
        try:
            conn.execute("SAVEPOINT obs_elig_breakdown")
            elig_row = conn.execute(
                "SELECT "
                "COUNT(*) FILTER (WHERE pg_input_is_valid(canonical_json, 'jsonb') "
                "  AND (COALESCE(canonical_json::jsonb -> 'eligibility' ->> 'classification', 'unknown') NOT IN ('', 'unknown') "
                "       OR NULLIF(TRIM(COALESCE(canonical_json::jsonb -> 'eligibility' ->> 'likely_country_lock', '')), '') IS NOT NULL "
                "       OR LOWER(COALESCE(canonical_json::jsonb -> 'eligibility' ->> 'us_benefits_clues', 'false')) = 'true' "
                "       OR LOWER(COALESCE(canonical_json::jsonb -> 'eligibility' ->> 'global_friendly_clues', 'false')) = 'true')), "
                "COUNT(*) FILTER (WHERE NOT pg_input_is_valid(canonical_json, 'jsonb') "
                "  OR (COALESCE(canonical_json::jsonb -> 'eligibility' ->> 'classification', 'unknown') IN ('', 'unknown') "
                "      AND NULLIF(TRIM(COALESCE(canonical_json::jsonb -> 'eligibility' ->> 'likely_country_lock', '')), '') IS NULL "
                "      AND LOWER(COALESCE(canonical_json::jsonb -> 'eligibility' ->> 'us_benefits_clues', 'false')) != 'true' "
                "      AND LOWER(COALESCE(canonical_json::jsonb -> 'eligibility' ->> 'global_friendly_clues', 'false')) != 'true')), "
                "COUNT(*) FILTER (WHERE pg_input_is_valid(canonical_json, 'jsonb') "
                "  AND (canonical_json::jsonb -> 'eligibility' ->> 'llm_checked_fp') IS NOT NULL) "
                "FROM monitored_jobs WHERE status = 'active'"
            ).fetchone()
            conn.execute("RELEASE SAVEPOINT obs_elig_breakdown")
            if elig_row:
                eligibility_resolved_count = int(elig_row[0] or 0)
                eligibility_unknown_count = int(elig_row[1] or 0)
                llm_verified_count = int(elig_row[2] or 0)
        except SafetyError:
            raise
        except DB_ERRORS:
            try:
                conn.execute("ROLLBACK TO SAVEPOINT obs_elig_breakdown")
                conn.execute("RELEASE SAVEPOINT obs_elig_breakdown")
            except SafetyError:
                raise
            except DB_ERRORS:
                pass

        db_size_bytes = int(
            _safe_scalar(conn, "obs_db_size", "SELECT pg_database_size(current_database())")
        )
        total_boards = int(
            _safe_scalar(
                conn,
                "obs_boards",
                "SELECT COUNT(*) FROM company_boards WHERE monitoring_capability = 'supported'",
            )
        )
        due_boards = int(
            _safe_scalar(
                conn,
                "obs_due_boards",
                "SELECT COUNT(*) FROM company_boards WHERE monitoring_capability = 'supported' "
                "AND verification_status != 'rejected' "
                "AND (next_scheduled_check IS NULL OR next_scheduled_check <= ?)",
                (time.time(),),
            )
        )
        failing_boards_count = int(
            _safe_scalar(
                conn,
                "obs_failing_boards",
                "SELECT COUNT(*) FROM company_boards WHERE monitoring_capability = 'supported' "
                "AND verification_status != 'rejected' AND failure_count > 0",
            )
        )
        spend = get_spend_summary(conn)
        publish_gate_rejections = int(
            _safe_scalar(
                conn,
                "obs_dead_letter",
                "SELECT COUNT(*) FROM enrichment_job_states "
                "WHERE state = 'dead_letter' AND updated_at >= ?",
                (time.time() - 7 * 86400,),
            )
        )
        ghost_risk_count = int(
            _safe_scalar(
                conn,
                "obs_ghosts",
                "SELECT COUNT(*) FROM job_repost_fingerprints WHERE repost_count >= 2 OR first_seen_at <= ?",
                (time.time() - 60 * 86400,),
            )
        )
        open_reports_count = int(
            _safe_scalar(
                conn,
                "obs_reports",
                "SELECT COUNT(DISTINCT job_id) FROM job_reports WHERE status = 'open'",
            )
        )
        blocked_companies_count = int(
            _safe_scalar(
                conn,
                "obs_blocked",
                "SELECT COUNT(*) FROM companies WHERE is_blocked = 1",
            )
        )
        fx_currencies_count = int(_safe_scalar(conn, "obs_fx_cnt", "SELECT COUNT(*) FROM fx_rates"))
        fx_last_synced_at = float(
            _safe_scalar(conn, "obs_fx_ts", "SELECT MAX(fetched_at) FROM fx_rates")
        )
        work_model_filled_count = int(
            _safe_scalar(
                conn,
                "obs_wm_filled",
                "SELECT COUNT(*) FROM monitored_jobs WHERE status = 'active' "
                "AND work_model IS NOT NULL AND LOWER(TRIM(work_model)) NOT IN ('', 'unknown')",
            )
        )
        hollow_shells_count = int(
            _safe_scalar(
                conn,
                "obs_hollow_shells",
                "SELECT COUNT(*) FROM monitored_jobs WHERE status = 'active' "
                "AND (description IS NULL OR length(TRIM(description)) < 120 "
                "OR description LIKE 'Sponsorship metadata:%' OR COALESCE(detail_status, 'hydrated') != 'hydrated')",
            )
        )
        leaked_chrome_count = int(
            _safe_scalar(
                conn,
                "obs_leaked_chrome",
                "SELECT COUNT(*) FROM monitored_jobs WHERE status = 'active' "
                "AND ((description ILIKE '%Login%Signup%Abia%Abuja%') "
                "OR (description ILIKE '%Return to Homepage%Recruiter - Dashboard%') "
                "OR (description ILIKE '%Build your CV for free.%') "
                "OR (description ILIKE '%Send your application%Your Name%Abia%') "
                "OR (description ILIKE '%hotnigerianjobs.com%comments%'))",
            )
        )
        avg_row_bytes = float(
            _safe_scalar(
                conn,
                "obs_avg_row_bytes",
                "SELECT COALESCE(AVG(COALESCE(length(description),0) + COALESCE(length(requirements),0) + COALESCE(length(canonical_json),0)), 0) "
                "FROM monitored_jobs WHERE status = 'active'",
            )
        )
        try:
            conn.execute("SAVEPOINT obs_cat_counts")
            for cat_raw, cat_cnt in conn.execute(
                "SELECT COALESCE(category, 'other'), COUNT(*) FROM monitored_jobs "
                "WHERE status = 'active' GROUP BY 1"
            ).fetchall():
                category_counts[str(cat_raw or "other")] = int(cat_cnt or 0)
            conn.execute("RELEASE SAVEPOINT obs_cat_counts")
        except SafetyError:
            raise
        except DB_ERRORS:
            try:
                conn.execute("ROLLBACK TO SAVEPOINT obs_cat_counts")
                conn.execute("RELEASE SAVEPOINT obs_cat_counts")
            except SafetyError:
                raise
            except DB_ERRORS:
                pass
        slug_indexer_last_run = float(
            _safe_scalar(
                conn,
                "obs_slug_last_run",
                "SELECT MAX(created_at) FROM admin_audit_log WHERE action = 'discover_slugs'",
            )
        )
        last_board_poll_at = float(
            _safe_scalar(
                conn,
                "obs_last_board_poll",
                "SELECT MAX(last_successful_check) FROM company_boards "
                "WHERE monitoring_capability = 'supported' AND verification_status != 'rejected'",
            )
        )
        last_job_discovered_at = float(
            _safe_scalar(
                conn,
                "obs_last_job_ts",
                "SELECT MAX(first_discovered_at) FROM monitored_jobs WHERE status = 'active'",
            )
        )

    now_ts = time.time()
    hours_since_last_board_poll = (
        round((now_ts - last_board_poll_at) / 3600.0, 1) if last_board_poll_at > 0 else None
    )
    hours_since_last_job_discovered = (
        round((now_ts - last_job_discovered_at) / 3600.0, 1) if last_job_discovered_at > 0 else None
    )

    hydration_pct = round((hydrated_count / total_active) * 100.0, 1) if total_active > 0 else 0.0
    work_model_filled_pct = round((work_model_filled_count / total_active) * 100.0, 1) if total_active > 0 else 0.0
    avg_row_kb = round(avg_row_bytes / 1024.0, 2) if avg_row_bytes > 0 else 0.0
    eligibility_resolved_pct = (
        round((eligibility_resolved_count / total_active) * 100.0, 1) if total_active > 0 else 0.0
    )
    db_limit_mb = 512
    db_size_mb = round(db_size_bytes / (1024 * 1024), 1)
    db_usage_pct = round((db_size_mb / db_limit_mb) * 100.0, 1) if db_limit_mb > 0 else 0.0
    active_supported_boards = sum(boards_by_source.values())
    discovery_guard = evaluate_auto_discovery_guard(
        active_supported_boards=active_supported_boards,
        db_size_bytes=db_size_bytes,
        db_limit_mb=db_limit_mb,
    )
    # Only alarm for providers that have at least one actually polled/failed board (ignore newly discovered unpolled candidates)
    zero_job_alarms = sorted(
        src
        for src, cnt in jobs_by_source.items()
        if cnt == 0 and polled_boards_by_source.get(src, 0) > 0
    )
    healthy = total_active > 0 and publish_gate_rejections < 250 and db_usage_pct < 90.0

    return {
        "healthy": healthy,
        "generated_at": time.time(),
        "total_active_jobs": total_active,
        "hydrated_jobs": hydrated_count,
        "hydration_pct": hydration_pct,
        "work_model_filled_count": work_model_filled_count,
        "work_model_filled_pct": work_model_filled_pct,
        "hollow_shells_count": hollow_shells_count,
        "leaked_chrome_count": leaked_chrome_count,
        "avg_row_kb": avg_row_kb,
        "category_counts": category_counts,
        "slug_indexer_last_run": slug_indexer_last_run,
        "last_board_poll_at": last_board_poll_at,
        "last_job_discovered_at": last_job_discovered_at,
        "hours_since_last_board_poll": hours_since_last_board_poll,
        "hours_since_last_job_discovered": hours_since_last_job_discovered,
        "eligibility_resolved_count": eligibility_resolved_count,
        "eligibility_unknown_count": eligibility_unknown_count,
        "eligibility_resolved_pct": eligibility_resolved_pct,
        "eligibility_actionable_pct": eligibility_resolved_pct,
        "llm_verified_count": llm_verified_count,
        "total_boards": total_boards,
        "due_boards": due_boards,
        "failing_boards_count": failing_boards_count,
        "db_size_bytes": db_size_bytes,
        "db_size_mb": db_size_mb,
        "db_limit_mb": db_limit_mb,
        "db_usage_pct": db_usage_pct,
        "auto_discovery_paused": discovery_guard["paused"],
        "auto_discovery_pause_reason": discovery_guard["reason"],
        "auto_discovery_board_cap": discovery_guard["board_cap"],
        "auto_discovery_db_pct_cap": discovery_guard["db_pct_cap"],
        "jobs_by_source": jobs_by_source,
        "boards_by_source": boards_by_source,
        "polled_boards_by_source": polled_boards_by_source,
        "zero_job_alarms": zero_job_alarms,
        "mtd_gemini_spend_usd": spend["month_spent_usd"],
        "month_cap_usd": spend["month_cap_usd"],
        "day_gemini_spend_usd": spend["day_spent_usd"],
        "day_cap_usd": spend["day_cap_usd"],
        "thoughts_token_count": int(spend.get("month_thoughts_tokens", 0)),
        "publish_gate_rejections": publish_gate_rejections,
        "ghost_risk_count": ghost_risk_count,
        "open_reports_count": open_reports_count,
        "blocked_companies_count": blocked_companies_count,
        "fx_currencies_count": fx_currencies_count,
        "fx_last_synced_at": fx_last_synced_at,
        "gemini_configured": bool(settings.gemini_api_key.strip()),
    }


def format_digest_message(summary: dict[str, Any]) -> str:
    """Format a concise daily health digest for Discord or Telegram."""
    alarms = summary.get("zero_job_alarms") or []
    alarm_str = ", ".join(alarms) if alarms else "none"
    stale_hours = summary.get("hours_since_last_board_poll")
    stale_note = (
        f"\n- Board poll staleness: {stale_hours}h since last successful poll"
        if stale_hours is not None and stale_hours > 36
        else ""
    )
    issues = summary.get("health_issues") or []
    issues_note = f"\n- Issues: {', '.join(issues)}" if issues else ""
    return (
        f"Bottom Pot Daily Health ({'OK' if summary.get('healthy') else 'ATTENTION'})\n"
        f"- Active jobs: {summary.get('total_active_jobs', 0)} "
        f"(hydration {summary.get('hydration_pct', 0)}%, eligibility verified {summary.get('eligibility_resolved_pct', 0)}%, "
        f"LLM verified {summary.get('llm_verified_count', 0)})\n"
        f"- Boards: {summary.get('total_boards', 0)} total / {summary.get('due_boards', 0)} due / "
        f"{summary.get('failing_boards_count', 0)} failing\n"
        f"- Database storage: {summary.get('db_size_mb', 0.0)} MB / {summary.get('db_limit_mb', 512)} MB "
        f"({summary.get('db_usage_pct', 0.0)}%)\n"
        f"- 0-job source alarms: {alarm_str}\n"
        f"- Gemini spend: ${summary.get('mtd_gemini_spend_usd', 0.0):.4f} / ${summary.get('month_cap_usd', 8.0):.2f} MTD "
        f"(thoughtsTokenCount={summary.get('thoughts_token_count', 0)})\n"
        f"- Publish-gate rejections: {summary.get('publish_gate_rejections', 0)} | "
        f"Open QA reports: {summary.get('open_reports_count', 0)} | "
        f"Blocked companies: {summary.get('blocked_companies_count', 0)}"
        f"{stale_note}{issues_note}"
    )


_ALLOWED_DISCORD_HOSTS: frozenset[str] = frozenset({
    "discord.com",
    "discordapp.com",
    "canary.discord.com",
    "ptb.discord.com",
})


def _is_valid_discord_webhook_url(url: str, *, allow_mock_host: bool = False) -> bool:
    from urllib.parse import urlsplit

    from src.safety.url_safety import is_safe_public_https_url

    if not is_safe_public_https_url(url, resolve_dns=False):
        return False
    if allow_mock_host:
        return True
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower()
    return host in _ALLOWED_DISCORD_HOSTS and parts.path.startswith("/api/webhooks/")


async def send_discord_or_telegram_alert(
    summary: dict[str, Any],
    *,
    discord_webhook_url: str | None = None,
    telegram_bot_token: str | None = None,
    telegram_chat_id: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, str]:
    """Send daily health digest or failure alert to Discord and/or Telegram (skips when unset)."""
    from src.safety.url_safety import create_ssrf_safe_async_client, is_safe_public_https_url_async

    text = format_digest_message(summary)
    d_url = (discord_webhook_url if discord_webhook_url is not None else settings.discord_webhook_url).strip()
    t_tok = (telegram_bot_token if telegram_bot_token is not None else settings.telegram_bot_token).strip()
    t_chat = (telegram_chat_id if telegram_chat_id is not None else settings.telegram_chat_id).strip()

    result = {"discord": "skipped", "telegram": "skipped"}
    client_kwargs: dict[str, Any] = {"follow_redirects": False}
    if transport is not None:
        client_kwargs["transport"] = transport

    async with create_ssrf_safe_async_client(**client_kwargs) as client:
        if d_url:
            valid_url = _is_valid_discord_webhook_url(d_url, allow_mock_host=transport is not None)
            if valid_url and transport is None:
                valid_url = await is_safe_public_https_url_async(d_url)
            if not valid_url:
                logger.warning("[observability] Rejected unsafe or non-Discord webhook URL")
                result["discord"] = "rejected_unsafe_url"
            else:
                try:
                    resp = await client.post(
                        d_url, json={"content": text[:1900]}, timeout=15.0, follow_redirects=False
                    )
                    result["discord"] = "sent" if resp.status_code < 300 else f"http_{resp.status_code}"
                except httpx.HTTPError as exc:
                    logger.warning(f"[observability] Discord webhook failed: {type(exc).__name__}")
                    result["discord"] = "error"
        if t_tok and t_chat:
            try:
                tg_url = f"https://api.telegram.org/bot{t_tok}/sendMessage"
                resp = await client.post(
                    tg_url,
                    json={"chat_id": t_chat, "text": text[:3900]},
                    timeout=15.0,
                    follow_redirects=False,
                )
                result["telegram"] = "sent" if resp.status_code < 300 else f"http_{resp.status_code}"
            except httpx.HTTPError as exc:
                logger.warning(f"[observability] Telegram webhook failed: {type(exc).__name__}")
                result["telegram"] = "error"
    return result
