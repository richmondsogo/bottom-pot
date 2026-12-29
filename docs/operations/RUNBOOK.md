# Operations Runbook: Neon PostgreSQL, Catalog Seeding, Config & Observability

Operational procedures for backing up and recovering Neon PostgreSQL, seeding the curated employer board catalog, configuring runtime environment variables, applying database migrations, and monitoring production health.

---

## 1. PostgreSQL-Only Storage & Neon Backup / Recovery

Bottom Pot runs strictly on **PostgreSQL** (`DATABASE_URL`, fallback `POSTGRES_URL`) across production (Neon Serverless PostgreSQL), local development, containers, and tests (`TEST_DATABASE_URL` or CI ephemeral Postgres 16). Legacy SQLite and CSV operational fallbacks have been removed.

### Safe Backup & Recovery Workflow (Neon PostgreSQL)

1. **Before any schema migration or bulk maintenance:** create a Neon snapshot or point-in-time branch from `main` in the Neon console (or via `neonctl` / Neon MCP with explicit owner approval).
2. **Test database isolation:** never run `pytest` against production `DATABASE_URL`. Point `TEST_DATABASE_URL` at a local PostgreSQL database or a dedicated disposable Neon branch (e.g., `pytest-ci`).
3. **Egress & storage hygiene (Neon Free Tier — 1 GB storage / 5 GB monthly egress):**
   - `BoardMonitor` fetches lightweight job summaries (`get_monitored_job_summaries_for_board`) and only hydrates full rows by ID when unchanged items need merging.
   - Company rates (`companies_store.py`), SEO role hubs/sitemaps (`seo_sitemaps.py`), and admin job eligibility filters run in SQL rather than streaming `canonical_json` blobs into Python.
   - `board-monitor.yml` and `global-feeds-sync.yml` run twice daily (`*/12`) with a 24-hour per-board re-check interval (`MONITORING_BOARD_INTERVAL_SECONDS=86400`), while `eligibility-enrich.yml` runs every 6 hours (`*/6`, `max_runs=3`, 28m graceful wall-clock cutoff, 45m timeout & lease TTL).
   - `neon_retention.py` prunes unseen inactive jobs (`NEON_UNSEEN_JOB_RETENTION_DAYS=5`), expired RSS listings (`NEON_RSS_TTL_DAYS=21`), and expired cache rows during `global-feeds-sync.yml`.
   - High-traffic search board auto-discovery automatically pauses at `AUTO_DISCOVERY_MAX_BOARDS=1500` or `AUTO_DISCOVERY_MAX_DB_USAGE_PCT=50.0%` (of the 512 MB Neon Free Tier safety cap) and surfaces a notice banner in `/admin`.
4. **If Neon hits a quota cap or outage:** `acquire_lease()` now propagates `DB_ERRORS` loudly instead of returning `"lease_busy"` — cron/admin routes return HTTP `503`, GitHub Actions workers exit non-zero (red), `/api/health` returns `503`, and `/admin` displays an inline alert banner.

---

## 2. Catalog Seeding Policy (Cloud Cron vs. Manual CLI Seed)

The 28 direct employer boards catalogued across Steps 54–56 (`VERIFIED_EMPLOYER_BOARDS` in [`src/monitoring/employer_board_catalog.py`](../../src/monitoring/employer_board_catalog.py)) span `6` providers (`ashby`: 14, `greenhouse`: 5, `workable`: 4, `lever`: 2, `teamtailor`: 2, `recruitee`: 1 — `0` `pinpointhq`).

### Cloud Cron Behavior (`/api/cron/monitor` & GitHub Actions)

