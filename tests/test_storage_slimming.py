"""Tests for slimming Neon/SQLite storage bloat in monitored_jobs and url_cache."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from src.core.models import (
    CanonicalJobField,
    ExtractionMethod,
    FieldEvidence,
    JobEligibility,
    JobListing,
)
from src.storage.company_board_registry import CompanyBoardRegistry


def _rich_job(
    job_id: str = "greenhouse:acme:101",
    title: str = "Staff Backend Engineer",
    description: str = "Build distributed Python and PostgreSQL services. " * 20,
    requirements: str = "5+ years Python, PostgreSQL, distributed systems.",
    scraped_at: datetime | None = None,
) -> JobListing:
    ts = scraped_at or datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
    return JobListing(
        id=job_id,
        provider="greenhouse",
        ats_source="greenhouse",
        data_source="api",
        title=title,
        company="Acme Corp",
        company_slug="acme",
        company_logo_url="https://acme.example/logo.png",
        company_logo_source="board_api",
        company_logo_verified=True,
        location="Remote - Europe",
        is_remote=True,
        work_model="remote",
        employment_type="full_time",
        salary="$160,000 - $190,000",
        description=description,
        description_ok=True,
        requirements=requirements,
        extraction_confidence=0.94,
        field_evidence=[
            FieldEvidence(
                field=CanonicalJobField.TITLE,
                method=ExtractionMethod.ATS_API,
                confidence=0.98,
                raw_value="Staff Backend Engineer",
            ),
            FieldEvidence(
                field=CanonicalJobField.LOCATION,
                method=ExtractionMethod.ATS_API,
                confidence=0.92,
                raw_value="Remote - Europe",
            ),
        ],
        eligibility=JobEligibility(
            scope="region_restricted",
            allowed_regions=["EU"],
            confidence=0.9,
        ),
        posted_at=datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc),
        scraped_at=ts,
        apply_url="https://boards.greenhouse.io/acme/jobs/101",
        source_url="https://boards.greenhouse.io/acme/jobs/101",
        query_used="backend engineer",
    )


def test_monitored_job_stores_slim_canonical_json_and_null_source_evidence(tmp_path: Path):
    reg = CompanyBoardRegistry(db_path=str(tmp_path / "slim.sqlite"))
    board = reg.register_candidate(
        company_name="Acme Corp",
        ats_provider="greenhouse",
        board_token="acme",
    )
    assert board is not None

    job = _rich_job()
    assert reg.upsert_monitored_jobs_batch([job], board_id=board.id) == 1

    with reg._get_connection() as conn:
        row = conn.execute(
            "SELECT canonical_json, source_evidence, description, requirements "
            "FROM monitored_jobs WHERE job_id = ?",
            (job.id,),
        ).fetchone()

    assert row is not None
    raw_json, source_evidence, desc_col, req_col = row
    assert source_evidence is None
    assert desc_col == job.description
    assert req_col == job.requirements

    parsed = json.loads(raw_json)
    assert "description" not in parsed
    assert "requirements" not in parsed
    assert "field_evidence" not in parsed
    assert "scraped_at" not in parsed

    # Round-trip via all three registry read paths restores full JobListing
    by_id = reg.get_monitored_job(job.id)
    by_board = reg.get_monitored_jobs_for_board(board.id)
    by_search = reg.search_monitored_jobs("Staff Backend Engineer")

    assert by_id is not None
    assert job.id in by_board
    assert len(by_search) == 1

    for loaded in (by_id, by_board[job.id][0], by_search[0]):
        assert loaded.id == job.id
        assert loaded.title == job.title
        assert loaded.company == job.company
        assert loaded.description == job.description
        assert loaded.requirements == job.requirements
        assert loaded.salary == job.salary
        assert loaded.company_logo_verified is True
        assert loaded.company_logo_url == job.company_logo_url
        assert loaded.eligibility is not None
        assert loaded.eligibility.allowed_regions == ["EU"]
        assert loaded.extraction_confidence == job.extraction_confidence
        assert loaded.field_evidence is None
        assert loaded.scraped_at.tzinfo is not None


def test_legacy_full_canonical_json_rows_still_deserialize(tmp_path: Path):
    reg = CompanyBoardRegistry(db_path=str(tmp_path / "legacy.sqlite"))
    job = _rich_job(job_id="greenhouse:acme:legacy-1", title="Legacy Platform Engineer")
    full_legacy_json = job.model_dump_json()

    with reg._get_connection() as conn:
        conn.execute(
            """
            INSERT INTO monitored_jobs (
                job_id, ats_provider, company_slug, company_name, title,
                description, requirements, first_discovered_at, last_checked_at,
                source_url, status, canonical_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)
            """,
            (
                job.id,
                "greenhouse",
                "acme",
                "Acme Corp",
                job.title,
                None,
                None,
                1700000000.0,
                1700000000.0,
                job.source_url,
                full_legacy_json,
            ),
        )
        conn.commit()

    loaded = reg.get_monitored_job(job.id)
    assert loaded is not None
    assert loaded.description == job.description
    assert loaded.requirements == job.requirements


def test_unchanged_monitored_job_skips_full_upsert_and_store_version_bump(tmp_path: Path):
    from contextlib import contextmanager

    reg = CompanyBoardRegistry(db_path=str(tmp_path / "noop.sqlite"))
    board = reg.register_candidate(company_name="Acme Corp", ats_provider="greenhouse", board_token="acme")
    assert board is not None

    j1 = _rich_job(job_id="greenhouse:acme:1", title="Backend Engineer")
    j2 = _rich_job(job_id="greenhouse:acme:2", title="Data Engineer")
    assert reg.upsert_monitored_jobs_batch([j1, j2], board_id=board.id) == 2
    v_after_insert = reg.get_monitored_store_version()

    # Re-poll 2 hours later with newer scraped_at but identical job content
    later = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
    j1_same = _rich_job(job_id="greenhouse:acme:1", title="Backend Engineer", scraped_at=later)
    j2_same = _rich_job(job_id="greenhouse:acme:2", title="Data Engineer", scraped_at=later)

    recorded_sqls: list[tuple[str, int]] = []
    orig_get_conn = reg._get_connection

    @contextmanager
    def _spy_conn(*args, **kwargs):
        with orig_get_conn(*args, **kwargs) as real_conn:
            class _Spy:
                def __getattr__(self, name):
                    return getattr(real_conn, name)

                def execute(self, sql, params=()):
                    recorded_sqls.append((" ".join(sql.split()), 1))
                    return real_conn.execute(sql, params)

                def executemany(self, sql, seq):
                    rows = list(seq)
                    recorded_sqls.append((" ".join(sql.split()), len(rows)))
                    return real_conn.executemany(sql, rows)

            yield _Spy()

    reg._get_connection = _spy_conn  # type: ignore[method-assign]
    assert reg.upsert_monitored_jobs_batch([j1_same, j2_same], board_id=board.id) == 2

    # Zero full INSERT/ON CONFLICT rewrites and zero store_version bumps on unchanged jobs
    assert not any("INSERT INTO monitored_jobs" in s for s, _ in recorded_sqls)
    assert any("UPDATE monitored_jobs SET last_checked_at" in s for s, _ in recorded_sqls)
    assert reg.get_monitored_store_version() == v_after_insert


def test_unchanged_preserved_job_executes_zero_writes(tmp_path: Path):
    from contextlib import contextmanager

    reg = CompanyBoardRegistry(db_path=str(tmp_path / "noop_preserve.sqlite"))
    board = reg.register_candidate(company_name="Acme Corp", ats_provider="greenhouse", board_token="acme")
    assert board is not None

    j1 = _rich_job(job_id="greenhouse:acme:10", title="Backend Engineer")
    assert reg.upsert_monitored_jobs_batch([j1], board_id=board.id) == 1

    writes: list[str] = []
    orig_get_conn = reg._get_connection

    @contextmanager
    def _spy_conn(*args, **kwargs):
        with orig_get_conn(*args, **kwargs) as real_conn:
            class _Spy:
                def __getattr__(self, name):
                    return getattr(real_conn, name)

                def execute(self, sql, params=()):
                    norm = " ".join(sql.split())
                    if norm.upper().startswith(("INSERT", "UPDATE", "DELETE")):
                        writes.append(norm)
                    return real_conn.execute(sql, params)

                def executemany(self, sql, seq):
                    rows = list(seq)
                    if rows:
                        writes.append(" ".join(sql.split()))
                    return real_conn.executemany(sql, rows)

            yield _Spy()

    reg._get_connection = _spy_conn  # type: ignore[method-assign]
    assert reg.upsert_monitored_jobs_batch([j1], board_id=board.id, refreshed_job_ids=set()) == 1
    assert writes == []


def test_changed_and_reactivated_jobs_still_trigger_full_upsert(tmp_path: Path):
    from contextlib import contextmanager

    reg = CompanyBoardRegistry(db_path=str(tmp_path / "partial_change.sqlite"))
    board = reg.register_candidate(company_name="Acme Corp", ats_provider="greenhouse", board_token="acme")
    assert board is not None

    j1 = _rich_job(job_id="greenhouse:acme:21", title="Unchanged Role")
    j2 = _rich_job(job_id="greenhouse:acme:22", title="Old Role Title")
    j3 = _rich_job(job_id="greenhouse:acme:23", title="Closed Role")
    assert reg.upsert_monitored_jobs_batch([j1, j2, j3], board_id=board.id) == 3

    with reg._get_connection() as conn:
        conn.execute("UPDATE monitored_jobs SET status = 'closed', missing_confirmation_count = 2 WHERE job_id = ?", (j3.id,))
        conn.commit()

    v_before = reg.get_monitored_store_version()
    j2_updated = _rich_job(job_id="greenhouse:acme:22", title="New Role Title")
    j4_new = _rich_job(job_id="greenhouse:acme:24", title="Brand New Role")

    full_upsert_row_counts: list[int] = []
    orig_get_conn = reg._get_connection

    @contextmanager
    def _spy_conn(*args, **kwargs):
        with orig_get_conn(*args, **kwargs) as real_conn:
            class _Spy:
                def __getattr__(self, name):
                    return getattr(real_conn, name)

                def executemany(self, sql, seq):
                    rows = list(seq)
                    if "INSERT INTO monitored_jobs" in sql:
                        full_upsert_row_counts.append(len(rows))
                    return real_conn.executemany(sql, rows)

            yield _Spy()

    reg._get_connection = _spy_conn  # type: ignore[method-assign]
    assert reg.upsert_monitored_jobs_batch([j1, j2_updated, j3, j4_new], board_id=board.id) == 4
    reg._get_connection = orig_get_conn  # type: ignore[method-assign]

    # Only j2_updated, j3 (reactivated), and j4_new should be full-upserted (3 rows, NOT j1)
    assert sum(full_upsert_row_counts) == 3
    assert reg.get_monitored_store_version() == v_before + 1
    assert reg.get_monitored_job(j2.id).title == "New Role Title"  # type: ignore[union-attr]
    assert reg.get_monitored_job(j4_new.id) is not None
    with reg._get_connection() as conn:
        st, mc = conn.execute(
            "SELECT status, missing_confirmation_count FROM monitored_jobs WHERE job_id = ?",
            (j3.id,),
        ).fetchone()
    assert (st, mc) == ("active", 0)


def test_url_cache_omits_field_evidence_and_prunes_expired_rows(tmp_path: Path):
    import time

    from src.storage.cache_store import CacheStore

    cache = CacheStore(db_path=str(tmp_path / "url_cache_slim.sqlite"))
    job = _rich_job()
    cache.set_url_cache(job.source_url, job, ttl_hours=24)

    with cache._get_connection() as conn:
        raw = conn.execute("SELECT listing_json FROM url_cache WHERE url = ?", (job.source_url,)).fetchone()[0]
    parsed = json.loads(raw)
    assert "field_evidence" not in parsed

    loaded = cache.get_url_cache(job.source_url)
    assert loaded is not None
    assert loaded.title == job.title
    assert loaded.description == job.description
    assert loaded.field_evidence is None

    # Seed two expired rows alongside the live row
    past = time.time() - 120.0
    with cache._get_connection() as conn:
        conn.execute(
            "INSERT INTO url_cache (url, listing_json, created_at, expires_at) VALUES (?, ?, ?, ?)",
            ("https://expired.example/1", raw, past - 3600, past),
        )
        conn.execute(
            "INSERT INTO url_cache (url, listing_json, created_at, expires_at) VALUES (?, ?, ?, ?)",
            ("https://expired.example/2", raw, past - 3600, past),
        )
        conn.commit()

    deleted = cache.prune_expired_url_cache()
    assert deleted == 2

    with cache._get_connection() as conn:
        remaining = [r[0] for r in conn.execute("SELECT url FROM url_cache").fetchall()]
    assert remaining == [job.source_url]


def test_board_monitor_does_not_mirror_monitored_jobs_into_url_cache_and_prunes_expired(tmp_path: Path):
    import asyncio
    import time

    import httpx

    from src.monitoring.board_monitor import BoardMonitor
    from src.storage.cache_store import CacheStore

    db_file = str(tmp_path / "monitor_no_mirror.sqlite")
    reg = CompanyBoardRegistry(db_path=db_file)
    cache = CacheStore(db_path=db_file)
    monitor = BoardMonitor(registry=reg, cache=cache)

    board = reg.register_candidate(company_name="Acme Corp", ats_provider="greenhouse", board_token="acme")
    assert board is not None

    # Seed one expired and one live unrelated url_cache row
    live_job = _rich_job(job_id="serper:other:1", title="Live Cached Job")
    live_url = "https://other.example/jobs/1"
    cache.set_url_cache(live_url, live_job, ttl_hours=24)
    past = time.time() - 300.0
    with cache._get_connection() as conn:
        conn.execute(
            "INSERT INTO url_cache (url, listing_json, created_at, expires_at) VALUES (?, ?, ?, ?)",
            ("https://expired.example/old", "{}", past - 3600, past),
        )
        conn.commit()

    gh_payload = {
        "jobs": [
            {
                "id": 555,
                "title": "Platform Engineer",
                "absolute_url": "https://boards.greenhouse.io/acme/jobs/555",
                "location": {"name": "Remote"},
                "updated_at": "2026-12-01T10:00:00Z",
                "content": "<p>Build fast systems in Python and Go.</p>",
            }
        ]
    }

    async def _run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json=gh_payload))
        ) as client:
            return await monitor.poll_due_boards(max_boards=5, client=client, cache_store=cache)

    polled = asyncio.run(_run())
    assert len(polled) == 1
    assert reg.get_monitored_job(polled[0].id) is not None
    # Monitored job must NOT be mirrored into url_cache
    assert cache.get_url_cache(polled[0].source_url) is None

    # Expired url_cache row must be pruned while live unrelated row stays
    with cache._get_connection() as conn:
        remaining = [r[0] for r in conn.execute("SELECT url FROM url_cache").fetchall()]
    assert remaining == [live_url]


def test_fresh_postgres_ddl_omits_full_body_search_vector():
    from src.storage.registry_schema import ensure_postgres_registry_schema

    executed: list[str] = []

    class _FakeCursor:
        def fetchone(self):
            return (1,)

    class _FakePgConn:
        is_postgres = True

        def execute(self, sql: str, params=()):
            executed.append(" ".join(sql.split()))
            return _FakeCursor()

        def commit(self):
            pass

    ensure_postgres_registry_schema(_FakePgConn(), frozenset({"greenhouse"}))
    joined = "\n".join(executed)
    assert "title_search_vector tsvector GENERATED ALWAYS AS" in joined
    assert "idx_monitored_jobs_title_search_vec" in joined
    assert " search_vector tsvector" not in joined
    assert "idx_monitored_jobs_search_vec" not in joined


def test_migration_002_sql_contains_safe_slimming_and_drop_steps():
    mig_path = (
        Path(__file__).resolve().parent.parent
        / "src"
        / "storage"
        / "migrations"
        / "002_slim_storage_and_drop_full_body_search_vector.sql"
    )
    assert mig_path.is_file(), f"Missing migration file: {mig_path}"
    sql = mig_path.read_text(encoding="utf-8")
    assert "DROP INDEX CONCURRENTLY IF EXISTS idx_monitored_jobs_search_vec" in sql
    assert "ALTER TABLE monitored_jobs DROP COLUMN IF EXISTS search_vector" in sql
    assert "source_evidence = NULL" in sql
    assert "field_evidence" in sql
    assert "DELETE FROM url_cache WHERE expires_at" in sql
    assert "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_url_cache_expires_at" in sql



