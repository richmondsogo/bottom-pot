"""Fail-closed $8.00/month hard cap & ~$0.26/day throttle spend ledger (SQLite & Neon Postgres).

All monetary math uses exact integer micro-USD (``$1.00 == 1_000_000`` micro-USD)
to prevent floating-point drift. Every LLM request reserves worst-case estimated
cost pre-flight and reconciles actual token usage post-call.
"""

from __future__ import annotations

import math
import secrets
import time
from datetime import datetime, timezone
from typing import Any

from src.core.settings import settings

MICROUSD_PER_USD = 1_000_000

# Conservative per-model Gemini Flash-Lite paid rates (USD per 1M input/output tokens)
# so budget ledger estimates never undercount real spend.
FAST_LANE_INPUT_USD_PER_1M = 0.30
FAST_LANE_OUTPUT_USD_PER_1M = 2.50
BULK_LANE_DISCOUNT = 0.50

_MODEL_RATES_USD_PER_1M: tuple[tuple[str, tuple[float, float]], ...] = (
    ("gemini-3.5-flash-lite", (0.30, 2.50)),
    ("gemini-3.1-flash-lite", (0.25, 1.50)),
    ("gemini-2.5-flash-lite", (0.10, 0.40)),
)


def _rates_for_model(model: str | None) -> tuple[float, float]:
    m = (model or settings.gemini_model or "").strip().lower()
    for prefix, rates in _MODEL_RATES_USD_PER_1M:
        if prefix in m:
            return rates
    return FAST_LANE_INPUT_USD_PER_1M, FAST_LANE_OUTPUT_USD_PER_1M


_CREATE_LEDGER_SQL = (
    "CREATE TABLE IF NOT EXISTS eligibility_spend_ledger ("
    "period_type TEXT NOT NULL, "
    "period_key TEXT NOT NULL, "
    "spent_microusd BIGINT NOT NULL DEFAULT 0, "
    "reserved_microusd BIGINT NOT NULL DEFAULT 0, "
    "input_tokens BIGINT NOT NULL DEFAULT 0, "
    "output_tokens BIGINT NOT NULL DEFAULT 0, "
    "thoughts_tokens BIGINT NOT NULL DEFAULT 0, "
    "request_count BIGINT NOT NULL DEFAULT 0, "
    "updated_at DOUBLE PRECISION NOT NULL, "
    "PRIMARY KEY (period_type, period_key))"
)

_CREATE_RESERVATIONS_SQL = (
    "CREATE TABLE IF NOT EXISTS eligibility_budget_reservations ("
    "reservation_id TEXT PRIMARY KEY, "
    "month_key TEXT NOT NULL, "
    "day_key TEXT NOT NULL, "
    "amount_microusd BIGINT NOT NULL, "
    "created_at DOUBLE PRECISION NOT NULL, "
    "expires_at DOUBLE PRECISION NOT NULL, "
    "status TEXT NOT NULL)"
)


class BudgetExhaustedError(RuntimeError):
    """Raised fail-closed when a reservation would breach the monthly or daily budget lock."""


def ensure_budget_tables(conn: Any) -> None:
    conn.execute(_CREATE_LEDGER_SQL)
    conn.execute(_CREATE_RESERVATIONS_SQL)
    # Additive migration for pre-existing tables without thoughts_tokens
    if getattr(conn, "is_postgres", False):
        conn.execute(
            "ALTER TABLE eligibility_spend_ledger ADD COLUMN IF NOT EXISTS thoughts_tokens BIGINT NOT NULL DEFAULT 0"
        )
    else:
        cols = {str(r[1]).lower() for r in conn.execute("PRAGMA table_info(eligibility_spend_ledger)").fetchall()}
        if "thoughts_tokens" not in cols:
            conn.execute(
                "ALTER TABLE eligibility_spend_ledger ADD COLUMN thoughts_tokens BIGINT NOT NULL DEFAULT 0"
            )
    conn.commit()


def _period_keys(ts: float) -> tuple[str, str]:
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    return dt.strftime("%Y-%m"), dt.strftime("%Y-%m-%d")


def _usd_to_microusd(amount_usd: float) -> int:
    if not isinstance(amount_usd, (int, float)) or math.isnan(amount_usd) or amount_usd <= 0:
        return 0
    return int(round(float(amount_usd) * MICROUSD_PER_USD))


def compute_usage_microusd(
    *,
    input_tokens: int,
    output_tokens: int,
    lane: str = "fast",
    model: str | None = None,
) -> int:
    """Compute exact integer micro-USD cost from token counts, model rates, and lane pricing."""
    in_tok = max(0, int(input_tokens))
    out_tok = max(0, int(output_tokens))
    in_rate, out_rate = _rates_for_model(model)
    mult = BULK_LANE_DISCOUNT if lane == "bulk" else 1.0
    usd = (
        (in_tok / 1_000_000.0) * in_rate
        + (out_tok / 1_000_000.0) * out_rate
    ) * mult
    return max(1, math.ceil(usd * MICROUSD_PER_USD)) if (in_tok + out_tok) > 0 else 0