- **Auto-seeding on `/api/cron/monitor` (`src/api/cron_and_auth_routes.py`):** `GET`/`POST /api/cron/monitor` accepts `seed` (default **`true`**) and `max_boards` (default `20`, bounded **`1..50`**), acquires a `"board_monitor"` lease (`330s` TTL — strictly longer than the `300s` Vercel function `maxDuration`), enforces a `180s` per-invocation run budget (`cron_run_budget_seconds`), and idempotently calls `monitor.seed_curated_boards()` whenever `seed=true`.
- **24-hour refresh & large-board policy:** Default board refresh interval is `86400s` (24 hours) with a `55s` per-board poll timeout, ATS monitored board payloads allow up to `16 MiB` (`monitored_board_max_response_bytes`), and Greenhouse boards exceeding `8 MiB` (`greenhouse_full_content_max_bytes`) or `15s` fall back automatically to bare `/jobs` metadata (`greenhouse_metadata_fallback_max_bytes = 28 MiB`) with progressive detail hydration (`greenhouse_max_detail_fetches_per_poll=25`), skipping `<120`-char shells while keeping `present_job_ids` intact. Permanent board failures (`not_found`, `gone`, `unsafe_url`) reject after `2` consecutive failures; transient errors keep `5`.
- [`vercel.json`](../../vercel.json) runs a daily safety cron at `11 6 * * *` (`max_boards=20`), while [`.github/workflows/board-monitor.yml`](../../.github/workflows/board-monitor.yml) runs twice daily off-the-hour (`17 */12 * * *`) directly against Neon `DATABASE_URL` when configured (or falls back to calling `POST /api/cron/monitor`). Any external scheduler can also trigger `POST /api/cron/monitor?max_boards=20&seed=false` with `Authorization: Bearer <CRON_SECRET>`.

### Manual CLI Preview & Seed Sequence

1. Read-only preview of all 28 curated boards:
   ```powershell
   python -m src.monitoring.board_monitor --preview-catalog
   ```
2. Idempotently seed all 28 curated boards into the configured PostgreSQL `DATABASE_URL`:
   ```powershell
   python -m src.monitoring.board_monitor --seed-catalog
   ```
3. Run a single due-board polling pass manually:
   ```powershell
   python -m src.monitoring.board_monitor --run-once --limit 25 --budget 900
   ```

---

## 3. Configuration Reference

Complete environment configuration resolved from [`src/core/settings.py`](../../src/core/settings.py), [`src/storage/db_conn.py`](../../src/storage/db_conn.py), [`src/api/main.py`](../../src/api/main.py), [`src/api/crawler_seo.py`](../../src/api/crawler_seo.py), [`.env.example`](../../.env.example), [`frontend/.env.example`](../../frontend/.env.example), and `frontend/src/lib/`. Rows marked **`[DIFFERS]`** actively override the code default in `.env.example`.

### Backend Settings (`src/core/settings.py`)

