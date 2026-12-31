"""Unit and real-PostgreSQL tests for first-party daily-rollup analytics & /admin Growth endpoints."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from src.api.main import app
from src.storage.analytics_store import (
    compute_delta_pct,
    prune_analytics_events,
    query_growth_dashboard,
    record_analytics_event,
    sanitize_dimension_value,
)
from src.storage.db_conn import managed_postgres_connection
from src.storage.neon_retention import prune_neon_storage
from src.storage.subscriptions import save_subscription

client = TestClient(app)


def _login_admin() -> None:
    r = client.post("/api/admin/login", json={"password": "test-admin-password-123"})
    assert r.status_code == 200


def test_sanitize_dimension_value_and_delta_pct() -> None:
    assert sanitize_dimension_value("route", "/jobs/greenhouse-paystack-123") == "/jobs"
    assert sanitize_dimension_value("route", "/companies/paystack") == "/companies"
    assert sanitize_dimension_value("route", "/roles/backend-engineer") == "/roles"
    assert sanitize_dimension_value("route", "/app?q=secret-query") == "/app"
    assert sanitize_dimension_value("referrer", "https://www.google.com/search?q=jobs") == "google.com"
    assert sanitize_dimension_value("referrer", "http://localhost:5173/app") == "direct"
    assert sanitize_dimension_value("referrer", "") == "direct"
    assert sanitize_dimension_value("country", "ng") == "NG"
    assert sanitize_dimension_value("visitor_country", "XX") is None
    assert sanitize_dimension_value("raw_query", "backend engineer") is None
    assert sanitize_dimension_value("category", "invalid value with spaces!") is None
    assert sanitize_dimension_value("has_query", "true") == "1"
    assert sanitize_dimension_value("apply_kind", "direct") == "direct"
    assert sanitize_dimension_value("apply_kind", "javascript") == "other"

    assert compute_delta_pct(120, 100) == 20.0
    assert compute_delta_pct(50, 100) == -50.0
    assert compute_delta_pct(10, 0) is None


def test_analytics_event_validation_and_admin_auth() -> None:
    r_bad = client.post(
        "/api/analytics/event",
        json={"event": "not_a_real_event", "dimensions": {}},
    )
    assert r_bad.status_code == 422

    r_growth = client.get("/api/admin/growth?days=30")
    assert r_growth.status_code == 401

    r_csv = client.get("/api/admin/growth/subscribers.csv")
    assert r_csv.status_code == 401


def test_growth_dashboard_rollups_csv_neutralization_and_retention(clean_pg: str) -> None:
    now = time.time()
    prev_day = now - 35 * 86400.0
    old_rollup = now - 400 * 86400.0

    with managed_postgres_connection(clean_pg) as conn:
        record_analytics_event(
            conn,
            "page_view",
            {"route": "/jobs/gh-123", "referrer": "https://www.google.com/search", "visitor_country": "NG"},
            now=now,
        )
        record_analytics_event(
            conn,
            "page_view",
            {"route": "/jobs/gh-456", "referrer": "https://google.com/", "visitor_country": "NG"},
            now=now,
        )
        record_analytics_event(conn, "search_submitted", {"has_query": "1", "country": "NG"}, now=now)
        record_analytics_event(conn, "search_zero_results", {"has_query": "1", "country": "NG"}, now=now)
        record_analytics_event(conn, "job_opened", {"provider": "greenhouse", "category": "engineering"}, now=now)
        record_analytics_event(conn, "apply_clicked", {"provider": "greenhouse", "category": "engineering"}, now=now)
        record_analytics_event(conn, "country_selected", {"country": "NG", "surface": "app"}, now=now)
        record_analytics_event(conn, "page_view", {"route": "/"}, now=prev_day)
        record_analytics_event(conn, "page_view", {"route": "/old"}, now=old_rollup)

        data = query_growth_dashboard(conn, days=30, now=now)
        assert data["window_days"] == 30
        assert len(data["timeseries"]) == 30
        assert data["kpis"]["page_views"]["current"] == 2
        assert data["kpis"]["page_views"]["previous"] == 1
        assert data["kpis"]["page_views"]["delta_pct"] == 100.0
        assert data["kpis"]["searches"]["current"] == 1
        assert data["kpis"]["apply_clicks"]["current"] == 1
        assert data["kpis"]["apply_ctr_pct"] == 100.0
        assert data["kpis"]["zero_result_rate_pct"] == 100.0
        assert data["breakdowns"]["top_routes"][0]["label"] == "/jobs"
        assert data["breakdowns"]["top_routes"][0]["count"] == 2
        assert data["breakdowns"]["top_referrers"][0]["label"] == "google.com"
        assert data["breakdowns"]["top_visitor_countries"][0]["label"] == "NG"

        # Prune >365d rows via neon retention (1 total row + 1 route dimension row)
        pruned = prune_neon_storage(conn, now=now)
        assert pruned["pruned_analytics_rows"] == 2
        assert prune_analytics_events(conn, keep_days=365, now=now) == 0

        today_rows = conn.execute(
            "SELECT count FROM analytics_daily_events WHERE day = ? AND event_name = 'page_view' AND dim_key = 'route' AND dim_value = '/jobs'",
            (datetime.fromtimestamp(now, tz=timezone.utc).date(),),
        ).fetchone()
        assert today_rows is not None and int(today_rows[0]) == 2
        old_rows = conn.execute(
            "SELECT COUNT(*) FROM analytics_daily_events WHERE day < ?",
            (datetime.fromtimestamp(now, tz=timezone.utc).date() - timedelta(days=365),),
        ).fetchone()
        assert int(old_rows[0]) == 0

    save_subscription("=evil@example.com", "+SUM(1,2)", consent=True, database_url=clean_pg)
    _login_admin()
    r_bad_days = client.get("/api/admin/growth?days=14")
    assert r_bad_days.status_code == 422

    r_growth = client.get("/api/admin/growth?days=30")
    assert r_growth.status_code == 200
    assert r_growth.headers.get("cache-control") == "private, no-store"
    assert r_growth.json()["kpis"]["total_subscribers"] == 1

    r_csv = client.get("/api/admin/growth/subscribers.csv")
    assert r_csv.status_code == 200
    assert "'=evil@example.com" in r_csv.text
    assert "'+SUM(1,2)" in r_csv.text
    client.post("/api/admin/logout")
