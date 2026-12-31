# Changelog

All notable changes to **Bottom Pot**, maintained chronologically from the repository history.

## 2026-12-31 (Salary Display Collapse, /app Role Count Reconciliation & /admin Growth Analytics)

### Features & Fixes
- Collapsed equal-bound salary ranges (`80,000 – 80,000`) to a single figure across structured and string inputs in `formatSalary()` and `formatSalaryParts()`.
- Reconciled `/app` open role counts end-to-end: pushed blocked-company filtering and `(company_name, title)` `DISTINCT ON` deduplication into PostgreSQL CTEs inside `src/storage/feed_query.py`, removed the 600-row direct-paging cliff, defaulted `DEFAULT_POST_AGE` to `'all'` with an explicit `"All open roles"` option in `SearchForm` and `CompactSearchBar`, and unified header/pagination formatting via `frontend/src/lib/roleCounts.ts`.
- Added a lazy-loaded Vercel-style **Growth & Analytics** tab in `/admin` powered by Recharts (`frontend/src/components/ui/chart.tsx` + `AdminGrowthSection.tsx`) and privacy-safe, zero-cookie first-party daily rollups in PostgreSQL (`analytics_daily_events`, `src/storage/analytics_store.py`, `src/api/analytics_routes.py`) with 365-day retention pruning, SEO footprint metrics, aggregated alert topics, and formula-safe subscriber CSV export.

## 2026-12-29 (Zero-Proxy Himalayas, Workday CXS & Salary Fixes, Facet Sync, Hollow-Shell Elimination & Timeout-Proof Gemini)

### Features & Fixes
- Rebuilt `HimalayasConnector` as a strict zero-proxy direct-ATS lead resolver (resolves verified Greenhouse, Ashby, Lever, Workable, Pinpoint, Recruitee, and SmartRecruiters boards using `known_boards`, Greenhouse `company_name`, Ashby/Pinpoint HTML titles, and strict Lever compound-slug checks; never emits `himalayas.app` proxy URLs or skips closed proxy URLs before resolution).
- Added smart Apply flows (direct `mailto:` + copy email for email-based Nigerian roles, direct employer ATS links otherwise) and redesigned shareable `/jobs/...` pages to match Bottom Pot.
- Fixed the `httpx.Response` double-decompression bug in `fetch_public_https_response()` by stripping `content-encoding`, `content-length`, and `transfer-encoding` headers after `aiter_bytes()` decoding, restoring Workday CXS rich HTML extraction.
- Switched full-description salary extraction in `simplify_jobs_connector.py` and `universal_connectors.py` from `parse_text_salary()` to `extract_salary()`, added `U.S.` abbreviation dot and trailing `plus bonus/equity` handling, supported `<ISO> $` prefixes (`CAD $`, `USD $`), stopped bare prose `"day"` from producing `period="day"`, and rejected currencyless/periodless text ranges.
- Aligned `/api/jobs/feed` facet counts (`All` and category tabs, including `ops_growth` and `intern_junior`) with active non-category SQL filters and freshly discovered `posted_at IS NULL` rows, and cleared stale feed tab counts on keyword search.
- Blocked `<120`-char hollow shells at source across `GreenhouseBoardAdapter`, `LeverBoardAdapter`, and `WorkableBoardAdapter` while preserving `present_job_ids`; rejected spam board `workable:weekday-1` and pruned expired Workday and empty shell rows in Neon.
- Stripped HotNigerianJobs title links, `Posted on ... hotnigerianjobs.com --- (0 comments)` bylines, and bold `**Share this job:**` footers in `strip_leaked_board_chrome()` and tracked regressions in `observability_digest.py`.
- Timeout-proofed `eligibility-enrich.yml` (`*/6` schedule, `max_runs=3`, 28m graceful wall-clock cutoff, 45m workflow timeout, 45m lease TTL, and aggregated multi-run summary totals).

## 2026-12-22 – 2026-12-24 (PostgreSQL-Only Consolidation, Neon Egress Hardening & Admin Reliability)