| Variable | Code Default | `.env.example` Default | Purpose |
|---|---|---|---|
| `DATABASE_URL` | `""` | Neon PostgreSQL `-pooler` placeholder | Required PostgreSQL connection string (Neon in production, local Postgres in dev) |
| `SERPER_API_KEY` | `""` | `your_serper_api_key_here` (placeholder) | Serper Google Search API key for fallback ATS discovery |
| `SERPER_ENDPOINT` | `"https://google.serper.dev/search"` | *Omitted* | Serper REST search endpoint URL |
| `SERPER_DAILY_BUDGET` | `500` | `500` | UTC daily outbound Serper query budget cap |
| `SERPER_MODE` | `"fallback"` | `fallback` | Serper execution mode (`"fallback"`, `"live"`, or `"cache_only"`) |
| `SERPER_FALLBACK_MIN_RESULTS` | `25` | `25` | Phase 1 indexed result threshold below which `"fallback"` triggers Serper |
| `SERPER_CACHE_TTL_HOURS` | `12` | `12` | Persistent Postgres cache TTL (hours) for Serper query results |
| `URL_CACHE_TTL_HOURS` | `24` | `24` | Persistent Postgres cache TTL (hours) for enriched job URLs |
| `MAX_SERPER_QUERIES_PER_SEARCH` | `60` | `60` | Hard cap on outbound Serper queries per search run |
| `SERPER_MAX_PAGES` | `5` | `5` | Maximum pages fetched per Serper query |
| `MAX_RESULTS` | `300` | `300` | Maximum job results emitted per search response when `max_results` is omitted (or upper bound for explicit caller caps) |
| `MONITORED_STORE_MAX_RESULTS` | `200` | `200` | Maximum monitored-store rows queried per search |
| `DIRECT_BOARD_MAX_PROBES_PER_REQUEST` | `9` | *Omitted* | Maximum direct ATS board probes per search request |
| `DIRECT_BOARD_NEGATIVE_CACHE_TTL_DAYS` | `7` | *Omitted* | Negative cache TTL (days) for missed direct-board probes |
| `MAX_BOARD_REGISTRATIONS_PER_SEARCH` | `25` | *Omitted* | Maximum auto-discovered board candidates upserted per search |
| `AUTO_DISCOVERY_MAX_BOARDS` | `1500` | Commented (`# AUTO_DISCOVERY_MAX_BOARDS=1500`) | Active supported board cap at which search-driven board auto-discovery automatically pauses (with `/admin` notice) |
| `AUTO_DISCOVERY_MAX_DB_USAGE_PCT` | `50.0` | Commented (`# AUTO_DISCOVERY_MAX_DB_USAGE_PCT=50.0`) | PostgreSQL storage usage `%` (of 512 MB Free Tier safety cap) at which search-driven board auto-discovery automatically pauses (with `/admin` notice) |
| `RELEVANCE_MODE` | `"filter"` | `filter` | Title-first relevance gate mode (`"filter"` or `"off"`) |
| `MONITORING_ENABLED` | `False` | **`true` `[DIFFERS]`** | Enables in-process `BoardMonitor` polling on persistent hosts (skipped when `VERCEL` or `TESTING` is set) |
| `MONITORING_INTERVAL_SECONDS` | `300` | *Omitted* | Polling loop sleep interval in seconds (daemon mode) |
| `MONITORING_BOARD_INTERVAL_SECONDS` | `86400` | Commented (`# MONITORING_BOARD_INTERVAL_SECONDS=86400`) | Minimum re-poll interval per employer board in seconds (24h default, egress-safe) |
| `MONITORING_CONCURRENCY_LIMIT` | `5` | *Omitted* | Concurrent board fetches per monitoring sweep |
| `MONITORING_BATCH_SIZE` | `25` | *Omitted* | Due boards fetched per local monitoring tick |
| `CRON_RUN_BUDGET_SECONDS` | `180.0` | *Omitted* | Wall-clock execution budget for `/api/cron/monitor` |
| `CRON_LEASE_TTL_SECONDS` | `330.0` | *Omitted* | Distributed lease TTL for cron monitoring runs |
| `GREENHOUSE_MAX_DETAIL_FETCHES_PER_POLL` | `25` | *Omitted* | Progressive detail fetch cap for large Greenhouse metadata-fallback boards |
| `ATS_REQUEST_TIMEOUT_SECONDS` | `5` | `5` | Timeout (seconds) for direct ATS HTTP calls |
| `SEARCH_HARD_TIMEOUT_SECONDS` | `16` | **`90` `[DIFFERS]`** | Overall SSE search wall-clock budget in seconds |
| `BOARD_POLL_TIMEOUT_SECONDS` | `55.0` | *Omitted* | Per-board polling timeout (seconds) |
| `PINPOINT_BOARD_REQUEST_TIMEOUT_SECONDS` | `25.0` | *Omitted* | Timeout (seconds) for Pinpoint `/postings.json` board feeds |
| `CACHE_TTL_SECONDS` | `300` | `300` | In-memory search LRU cache TTL in seconds |
| `IN_MEMORY_CACHE_MAX_ENTRIES` | `100` | `100` | Maximum cached search entries retained in memory |
| `GLOBAL_CONCURRENCY_LIMIT` | `20` | `20` | Global outbound async HTTP request concurrency limit |
| `PER_HOST_CONCURRENCY_LIMIT` | `3` | `3` | Maximum simultaneous outbound requests per hostname |
| `CIRCUIT_BREAKER_FAILURE_THRESHOLD` | `5` | `5` | Consecutive host failures before opening circuit breaker |
| `CIRCUIT_BREAKER_COOLDOWN_SECONDS` | `600` | `600` | Cooldown duration (seconds) while host circuit is open |
| `MAX_RESPONSE_BYTES` | `3145728` (`3 MiB`) | `3145728` | Default fail-closed streaming byte limit per HTTP response |
| `MONITORED_BOARD_MAX_RESPONSE_BYTES` | `16777216` (`16 MiB`) | *Omitted* | Byte limit for monitored ATS board snapshots |
| `GREENHOUSE_FULL_CONTENT_MAX_BYTES` | `8388608` (`8 MiB`) | *Omitted* | Byte threshold above which Greenhouse falls back to bare `/jobs` metadata |
| `GREENHOUSE_METADATA_FALLBACK_MAX_BYTES` | `29360128` (`28 MiB`) | *Omitted* | Byte limit for Greenhouse bare `/jobs` metadata fallback |
| `RECRUITEE_BOARD_MAX_RESPONSE_BYTES` | `16777216` (`16 MiB`) | *Omitted* | Byte limit for Recruitee `/api/offers/` full-board snapshots |
| `PINPOINT_BOARD_MAX_RESPONSE_BYTES` | `3145728` (`3 MiB`) | *Omitted* | Byte limit for Pinpoint `/postings.json` board feeds |
| `RATE_LIMIT_SEARCH` | `"20/hour"` | `20/hour` | `slowapi` rate limit for `GET /search`, `/api/search`, and `/api/search/cards` |
| `RATE_LIMIT_SUBSCRIBE` | `"10/hour"` | `10/hour` | `slowapi` rate limit for `POST /subscribe`, `/api/subscriptions/unsubscribe`, and `/api/subscriptions/delete` |
| `RATE_LIMIT_REPORTS` | `"10/hour"` | `10/hour` | `slowapi` rate limit for `POST /api/reports` |
| `RATE_LIMIT_ELIGIBILITY` | `"60/minute"` | `60/minute` | `slowapi` rate limit for `POST /api/eligibility/evaluate` and `GET /api/jobs/{job_id}` |
| `RATE_LIMIT_ADMIN_LOGIN` | `"5/minute"` | `5/minute` | `slowapi` rate limit for `POST /api/admin/login` |
| `TRUST_PROXY_HEADERS` | `False` | `false` | Honor `X-Forwarded-For` / proxy headers for rate limiting (also enabled when `VERCEL` is set) |
| `CORS_ALLOW_ORIGINS` | `"http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000"` | Same | Comma-separated allowed browser origins for CORS |
| `ADMIN_PASSWORD` | `""` | `""` | Shared admin password required for `/admin` authentication |
| `ADMIN_SESSION_SECRET` | `""` | `""` | HMAC signing key for admin session cookies (required in serverless/prod) |
| `ADMIN_COOKIE_NAME` | `"bp_admin_session"` | *Omitted* | Cookie name for admin HMAC session token |
| `ADMIN_COOKIE_SAMESITE` | `"lax"` | `lax` | Cookie `SameSite` policy (`"none"` for cross-origin HTTPS deployments) |
| `ADMIN_COOKIE_MAX_AGE_SECONDS` | `604800` (`7d`) | *Omitted* | Admin session cookie lifetime in seconds |
| `CRON_SECRET` | `""` | `""` | Bearer secret protecting `/api/cron/monitor`, `/api/cron/enrich-eligibility`, `/api/cron/sync-fx`, and `/api/cron/health-digest` |
| `GEMINI_API_KEY` | `""` | `""` | Background Gemini Flash-Lite API key (unset skips LLM calls cleanly) |
| `GEMINI_MODEL` | `"gemini-3.5-flash-lite"` | Commented | Primary Gemini model for background eligibility verification |
| `GEMINI_FALLBACK_MODELS` | `"gemini-3.1-flash-lite"` | Commented | Comma-separated fallback Gemini models on Free Tier `429`/`503` |
| `GEMINI_FREE_TIER_MODE` | `False` | Commented | Enables paced `$0` Free Tier mode (`GEMINI_FREE_CALL_INTERVAL_SECONDS=8.0`, `GEMINI_FREE_MAX_CALLS_PER_RUN=30`) |
| `GEMINI_MAX_CALLS_PER_RUN` | `40` | Commented | Max Gemini calls per standard enrichment run |
| `GEMINI_MONTHLY_BUDGET_USD` / `GEMINI_DAILY_BUDGET_USD` | `8.00` / `0.26` | Commented | Internal Postgres spend-ledger hard halt (`$8.00/mo`) and daily throttle (`$0.26/day`) |
| `GEMINI_BATCH_STALE_HOURS` / `GEMINI_FAST_LANE_CIRCUIT_THRESHOLD` | `48` / `5` | Commented | Batch reaper timeout (`48h`) and Fast Lane consecutive `503` circuit-breaker threshold (`5`) |
| `ENFORCE_HARD_PUBLISH_GATE` | `False` | Commented | When `true`, filters unverified/stub/spam rows out of public search |
| `UNIVERSAL_FEEDS_ENABLED`, `SIMPLIFY_JOBS_ENABLED`, `STAPPLY_PARQUET_ENABLED`, `HIMALAYAS_FEED_ENABLED` | `True` | Commented | Feature toggles for Stage 2 & Stage 4 background connectors (incl. zero-proxy Himalayas resolver) |
| `NEON_UNSEEN_JOB_RETENTION_DAYS` / `NEON_RSS_TTL_DAYS` | `5` / `21` | Commented | Daily dead-job pruning thresholds for Neon Free Tier storage hygiene |
| `GOOGLE_INDEXING_ACCESS_TOKEN`, `GOOGLE_INDEXING_DAILY_LIMIT`, `INDEXNOW_KEY` | `""` / `200` / `""` | Commented | Optional push-indexing credentials for Google Indexing API and IndexNow |
| `BLOCK_AI_TRAINING_CRAWLERS` | `False` | Commented | When `true`, `robots.txt` disallows training-only crawlers (`GPTBot`, `CCBot`) |
| `SITE_SAME_AS_URLS` | `""` | Commented | Comma-separated canonical `sameAs` links for homepage `Organization` JSON-LD |
| `DISCORD_WEBHOOK_URL`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | `""` | Commented | Optional observability digest and dead-man's-switch alert webhooks |
| `LOG_LEVEL` | `"INFO"` | `INFO` | Python logging level |

