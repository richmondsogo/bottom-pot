"""Daily free FX normalization (ECB XML + free open.er-api.com USD feed).

Computes ``salary_usd_annual_min`` and ``salary_usd_annual_max`` for accurate
cross-currency sorting and filtering (e.g., ``NGN 400k/mo``, ``EUR 2,700/mo``,
``CAD 181k/yr``, ``$200/hr``) while always preserving the exact original
employer salary string/object for display.
"""

from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from typing import Any

import httpx
from loguru import logger

from src.core.exceptions import SafetyError
from src.core.models import JobSalary
from src.storage.db_conn import DB_ERRORS

ECB_DAILY_XML_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
ER_API_FREE_USD_URL = "https://open.er-api.com/v6/latest/USD"

# Baseline fallback USD-per-1-unit rates when offline or before first daily sync.
DEFAULT_USD_PER_UNIT: dict[str, float] = {
    "USD": 1.0,
    "EUR": 1.08,
    "GBP": 1.27,
    "CAD": 0.73,
    "AUD": 0.65,
    "NZD": 0.60,
    "CHF": 1.13,
    "SGD": 0.74,
    "SEK": 0.095,
    "NOK": 0.092,
    "DKK": 0.145,
    "PLN": 0.25,
    "JPY": 0.0066,
    "KRW": 0.00073,
    "INR": 0.012,
    "NGN": 0.00063,
    "KES": 0.0077,
    "ZAR": 0.055,
    "GHS": 0.065,
    "EGP": 0.020,
    "BRL": 0.18,
    "MXN": 0.052,
    "AED": 0.272,
}

_SYMBOL_TO_ISO: dict[str, str] = {
    "$": "USD",
    "US$": "USD",
    "€": "EUR",
    "£": "GBP",
    "₦": "NGN",
    "C$": "CAD",
    "CA$": "CAD",
    "A$": "AUD",
    "AU$": "AUD",
    "₹": "INR",
    "¥": "JPY",
    "R$": "BRL",
}

_PERIOD_MULTIPLIERS: dict[str, float] = {
    "year": 1.0, "annual": 1.0, "annually": 1.0, "yr": 1.0, "pa": 1.0, "p.a": 1.0,
    "month": 12.0, "monthly": 12.0, "mo": 12.0, "mth": 12.0, "pm": 12.0,
    "week": 52.0, "weekly": 52.0, "wk": 52.0,
    "day": 260.0, "daily": 260.0,
    "hour": 2080.0, "hourly": 2080.0, "hr": 2080.0,
}

_CREATE_FX_SQL = (
    "CREATE TABLE IF NOT EXISTS fx_rates ("
    "currency TEXT PRIMARY KEY, "
    "usd_per_unit DOUBLE PRECISION NOT NULL, "
    "source TEXT NOT NULL, "
    "fetched_at DOUBLE PRECISION NOT NULL)"
)

_AMOUNT_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*([kKmM])?")
_CURRENCY_CODE_RE = re.compile(
    r"\b(USD|EUR|GBP|CAD|AUD|NZD|CHF|SGD|SEK|NOK|DKK|PLN|JPY|KRW|INR|NGN|KES|ZAR|GHS|EGP|BRL|MXN|AED)\b",
    re.IGNORECASE,
)
_PERIOD_RE = re.compile(
    r"(?:/|\bper\s+|\b)(year|annual(?:ly)?|yr|month(?:ly)?|mo|mth|week(?:ly)?|wk|day|daily|hour(?:ly)?|hr)\b",
    re.IGNORECASE,
)


def parse_ecb_daily_xml(xml_text: str) -> dict[str, float]:
    """Parse ECB daily XML feed and convert EUR-base quotes into ``currency -> usd_per_unit``."""
    root = ET.fromstring(xml_text.strip())
    eur_rates: dict[str, float] = {"EUR": 1.0}
    for elem in root.iter():
        cur = elem.attrib.get("currency")
        rate_raw = elem.attrib.get("rate")
        if cur and rate_raw:
            try:
                val = float(rate_raw)
                if val > 0:
                    eur_rates[cur.strip().upper()] = val
            except ValueError:
                continue
    usd_per_eur = eur_rates.get("USD")
    if not usd_per_eur or usd_per_eur <= 0:
        return {}
    out: dict[str, float] = {"USD": 1.0, "EUR": usd_per_eur}
    for cur, units_per_eur in eur_rates.items():
        if cur in ("USD", "EUR"):
            continue
        out[cur] = usd_per_eur / units_per_eur
    return out


