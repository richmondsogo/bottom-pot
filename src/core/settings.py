"""Authoritative backend settings and ATS platform configuration.

Unifies runtime environment settings (Pydantic BaseSettings) and the active
ATS platform registry (ATS_PLATFORMS) formerly duplicated in
``src/project_files/config.py``.
"""

from __future__ import annotations

import os
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.data_dir import resolve_data_paths
from src.core.models import ATSConfig


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    serper_api_key: str = ""
    serper_endpoint: str = "https://google.serper.dev/search"

    # Search behaviour
    max_results: int = 300
    monitored_store_max_results: int = 200
    nigerian_per_scraper_cap: int = 30
    nigerian_total_cap: int = 75
    nigerian_detail_enrichment_cap: int = 10
    max_serper_queries_per_search: int = 60
    serper_max_pages: int = 5
    direct_board_max_probes_per_request: int = 9
    direct_board_negative_cache_ttl_days: int = 7
    max_board_registrations_per_search: int = 25
    relevance_mode: str = "filter"  # "filter" | "off"

    # Monitoring & Registry
    monitoring_enabled: bool = False
    monitoring_interval_seconds: int = 300
    monitoring_board_interval_seconds: int = 7200  # 2h per board default
    monitoring_concurrency_limit: int = 5
    monitoring_batch_size: int = 25
    cron_run_budget_seconds: float = 180.0
    cron_lease_ttl_seconds: float = 330.0
    greenhouse_max_detail_fetches_per_poll: int = 25

    # Gemini eligibility enricher (background only, never on /search)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_fallback_models: str = "gemini-3.1-flash-lite"
    gemini_free_tier_mode: bool = False
    gemini_free_call_interval_seconds: float = 7.0
    gemini_free_max_calls_per_run: int = 30
    gemini_batch_size: int = 8
    gemini_max_calls_per_run: int = 25
    gemini_call_interval_seconds: float = 1.0
    gemini_run_budget_seconds: float = 170.0
    gemini_monthly_budget_usd: float = 8.00
    gemini_daily_budget_usd: float = 0.26
    gemini_bulk_batch_max_size: int = 500
    gemini_batch_stale_hours: int = 48
    gemini_fast_lane_circuit_threshold: int = 5
    enforce_hard_publish_gate: bool = False

    # Stage 2 & Stage 4 Feed Toggles
    jobberman_enabled: bool = True
    universal_feeds_enabled: bool = True
    simplify_jobs_enabled: bool = True
    stapply_parquet_enabled: bool = True

    # Neon Free Tier retention limits
    neon_unseen_job_retention_days: int = 7
    neon_rss_ttl_days: int = 21

    # SEO / GEO / AEO & Push Indexing
    google_indexing_access_token: str = ""
    google_indexing_daily_limit: int = 200
    indexnow_key: str = ""
    block_ai_training_crawlers: bool = False
    site_same_as_urls: str = ""

    # Free Observability Webhooks (Discord / Telegram)
    discord_webhook_url: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    # Timeouts
    ats_request_timeout_seconds: int = 5
    scraper_request_timeout_seconds: int = 10
    search_hard_timeout_seconds: int = 16
    provider_timeout_ats_seconds: float = 8.0
    provider_timeout_nigerian_seconds: float = 5.0
    provider_timeout_direct_boards_seconds: float = 6.0
    provider_timeout_monitored_store_seconds: float = 6.0
    board_poll_timeout_seconds: float = 55.0
    pinpoint_board_request_timeout_seconds: float = 25.0  # Pinpoint /postings.json feeds observed at ~16-20s

    # Nigerian scraper politeness
    scraper_delay_seconds: float = 5.0

    # In-memory cache
    cache_ttl_seconds: int = 300  # 5 minutes
    in_memory_cache_max_entries: int = 100

    # Serper cost & replay
    serper_daily_budget: int = 500
    serper_mode: str = "live"  # "live" | "fallback" | "cache_only"
    serper_fallback_min_results: int = 25
    # Data storage & SQLite / Neon Postgres (Phase 7 + Step 61 dual backend)
    bottom_pot_data_dir: str = ""
    serper_cache_ttl_hours: int = 12
    url_cache_ttl_hours: int = 24
    sqlite_db_path: str = ""
    database_url: str = ""

    # Concurrency & Resilience
    global_concurrency_limit: int = 20
    per_host_concurrency_limit: int = 3
    circuit_breaker_failure_threshold: int = 5
    circuit_breaker_cooldown_seconds: int = 600  # 10 minutes
    max_response_bytes: int = 3 * 1024 * 1024  # 3 MB
    monitored_board_max_response_bytes: int = 16 * 1024 * 1024  # 16 MiB for full-board ATS API snapshots
    greenhouse_full_content_max_bytes: int = 8 * 1024 * 1024  # 8 MiB before switching Greenhouse to metadata fallback
    greenhouse_metadata_fallback_max_bytes: int = 28 * 1024 * 1024  # 28 MiB for bare Greenhouse /jobs fallback
    recruitee_board_max_response_bytes: int = 16 * 1024 * 1024  # 16 MiB for full-board JSON listings
    pinpoint_board_max_response_bytes: int = 3 * 1024 * 1024  # 3 MiB cap for Pinpoint /postings.json

    # Rate limiting & proxy configuration
    rate_limit_per_hour: int = 20  # per IP (legacy)
    rate_limit_search: str = "20/hour"  # per IP on /search
    rate_limit_subscribe: str = "10/hour"  # per IP on /subscribe
    rate_limit_reports: str = "10/hour"  # per IP on /api/reports
    rate_limit_eligibility: str = "60/minute"  # per IP on /api/eligibility/evaluate
    rate_limit_admin_login: str = "5/minute"  # per IP on /api/admin/login
    trust_proxy_headers: bool = False
    cors_allow_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000"
    )

    # Admin & Cron authentication
    admin_password: str = ""
    admin_session_secret: str = ""
    admin_cookie_name: str = "bp_admin_session"
    admin_cookie_samesite: str = "lax"
    admin_cookie_max_age_seconds: int = 604800  # 7 days
    cron_secret: str = ""

    # Subscriptions
    subscriptions_file: str = ""

    log_level: str = "INFO"

    def __init__(self, **values: Any) -> None:
        super().__init__(**values)
        resolved = resolve_data_paths(
            configured_data_dir=self.bottom_pot_data_dir,
            configured_db_path=self.sqlite_db_path,
            configured_subscriptions_file=self.subscriptions_file,
        )
        self.bottom_pot_data_dir = str(resolved.data_dir)
        self.sqlite_db_path = str(resolved.sqlite_db_path)
        self.subscriptions_file = str(resolved.subscriptions_file)