### Runtime Environment Flags (`os.environ`)

| Variable | Code Default | `.env.example` Default | Purpose |
|---|---|---|---|
| `POSTGRES_URL` | Unset | *Omitted* | Fallback PostgreSQL DSN checked by `src/storage/db_conn.py` after `DATABASE_URL` |
| `TEST_DATABASE_URL` | Unset | Commented | Dedicated PostgreSQL DSN used by `tests/conftest.py` (never production `DATABASE_URL`) |
| `SITE_URL` | Falls back to `VITE_SITE_URL` / `VERCEL_PROJECT_PRODUCTION_URL` | Commented (`# SITE_URL=`) | Canonical public origin for backend SSR HTML shells, sitemaps, `robots.txt`, and `llms.txt` |
| `VERCEL` | Unset | *Omitted* | Disables in-process `BoardMonitor` startup and enables proxy client IP detection (`src/api/main.py`) |
| `TESTING` | Unset | *Omitted* | Disables in-process `BoardMonitor` startup during automated test runs (`src/api/main.py`) |

### Frontend Build Variables (`frontend/.env.example`, `.env.example`, `frontend/src/lib/`)

| Variable | Code Default | `.env.example` / `frontend/.env.example` Default | Purpose |
|---|---|---|---|
| `VITE_API_BASE_URL` | `""` (same-origin) | Commented (`# VITE_API_BASE_URL=`) | Optional external backend origin for split-host SPA deploys (`frontend/src/lib/apiBase.ts`) |
| `VITE_LOGO_DEV_TOKEN` | `""` | Commented (`# VITE_LOGO_DEV_TOKEN=pk_...`) | Optional domain-restricted publishable `pk_*` Logo.dev token (`frontend/src/lib/logo.ts`; never use `sk_*`) |
| `VITE_REPORT_PROBLEM_URL` | Defaults to `mailto:<contactEmail>` (`reportLink.ts`) | Commented (`# VITE_REPORT_PROBLEM_URL=mailto:...`) | Optional `https://` or `mailto:` override for `"Report a problem with this listing"` (`frontend/src/lib/reportLink.ts`) |
| `VITE_CONTACT_EMAIL` | `"richmondsogo@gmail.com"` (`DEFAULT_CONTACT_EMAIL`) | Commented (`# VITE_CONTACT_EMAIL=richmondsogo@gmail.com`) | Optional override for public contact email on `/contact`, `/takedown`, `/privacy`, `/terms`, and footer (`frontend/src/lib/contactConfig.ts`) |
| `VITE_SITE_URL` | Falls back to `VERCEL_PROJECT_PRODUCTION_URL` / default origin | Commented (`# VITE_SITE_URL=...`) | Canonical site origin injected at build time for canonical links, OG/Twitter tags, `robots.txt`, and `sitemap.xml` (`frontend/src/lib/routeMetadata.ts`) |
| `VITE_ENABLE_MOCK` | `false` (`DEV` only by default) | *Omitted* | Set to `"true"` to enable persisted `bp.mock` mode in production builds (`frontend/src/lib/mock.ts`) |

