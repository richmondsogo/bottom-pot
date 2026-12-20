"""Observability health digest & free Discord/Telegram dead-man's switch alerts."""

from __future__ import annotations

import time
from typing import Any

import httpx
from loguru import logger

from src.core.exceptions import SafetyError
from src.core.settings import settings
from src.providers.board_adapters import BOARD_ADAPTERS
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
    total_active = 0
    hydrated_count = 0
    total_boards = 0
    due_boards = 0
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
                "SELECT LOWER(ats_provider), COUNT(*) FROM company_boards "
                "WHERE monitoring_capability = 'supported' AND verification_status != 'rejected' "
                "GROUP BY LOWER(ats_provider)"
            ).fetchall()
            conn.execute("RELEASE SAVEPOINT obs_boards_by_src")
            for b_prov, b_cnt in b_rows:
                boards_by_source[str(b_prov or "unknown")] = int(b_cnt or 0)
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
                "AND (next_scheduled_check IS NULL OR next_scheduled_check <= ?)",
                (time.time(),),
            )
        )
        spend = get_spend_summary(conn)
        publish_gate_rejections = int(
            _safe_scalar(
                conn,
                "obs_dead_letter",
                "SELECT COUNT(*) FROM enrichment_job_states WHERE state = 'dead_letter'",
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

    hydration_pct = round((hydrated_count / total_active) * 100.0, 1) if total_active > 0 else 0.0
    zero_job_alarms = sorted(
        src
        for src, cnt in jobs_by_source.items()
        if cnt == 0 and boards_by_source.get(src, 0) > 0
    )
    healthy = total_active > 0 and publish_gate_rejections < 250

    return {
        "healthy": healthy,
        "generated_at": time.time(),
        "total_active_jobs": total_active,
        "hydrated_jobs": hydrated_count,
        "hydration_pct": hydration_pct,
        "total_boards": total_boards,
        "due_boards": due_boards,
        "jobs_by_source": jobs_by_source,
        "boards_by_source": boards_by_source,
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
    return (
        f"Bottom Pot Daily Health ({'OK' if summary.get('healthy') else 'ATTENTION'})\n"
        f"- Active jobs: {summary.get('total_active_jobs', 0)} (hydration {summary.get('hydration_pct', 0)}%)\n"
        f"- Boards: {summary.get('total_boards', 0)} total / {summary.get('due_boards', 0)} due\n"
        f"- 0-job source alarms: {alarm_str}\n"
        f"- Gemini spend: ${summary.get('mtd_gemini_spend_usd', 0.0):.4f} / ${summary.get('month_cap_usd', 8.0):.2f} MTD "
        f"(thoughtsTokenCount={summary.get('thoughts_token_count', 0)})\n"
        f"- Publish-gate rejections: {summary.get('publish_gate_rejections', 0)} | "
        f"Open QA reports: {summary.get('open_reports_count', 0)} | "
        f"Blocked companies: {summary.get('blocked_companies_count', 0)}"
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
