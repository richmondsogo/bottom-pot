"""Regression tests for Workstream 5: production error handling without leaking secrets."""

from __future__ import annotations

import json
import sqlite3

from fastapi.testclient import TestClient

from src.api.main import app, limiter


def test_unhandled_router_exception_returns_safe_500_without_secrets(monkeypatch):
    """Unhandled runtime errors return sanitized 500 JSON without leaking DSNs or tracebacks."""
    monkeypatch.setattr(limiter, "enabled", False)

    def explode(*args, **kwargs):
        raise sqlite3.OperationalError(
            "connection failed postgresql://user:secret_pw@ep-prod.neon.tech/neondb"
        )

    monkeypatch.setattr("src.api.main.evaluate_eligibility_for_country", explode)

    with TestClient(app, raise_server_exceptions=False) as client:
        res = client.post(
            "/api/eligibility/evaluate",
            json={
                "applicant_country": "NG",
                "jobs": [
                    {
                        "id": "job-1",
                        "provider": "greenhouse",
                        "work_model": "remote",
                        "location": "Remote",
                    }
                ],
            },
        )
        assert res.status_code == 500
        body = res.json()
        text = res.text.lower()
        assert body["code"] == "INTERNAL_ERROR"
        assert "secret_pw" not in text
        assert "postgresql://" not in text
        assert "traceback" not in text
        assert "operationalerror" not in text


def test_search_stream_database_failure_emits_safe_error_event_without_dsn(monkeypatch):
    """If the search generator raises unexpectedly, client gets sanitized SSE ErrorEvent cleanly."""
    monkeypatch.setattr(limiter, "enabled", False)

    async def crashing_search(*args, **kwargs):
        if False:
            yield None
        raise RuntimeError(
            "DB down: postgresql://neondb_owner:secret_token@db.neon.tech/bottompot?sslmode=require"
        )

    monkeypatch.setattr("src.api.main.orchestrator.run", crashing_search)

    with TestClient(app) as client:
        res = client.get(
            "/search",
            params={"q": "Product Designer"},
            headers={"Accept": "text/event-stream"},
        )
        assert res.status_code == 200
        body_lower = res.text.lower()
        assert "secret_token" not in body_lower
        assert "postgresql://" not in body_lower
        assert "traceback" not in body_lower
        assert "event: error" in body_lower


def test_subscribe_storage_failure_returns_safe_503_without_leaking_email_or_path(monkeypatch):
    monkeypatch.setattr(limiter, "enabled", False)

    def fail_save(*args, **kwargs):
        raise OSError("Permission denied: C:\\secret\\prod\\subscriptions.csv")

    monkeypatch.setattr("src.api.main.save_subscription", fail_save)

    with TestClient(app, raise_server_exceptions=False) as client:
        res = client.post(
            "/subscribe",
            json={
                "email": "applicant@example.com",
                "search_query": "Product Designer",
                "consent": True,
            },
        )
        assert res.status_code in (500, 503)
        body = res.json()
        assert "detail" in body
        assert "applicant@example.com" not in res.text
        assert "permission denied" not in res.text.lower()
        assert "c:\\secret" not in res.text.lower()


def test_rate_limit_response_returns_clean_json_and_retry_after():
    from slowapi.errors import RateLimitExceeded
    from starlette.requests import Request

    from src.api.main import _safe_rate_limit_handler

    scope = {"type": "http", "method": "GET", "path": "/search", "headers": []}
    request = Request(scope)

    class _DummyLimit:
        error_message = "20 per 1 hour"
        limit = "20/hour"

    exc = RateLimitExceeded(_DummyLimit())
    response = _safe_rate_limit_handler(request, exc)
    assert response.status_code == 429
    assert "Retry-After" in response.headers
    payload = json.loads(response.body.decode("utf-8"))
    assert "Too many" in payload["detail"]
    assert payload["code"] == "RATE_LIMITED"