def parse_er_api_usd_json(payload: dict[str, Any]) -> dict[str, float]:
    """Parse free open.er-api.com USD-base JSON into ``currency -> usd_per_unit``."""
    rates_raw = payload.get("rates") if isinstance(payload, dict) else None
    if not isinstance(rates_raw, dict):
        return {}
    out: dict[str, float] = {"USD": 1.0}
    for cur, units_per_usd in rates_raw.items():
        if not isinstance(cur, str) or len(cur.strip()) != 3:
            continue
        try:
            val = float(units_per_usd)
            if val > 0:
                out[cur.strip().upper()] = 1.0 / val
        except (ValueError, TypeError):
            continue
    return out


async def fetch_daily_free_fx_rates(
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, float]:
    """Fetch free daily FX rates from ECB XML + open.er-api.com USD feed (zero API key)."""
    import json

    from src.core.exceptions import ResponseTooLargeError
    from src.safety.url_safety import (
        UnsafeRedirectError,
        create_ssrf_safe_async_client,
        fetch_public_https_bytes,
    )

    merged: dict[str, float] = dict(DEFAULT_USD_PER_UNIT)
    client_kwargs: dict[str, Any] = {"follow_redirects": False}
    if transport is not None:
        client_kwargs["transport"] = transport

    async with create_ssrf_safe_async_client(**client_kwargs) as client:
        # 1. Open ER-API covers global + African currencies (NGN, KES, GHS, etc.)
        try:
            er_status, er_bytes, _, _ = await fetch_public_https_bytes(
                client, ER_API_FREE_USD_URL, timeout=15.0, max_bytes=2 * 1024 * 1024
            )
            if er_status == 200 and er_bytes:
                merged.update(parse_er_api_usd_json(json.loads(er_bytes.decode("utf-8", errors="replace"))))
        except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, ValueError) as exc:
            logger.warning(f"[fx] open.er-api.com fetch failed: {type(exc).__name__}")

        # 2. ECB daily XML overrides ECB-published benchmark currencies (EUR, GBP, CAD, etc.)
        try:
            ecb_status, ecb_bytes, _, _ = await fetch_public_https_bytes(
                client, ECB_DAILY_XML_URL, timeout=15.0, max_bytes=2 * 1024 * 1024
            )
            if ecb_status == 200 and ecb_bytes:
                merged.update(parse_ecb_daily_xml(ecb_bytes.decode("utf-8", errors="replace")))
        except (httpx.HTTPError, UnsafeRedirectError, ResponseTooLargeError, ET.ParseError, ValueError) as exc:
            logger.warning(f"[fx] ECB XML fetch failed: {type(exc).__name__}")

    merged["USD"] = 1.0
    return merged


def ensure_fx_table(conn: Any) -> None:
    conn.execute(_CREATE_FX_SQL)
    conn.commit()


def save_fx_rates(
    conn: Any,
    rates: dict[str, float],
    *,
    source: str = "ecb+er-api",
    now: float | None = None,
) -> int:
    ensure_fx_table(conn)
    ts = time.time() if now is None else float(now)
    saved = 0
    for cur, rate in rates.items():
        code = (cur or "").strip().upper()
        if len(code) != 3 or not isinstance(rate, (int, float)) or rate <= 0:
            continue
        conn.execute(
            "INSERT INTO fx_rates (currency, usd_per_unit, source, fetched_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(currency) DO UPDATE SET "
            "usd_per_unit = excluded.usd_per_unit, source = excluded.source, fetched_at = excluded.fetched_at",
            (code, float(rate), source, ts),
        )
        saved += 1
    conn.commit()
    return saved