def estimate_single_job_microusd(
    *,
    input_chars: int,
    max_output_tokens: int = 1024,
    lane: str = "fast",
    model: str | None = None,
) -> int:
    """Conservative worst-case pre-flight cost estimate for one single-job Gemini call."""
    # ~3.5 chars/token plus ~350 tokens system instruction & schema overhead
    est_input_tokens = max(400, math.ceil(max(0, int(input_chars)) / 3.5) + 350)
    return compute_usage_microusd(
        input_tokens=est_input_tokens,
        output_tokens=max(128, int(max_output_tokens)),
        lane=lane,
        model=model,
    )


def _ensure_period_row(
    conn: Any, period_type: str, period_key: str, now: float, *, lock: bool = False
) -> tuple[int, int]:
    suffix = " FOR UPDATE" if (lock and getattr(conn, "is_postgres", False)) else ""
    row = conn.execute(
        "SELECT spent_microusd, reserved_microusd FROM eligibility_spend_ledger "
        f"WHERE period_type = ? AND period_key = ?{suffix}",
        (period_type, period_key),
    ).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO eligibility_spend_ledger "
            "(period_type, period_key, spent_microusd, reserved_microusd, input_tokens, output_tokens, thoughts_tokens, request_count, updated_at) "
            "VALUES (?, ?, 0, 0, 0, 0, 0, 0, ?) "
            "ON CONFLICT(period_type, period_key) DO NOTHING",
            (period_type, period_key, now),
        )
        row = conn.execute(
            "SELECT spent_microusd, reserved_microusd FROM eligibility_spend_ledger "
            f"WHERE period_type = ? AND period_key = ?{suffix}",
            (period_type, period_key),
        ).fetchone()
    return int(row[0] or 0), int(row[1] or 0)


def reap_expired_reservations(conn: Any, *, now: float | None = None) -> int:
    """Release orphaned in-flight reservations whose TTL expired so crashed runs never lock budget."""
    ts = time.time() if now is None else float(now)
    ensure_budget_tables(conn)
    rows = conn.execute(
        "SELECT reservation_id, month_key, day_key, amount_microusd "
        "FROM eligibility_budget_reservations "
        "WHERE status = 'active' AND expires_at <= ?",
        (ts,),
    ).fetchall()
    if not rows:
        return 0
    for res_id, month_key, day_key, amt in rows:
        amount = max(0, int(amt or 0))
        conn.execute(
            "UPDATE eligibility_budget_reservations SET status = 'expired' WHERE reservation_id = ?",
            (res_id,),
        )
        for ptype, pkey in (("month", month_key), ("day", day_key)):
            conn.execute(
                "UPDATE eligibility_spend_ledger "
                "SET reserved_microusd = CASE WHEN reserved_microusd >= ? THEN reserved_microusd - ? ELSE 0 END, "
                "updated_at = ? WHERE period_type = ? AND period_key = ?",
                (amount, amount, ts, ptype, pkey),
            )
    conn.commit()
    return len(rows)


def reserve_budget(
    conn: Any,
    *,
    estimated_microusd: int,
    now: float | None = None,
    monthly_cap_usd: float | None = None,
    daily_cap_usd: float | None = None,
    ttl_seconds: float = 300.0,
) -> str:
    """Atomically reserve micro-USD against both $8.00/mo hard cap and ~$0.26/day throttle."""
    ts = time.time() if now is None else float(now)
    ensure_budget_tables(conn)
    reap_expired_reservations(conn, now=ts)

    est = max(1, int(estimated_microusd))
    m_cap = _usd_to_microusd(settings.gemini_monthly_budget_usd if monthly_cap_usd is None else monthly_cap_usd)
    d_cap = _usd_to_microusd(settings.gemini_daily_budget_usd if daily_cap_usd is None else daily_cap_usd)
    if m_cap <= 0:
        raise BudgetExhaustedError("monthly budget cap is zero or disabled")
    if d_cap <= 0:
        raise BudgetExhaustedError("daily budget throttle is zero or disabled")

    month_key, day_key = _period_keys(ts)
    m_spent, m_res = _ensure_period_row(conn, "month", month_key, ts, lock=True)
    d_spent, d_res = _ensure_period_row(conn, "day", day_key, ts, lock=True)

    if (m_spent + m_res + est) > m_cap:
        raise BudgetExhaustedError(
            f"monthly hard cap reached ({(m_spent + m_res) / MICROUSD_PER_USD:.4f} / {m_cap / MICROUSD_PER_USD:.2f} USD)"
        )
    if (d_spent + d_res + est) > d_cap:
        raise BudgetExhaustedError(
            f"daily throttle reached ({(d_spent + d_res) / MICROUSD_PER_USD:.4f} / {d_cap / MICROUSD_PER_USD:.2f} USD)"
        )

    reservation_id = f"res-{secrets.token_hex(8)}"
    conn.execute(
        "INSERT INTO eligibility_budget_reservations "
        "(reservation_id, month_key, day_key, amount_microusd, created_at, expires_at, status) "
        "VALUES (?, ?, ?, ?, ?, ?, 'active')",
        (reservation_id, month_key, day_key, est, ts, ts + max(30.0, float(ttl_seconds))),
    )
    for ptype, pkey in (("month", month_key), ("day", day_key)):
        conn.execute(
            "UPDATE eligibility_spend_ledger "
            "SET reserved_microusd = reserved_microusd + ?, updated_at = ? "
            "WHERE period_type = ? AND period_key = ?",
            (est, ts, ptype, pkey),
        )
    conn.commit()
    return reservation_id