---

## 4. Search Caching, Canonicalization & `v3` URL Cache Invalidation

- **Boundary canonicalization & effective caps (`src/discovery/search_canonicalizer.py`, `src/discovery/query_builder.py`):** Incoming search requests normalize whitespace, NFKC compatibility forms, quotes/dashes, separator spacing, casefolding (while preserving keyword token order), and sorted unique platform/exclude lists before building `api-v4-canonical` search cache keys or ATS `site:` dork queries. Explicit `SearchParams.max_results` overrides apply only when present in `model_fields_set`; otherwise searches inherit `MAX_RESULTS`.
- **Single-flight request coalescing (`SingleFlightRegistry`):** Concurrent searches sharing one canonical `cache_key` attach to the active leader instead of firing duplicate Serper/board requests. Follower client disconnects stop waiting without canceling the leader, and leader errors/cancellations abort cleanly without poisoning subsequent callers. Degraded or empty searches (`budget_exhausted`, `timed_out`, `had_failure`, `partial`, or zero results) skip in-memory search caching.
- **Persistent `serper-v2:` & `v3` `url_cache` invalidation (`src/storage/cache_store.py`):** Persistent Serper cache keys use `serper-v2:` sorted-payload SHA-256 hashes, and `url_cache` writes attach `_url_cache_version: "v3"` (`URL_CACHE_VERSION = "v3"`) inside `listing_json`. Legacy unversioned and `"v2"` rows are automatically ignored on `CacheStore` reads (triggering clean re-enrichment on demand) while `url_cache.url` keys stay canonical.

