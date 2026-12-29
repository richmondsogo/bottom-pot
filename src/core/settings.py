"""Authoritative backend settings and ATS platform configuration."""

from __future__ import annotations

import os

from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.models import ATSConfig


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Database (PostgreSQL only)
    database_url: str = ""

    # Serper discovery fallback
    serper_api_key: str = ""
    serper_endpoint: str = "https://google.serper.dev/search"
    serper_daily_budget: int = 500
    serper_mode: str = "fallback"  # "live" | "fallback" | "cache_only"
    serper_fallback_min_results: int = 25
    serper_cache_ttl_hours: int = 12
    url_cache_ttl_hours: int = 24
    max_serper_queries_per_search: int = 60
    serper_max_pages: int = 5

    # Search behaviour (index-first Postgres + optional live ATS probes/Serper fallback)
    max_results: int = 300
    monitored_store_max_results: int = 200
    direct_board_max_probes_per_request: int = 9
    direct_board_negative_cache_ttl_days: int = 7
    max_board_registrations_per_search: int = 25
    # High-traffic guardrails: storage-first safety ceiling for board auto-discovery
    auto_discovery_max_boards: int = 1500
    auto_discovery_max_db_usage_pct: float = 50.0
    per_board_max_active_jobs: int = 350
    relevance_mode: str = "filter"  # "filter" | "off"

    # Monitoring & Registry
    monitoring_enabled: bool = False
    monitoring_interval_seconds: int = 300
    monitoring_board_interval_seconds: int = 86400  # 24h per board default (egress-safe)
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
    gemini_free_call_interval_seconds: float = 8.0
    gemini_free_max_calls_per_run: int = 30
    gemini_batch_size: int = 5
    gemini_max_calls_per_run: int = 40
    gemini_call_interval_seconds: float = 1.0
    gemini_run_budget_seconds: float = 170.0
    gemini_monthly_budget_usd: float = 8.00
    gemini_daily_budget_usd: float = 0.26
    gemini_bulk_batch_max_size: int = 500
    gemini_batch_stale_hours: int = 48
    gemini_fast_lane_circuit_threshold: int = 5
    enforce_hard_publish_gate: bool = False

    # Background feed toggles
    universal_feeds_enabled: bool = True
    simplify_jobs_enabled: bool = True
    # CC0 1.0 public per-ATS Parquet shards via storage.stapply.ai/jobs/v1/manifest.json.
    stapply_parquet_enabled: bool = True
    himalayas_feed_enabled: bool = True

    # Neon storage retention limits
    neon_unseen_job_retention_days: int = 5
    neon_rss_ttl_days: int = 21
    neon_hollow_shell_hours: int = 48
    neon_stale_active_days: int = 90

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
    search_hard_timeout_seconds: int = 16
    provider_timeout_ats_seconds: float = 8.0
    provider_timeout_direct_boards_seconds: float = 6.0
    provider_timeout_monitored_store_seconds: float = 6.0
    board_poll_timeout_seconds: float = 55.0
    pinpoint_board_request_timeout_seconds: float = 25.0

    # In-memory cache
    cache_ttl_seconds: int = 300
    in_memory_cache_max_entries: int = 100

    # Concurrency & Resilience
    global_concurrency_limit: int = 20
    per_host_concurrency_limit: int = 3
    circuit_breaker_failure_threshold: int = 5
    circuit_breaker_cooldown_seconds: int = 600
    max_response_bytes: int = 3 * 1024 * 1024
    monitored_board_max_response_bytes: int = 16 * 1024 * 1024
    greenhouse_full_content_max_bytes: int = 8 * 1024 * 1024
    greenhouse_metadata_fallback_max_bytes: int = 28 * 1024 * 1024
    recruitee_board_max_response_bytes: int = 16 * 1024 * 1024
    pinpoint_board_max_response_bytes: int = 3 * 1024 * 1024

    # Rate limiting & proxy configuration
    rate_limit_search: str = "20/hour"
    rate_limit_subscribe: str = "10/hour"
    rate_limit_reports: str = "10/hour"
    rate_limit_eligibility: str = "60/minute"
    rate_limit_admin_login: str = "5/minute"
    trust_proxy_headers: bool = False
    cors_allow_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000"
    )

    # Admin & Cron authentication
    admin_password: str = ""
    admin_session_secret: str = ""
    admin_cookie_name: str = "bp_admin_session"
    admin_cookie_samesite: str = "lax"
    admin_cookie_max_age_seconds: int = 604800
    cron_secret: str = ""

    log_level: str = "INFO"


settings = Settings()

# Active ATS platforms used for discovery and provider reconciliation.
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

SERPER_ENDPOINT: str = settings.serper_endpoint
SERPER_MAX_PAGES: int = settings.serper_max_pages
SERPER_API_KEY: str | None = settings.serper_api_key or os.environ.get("SERPER_API_KEY") or None
