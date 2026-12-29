"""Declarative feed configurations for Stage 2 (Nigerian RSS) & Stage 4 (Global Inventory).

Adding a new regional RSS feed or Sitemap+JSON-LD board (e.g., French healthcare or
Canadian creative/media) requires only appending a config dataclass here after
verifying robots.txt and redistribution terms.
"""

from __future__ import annotations

from src.discovery.himalayas_connector import HimalayasFeedConfig
from src.discovery.simplify_jobs_connector import DEFAULT_SIMPLIFY_FEEDS, SimplifyJobsConfig
from src.discovery.stapply_parquet_connector import StapplyCohortConfig
from src.discovery.universal_connectors import RssFeedConfig, SitemapJsonLdConfig

# Stage 2: Local Nigerian background RSS feeds (21-day TTL or closing_date auto-expiry)
NIGERIAN_RSS_FEEDS: tuple[RssFeedConfig, ...] = (
    RssFeedConfig(
        source_id="myjobmag_ng",
        feed_url="https://www.myjobmag.com/jobsxml.xml",
        provider_name="myjobmag",
        default_country="Nigeria",
        hydrate_detail=True,
        max_items_per_run=40,
        ttl_days=21,
        enabled=True,
    ),
    RssFeedConfig(
        source_id="hotnigerianjobs_ng",
        feed_url="https://www.hotnigerianjobs.com/feed/",
        provider_name="hotnigerianjobs",
        default_country="Nigeria",
        hydrate_detail=True,
        max_items_per_run=40,
        ttl_days=21,
        enabled=True,
    ),
)

# Stage 4: SimplifyJobs GitHub JSON feeds -> ATS hydrate -> Fast Lane
SIMPLIFY_JOBS_CONFIGS: tuple[SimplifyJobsConfig, ...] = tuple(
    SimplifyJobsConfig(
        source_id=src_id,
        listings_json_url=url,
        max_items_per_run=80,
        max_age_days=14,
        hydrate_detail=True,
        enabled=True,
    )
    for src_id, url in DEFAULT_SIMPLIFY_FEEDS
)

# Stage 4: Stapply CC0 1.0 per-ATS Parquet shards -> RAM filter & dedupe -> Bulk Lane
STAPPLY_COHORT_CONFIG = StapplyCohortConfig(
    ats_shards=("pinpoint", "lever", "ashby"),
    max_age_days=14,
    max_jobs_per_run=200,
    max_per_company=4,
    remote_only=False,
    remote_or_africa_only=True,
    bulk_batch_size=300,
    enabled=True,
)

# Stage 4: Guarded Himalayas public JSON API (worldwide + Nigeria remote roles)
HIMALAYAS_FEED_CONFIG = HimalayasFeedConfig(
    source_id="himalayas_remote",
    max_pages_worldwide=4,
    max_pages_nigeria=4,
    max_items_per_run=160,
    max_per_company=4,
    enabled=True,
)

# Stage 4: Config-driven global RSS templates (enable per board after robots/terms review)
GLOBAL_RSS_FEEDS: tuple[RssFeedConfig, ...] = (
    RssFeedConfig(
        source_id="global_remote_rss_template",
        feed_url="https://example.org/remote-jobs.rss",
        provider_name="generic_rss",
        default_country=None,
        category_hint="software",
        hydrate_detail=True,
        max_items_per_run=30,
        ttl_days=21,
        enabled=False,
    ),
)

# Stage 4: Config-driven Sitemap + JobPosting JSON-LD templates
# Onboard French healthcare, Canadian creative/media, and regional aggregators via config.
GLOBAL_SITEMAP_FEEDS: tuple[SitemapJsonLdConfig, ...] = (
    SitemapJsonLdConfig(
        source_id="fr_healthcare_sitemap_template",
        sitemap_url="https://example.fr/sitemap-emplois.xml",
        provider_name="generic_sitemap",
        url_include_regex=r"/(?:offres?|emplois?|sante|infirmier)/",
        default_country="France",
        category_hint="healthcare",
        max_urls_per_run=40,
        max_age_days=14,
        enabled=False,
    ),
    SitemapJsonLdConfig(
        source_id="ca_creative_sitemap_template",
        sitemap_url="https://example.ca/sitemap-jobs.xml",
        provider_name="generic_sitemap",
        url_include_regex=r"/(?:jobs?|careers?|creative|media|video)/",
        default_country="Canada",
        category_hint="media_creative",
        max_urls_per_run=40,
        max_age_days=14,
        enabled=False,
    ),
)
