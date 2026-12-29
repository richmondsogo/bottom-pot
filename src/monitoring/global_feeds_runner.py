"""Background Stage 2 (Nigerian RSS) & Stage 4 (Global Inventory) ingestion runner.

Runs directly in GitHub Actions against Neon ``DATABASE_URL`` (no Vercel 300s timeout):
- Stage 2: MyJobMag & HotNigerianJobs background RSS discovery + detail hydration
- Stage 4: SimplifyJobs (Fast Lane), Stapply all.parquet (Bulk Lane), and enabled
  config-driven Generic RSS & Generic Sitemap+JSON-LD feeds
- Persists to ``monitored_jobs``, syncs ``companies`` + ``ghost_detector``, sets
  ``enrichment_job_states``, and prunes expired/stale rows with ``URL_DELETED`` push indexing.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import time
from typing import Any

import httpx
from loguru import logger

from src.core.exceptions import SafetyError
from src.core.models import JobListing
from src.core.settings import settings
from src.discovery.himalayas_connector import (
    HimalayasConnector,
    HimalayasFeedConfig,
    _norm_company_name,
)
from src.discovery.simplify_jobs_connector import SimplifyJobsConfig, SimplifyJobsConnector
from src.discovery.stapply_parquet_connector import StapplyCohortConfig, StapplyParquetConnector
from src.discovery.universal_connectors import (
    GenericRssConnector,
    GenericSitemapJsonLdConnector,
    RssFeedConfig,
    SitemapJsonLdConfig,
)
from src.discovery.universal_feed_configs import (
    GLOBAL_RSS_FEEDS,
    GLOBAL_SITEMAP_FEEDS,
    HIMALAYAS_FEED_CONFIG,
    NIGERIAN_RSS_FEEDS,
    SIMPLIFY_JOBS_CONFIGS,
    STAPPLY_COHORT_CONFIG,
)
from src.extraction.ghost_detector import ensure_repost_table, record_job_repost_fingerprints
from src.extraction.llm_eligibility import canonical_apply_url, content_hash_for_job
from src.storage.companies_store import ensure_companies_table, upsert_companies_from_jobs
from src.storage.company_board_registry import CompanyBoardRegistry
from src.storage.db_conn import DB_ERRORS
from src.storage.eligibility_state_machine import (
    classify_priority_tier,
    ensure_state_tables,
    transition_job_state,
)


def _load_existing_urls_and_hashes(registry: CompanyBoardRegistry) -> tuple[set[str], set[str]]:
    urls: set[str] = set()
    hashes: set[str] = set()
    with registry._get_connection() as conn:
        for (raw_url,) in conn.execute(
            "SELECT source_url FROM monitored_jobs "
            "WHERE source_url IS NOT NULL AND source_url NOT ILIKE '%himalayas.app%'"
        ).fetchall():
            if raw_url:
                urls.add(str(raw_url))
                urls.add(canonical_apply_url(str(raw_url)))
        try:
            conn.execute("SAVEPOINT gfr_llm_cache_read")
            for (h,) in conn.execute("SELECT fingerprint FROM eligibility_llm_cache").fetchall():
                if h:
                    hashes.add(str(h))
            conn.execute("RELEASE SAVEPOINT gfr_llm_cache_read")
        except SafetyError:
            raise
        except DB_ERRORS:
            try:
                conn.execute("ROLLBACK TO SAVEPOINT gfr_llm_cache_read")
                conn.execute("RELEASE SAVEPOINT gfr_llm_cache_read")
            except SafetyError:
                raise
            except DB_ERRORS:
                pass
    return urls, hashes


def persist_ingested_jobs(
    registry: CompanyBoardRegistry,
    jobs: list[JobListing],
    *,
    source_board_slug: str,
    ats_provider: str,
    lane: str,
) -> int:
    """Persist jobs into ``monitored_jobs`` + ``enrichment_job_states`` + ``ghost_detector``."""
    if not jobs:
        return 0
    _ = source_board_slug
    now = time.time()
    persisted = 0
    for job in jobs:
        if registry.upsert_monitored_job(job):
            persisted += 1

    with registry._get_connection() as conn:
        ensure_state_tables(conn)
        ensure_repost_table(conn)
        ensure_companies_table(conn)

        existing_states = {
            str(r[0]): str(r[1])
            for r in conn.execute("SELECT job_id, state FROM enrichment_job_states").fetchall()
        }
        for job in jobs:
            chash = content_hash_for_job(job)
            cur_state = existing_states.get(job.id)
            if cur_state in ("published", "dead_letter", "in_batch"):
                if cur_state == "published" and lane:
                    conn.execute(
                        "UPDATE enrichment_job_states SET lane = ?, updated_at = ? WHERE job_id = ?",
                        (lane, now, job.id),
                    )
                continue
            target_state = "hydrated" if (job.description and len(job.description.strip()) >= 120) else "raw"
            if cur_state is not None and target_state == "raw":
                continue
            transition_job_state(
                conn,
                job.id,
                target_state,
                content_hash=chash,
                lane=lane,
                priority_tier=classify_priority_tier(job),
                now=now,
            )

        record_job_repost_fingerprints(conn, jobs, now=now)
        upsert_companies_from_jobs(conn, jobs, now=now)
        conn.commit()
    return persisted


async def run_global_feeds_sync(
    registry: CompanyBoardRegistry,
    *,
    nigerian_rss_feeds: tuple[RssFeedConfig, ...] = NIGERIAN_RSS_FEEDS,
    global_rss_feeds: tuple[RssFeedConfig, ...] = GLOBAL_RSS_FEEDS,
    global_sitemap_feeds: tuple[SitemapJsonLdConfig, ...] = GLOBAL_SITEMAP_FEEDS,
    simplify_configs: tuple[SimplifyJobsConfig, ...] = SIMPLIFY_JOBS_CONFIGS,
    stapply_config: StapplyCohortConfig | None = STAPPLY_COHORT_CONFIG,
    himalayas_config: HimalayasFeedConfig | None = HIMALAYAS_FEED_CONFIG,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Run one full Stage 2 + Stage 4 ingestion & retention sweep."""
    started = time.monotonic()
    known_urls, known_hashes = await asyncio.to_thread(_load_existing_urls_and_hashes, registry)
    stats: dict[str, Any] = {
        "nigerian_rss_ingested": 0,
        "simplify_fast_lane_ingested": 0,
        "stapply_bulk_lane_ingested": 0,
        "stapply_bulk_batches": 0,
        "himalayas_ingested": 0,
        "universal_rss_ingested": 0,
        "universal_sitemap_ingested": 0,
        "errors": [],
    }

    # 1) Stage 2: Nigerian RSS Feeds (MyJobMag + HotNigerianJobs) -> Fast Lane
    for cfg in nigerian_rss_feeds:
        if not cfg.enabled:
            continue
        try:
            jobs = await GenericRssConnector(cfg, transport=transport).fetch_jobs(known_urls=known_urls)
            count = await asyncio.to_thread(
                persist_ingested_jobs,
                registry,
                jobs,
                source_board_slug=cfg.source_id,
                ats_provider=cfg.provider_name,
                lane="fast",
            )
            stats["nigerian_rss_ingested"] += count
            for j in jobs:
                if j.apply_url:
                    known_urls.add(canonical_apply_url(j.apply_url))
        except (httpx.HTTPError, ValueError, OSError) as exc:
            stats["errors"].append(f"rss:{cfg.source_id}:{type(exc).__name__}")

    # 2) Stage 4a: SimplifyJobs listings.json -> ATS hydrate -> Fast Lane
    if settings.simplify_jobs_enabled:
        for scfg in simplify_configs:
            if not scfg.enabled:
                continue
            try:
                s_conn = SimplifyJobsConnector(scfg, transport=transport)
                jobs = await s_conn.fetch_jobs(known_urls=known_urls)
                if s_conn.discovered_board_candidates:
                    await asyncio.to_thread(
                        registry.register_candidates_batch,
                        s_conn.discovered_board_candidates,
                        max_per_request=25,
                    )
                count = await asyncio.to_thread(
                    persist_ingested_jobs,
                    registry,
                    jobs,
                    source_board_slug=scfg.source_id,
                    ats_provider="simplifyjobs",
                    lane="fast",
                )
                stats["simplify_fast_lane_ingested"] += count
                for j in jobs:
                    if j.apply_url:
                        known_urls.add(canonical_apply_url(j.apply_url))
            except (httpx.HTTPError, ValueError, OSError) as exc:
                stats["errors"].append(f"simplify:{scfg.source_id}:{type(exc).__name__}")

    # 3) Stage 4b: Stapply all.parquet -> RAM cohort filter + dedupe -> Bulk Lane
    if settings.stapply_parquet_enabled and stapply_config and stapply_config.enabled:
        try:
            plan = await StapplyParquetConnector(stapply_config, transport=transport).fetch_plan(
                existing_canonical_urls=known_urls,
                existing_content_hashes=known_hashes,
            )
            count = await asyncio.to_thread(
                persist_ingested_jobs,
                registry,
                plan.net_new_jobs,
                source_board_slug="stapply_cohort",
                ats_provider="stapply",
                lane="bulk",
            )
            stats["stapply_bulk_lane_ingested"] += count
            stats["stapply_bulk_batches"] = len(plan.bulk_batches)
            stats["stapply_shards_loaded"] = plan.shards_loaded
            stats["stapply_shards_skipped"] = plan.shards_skipped
            stats["stapply_scanned"] = plan.total_scanned
        except (httpx.HTTPError, ValueError, OSError, RuntimeError) as exc:
            logger.warning(f"[global-feeds] stapply failed: {type(exc).__name__}: {exc}")
            stats["errors"].append(f"stapply:{type(exc).__name__}")

    # 4) Stage 4c: Config-driven Generic RSS & Generic Sitemap+JSON-LD feeds
    if settings.universal_feeds_enabled:
        for rcfg in global_rss_feeds:
            if not rcfg.enabled:
                continue
            try:
                jobs = await GenericRssConnector(rcfg, transport=transport).fetch_jobs(known_urls=known_urls)
                stats["universal_rss_ingested"] += await asyncio.to_thread(
                    persist_ingested_jobs,
                    registry,
                    jobs,
                    source_board_slug=rcfg.source_id,
                    ats_provider=rcfg.provider_name,
                    lane="fast",
                )
            except (httpx.HTTPError, ValueError, OSError) as exc:
                stats["errors"].append(f"global_rss:{rcfg.source_id}:{type(exc).__name__}")

        for mcfg in global_sitemap_feeds:
            if not mcfg.enabled:
                continue
            try:
                jobs = await GenericSitemapJsonLdConnector(mcfg, transport=transport).fetch_jobs(
                    known_urls=known_urls
                )
                stats["universal_sitemap_ingested"] += await asyncio.to_thread(
                    persist_ingested_jobs,
                    registry,
                    jobs,
                    source_board_slug=mcfg.source_id,
                    ats_provider=mcfg.provider_name,
                    lane="fast",
                )
            except (httpx.HTTPError, ValueError, OSError) as exc:
                stats["errors"].append(f"global_sitemap:{mcfg.source_id}:{type(exc).__name__}")

    # 4d) Zero-proxy Himalayas -> direct employer ATS board & form URL resolver
    if settings.himalayas_feed_enabled and himalayas_config and himalayas_config.enabled:
        try:
            verified_boards = await asyncio.to_thread(
                registry.list_boards,
                status="verified",
                monitoring_capability="supported",
                limit=2000,
            )
            known_boards = {
                _norm_company_name(b.company_name): (b.ats_provider, b.board_token)
                for b in verified_boards
                if b.company_name and b.ats_provider and b.board_token
            }
            h_conn = HimalayasConnector(himalayas_config, transport=transport)
            h_jobs = await h_conn.fetch_jobs(
                known_urls=known_urls,
                known_boards=known_boards,
            )
            if h_conn.discovered_board_candidates:
                await asyncio.to_thread(
                    registry.register_candidates_batch,
                    h_conn.discovered_board_candidates,
                    max_per_request=25,
                )
            stats["himalayas_stats"] = h_conn.last_stats
            stats["himalayas_ingested"] += await asyncio.to_thread(
                persist_ingested_jobs,
                registry,
                h_jobs,
                source_board_slug=himalayas_config.source_id,
                ats_provider="himalayas",
                lane="fast",
            )
        except (httpx.HTTPError, ValueError, OSError) as exc:
            stats["errors"].append(f"himalayas:{type(exc).__name__}")

    # 5) Retention & Push Indexing URL_DELETED (close DB connection BEFORE network I/O)
    from src.api.push_indexing import notify_job_urls
    from src.storage.neon_retention import prune_neon_storage

    def _run_prune() -> dict[str, Any]:
        with registry._get_connection() as conn:
            return prune_neon_storage(
                conn,
                unseen_days=settings.neon_unseen_job_retention_days,
                rss_ttl_days=settings.neon_rss_ttl_days,
            )

    prune_res = await asyncio.to_thread(_run_prune)
    deleted_urls = list(prune_res.get("deleted_urls") or [])
    if deleted_urls:
        prune_res["push_indexing"] = await notify_job_urls(
            deleted_urls,
            action="URL_DELETED",
            transport=transport,
        )
    stats["retention"] = {
        k: v for k, v in prune_res.items() if k != "deleted_urls"
    }
    stats["deleted_urls_count"] = len(prune_res.get("deleted_urls") or [])
    stats["duration_ms"] = int((time.monotonic() - started) * 1000)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Bottom Pot Stage 2 & Stage 4 Global Feeds Sync")
    parser.parse_args()

    registry = CompanyBoardRegistry()
    holder_id = f"gh-feeds-{os.getpid()}-{secrets.token_hex(4)}"
    if not registry.acquire_lease("global_feeds_sync", holder_id, ttl_seconds=600.0):
        print(json.dumps({"ok": True, "skipped": "lease_busy"}))
        return
    try:
        res = asyncio.run(run_global_feeds_sync(registry))
        logger.info(f"[global-feeds] sync complete: {res}")
        print(json.dumps({"ok": True, **res}, default=str))
    finally:
        registry.release_lease("global_feeds_sync", holder_id)


if __name__ == "__main__":
    main()