---

## 5. Migration 001: `monitored_jobs.title_search_vector` (Production Apply & Rollback)

Adds the stored generated column `title_search_vector` and partial GIN index `idx_monitored_jobs_title_search_vec` (`WHERE status = 'active'`) defined in [`src/storage/migrations/001_monitored_jobs_title_search_vector.sql`](../../src/storage/migrations/001_monitored_jobs_title_search_vector.sql). Cold-start application requests do **not** run PostgreSQL DDL automatically and fall back safely whenever `title_search_vector` is absent.

### Production Apply Steps (Autocommit Only — Outside Any Transaction)

Take a pre-migration Neon snapshot or backup branch first, then run each statement individually in autocommit mode (never wrap `CREATE INDEX CONCURRENTLY` inside `BEGIN`/`COMMIT`):

1. Add the generated column under a bounded lock wait:
   ```sql
   SET lock_timeout = '15s';
   ALTER TABLE monitored_jobs
   ADD COLUMN IF NOT EXISTS title_search_vector tsvector GENERATED ALWAYS AS (
       to_tsvector(
           'simple',
           coalesce(title, '') || ' ' ||
           coalesce(company_name, '') || ' ' ||
           replace(coalesce(title, ''), '-', '') || ' ' ||
           replace(coalesce(company_name, ''), '-', '')
       )
   ) STORED;
   ```
