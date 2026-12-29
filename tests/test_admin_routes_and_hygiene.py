"""Real PostgreSQL tests for /admin health-summary hygiene metrics, jobs filters, cleanup-hygiene, discover-slugs, and config caps."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient

from src.api.main import app
from src.core.models import JobEligibility, JobListing
from src.core.settings import settings
from src.storage.company_board_registry import CompanyBoardRegistry

client = TestClient(app)


def _login_admin() -> None:
    r = client.post("/api/admin/login", json={"password": "test-admin-password-123"})
    assert r.status_code == 200


def test_admin_hygiene_metrics_filters_cleanup_and_config(clean_pg: str, monkeypatch) -> None:
    _login_admin()
    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    board = reg.register_candidate(company_name="Paystack", ats_provider="greenhouse", board_token="paystack")
    assert board is not None
    now = datetime.now(timezone.utc)
    jobs = [
        JobListing(
            id="gh:paystack:good",
            provider="greenhouse",
            ats_source="greenhouse",
            data_source="api",
            scraped_at=now,
            query_used="board_monitor",
            title="Senior Backend Engineer",
            company="Paystack",
            location="Remote (Worldwide)",
            work_model="remote",
            description="Design and scale distributed payment infrastructure with Python and PostgreSQL across global engineering teams." * 3,
            apply_url="https://boards.greenhouse.io/paystack/jobs/1",
            source_url="https://boards.greenhouse.io/paystack/jobs/1",
            eligibility=JobEligibility(classification="worldwide", global_remote_explicit=True),
        ),
        JobListing(
            id="simplify:stub:1",
            provider="simplifyjobs",
            ats_source="simplifyjobs",
            data_source="api",
            scraped_at=now,
            query_used="simplify",
            title="Software Engineer Intern",
            company="StubCo",
            location="US",
            description="Sponsorship metadata: Other",
            apply_url="https://example.com/job/stub",
            source_url="https://example.com/job/stub",
        ),
        JobListing(
            id="myjobmag:leaked:1",
            provider="myjobmag",
            ats_source="myjobmag",
            data_source="scrape",
            scraped_at=now,
            query_used="rss",
            title="Projects Manager, Power",
            company="HRleverage Africa",
            location="Lagos, Nigeria",
            description="Login\nSignup\nAbia\nAbuja\nAdamawa\nAkwa Ibom\nAbout the Role\nManage regional electrical distribution infrastructure projects across Nigeria safely and on budget with vendor oversight.",
            apply_url="https://www.myjobmag.com/job/1",
            source_url="https://www.myjobmag.com/job/1",
        ),
        JobListing(
            id="gh:restricted:1",
            provider="greenhouse",
            ats_source="greenhouse",
            data_source="api",
            scraped_at=now,
            query_used="board_monitor",
            title="US Compliance Manager",
            company="AcmeUS",
            location="Austin, TX",
            work_model="onsite",
            description="Oversee domestic regulatory compliance programs and internal audits across US offices with cross-functional legal partners." * 3,
            apply_url="https://boards.greenhouse.io/acmeus/jobs/2",
            source_url="https://boards.greenhouse.io/acmeus/jobs/2",
            eligibility=JobEligibility(classification="onsite_or_hybrid_local"),
        ),
    ]
    reg.upsert_monitored_jobs_batch(jobs, board_id=board.id)
    # Simulate a pre-fix legacy row containing raw MyJobMag chrome (bypassing write-time stripping)
    with reg._get_connection() as conn:
        conn.execute(
            "UPDATE monitored_jobs SET description = ? WHERE job_id = ?",
            (
                "Login\nSignup\nAbia\nAbuja\nAdamawa\nAkwa Ibom\nAbout the Role\n"
                "Manage regional electrical distribution infrastructure projects across Nigeria safely and on budget.",
                "myjobmag:leaked:1",
            ),
        )

    # 1. Health summary returns v3 hygiene metrics
    r_sum = client.get("/api/admin/health-summary")
    assert r_sum.status_code == 200
    summary = r_sum.json()
    for key in (
        "work_model_filled_pct",
        "eligibility_actionable_pct",
        "hollow_shells_count",
        "leaked_chrome_count",
        "avg_row_kb",
        "category_counts",
    ):
        assert key in summary, f"Missing {key} in health-summary"
    assert summary["hollow_shells_count"] >= 1

    # 2. Jobs inspector filters by category & hygiene/eligibility
    r_hollow = client.get("/api/admin/jobs", params={"eligibility": "hollow"})
    assert r_hollow.status_code == 200
    assert any(j["job_id"] == "simplify:stub:1" for j in r_hollow.json()["jobs"])

    r_eng = client.get("/api/admin/jobs", params={"category": "engineering"})
    assert r_eng.status_code == 200
    assert any(j["job_id"] == "gh:paystack:good" for j in r_eng.json()["jobs"])

    r_elig = client.get("/api/admin/jobs", params={"eligibility": "eligible"})
    assert r_elig.status_code == 200
    assert any(j["job_id"] == "gh:paystack:good" for j in r_elig.json()["jobs"])

    r_rest = client.get("/api/admin/jobs", params={"eligibility": "restricted"})
    assert r_rest.status_code == 200
    assert any(j["job_id"] == "gh:restricted:1" for j in r_rest.json()["jobs"])

    r_leaked = client.get("/api/admin/jobs", params={"eligibility": "leaked_chrome"})
    assert r_leaked.status_code == 200
    assert any(j["job_id"] == "myjobmag:leaked:1" for j in r_leaked.json()["jobs"])

    # 3. Cleanup hygiene dry_run=true reports without deleting, dry_run=false cleans
    r_dry = client.post("/api/admin/actions/cleanup-hygiene", params={"dry_run": "true"})
    assert r_dry.status_code == 200
    assert r_dry.json()["dry_run"] is True
    assert r_dry.json()["hollow_shells_found"] >= 1

    r_clean = client.post("/api/admin/actions/cleanup-hygiene", params={"dry_run": "false"})
    assert r_clean.status_code == 200
    assert r_clean.json()["dry_run"] is False

    # 4. Runtime config cap patch
    orig_boards = settings.auto_discovery_max_boards
    orig_db_pct = settings.auto_discovery_max_db_usage_pct
    orig_per_board = settings.per_board_max_active_jobs
    try:
        r_cfg = client.patch(
            "/api/admin/config",
            json={
                "auto_discovery_max_boards": 1800,
                "auto_discovery_max_db_usage_pct": 55.0,
                "per_board_max_active_jobs": 400,
            },
        )
        assert r_cfg.status_code == 200
        cfg = r_cfg.json()
        assert cfg["auto_discovery_max_boards"] == 1800
        assert cfg["auto_discovery_max_db_usage_pct"] == 55.0
        assert cfg["per_board_max_active_jobs"] == 400
    finally:
        monkeypatch.setattr(settings, "auto_discovery_max_boards", orig_boards)
        monkeypatch.setattr(settings, "auto_discovery_max_db_usage_pct", orig_db_pct)
        monkeypatch.setattr(settings, "per_board_max_active_jobs", orig_per_board)

    # 5. Slug discovery endpoint runs cleanly (using monkeypatched empty result to stay offline)
    from src.discovery import slug_indexer

    async def _fake_discover(*_a, **_kw):
        return slug_indexer.SlugDiscoveryResult(candidates_found=0, candidates_probed=0, boards_registered=0)

    monkeypatch.setattr(slug_indexer, "run_slug_discovery", _fake_discover)
    r_slug = client.post("/api/admin/actions/discover-slugs", params={"sources": "harvest"})
    assert r_slug.status_code == 200
    assert r_slug.json()["ok"] is True

    client.post("/api/admin/logout")


def test_pg_pool_drains_multiple_dead_sockets() -> None:
    import psycopg2

    from src.storage.db_conn import _PG_LAST_OK, _acquire_healthy_pg_conn

    class _FakeCursor:
        def __init__(self, alive: bool) -> None:
            self._alive = alive

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, _sql: str) -> None:
            if not self._alive:
                raise psycopg2.OperationalError("server closed the connection unexpectedly")

    class _FakeConn:
        def __init__(self, name: str, *, closed: int = 0, alive: bool = True) -> None:
            self.name = name
            self.closed = closed
            self._alive = alive

        def cursor(self) -> _FakeCursor:
            return _FakeCursor(self._alive)

        def rollback(self) -> None:
            return None

    class _FakePool:
        maxconn = 5

        def __init__(self, conns: list[_FakeConn]) -> None:
            self._conns = list(conns)
            self.returned: list[tuple[str, bool]] = []

        def getconn(self) -> _FakeConn:
            return self._conns.pop(0)

        def putconn(self, conn: _FakeConn, close: bool = False) -> None:
            self.returned.append((conn.name, close))

    dead1 = _FakeConn("dead1", closed=1, alive=False)
    dead2 = _FakeConn("dead2", closed=0, alive=False)
    dead3 = _FakeConn("dead3", closed=0, alive=False)
    good = _FakeConn("good", closed=0, alive=True)
    pool = _FakePool([dead1, dead2, dead3, good])
    try:
        conn = _acquire_healthy_pg_conn(pool)  # type: ignore[arg-type]
        assert conn is good
        assert pool.returned == [("dead1", True), ("dead2", True), ("dead3", True)]
    finally:
        for c in (dead1, dead2, dead3, good):
            _PG_LAST_OK.pop(id(c), None)


def test_cron_health_digest_strict_dead_mans_switch(clean_pg: str) -> None:
    import time

    reg = CompanyBoardRegistry(database_url=clean_pg, _defer_init=True)
    board = reg.register_candidate(company_name="Acme Corp", ats_provider="greenhouse", board_token="acme")
    assert board is not None
    # Simulate stale poll (72h ago) and only 1 active job (< 100 floor)
    reg.record_check_success(board.id, active_job_count=1, interval_seconds=86400)
    with reg._get_connection() as conn:
        conn.execute(
            "UPDATE company_boards SET last_successful_check = ? WHERE id = ?",
            (time.time() - 72 * 3600, board.id),
        )
    now = datetime.now(timezone.utc)
    reg.upsert_monitored_jobs_batch(
        [
            JobListing(
                id="gh:acme:solo",
                provider="greenhouse",
                ats_source="greenhouse",
                data_source="api",
                scraped_at=now,
                query_used="board_monitor",
                title="Backend Engineer",
                company="Acme Corp",
                location="Remote",
                work_model="remote",
                description="Build and maintain distributed API services in Python and PostgreSQL across global teams." * 3,
                apply_url="https://boards.greenhouse.io/acme/jobs/1",
                source_url="https://boards.greenhouse.io/acme/jobs/1",
            )
        ],
        board_id=board.id,
    )

    headers = {"Authorization": f"Bearer {settings.cron_secret}"}
    r_fail = client.post(
        "/api/cron/health-digest?min_active_jobs=100&max_poll_stale_hours=36&strict=1",
        headers=headers,
    )
    assert r_fail.status_code == 503
    body_fail = r_fail.json()
    assert body_fail["ok"] is False
    assert body_fail["healthy"] is False
    assert any("active_jobs_below_floor" in i for i in body_fail["health_issues"])
    assert any("board_monitor_stale" in i for i in body_fail["health_issues"])

    # Refresh poll timestamp and check threshold=1 passes cleanly
    reg.record_check_success(board.id, active_job_count=1, interval_seconds=86400)
    r_ok = client.post(
        "/api/cron/health-digest?min_active_jobs=1&max_poll_stale_hours=36&strict=1",
        headers=headers,
    )
    assert r_ok.status_code == 200
    body_ok = r_ok.json()
    assert body_ok["ok"] is True
    assert body_ok["healthy"] is True
    assert body_ok["health_issues"] == []