def load_fx_rates(conn: Any | None = None) -> dict[str, float]:
    """Load persisted daily FX rates merged over deterministic defaults."""
    rates = dict(DEFAULT_USD_PER_UNIT)
    if conn is None:
        return rates
    try:
        conn.execute("SAVEPOINT fx_rates_read")
        rows = conn.execute("SELECT currency, usd_per_unit FROM fx_rates").fetchall()
        conn.execute("RELEASE SAVEPOINT fx_rates_read")
        for cur, val in rows:
            if cur and isinstance(val, (int, float)) and float(val) > 0:
                rates[str(cur).upper()] = float(val)
    except SafetyError:
        raise
    except DB_ERRORS:
        try:
            conn.execute("ROLLBACK TO SAVEPOINT fx_rates_read")
            conn.execute("RELEASE SAVEPOINT fx_rates_read")
        except SafetyError:
            raise
        except DB_ERRORS:
            pass
    return rates


def _detect_currency(text: str) -> str | None:
    m = _CURRENCY_CODE_RE.search(text)
    if m:
        return m.group(1).upper()
    for sym in ("US$", "CA$", "AU$", "C$", "A$", "R$", "₦", "€", "£", "₹", "¥", "$"):
        if sym in text:
            return _SYMBOL_TO_ISO[sym]
    return None


def _detect_period(text: str) -> str:
    m = _PERIOD_RE.search(text)
    if not m:
        return "year"
    raw = m.group(1).lower()
    if raw.startswith(("hr", "hour")):
        return "hour"
    if raw.startswith(("day", "dai")):
        return "day"
    if raw.startswith(("wk", "week")):
        return "week"
    if raw.startswith(("mo", "mth")):
        return "month"
    return "year"


def normalize_salary_usd_annual(
    salary: JobSalary | str | dict[str, Any] | None,
    *,
    rates: dict[str, float] | None = None,
) -> tuple[float | None, float | None]:
    """Return ``(salary_usd_annual_min, salary_usd_annual_max)`` without altering display salary."""
    if salary is None:
        return None, None
    fx_table = rates or DEFAULT_USD_PER_UNIT

    s_min: float | None = None
    s_max: float | None = None
    currency: str | None = None
    period: str = "year"

    if isinstance(salary, JobSalary):
        s_min = float(salary.minimum) if salary.minimum is not None else None
        s_max = float(salary.maximum) if salary.maximum is not None else None
        currency = (salary.currency or "").strip().upper() or None
        period = (salary.period or "year").strip().lower()
    elif isinstance(salary, dict):
        raw_min = salary.get("minimum", salary.get("min"))
        raw_max = salary.get("maximum", salary.get("max"))
        s_min = float(raw_min) if isinstance(raw_min, (int, float)) else None
        s_max = float(raw_max) if isinstance(raw_max, (int, float)) else None
        currency = str(salary.get("currency") or "").strip().upper() or None
        period = str(salary.get("period") or "year").strip().lower()
    elif isinstance(salary, str) and salary.strip():
        txt = salary.strip()
        currency = _detect_currency(txt)
        period = _detect_period(txt)
        nums: list[float] = []
        for match in _AMOUNT_RE.finditer(txt):
            base_val = float(match.group(1).replace(",", ""))
            suffix = (match.group(2) or "").lower()
            if suffix == "k":
                base_val *= 1_000.0
            elif suffix == "m":
                base_val *= 1_000_000.0
            if base_val > 0:
                nums.append(base_val)
        if not nums:
            return None, None
        s_min = nums[0]
        s_max = nums[1] if len(nums) >= 2 and nums[1] >= nums[0] else nums[0]

    if not currency:
        return None, None
    usd_per_unit = fx_table.get(currency)
    if not usd_per_unit or usd_per_unit <= 0:
        return None, None
    mult = _PERIOD_MULTIPLIERS.get(period, 1.0)

    lo = s_min if s_min is not None else s_max
    hi = s_max if s_max is not None else s_min
    if lo is None or hi is None or lo <= 0 or hi <= 0:
        return None, None
    if lo > hi:
        lo, hi = hi, lo
    return round(lo * mult * usd_per_unit, 2), round(hi * mult * usd_per_unit, 2)