2. Build the partial GIN index concurrently:
   ```sql
   CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_monitored_jobs_title_search_vec
       ON monitored_jobs USING GIN (title_search_vector)
       WHERE status = 'active';
   ```
3. Verify `indisvalid = true` and refresh planner statistics (`ANALYZE monitored_jobs;`).

### Rollback Steps (Autocommit Only)

```sql
DROP INDEX CONCURRENTLY IF EXISTS idx_monitored_jobs_title_search_vec;
SET lock_timeout = '15s';
ALTER TABLE monitored_jobs DROP COLUMN IF EXISTS title_search_vector;
```

---

## 6. Migration 002: Slim Storage & Drop Full-Body `search_vector`

Reclaims ~75–80% of PostgreSQL storage on `monitored_jobs` and `url_cache` using [`src/storage/migrations/002_slim_storage_and_drop_full_body_search_vector.sql`](../../src/storage/migrations/002_slim_storage_and_drop_full_body_search_vector.sql):

- Drops legacy full-body `search_vector` and `idx_monitored_jobs_search_vec` (superseded by `title_search_vector` / `weighted_search_vector`).
- Clears unused `monitored_jobs.source_evidence` and strips duplicated `description`, `requirements`, `field_evidence`, and volatile timestamps from `monitored_jobs.canonical_json` (reconstructed on read from dedicated SQL columns).
- Purges expired `url_cache`/`serper_cache` rows and removes monitored-job duplicates from `url_cache`, adding `expires_at` indexes.
- Runs `VACUUM FULL` + `ANALYZE` during low traffic to reclaim physical heap/TOAST disk space.

---

## 7. Migration 003: Multilingual & Typo-Tolerant Search (`pg_trgm` + `unaccent`)

- SQL migration: [`src/storage/migrations/003_multilingual_typo_search_pg_trgm_unaccent.sql`](../../src/storage/migrations/003_multilingual_typo_search_pg_trgm_unaccent.sql)
- Installs `pg_trgm` + `unaccent` extensions, immutable `bp_unaccent(text)` wrapper, `monitored_jobs.weighted_search_vector` generated column, and GIN indexes `idx_monitored_jobs_weighted_search_vec`, `idx_monitored_jobs_title_trgm`, and `idx_monitored_jobs_company_trgm`.
- `src/storage/monitored_search.py` automatically queries `weighted_search_vector` (with `bp_unaccent`) plus `gin_trgm_ops`-backed trigram (`%`) matching when Migration 003 is present, falling back cleanly to `title_search_vector` on pre-migration databases.

---

## 8. Observability, Dead-Man's Switch & User QA Loop

- **Uptime probe (`/api/health`):** Public `GET /api/health` executes a lightweight `SELECT 1` DB connectivity probe (`200 OK` with `{"status": "ok", "db": "ok"}` when healthy, `503 Service Unavailable` when Postgres is unreachable); `GET /health` remains a fast app-only liveness check.
- **Daily digest & failure alerts (`observability_digest.py`):** [`.github/workflows/daily-health-digest.yml`](../../.github/workflows/daily-health-digest.yml) calls `POST /api/cron/health-digest` once daily at `07:37 UTC` (`37 7 * * *`) and posts summaries to `DISCORD_WEBHOOK_URL` or `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`. Reports:
  - Active jobs per source, `boards_by_source`, and `polled_boards_by_source` (0-job alarms fire only when a provider has at least one actually polled/failed board, ignoring newly discovered unpolled candidates).
  - Live PostgreSQL storage (`db_size_mb`, `db_limit_mb`, `db_usage_pct`) and `failing_boards_count`.
  - Hydration `%`, deterministic + Gemini eligibility coverage (`eligibility_resolved_count`, `eligibility_resolved_pct`, `llm_verified_count`), and MTD/daily Gemini spend.
  - Rolling 7-day `publish_gate_rejections` (`enrichment_job_states` `dead_letter` rows updated within 7 days), `ghost_risk_count`, and `open_reports_count`.
  - High-traffic auto-discovery status (`auto_discovery_paused`, `auto_discovery_pause_reason`, `auto_discovery_board_cap`, `auto_discovery_db_pct_cap`), surfaced as a status banner in `/admin` whenever paused.
