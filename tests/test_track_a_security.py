"""Track A security hardening & regression tests."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request as StarletteRequest

from src.api import main as api_main
from src.api.auth import create_session_token
from src.api.crawler_seo import resolve_site_origin
from src.api.rate_limit import _get_client_ip
from src.api.seo_pages import render_leaf_job_html, render_leaf_job_markdown
from src.core.exceptions import ResponseTooLargeError
from src.core.models import JobListing
from src.core.settings import settings
from src.extraction.extraction_outcome import sanitize_error_text
from src.monitoring.observability_digest import _is_valid_discord_webhook_url
from src.safety.url_safety import UnsafeRedirectError, fetch_public_https_bytes, safe_http_url
from src.storage.company_board_registry import CompanyBoardRegistry
from src.storage.job_reports_store import resolve_job_report, submit_job_report

client = TestClient(api_main.app)


def _admin_cookies(monkeypatch) -> dict[str, str]:
    secret = "track-a-admin-session-secret-0123456789"
    monkeypatch.setattr(settings, "admin_password", "track-a-pw")
    monkeypatch.setattr(settings, "admin_session_secret", secret)
    return {settings.admin_cookie_name: create_session_token()}


def _sample_job(**overrides) -> JobListing:
    base = dict(
        id="greenhouse:acme:999",
        provider="greenhouse",
        data_source="api",
        title="Backend Engineer",
        company="Acme",
        company_slug="acme",
        company_domain="acme.example",
        location="Remote",
        work_model="remote",
        description="Build reliable services for global users. " * 6,
        requirements="Python and PostgreSQL",
        posted_at=datetime.now(timezone.utc) - timedelta(days=1),
        scraped_at=datetime.now(timezone.utc),
        apply_url="https://boards.greenhouse.io/acme/jobs/999",
        source_url="https://boards.greenhouse.io/acme/jobs/999",
        query_used="backend",
        ats_source="greenhouse",
    )
    base.update(overrides)
    return JobListing(**base)


def test_fetch_public_https_bytes_blocks_http_downgrade_private_redirect_and_oversized():
    async def _run():
        # 1. Initial http:// rejected
        transport = httpx.MockTransport(lambda req: httpx.Response(200, content=b"ok"))
        async with httpx.AsyncClient(transport=transport) as c:
            with pytest.raises(UnsafeRedirectError):
                await fetch_public_https_bytes(c, "http://example.com/feed.xml")

        # 2. Redirect to loopback / metadata IP rejected
        def redir_private(req: httpx.Request) -> httpx.Response:
            return httpx.Response(302, headers={"location": "https://127.0.0.1/internal"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(redir_private)) as c:
            with pytest.raises(UnsafeRedirectError):
                await fetch_public_https_bytes(c, "https://example.com/feed.xml")

        # 3. Redirect downgrade to http:// rejected
        def redir_http(req: httpx.Request) -> httpx.Response:
            return httpx.Response(301, headers={"location": "http://example.com/feed.xml"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(redir_http)) as c:
            with pytest.raises(UnsafeRedirectError):
                await fetch_public_https_bytes(c, "https://example.com/feed.xml")

        # 4. Oversized payload raises ResponseTooLargeError
        big_transport = httpx.MockTransport(lambda req: httpx.Response(200, content=b"x" * 2048))
        async with httpx.AsyncClient(transport=big_transport) as c:
            with pytest.raises(ResponseTooLargeError):
                await fetch_public_https_bytes(c, "https://example.com/big", max_bytes=1024)

    asyncio.run(_run())


def test_safe_http_url_and_ssr_leaf_strip_javascript_and_escape_jsonld():
    assert safe_http_url("https://boards.greenhouse.io/acme/1") == "https://boards.greenhouse.io/acme/1"
    assert safe_http_url("javascript:alert(1)") is None
    assert safe_http_url("data:text/html,<script>alert(1)</script>") is None
    assert safe_http_url("https://user:pass@example.com/job") is None

    evil_job = _sample_job(
        title='Engineer </script><script>alert("xss")</script>',
        apply_url="javascript:alert(1)",
        source_url="javascript:alert(2)",
    )
    template = '<!doctype html><html><head><title>App</title></head><body><div id="root"></div></body></html>'
    html_out = render_leaf_job_html(
        evil_job, template_html=template, site_origin="https://bottompot.test", is_expired=False
    )
    assert "javascript:alert" not in html_out.lower()
    assert '</script><script>alert("xss")' not in html_out
    assert "\\u003c/script\\u003e" in html_out

    md_active = render_leaf_job_markdown(evil_job, site_origin="https://bottompot.test", is_expired=False)
    assert "javascript:alert" not in md_active.lower()

    valid_job = _sample_job()
    md_expired = render_leaf_job_markdown(valid_job, site_origin="https://bottompot.test", is_expired=True)
    assert "Apply URL:" not in md_expired


def test_resolve_site_origin_rejects_untrusted_forwarded_host_and_takedown_escapes(monkeypatch):
    monkeypatch.setattr(settings, "trust_proxy_headers", False)
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("SITE_URL", raising=False)
    monkeypatch.delenv("VITE_SITE_URL", raising=False)
    monkeypatch.delenv("VERCEL_PROJECT_PRODUCTION_URL", raising=False)

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/takedown",
        "headers": [
            (b"host", b'evil.com"><script>alert(1)</script>'),
            (b"x-forwarded-host", b"spoofed.attacker.test"),
            (b"x-forwarded-proto", b"javascript"),
        ],
    }
    req = StarletteRequest(scope)
    origin = resolve_site_origin(req)
    assert "<script>" not in origin
    assert "spoofed.attacker.test" not in origin
    assert origin.startswith("https://")

    res = client.get(
        "/takedown",
        headers={
            "host": 'bad"><script>alert(1)</script>',
            "x-forwarded-host": 'evil"><img src=x onerror=alert(1)>',
        },
    )
    assert res.status_code == 200
    assert "<script>alert(1)</script>" not in res.text
    assert "onerror=alert(1)" not in res.text


def test_indexnow_txt_route_rejects_traversal_and_unsafe_keys(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(settings, "indexnow_key", "valid-indexnow-key-123456")
    # Valid key returns 200
    ok = client.get("/valid-indexnow-key-123456.txt")
    assert ok.status_code == 200
    assert ok.text.strip() == "valid-indexnow-key-123456"

    # Backslash/path-traversal attempts rejected with 404
    for bad_path in (
        "/..%5c..%5c.env.txt",
        "/foo%5cbar.txt",
        "/..%2fsecrets.txt",
        "/invalid!key$.txt",
    ):
        resp = client.get(bad_path)
        assert resp.status_code == 404


def test_sanitize_error_text_redacts_postgres_dsn_bearer_and_google_key():
    fake_dsn = "postgres" + "ql://admin_user:Sup3rS3cretPass@ep-123.neon.tech:5432/neondb?sslmode=require"
    fake_bearer = "Bearer " + "eyJhbGciOiJIUzI1NiJ9.secretpayload.signature123"
    fake_google = "AIza" + "SyA1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6Q"
    raw = f"db connect failed: {fake_dsn} auth={fake_bearer} key={fake_google} password=myrealpw"
    cleaned = sanitize_error_text(raw)
    assert "Sup3rS3cretPass" not in cleaned
    assert "admin_user" not in cleaned
    assert "secretpayload" not in cleaned
    assert fake_google not in cleaned
    assert "myrealpw" not in cleaned
    assert "sslmode=require" not in cleaned


def test_get_client_ip_resists_client_prepended_xff_spoofing(monkeypatch):
    monkeypatch.setattr(settings, "trust_proxy_headers", True)
    monkeypatch.delenv("VERCEL", raising=False)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/health",
        "client": ("10.0.0.5", 43210),
        "headers": [
            (b"x-forwarded-for", b"203.0.113.99, 198.51.100.7, 10.0.0.5"),
        ],
    }
    req = StarletteRequest(scope)
    assert _get_client_ip(req) == "198.51.100.7"


def test_job_reports_do_not_reopen_dismissed_report(tmp_path: Path):
    registry = CompanyBoardRegistry(db_path=str(tmp_path / "reports.sqlite"))
    job = _sample_job(id="greenhouse:acme:rep1")
    assert registry.upsert_monitored_job(job)

    with registry._get_connection() as conn:
        first = submit_job_report(conn, job_id=job.id, reason="expired", reporter_id="198.51.100.1")
        assert first["report_count"] == 1
        resolved = resolve_job_report(conn, job_id=job.id, action="dismiss")
        assert resolved["report_status"] == "dismissed"

        # Same reporter cannot re-open a dismissed report
        repeat = submit_job_report(conn, job_id=job.id, reason="scam", reporter_id="198.51.100.1")
        assert repeat["report_count"] == 0
        row = conn.execute(
            "SELECT status FROM job_reports WHERE job_id = ?",
            (job.id,),
        ).fetchone()
        assert row is not None and row[0] == "dismissed"


def test_subscribe_requires_explicit_consent(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(settings, "subscriptions_file", str(tmp_path / "subs.csv"))
    res = client.post(
        "/subscribe",
        json={"email": "noconsent@example.com", "search_query": "python"},
    )
    assert res.status_code == 422


def test_admin_csrf_origin_validation_model_regex_and_push_index_host_lock(monkeypatch, tmp_path: Path):
    registry = CompanyBoardRegistry(db_path=str(tmp_path / "admin_sec.sqlite"))
    monkeypatch.setattr(api_main, "board_registry", registry)
    monkeypatch.setenv("SITE_URL", "https://bottompot.com")
    cookies = _admin_cookies(monkeypatch)

    # 1. Cross-origin admin mutation rejected with 403
    csrf_res = client.patch(
        "/api/admin/config",
        json={"enforce_hard_publish_gate": True},
        cookies=cookies,
        headers={"Origin": "https://evil.attacker.example"},
    )
    assert csrf_res.status_code == 403

    # 2. Invalid gemini_model rejected with 422
    bad_model = client.patch(
        "/api/admin/config",
        json={"gemini_model": "../../etc/passwd?key=1"},
        cookies=cookies,
    )
    assert bad_model.status_code == 422

    # 3. Off-origin push-index URL rejected with 422
    bad_index = client.post(
        "/api/admin/actions/push-index",
        json={"url": "https://evil.attacker.example/jobs/123", "action": "URL_UPDATED"},
        cookies=cookies,
    )
    assert bad_index.status_code == 422

    # 4. Discord webhook allowlist rejects arbitrary non-Discord hosts
    assert _is_valid_discord_webhook_url("https://discord.com/api/webhooks/123456789012345678/abcdef")
    assert not _is_valid_discord_webhook_url("https://evil.example/api/webhooks/123/abc")
    assert not _is_valid_discord_webhook_url("http://discord.com/api/webhooks/123/abc")