### Architecture & Reliability
- Consolidated storage strictly onto PostgreSQL (`DATABASE_URL` / `POSTGRES_URL`), removing legacy SQLite/CSV runtime fallbacks, live `/search` HTML scraping (`nigerian_scrapers.py`), and dead scaffolding in favor of index-first search and background RSS ingestion (`MyJobMag`, `HotNigerianJobs`).
- Split monolithic API, ATS client, and storage modules into focused sub-modules (`cron_and_auth_routes.py`, `search_routes.py`, `seo_routes.py`, `seo_renderers.py`, `seo_sitemaps.py`, `src/ats/clients/*`, `board_models.py`, `registry_upserts.py`, `search_query_plan.py`).
- Eliminated the 3 primary Neon Postgres egress leaks (~95% daily transfer reduction): switched `BoardMonitor` to lightweight summary queries + selective ID hydration (`get_monitored_job_summaries_for_board` / `BoardCheckResult.present_job_ids`), replaced `canonical_json` Python streaming in `companies_store.py` with SQL `COUNT(*) FILTER (...)` aggregates, and pushed SEO role-hub/sitemap filtering into SQL `jsonb` queries (PR #121).
- Right-sized scheduled GitHub Actions crons (`board-monitor.yml`, `eligibility-enrich.yml`, `global-feeds-sync.yml`) to twice daily (`*/12`) with a 24-hour default board re-check interval (`MONITORING_BOARD_INTERVAL_SECONDS=86400`).
- Made `acquire_lease()` fail loud on database errors (HTTP `503` on cron/admin routes and non-zero CLI exit instead of silent `"lease_busy"` green exits) and added inline API 5xx error banners in `AdminDashboard.tsx` (PR #121).

### Observability, Admin & Discovery Fixes
- Added live PostgreSQL storage metrics (`pg_database_size` MB / `%`), failing-board count, and deterministic/Gemini eligibility coverage metrics to `collect_health_summary()` and `AdminOverviewSection`, and eliminated false-positive `zero_job_alarms` on newly discovered unpolled boards (PR #122).
- Fixed empirical `HotNigerianJobs` `"Unknown Company"` dead-letter churn in `_split_title_company()` (hyphenated employers, generic descriptors before spaced dashes, and multi-position roundup posts) and bounded `publish_gate_rejections` in `observability_digest.py` to a rolling 7-day window (PR #123).
- Added high-traffic search board auto-discovery guardrails (`AUTO_DISCOVERY_MAX_BOARDS=120`, `AUTO_DISCOVERY_MAX_DB_USAGE_PCT=60.0`) enforced in `register_candidates_batch()`, pausing search-driven board growth automatically under high load with a calm status banner in `/admin` (PR #123).

## 2026-12-15 (Step 74 — Search, QA, Compliance, Admin Dashboard, Changelog & Mobile Footer)

### Features
- Add multilingual accent-folded and typo-tolerant search (`pg_trgm` + `unaccent` migration 003 + weighted `tsvector` + SQLite trigram fallback).
- Add free observability & dead-man's switch (`/api/health`, `GET /api/admin/health-summary`, `POST /api/cron/health-digest`, Discord/Telegram webhooks, and daily GitHub Actions digest workflow).
- Add user-powered QA loop (`job_reports` table, `POST /api/reports`, 2-reporter auto-hide, `/admin` confirm/dismiss moderation, golden eval export, and `DetailSheet` report-link wiring).
- Add legal compliance & deliverability readiness (public `/takedown` page, NDPA/GDPR/PIPEDA explicit opt-in consent, one-click unsubscribe and instant erase endpoints, and SPF/DKIM/DMARC subdomain runbook).
- Add prompt injection isolation (`<job_posting>` delimiters + breakout escaping) and XSS HTML sanitization (`sanitize_untrusted_html`) for SSR `/jobs/*` pages.
- Build a full `/admin` Operations Dashboard with live health/hydration/budget KPIs, one-click pipeline triggers, user QA report moderation, company 410 takedown kill-switch, and source alarm visibility.
- Generate complete `CHANGELOG.md` from all repository commits.

### Fixes
- Compact mobile footer vertical spacing across sub-components while preserving `>= 44x44px` mobile touch targets and fixing UTF-8 copyright/separator encoding.

## 2026-12-15 (2 commits)

### Features
- feat: add ghost/repost detector, first-class companies table with kill-switch, and daily free FX normalization
- feat(seo): add SSR leaf/hub pages, JobPosting JSON-LD, sharded sitemaps, Markdown routes, and push indexing

## 2026-12-14 (1 commit)

### Features
- feat: align license, lock down vercel.app SEO/AI crawlers, and harden universal enrichment pipeline

## 2026-12-07 (3 commits)

### Documentation
- docs(workflow): require deleting merged branches in build protocol

### Maintenance & Tooling
- chore(deps-dev): bump @vitejs/plugin-react in /frontend
- chore(deps-dev): bump @playwright/test from 1.65.1 to 1.65.2

## 2026-12-06 (1 commit)

### Documentation
- docs: switch to proprietary source-available license and rewrite README with current hero

## 2026-12-04 (4 commits)

### Features
- feat: treat single specific city with no remote mention as on-site (country-restricted)

### Documentation
- docs: update README with two-tier Gemini eligibility enricher, split-pane UI, and current cron schedules

### Maintenance & Tooling
- chore: log enrichment response to workflow output (#107)

### Other Changes
- Gemini eligibility enricher (isolated cron) + tighter mobile footer (#106)

## 2026-12-03 (3 commits)

### Features
- feat: full-bleed split-pane desktop workspace with pinned detail inspector (#105)
- feat: redesigned search panel, real source logos, jollof particle sync, minimal cursor, and diamond easter egg (#104)
- feat: neon editorial redesign, interactive widgets, and mobile overlay sheet (#103)

## 2026-12-02 (14 commits)

### Features
- feat(monitoring): add 16MB ATS board cap, Greenhouse metadata fallback, and fast permanent-failure rejection
- feat(observability): add monitored/direct-board lane durations and admin-only index_only telemetry

### Performance
- perf(storage): drop full-body search_vector from fresh DDL and add Migration 002 slimming SQL
- perf(storage): stop mirroring monitored jobs to url_cache, omit field_evidence, and prune expired rows
- perf(storage): skip full row rewrites and store_version bumps for unchanged monitored jobs
- perf(storage): slim monitored_jobs canonical_json and stop persisting unused source_evidence
- perf(monitoring): speed up to_markdown and route >8MB Greenhouse boards to bare /jobs fallback
- perf(serper): batch page-1 cache reads and reserve daily budget atomically per search

### Fixes
- fix(cache): detect active method overrides without false positives after monkeypatch.undo()
- fix(tests): await fallback serper enqueue and align conformance, catalog, timeout, and golden tests
- fix(monitoring): raise board_poll_timeout_seconds to 55s and avoid duplicate requirements markdown pass
- fix(providers): fix Recruitee NoneType strip crash, cap Workable detail hydration, parallelize SmartRecruiters pagination, and tune large-board timeouts
- fix(cron): enforce run budget, 330s lease TTL, 2h interval, and multi-batch backlog drain
- fix(search): support dual title-or-location reading for bare ambiguous place words

## 2026-12-01 (12 commits)

### Features
- feat(search): extract unambiguous query locations before title relevance scoring
- feat(db): harden migration 001, skip cold-start PG DDL, and add title_search_vector fallback

### Performance
- perf(registry): batch search-time board registrations into one bounded upsert per request
- perf(direct-boards): add negative cache, registry lookup, probe cap, and per-probe streaming
- perf(search): narrow-column ranking and title search vector for monitored_jobs

### Fixes
- fix(search): include Tier 2d related-role title terms in title_search_vector OR query
- fix(search): stream monitored_store results without blocking on live lanes
- fix(lint): fix 6 branch ruff import errors (I001/F401)

### Maintenance & Tooling
- wip(errors): add safe 422/429/500/503 and SSE error handling
- wip(cron): add fair due-board scheduling, per-board timeout, and workflow retries
- wip(links): add external URL validation and listing_url selection
- wip(search): add search resilience, timeouts, and query validation

## 2026-11-30 (8 commits)

### Maintenance & Tooling
- chore(deps-dev): bump @types/node from 26.6.6 to 26.6.11 in /frontend
- chore(deps-dev): bump oxlint from 1.83.0 to 1.95.0 in /frontend
- chore(deps): bump httpx from 0.28.1 to 0.29.0
- chore(deps-dev): bump vite from 8.3.0 to 8.4.0 in /frontend
- chore(deps-dev): update ruff requirement
- chore(deps-dev): bump @axe-core/playwright from 4.14.0 to 4.14.1
- chore(deps): update beautifulsoup4 requirement from >=4.12.0 to >=4.15.0
- chore(deps): update fastapi requirement from >=0.115.0 to >=0.165.0

## 2026-11-27 (9 commits)

### Features
- feat(copy,seo): implement approved copy deck and route-specific metadata

### Other Changes
- UI refinement, mobile footer compaction, and product-polish pass (Step 70)
- Step 68: keep <br> as single newline in to_markdown to preserve SmartRecruiters golden snapshot
- Step 68 (6/6): sync docs, add L-22 lesson, and refresh README screenshots
- Step 68 (5/6): fix MyJobMag description extraction with real HTML fixtures
- Step 68 (4/6): add plain-language Privacy and Terms pages with readability and a11y checks
- Step 68 (3/6): wire /privacy and /terms routes and rebuild footer columns
- Step 68 (2/6): remove GitHub from user-facing surfaces and default contact/report to email
- Step 68 (1/6): footer grid opacity 0.37, flat country picker, and DetailSheet unknown-value parity

## 2026-11-26 (24 commits)

### Features
- feat(step-67): integrate handoffs, sync docs, and refresh screenshots
- feat(search): raise caps, enforce Serper budgets, add boundary canonicalization, single-flight & cache v2
- feat(eligibility): treat active Nigerian job boards as NG-eligible unless excluded (ADR 0037)
- feat(ws-a): add about accordions, contact route, footer grid, and analytics guard
- feat(run-3): reshape search box, center hero, and streamline mobile results
- feat(run-3): landing hero search, soft-square radius scale, and mobile touch targets

### Fixes
- fix(search): abort single-flight slot on empty leader failure
- fix(e2e): route ws-a screenshots through testInfo.outputPath (L-09)

### Documentation
- docs(process): sync checklists, lessons, index and agent structure docs
- docs(ops): sync architecture, runbook config reference, cron seeding and security docs
- docs(frontend): sync FRONTEND.md layout, admin palette, URL/storage state and sorting
- docs(design): align DESIGN.md and soft-square geometry references

### Maintenance & Tooling
- chore(deps-dev): bump vitest from 4.1.12 to 5.1.1 in /frontend
- chore(deps): bump cn from 0.3.0 to 0.5.2 in /frontend
- chore(deps-dev): bump tailwindcss from 4.0.0 to 4.3.5 in /frontend
- chore(deps): bump actions/setup-python from 5 to 7
- chore(deps): bump actions/setup-node from 4 to 7
- chore(deps): bump @base-ui/react from 1.8.0 to 1.9.0 in /frontend
- chore(frontend): install reui accordion, magicui flickering-grid, and vercel analytics
- chore(deps-dev): bump @types/node from 24.13.5 to 26.6.6 in /frontend
- chore(deps-dev): bump @playwright/test from 1.64.1 to 1.65.1

### Other Changes
- step 67 ws-b: hide user source tags, remove saved-ago stamp, add diamond-miner empty state, verify NG eligibility
- polish(run-3): match SearchForm Filters button surface fill to work-model trigger
- polish(run-3): de-cramp mobile hero/form, unify counter copy, tighten row dots

## 2026-11-25 (6 commits)

### Features
- feat(run-2): domain-agnostic title-first search relevance across all paths
- feat(step-62): polish candidate copy, remove em dashes, upgrade easter egg cursor, and refine guardrails

### Maintenance & Tooling
- chore(run-1): trim unused skills/deps, sync docs, and polish search/results UI
- chore(deps): update lxml requirement from >=5.2.0 to >=6.1.3
- chore(deps): update publicsuffixlist requirement
- chore(deploy): keep eligibility vectors for tsc build and disable FastAPI preset override

## 2026-11-24 (7 commits)

### Features
- feat(step-61): add Neon Postgres storage, batch board upserts, Vercel config, and cron monitor
- feat(step-60): polish search UX, dark monograms, 5% easter egg, prod hardening, and docs
- feat(step-59): overhaul search controls, accessibility contrast, seeker copy, motion, and performance
- feat(step-58): board-first discovery, Nigerian logo/domain extraction, multi-page UI overhaul, and docs updates

### Maintenance & Tooling
- chore(deploy): keep tests/vectors/eligibility.json in Vercel source for frontend tsc build
- chore(deploy): add .vercelignore to keep CLI source uploads minimal and secret-free
- chore(fixtures): redact personal LinkedIn URLs in dotworld_rss.xml

## 2026-11-23 (21 commits)

### Features
- feat(data-dir): configurable BOTTOM_POT_DATA_DIR, WAL-safe backup/check/rehearse CLI, ADR 0030 parity, ops runbook
- feat(frontend): add Logo.dev fallback chain in CompanyMark and footer attribution (6.2)
- feat(logos): add verified company_domain resolution, catalog domains, and logo_coverage report (6.1)
- feat(frontend): isolate legacy eligibility fallback, add shared vectors, and implement freshness UI & tier ordering (5.2)
- feat(freshness,eligibility): add canonical freshness model, backend eligibility endpoint, and read-only freshness report (5.1)

### Fixes
- fix(ats): explicitly re-export is_safe_public_https_url and record L-15
- fix(tests): import is_safe_public_https_url from url_safety and disambiguate mobile divider locator
- fix(storage): deterministically close file-backed sqlite connections on context exit
- fix(eligibility): coerce legacy undisclosed/unknown fields on JobEligibility
- fix(tests): import shared eligibility vectors via ES JSON module for tsc compatibility
- fix(safety): introduce SafetyError hierarchy and prevent safety swallowing across storage, monitoring, and network boundaries (4.6)

### Refactoring
- refactor(monitoring): unify cache repair modules into bounded dry-run-by-default engine (4.5)

### Tests
- test(logos): add domain/coverage tests, mocked Logo.dev E2E, and ADR 0031 docs (6.3)
- test(golden): handle Step 57 additive freshness fields in description extraction replays
- test(eligibility,freshness): add dual-language vectors, freshness tests, E2E tier/divider suite, and docs (5.3)

### Documentation
- docs(step-57-8): rewrite current-state docs, add provider refs, CI gates, and beta readiness
- docs: move historical step logs from docs/steps/ to docs/history/
- docs(safety): enforce SafetyError propagation in CI, clear broad-except debt, and document exception audit (4.6)

### Maintenance & Tooling
- chore(deps): update pydantic-settings requirement
- chore(deps-dev): update mypy requirement
- chore(deps): bump actions/checkout from 4 to 7

## 2026-11-22 (12 commits)

### Features
- feat(providers): extract shared HTTP/SSRF, pagination, and detail-hydration primitives and harden all 9 adapters (4.3c)
- feat(providers): extract canonical 64-hex SHA-256 fingerprint primitive (4.3b)
- feat(providers): extract contract, FailureKind, ReconciliationPolicy, ID drift, and injectable clock (4.3a)
- feat(url_safety): add injectable DnsResolver protocol, SystemDnsResolver, and StaticDnsResolver

### Fixes
- fix(providers): support Workable multi-city rows with exact-duplicate rejection and bind golden test clock

### Refactoring
- refactor(providers): mechanically split board_adapters.py into src/providers/<name>.py (4.4)
- refactor(structure): update imports, operational entrypoints, checkers, and file-structure docs
- refactor(structure): move src/project_files and src/config into domain subpackages (git mv only)

### Tests
- test(conformance): add C1-C12 executable conformance suite exposing pre-refactor defects (4.2)
- test(offline): add real-DNS conftest tripwire, markers, url_safety tests, and hermetic fixes

### Documentation
- docs(providers): update inventory matrix, file structure, and L-03 to post-refactor state
- docs(providers): add pre-refactor 9-provider inventory matrix (4.1)

## 2026-11-21 (14 commits)

### Features
- feat(catalog): add 8 verified global remote and early-career employer boards (28 total)
- feat(catalog): add 10 verified global remote and early-career employer boards with Step 55 fixtures

### Fixes
- fix(eligibility): handle global execution clauses, career-stage hierarchy, and city hubs
- fix(eligibility): handle multi-hub locations, Ashby multi-country remote lists, and perks footer guard

### Refactoring
- refactor: unify src/project_files/config.py into src/config.py

### Tests
- test(api): assert compiled dist and unbuilt frontend shell explicitly (L-10)
- test(e2e): verify 11-country global remote and early-career filter composition
- test(e2e): validate 7-country global and early-career eligibility UX flows

### Documentation
- docs: add Phase 1 repository inventory and docs index
- docs(step56): document verified worldwide revalidation, early-career cross-tab, and 28-board catalog
- docs(step55): record Step 54 audit, global employer coverage expansion, and source catalog sync

### Maintenance & Tooling
- chore(hygiene): add LESSONS.md, replace SHA-provenance rules, add provider freeze, and wire check_repo_hygiene.py
- chore: remove frontend-old, stale urls.txt, and unreferenced design screenshots
- chore: add .editorconfig, enforce LF for fixtures, and tighten .gitignore

## 2026-11-19 (13 commits)

### Features
- feat(boards): add verified direct employer board catalog and offline multi-country fixtures
- feat(ui): add selectable applicant country, eligibility filtering, and separated work/eligibility presentation
- feat(eligibility): add ISO-2 country-aware global applicant eligibility model and API projection
- feat(frontend): add Pinpoint to active platform inventory and v51 migration
- feat(ats): integrate Pinpoint (pinpointhq) monitoring, routing, and enrichment

### Fixes
- fix(fixtures): normalize workable_fairmoney_details.json to LF for cross-platform CI and record PR #54 provenance
- fix(eligibility): recognize AMER/NAMER regions, Wikimedia country lists, and prevent false worldwide overrides
- fix(pinpoint): align board timeout policy and tighten Step 51 evidence audit

### Documentation
- docs(step-54): record global eligibility model, direct employer audit, and catalog updates
- docs: codify global-by-design product principle and country-aware eligibility
- docs(step-51): record global job source discovery audit and update source catalog

### Other Changes
- Step 53: document 11-source global audit and sync catalog (Path B)
- Step 52: audit Pinpoint live performance and align detail enrichment timeout

## 2026-11-18 (5 commits)

### Features
- feat(step-50): remove rejected breezy integration and add job source catalog

### Tests
- test(personio): strengthen ETag request-sequence, ID-drift, and employment-type checks

### Documentation
- docs(step-50): fix 10-check detail accounting and codify global discovery policy
- docs(step-50): reconcile Breezy denominators, HTML probes, catalog & normalization
- docs(step-50): Breezy HR monitoring investigation and feasibility decision

## 2026-11-17 (13 commits)

### Features
- feat(personio): add Step 49 Personio XML monitoring and direct-routing pipeline
- feat(teamtailor): implement Step 47 monitoring adapter, snapshot completeness guard, HTML pagination fallback, and direct routing

### Fixes
- fix(personio): enforce schedule-based employment type and verify empty EN feed against default XML
- fix(tests): handle cross-drive Windows CI temp/workspace paths in dangling symlink test
- fix(teamtailor): harden Step 47 snapshot completeness, XML/pagination checks, and registry auto-promotion

### Documentation
- docs(step-48): correct Personio XML sync-interval guidance and jitter notes
- docs(step-48): reconcile Personio probe counts and bilingual ETag rule wording
- docs(step-48): Personio monitoring and direct-routing investigation
- docs(step-46): add Teamtailor monitoring investigation and feasibility decision
- docs(step-45): record Scenario B database restoration, manifest, and verification

### Maintenance & Tooling
- chore(safety): fix run_prod.ps1 env leak, enforce entrypoint allow-list, and add Windows CI
- chore(safety): default-deny operational DB access and fix CI synthetic safety tests
- chore(safety): enforce permanent multi-layer operational SQLite safety controls, tests, CI, AGENTS.md, and ADR 0030

## 2026-11-16 (11 commits)

### Features
- feat(smartrecruiters): implement Step 45 quality pipeline, monitoring, and direct routing

### Fixes
- fix(e2e): validate fallback tmpdir and protect backup hard-link aliases
- fix(e2e): resolve dangling symlinks/junctions and isolate test tmpdir cleanup
- fix(smartrecruiters,e2e): fail-closed Playwright DB isolation, PLAYWRIGHT_REUSE_SERVER=0 in verify.ps1, and strict numeric posting IDs
- fix(smartrecruiters): enforce identity validation, fail-closed reconciliation, backoff change refresh, and E2E DB isolation

### Documentation
- docs(step-45): record dangling-link hardening, cleanup audit, and backup recovery assessment
- docs(step-45): record final Playwright isolation, strict numeric ID validation, and verified results
- docs(step-45): document PR #42 review corrections and isolated verification results
- docs(steps): fix initial Step 45 doc commit SHA in provenance
- docs(steps): record Step 45 PR URL and provenance
- docs(steps): add Step 45 SmartRecruiters quality pipeline documentation

## 2026-11-15 (10 commits)

### Features
- feat(recruitee): implement Step 43 Recruitee quality pipeline

### Fixes
- fix(recruitee): validate complete offers snapshot in direct discovery
- fix(recruitee): validate explicit offer statuses and register all monitorable direct boards
- fix(recruitee): harden snapshot validation, full-payload hash, and stream accounting

### Documentation
- docs(steps): record Step 44 PR URL, first commit SHA, and clean trailing spaces
- docs(steps): add Step 44 SmartRecruiters monitoring feasibility investigation and real fixtures
- docs(steps): record Step 43 final implementation commit SHA
- docs(steps): record Step 43 final corrective commit SHA
- docs(steps): record Step 43 corrective commit SHA
- docs(steps): record Step 43 commit SHA and PR URL

## 2026-11-14 (8 commits)

### Fixes
- fix(resilience): recheck host readiness after semaphore and preserve active 429 backoff
- fix(workable): route monitoring and direct probing through shared host resilience limits
- fix(workable): tighten monitoring diff detection, detail retry accounting, and 404 lifecycle

### Documentation
- docs(step-42): record PR #39 URL and first commit provenance
- docs(step-42): add Recruitee monitoring feasibility investigation and update Step 41 merge provenance
- docs(step-41): record resilience race-condition follow-up and final verification
- docs(step-41): record shared Workable host resilience integration and final verification
- docs(step-41): record Workable monitoring correctness follow-up and verification results

## 2026-11-13 (9 commits)

### Features
- feat(step-41): implement Workable quality pipeline, api/v2 ingestion, monitoring, and zero-Serper cache repair
- feat(step-39): implement Ashby quality pipeline, square logos, and bounded cache repair

### Fixes
- fix(step-39): return full 64-character SHA-256 digest in _ashby_job_content_hash
- fix(step-39): use full canonical Ashby fields in AshbyBoardAdapter fingerprint

### Documentation
- docs(step-41): record PR URL and commit provenance
- docs(step-39): record full 64-character SHA-256 digest correction and provenance
- docs(step-39): record fingerprint follow-up commit and updated pytest count
- docs(step-39): record Ashby quality pipeline verification and provenance
- docs: reconcile provider quality history and platform inventory

## 2026-11-12 (7 commits)

### Features
- feat(step-37): implement Greenhouse quality pipeline, CDN logos, and bounded cache repair
- feat(step-36): implement Lever quality pipeline across discovery, extraction, eligibility, salary, and logos
- feat(step-35): implement Teamtailor quality pipeline and company logo extraction

### Fixes
- fix(step-37): exclude synthetic slugs from Greenhouse cache repair and board registry
- fix(step-36): add bounded Lever cache repair, edit-safe completeness merge, and audit tests
- fix(frontend): absorb AbortError on superseded ViewTransitions and update Step 35 verification
- fix(teamtailor): enforce per-hop SSRF redirect validation, IP pinning, logo provenance, and requirement headings

## 2026-11-11 (11 commits)

### Features
- feat(workday): complete provider quality pipeline and eligibility framework
- feat(smartrecruiters): complete provider quality pipeline and search relevance gate

### Fixes
- fix(deduplicator): propagate materially improved equal-rank duplicate records
- fix(monitoring): wire production Greenhouse publication dates and verify cross-source contribution
- fix(monitoring): close remaining verification gaps on Greenhouse dates, work-model precedence, and E2E deduplication
- fix(step-32): address final correctness pass for monitoring registry

### Documentation
- docs(step-34): record implementation commit SHA and merge commit SHA
- docs(step-33): record first commit SHA and merge commit SHA
- docs(step-32): remove hardcoded last commit SHA and use live PR head as provenance authority
- docs(step-32): record latest commit record
- docs(step-32): record latest commit record

## 2026-11-10 (6 commits)

### Features
- feat(scrapers): harden Nigerian scrapers and wire up automatic ATS board discovery
- feat(monitoring): add company board registry and independent ATS monitoring engine
- feat(discovery): reconcile 21 platforms, decouple Serper, and harden ATS tenant extraction

### Fixes
- fix(monitoring): resolve Step 32 review gaps with durable FTS5 job store, canonical extraction, and scraper hardening

### Documentation
- docs(step-32): update last commit SHA
- docs(step-32): document global ATS discovery, monitoring engine, and registry implementation

## 2026-11-04 (11 commits)

### Features
- feat(frontend): derive Nigerian boards checkbox from chips and unify selection state

### Documentation
- docs(step-30): record merge commit SHA and provenance
- docs(step-30): update step doc with PR URL and commit SHAs
- docs(readme): rewrite README and capture fresh production UI screenshots
- docs(provenance): record merge SHA for step 29
- docs(provenance): record commit SHAs for step 29
- docs(step-29): record cleanup step log and fix README screenshot link
- docs(provenance): record merge SHA for step 28
- docs(provenance): record PR URL and last commit SHA for step 28
- docs(step-28): record commit SHA in step log

### Maintenance & Tooling
- chore(cleanup): remove dead scripts, unreferenced exports and lockfiles, move compendium, and tighten gitignore

## 2026-11-03 (20 commits)

### Features
- feat(pipeline): wire direct board routing into SearchOrchestrator with deduplication
- feat(ats): company direct board router for Greenhouse, Lever, and Ashby
- feat(frontend): add hotnigerianjobs platform chip and remove legacy checkbox
- feat(backend): unify Nigerian scrapers with platforms filter and retire ngcareers

### Fixes
- fix(tests): freeze models clock in test_myjobmag_golden_replay to stabilize freshness label
- fix(scrapers,salary): route authentic detail salary through shared extractor and remove ad-hoc card regexes
- fix(ats): support Ashby /application URLs and verify order-independent deduplication
- fix(ats): prefer Ashby applyUrl over jobUrl for direct application link
- fix(ats): extract Greenhouse and Ashby structured compensation with tier agreement

### Tests
- test(fixtures): update ashby golden apply_url to reflect authentic applyUrl
- test(query_builder): assert build_ats_queries output contains site:jobs.ashbyhq.com

### Documentation
- docs(provenance): record step 27 merge commit SHA
- docs(provenance): record PR URL and commit SHAs for step 27
- docs(step-27): record step log and verification results
- docs(provenance): record step 26 merge commit SHA
- docs(steps): record red window and clock freeze structure comparison in step 26 log
- docs(steps): record explicit known gaps and operational notes in step 26 log
- docs(steps): record PR URL and provenance metadata in step 26 log
- docs(steps): record commit 4, commit 5, and clock freeze in step 26 log
- docs(steps): record commit 3 and commit 5 in step 26 log

## 2026-11-02 (17 commits)

### Features
- feat(wire,ui): plain partial results notice and anonymous allowlist classification
- feat(sort): structured salary sort strictly scoped to same currency and period
- feat(frontend): alias-matching helper and in-place upsert preserving UI state
- feat(dedup): backend upgrade-only emission for existing jobs without count inflation
- feat(eval): rebuild eval_work_model with production path, per-provider breakdown, and sample sizes

### Fixes
- fix(ats): include Lever opening and additional sections in description
- fix(config): correct Ashby ATS site operator to jobs.ashbyhq.com
- fix(salary_parser): normalize slash-prefixed pay periods and prioritize month over mo
- fix(tests,pipeline): freeze replay clock, restore dedup scenarios, and align pipeline identity
- fix(resilience): apply per-host throttle and 429 backoff to scraper fetch_html

### Tests
- test(e2e): playwright test cases for partial notice and in-place upsert

### Documentation
- docs(steps): record commits 1, 2, and Lever fix in step 26 log
- docs(provenance): record step 25b merge commit SHA
- docs(provenance): record step 25 merge commit SHA
- docs(step-25): record eval retraction, description schema, throttle interval, and test integrity
- docs(eval): reconcile labelled rows, print confusion matrix, and verify test integrity
- docs(step-25): record step 25 eval, frontend upsert, sort and partial notice

## 2026-11-01 (79 commits)

### Features
- feat(wire): add provider_outcomes to DoneEvent, classify in allowlist, and verify frontend tolerance and safe logging
- feat(pipeline): isolate provider failures and collect structured outcomes
- feat(retry): implement bounded retry engine with delay caps, jitter, and Retry-After controls
- feat(scrapers): add search_result and structured outcome tracking to Nigerian scrapers
- feat(enricher): add enrich_ats_page_result and outcome tracking
- feat(ats): add fetch_result and visible degradation to RecruiteeClient
- feat(ats): add fetch_result and visible degradation to BambooHRClient
- feat(ats): add fetch_result and visible degradation to WorkableClient
- feat(ats): add fetch_result and visible degradation to SmartRecruitersClient
- feat(ats): add fetch_result and visible degradation to AshbyClient
- feat(ats): add fetch_result and visible degradation to LeverClient
- feat(ats): add fetch_result and visible degradation to GreenhouseClient
- feat(outcomes): add ExtractionOutcome taxonomy, ADR 0029, and mapping tests
- feat(work-model): handle structured key-value workplace pairs, harden alias lookup and finalize step 23 doc
- feat(dedup): conservative order-independent deduplicator with field-level merging
- feat(identity): separate source-record id and canonical job id
- feat(url): shared URL normalization and provider identifier registry
- feat(wire): derive legacy scalar confidence and expose additive field evidence key
- feat(confidence): add ADR 0028, deterministic confidence scale, and field evidence emission
- feat(enricher): route snippet fallbacks through extraction service
- feat(enricher): route personio embedded json through extraction service
- feat(enricher): route json-ld pages through extraction service
- feat(enricher): route workday cxs through extraction service
- feat(scrapers): route hotnigerianjobs through raw envelope and extraction service
- feat(scrapers): route ngcareers through raw envelope and extraction service
- feat(scrapers): route myjobmag through raw envelope and extraction service
- feat(scrapers): route jobberman through raw envelope and extraction service
- feat(extraction): add structured json-ld extraction to job extraction service
- feat(salary): add adapter hints for nigerian currency and strict m suffix rules
- feat(ats): migrate RecruiteeClient to yield RawJobPosting and extract via JobExtractionService
- feat(ats): migrate BambooHRClient to yield RawJobPosting and extract via JobExtractionService
- feat(ats): migrate WorkableClient to yield RawJobPosting and extract via JobExtractionService
- feat(ats): migrate SmartRecruitersClient to yield RawJobPosting and extract via JobExtractionService
- feat(ats): migrate AshbyClient to yield RawJobPosting and extract via JobExtractionService
- feat(ats): migrate LeverClient to yield RawJobPosting and extract via JobExtractionService
- feat(ats): migrate GreenhouseClient to yield RawJobPosting and extract via JobExtractionService
- feat(extraction): add RawJobPosting envelope and JobExtractionService
- feat(salary): implement structured and deterministic text salary parser with ISO 4217 validation
- feat(models): establish CanonicalJob contract, JobSalary extensions, and CanonicalJobAdapter

### Fixes
- fix(contracts): preserve degradation attributes in canonical adapter and keep allowlist disjoint
- fix(step-23): address pre-merge feedback on work-model, saved-jobs, goldens, and playwright
- fix(salary): resolve $ to USD only without conflicting dollar signals
- fix(datetime): make freshness_label timezone-aware and handle naive datetimes safely (BUG-07)
- fix(work-model): decouple extraction eligibility and pass authentic descriptions from ATS clients (BUG-06-EXT)
- fix(work-model): set is_remote=None on fallbacks and stop passing snippet as workplace_type (BUG-05/BUG-06)
- fix(freshness): use Date not listed when unposted and remove Greenhouse updated_at fallback (BUG-04)
- fix(frontend): treat unknown work model as not specified in filter (BUG-03)
- fix(models): remove USD and year defaults from JobSalary (BUG-02)
- fix(enricher): resolve NameError on Personio page enrichment (BUG-01)

### Refactoring
- refactor(extraction): route fallback and snippet listings through JobExtractionService
- refactor(extraction): move provider branches to smartrecruiters and workable adapters
- refactor(cleaner): centralized idempotent html-to-markdown description cleaner

### Tests
- test(fixtures): update circuit breaker fallback golden fixture with degradation keys
- test(frontend): add wire compatibility tests for nigerian salary objects and legacy strings
- test(22b): snapshot baseline goldens and add synthetic short description fixture
- test(fixtures): add golden replay test asserting equality on all 10 real ATS fixtures

### Documentation
- docs(provenance): record step 24a merge commit SHA
- docs(step-24a): record PR URL and commit SHAs in step log
- docs(step-24a): complete checklist, record verification evidence and provenance
- docs(step-24a): pre-checks, read-only audit doc, and checklist
- docs(provenance): record step 23 PR and merge commit SHAs
- docs(step-23): update commit provenance table with f5b707a
- docs(steps): correct Playwright baselines in 21-22b and refine step 23 work-model finding
- docs(step-23): update commit provenance table with aa5caa3
- docs(step-23): record PR URL and commit SHAs in step documentation
- docs(step-23): add commit 2bd338c to provenance table
- docs(step-23): finalize step documentation and verification provenance
- docs(step-23): pre-check updates, negative tests, and step 23 document
- docs(provenance): record step 22b PR and merge commit SHAs
- docs(provenance): record step 22a PR and merge commit SHAs
- docs(step-22a): record verification results and checklist for canonical contract and ATS migration
- docs(step-21): record PR #24 merge commit SHA and provenance
- docs(step-21): record verified bug fixes and execution proof
- docs(build-protocol): document provenance-only commits exception on main
- docs(audit): record PR URL and merge provenance for Step 20
- docs(audit): rename to Step 20, record approved decisions, and update roadmap to Steps 21-25
- docs(audit): complete Step 01 repository audit and implementation plan

### Maintenance & Tooling
- chore(22b): finalize canonical adapter string compatibility and test assertions
- chore: snapshot pre-migration JobListing output for all real ATS fixtures

## 2026-10-30 (2 commits)

### Documentation
- docs(step-19): add PR URL
- docs(step-19): record provenance

## 2026-10-29 (23 commits)

### Features
- feat(frontend): integrate logo lockup across headers, admin login, and minimal footer
- feat(frontend): add BottomPotLogo component, web icons, and ADR 0023
- feat(frontend): add dedicated Export dropdown in user summary bar
- feat(frontend): add prompt-input composer primitives and upgrade user SearchForm

### Fixes
- fix(frontend): composer mobile layout and parity with the previous form
- fix(pipeline): restore max_results cap for ATS tasks while keeping Nigerian dominance caps
- fix(scrapers): use hostname matching in apply_url blocklist and scope roundup enrichment

### Refactoring
- refactor(frontend): replace logo lockup with symbol-only branding across all headers and login
- refactor(frontend): share the prompt composer and Export dropdown between user and admin

### Tests
- test(frontend): add unit and e2e tests for logo lockup, icons, and footer
- test(frontend): add contract round-trip test for workModel selection, url state, and search query
- test(pipeline): regression tests for result cap and Serper request count
- test(infra): isolate tests from data/cache.sqlite

### Documentation
- docs(step-19): record symbol-only header polish proof and updated contact sheet
- docs(step-19): record header, footer, and logo scope, proof, and contact sheet
- docs(step-17): add PR URL
- docs(step-17): record provenance
- docs(step-17): note ext-1 and user-1 retired, new baselines, known limits
- docs(step-17): record prominent exports and prompt composer scope, proof and contact sheet
- docs(step-18): record PR URL and commit SHAs
- docs(step-18): record search cap fix and sqlite test isolation
- docs(step-16): add PR URL
- docs(step-16): record provenance

## 2026-10-28 (16 commits)

### Features
- feat(frontend): support mailto apply_url targets cleanly in detail sheet and lock e2e cache_only mode
- feat(pipeline): prevent Nigerian scraper preemption of ATS queries and relax Nigerian ATS location dorks
- feat(scrapers): extract direct apply URLs and decoded emails from HotNigerianJobs
- feat(frontend): streamline user workspace heading and submit copy
- feat(marketing): remove sample results table, embedded hero form, and add CTA motion
- feat(api): allowlist-based redaction of the public search stream
- feat(frontend): gate telemetry, provenance and command palette to admin mode

### Documentation
- docs(step-16): record result mix and HNJ extraction scope, proof and metrics
- docs(step-15): add PR URL
- docs(step-15): record provenance
- docs(step-15): record hero cleanup scope, proof and known limits
- docs(step-14): add PR URL
- docs(step-14): record provenance
- docs(step-14): record scope, proof and known limits
- docs(step-12): add PR URL
- docs(step-12): record provenance

## 2026-10-27 (9 commits)

### Features
- feat(frontend): add admin login gate, session verification and admin mode
- feat(auth): implement backend admin security gate and session verification

### Fixes
- fix(routing): implement /search content negotiation and canonical /app workspace URL

### Refactoring
- refactor(frontend): extract workspace render branch into Workspace component

### Tests
- test(e2e): add admin auth specs and e2e admin env
- test(e2e): clear localStorage before navigation in runSearch helper

### Documentation
- docs(step-12): record baseline and renumber follow-up
- docs(step-13): add PR URL
- docs(step-13): record provenance

## 2026-10-26 (8 commits)

### Features
- feat(telemetry): decouple landing and search surfaces with prompt-kit telemetry deck
- feat(landing): rebuild hero with glyph portal and strip internal jargon
- feat(marketing,workspace): reverse-engineer Midday.ai marketing experience and elevate workspace to SOTD caliber

### Documentation
- docs(steps): record PR URL and commit SHA in step 11 log
- docs(steps): record last commit SHA in step 11 log
- docs(plan): step 11 decoupled pages architecture and prompt kit telemetry deck
- docs(steps): record PR URL and commit SHA in step 10 log
- docs(steps): update step-09 provenance with commit SHA

## 2026-10-22 (7 commits)

### Features
- feat: add Markdown previews, Jobberman & HNJ deep scraping, and SaaS shortlist/URL sync
- feat(ui): add Emil Kowalski tactile press states, drawer/modal starting-style transitions, and tooltip timing

### Fixes
- fix(scraper,pipeline): unbundle HotNigerianJobs roundups and wire platform filter

### Documentation
- docs: record PR #12 provenance in Step 08 log
- docs: update README.md and FRONTEND.md for Step 07 capabilities
- docs: record PR #11 provenance in Step 07 log
- docs(steps): record PR #10 merge provenance in step 06 log

## 2026-10-18 (6 commits)

### Features
- feat(ui): craft pass 2 — shadcn foundation, typography system, page shell, command palette
- feat(ui): restore download CSV and download JSON buttons in toolbar

### Fixes
- fix(ui): fix spacing foundation and restore layout structure, keep shadcn components
- fix(ui): overhaul layout spacing, widen page shell to 1140px, and expand list row padding

### Documentation
- docs(steps): record provenance tracking and merge commits for PR #5 and PR #6
- docs(design): update after screenshots with download CSV and JSON buttons in toolbar

## 2026-10-17 (3 commits)

### Features
- feat(ui): redesign with square design system, results workflow and polish

### Maintenance & Tooling
- chore: adopt agent starter (docs, skills, scripts)
- chore: snapshot before redesign with design references

## 2026-10-16 (10 commits)

### Features
- feat(phase-7): implement cohesive design tokens, square chips, and typography polish
- feat(phase-6): implement UI polish, persistence, keyboard nav, density, and responsive layouts
- feat(phase-5.5): fix jobvite extraction and smartrecruiters workplace mapping, update summarize script
- feat: implement Phase 4.5 Workday CXS and Phase 5 cost & robustness optimizations

### Fixes
- fix(config): format .env.example comments to avoid inline parsing errors
- fix(ats): strip /apply suffix and query string from Workday CXS URL derivation

### Refactoring
- refactor(frontend): extract components and helpers from App.tsx

### Documentation
- docs: update README

### Maintenance & Tooling
- chore: ignore temp_clean_clone
- chore(config): add .env.example template and expand .gitignore patterns

## 2026-10-15 (8 commits)

### Features
- feat: complete Phase 1.5 non-job URL dropping and Phase 2 work model resolution with provenance
- feat: elevate dashboard UX, fix normalizer parsers, and add e2e test suite

### Other Changes
- Workday description formatting via to_markdown, summarize_results script, and table width stretch
- Phase 3 follow-ups and Phase 4 UI table layout with resizable columns and markdown details
- Phase 3: description extraction ladder, quality validator, and Teamtailor/Avature body extraction
- Phase 2.5: real API fixtures, drop-rule safety, and eval golden set check
- Phase 1: fix company extraction regex, Avature URL parsing with real shapes, exception logging, and trailing ellipsis stripping
- Phase 0: context, principles, ADRs, skill, and fixture/audit tooling

## 2026-09-11 (3 commits)

### Features
- feat: update ATS platform support and enhance HTTP request handling
- feat: add JSON download functionality and enhance ATS parsing

### Other Changes
- In between a rock and a hard place

## 2026-09-10 (1 commit)

### Refactoring
- Refactor code structure for improved readability and maintainability

## 2026-09-01 (2 commits)

### Features
- feat: implement production-ready FastAPI backend with SSE streaming and Nigerian scrapers

### Other Changes
- Initial commit