- **Loud failure semantics:** `acquire_lease()` raises `DB_ERRORS` on Postgres outages (cron/admin endpoints return `503`, CLI workers exit non-zero), and `/admin` (`AdminDashboard.tsx` / `fetchAdminCoreData`) displays an inline error alert banner whenever `/api/admin/*` returns HTTP 4xx/5xx instead of rendering blank KPIs.
- **User QA Loop (`job_reports`):** `POST /api/reports` records listing issue reports. Once **2 independent reporters** flag the same listing, it transitions to `flagged_review` until an administrator resolves it via `/admin` (`Confirm & Hide` feeds `GET /api/admin/reports/export-eval`; `Dismiss & Restore` returns it to live search).

---

## 9. Legal Compliance, Employer Takedowns & Email Deliverability

- **10-Second Employer Takedown:** Public `/takedown` explains how employers request removal. In `/admin` (Companies panel), clicking **Block (410)** sets `companies.is_blocked = 1`, hiding the company's listings across `/search`, `/api/search`, `/api/search/cards`, and `/api/jobs/{id}`, and returning HTTP `410 Gone` on `/companies/{slug}` and leaf `/jobs/*` pages.
- **NDPA (Nigeria), GDPR (EU/France), PIPEDA (Canada):**
  - Alert sign-ups (`POST /subscribe`) require explicit `consent: true`, store an unguessable `unsubscribe_token`, and never store CVs or unconsented personal data.
  - **One-click unsubscribe:** `GET`/`POST /api/subscriptions/unsubscribe?token=<token>` deactivates alerts immediately without login (rate-limited via `RATE_LIMIT_SUBSCRIBE`).
  - **Instant erasure:** `POST /api/subscriptions/delete` requires `{"token": "..."}` for self-service erasure (`403` for anonymous email-only requests; `{"email": "..."}` erasure is permitted only for authenticated admins) and is rate-limited via `RATE_LIMIT_SUBSCRIBE`.
- **Email Deliverability (Dedicated Sending Subdomain — Day 1 Custom Domain Checklist):**
  When connecting a custom domain (`yourdomain.com`) for job alerts, send exclusively from a dedicated subdomain such as `alerts.yourdomain.com` so transactional/alert reputation is isolated from root domain mail:
  1. **SPF (`TXT` on `alerts.yourdomain.com`):** Authorize only your chosen ESP (e.g., Resend / Postmark / SES) and end with `-all` (hard fail):
     ```text
     v=spf1 include:<esp-spf-domain> -all
     ```
  2. **DKIM (`CNAME` or `TXT` selectors on `alerts.yourdomain.com`):** Publish 2048-bit DKIM keys issued by your ESP and verify aligned `d=alerts.yourdomain.com` signing before sending the first alert.
  3. **DMARC (`TXT` on `_dmarc.alerts.yourdomain.com` and `_dmarc.yourdomain.com`):** Start with `p=quarantine` during week 1 monitoring, then enforce `p=reject`:
     ```text
     v=DMARC1; p=reject; sp=reject; adkim=s; aspf=s; rua=mailto:dmarc@yourdomain.com; pct=100
     ```
  4. **List-Unsubscribe headers:** Include both `List-Unsubscribe: <https://yourdomain.com/api/subscriptions/unsubscribe?token=...>` and `List-Unsubscribe-Post: List-Unsubscribe=One-Click` (RFC 8058) on every alert email.