settings = Settings()

# Active ATS platforms used for Google site: discovery and provider reconciliation.
ATS_PLATFORMS: list[ATSConfig] = [
    ATSConfig(name="greenhouse", site_operator="greenhouse.io", label="Greenhouse"),
    ATSConfig(name="lever", site_operator="jobs.lever.co", label="Lever"),
    ATSConfig(name="ashby", site_operator="jobs.ashbyhq.com", label="Ashby"),
    ATSConfig(name="workable", site_operator="apply.workable.com", label="Workable"),
    ATSConfig(
        name="smartrecruiters",
        site_operator="jobs.smartrecruiters.com",
        label="SmartRecruiters",
    ),
    ATSConfig(name="personio", site_operator="jobs.personio.com", label="Personio"),
    ATSConfig(name="teamtailor", site_operator="teamtailor.com", label="Teamtailor"),
    ATSConfig(name="recruitee", site_operator="recruitee.com", label="Recruitee"),
    ATSConfig(name="workday", site_operator="myworkdayjobs.com", label="Workday"),
    ATSConfig(name="pinpointhq", site_operator="pinpointhq.com", label="Pinpoint"),
]

# Legacy module-level constants preserved from src/project_files/config.py.
SERPER_ENDPOINT: str = settings.serper_endpoint
SERPER_MAX_PAGES: int = settings.serper_max_pages
SERPER_API_KEY: str | None = settings.serper_api_key or os.environ.get("SERPER_API_KEY") or None