def reconcile_budget(
    conn: Any,
    reservation_id: str,
    *,
    actual_microusd: int,
    input_tokens: int = 0,
    output_tokens: int = 0,
    thoughts_tokens: int = 0,
    now: float | None = None,
) -> None:
    """Release reservation and commit actual billed micro-USD & token counters (even if TTL expired)."""
    ts = time.time() if now is None else float(now)
    row = conn.execute(
        "SELECT month_key, day_key, amount_microusd, status "
        "FROM eligibility_budget_reservations WHERE reservation_id = ?",
        (reservation_id,),
    ).fetchone()
    if row is None or row[3] in ("reconciled", "released"):
        return
    month_key, day_key, reserved_amt, res_status = row
    reserved = max(0, int(reserved_amt or 0)) if res_status == "active" else 0
    actual = max(0, int(actual_microusd))
    in_tok = max(0, int(input_tokens))
    out_tok = max(0, int(output_tokens))
    th_tok = max(0, int(thoughts_tokens))

    conn.execute(
        "UPDATE eligibility_budget_reservations SET status = 'reconciled' WHERE reservation_id = ?",
        (reservation_id,),
    )
    for ptype, pkey in (("month", month_key), ("day", day_key)):
        conn.execute(
            "UPDATE eligibility_spend_ledger "
            "SET spent_microusd = spent_microusd + ?, "
            "reserved_microusd = CASE WHEN reserved_microusd >= ? THEN reserved_microusd - ? ELSE 0 END, "
            "input_tokens = input_tokens + ?, "
            "output_tokens = output_tokens + ?, "
            "thoughts_tokens = thoughts_tokens + ?, "
            "request_count = request_count + 1, "
            "updated_at = ? "
            "WHERE period_type = ? AND period_key = ?",
            (actual, reserved, reserved, in_tok, out_tok, th_tok, ts, ptype, pkey),
        )
    conn.commit()


def release_reservation(conn: Any, reservation_id: str, *, now: float | None = None) -> None:
    """Release an unbilled active reservation (e.g. HTTP 429/503 or transport failure)."""
    ts = time.time() if now is None else float(now)
    row = conn.execute(
        "SELECT month_key, day_key, amount_microusd, status "
        "FROM eligibility_budget_reservations WHERE reservation_id = ?",
        (reservation_id,),
    ).fetchone()
    if row is None or row[3] != "active":
        return
    month_key, day_key, reserved_amt, _ = row
    reserved = max(0, int(reserved_amt or 0))
    conn.execute(
        "UPDATE eligibility_budget_reservations SET status = 'released' WHERE reservation_id = ?",
        (reservation_id,),
    )
    for ptype, pkey in (("month", month_key), ("day", day_key)):
        conn.execute(
            "UPDATE eligibility_spend_ledger "
            "SET reserved_microusd = CASE WHEN reserved_microusd >= ? THEN reserved_microusd - ? ELSE 0 END, "
            "updated_at = ? WHERE period_type = ? AND period_key = ?",
            (reserved, reserved, ts, ptype, pkey),
        )
    conn.commit()


def get_spend_summary(conn: Any, *, now: float | None = None) -> dict[str, Any]:
    """Return current UTC month and day spend/reservation telemetry."""
    ts = time.time() if now is None else float(now)
    ensure_budget_tables(conn)
    month_key, day_key = _period_keys(ts)
    m_spent, m_res = _ensure_period_row(conn, "month", month_key, ts)
    d_spent, d_res = _ensure_period_row(conn, "day", day_key, ts)
    th_row = conn.execute(
        "SELECT thoughts_tokens FROM eligibility_spend_ledger WHERE period_type = 'month' AND period_key = ?",
        (month_key,),
    ).fetchone()
    m_thoughts = int(th_row[0] or 0) if th_row else 0
    conn.commit()
    return {
        "month_key": month_key,
        "day_key": day_key,
        "month_spent_microusd": m_spent,
        "month_reserved_microusd": m_res,
        "month_spent_usd": round(m_spent / MICROUSD_PER_USD, 6),
        "month_thoughts_tokens": m_thoughts,
        "day_spent_microusd": d_spent,
        "day_reserved_microusd": d_res,
        "day_spent_usd": round(d_spent / MICROUSD_PER_USD, 6),
        "month_cap_usd": round(float(settings.gemini_monthly_budget_usd), 2),
        "day_cap_usd": round(float(settings.gemini_daily_budget_usd), 2),
    }
