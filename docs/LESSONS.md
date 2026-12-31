# Institutional Memory & Lessons Learned

Every recurring defect or process failure fixed in Bottom Pot is recorded here with the automated mechanism that prevents it from happening again. Read this file before touching code.

---

### L-01: Offline tests used real DNS
- **Symptom:** Fixture-replay and URL validation tests called real `socket.getaddrinfo` via `url_safety.py` and failed whenever DNS/network was unavailable.
- **Root cause:** `url_safety.py` defaulted directly to `socket.getaddrinfo` with no injected test resolver, and `pytest` had no tripwire catching hidden real-network calls.
- **Mechanism that prevents it:** Injectable `DnsResolver` protocol (`SystemDnsResolver` default, explicit-table `StaticDnsResolver`, scoped `use_dns_resolver`) in `url_safety.py`, autouse `socket.getaddrinfo` tripwire in `tests/conftest.py` for non-`@pytest.mark.live` tests, and static network-call check in `scripts/check_repo_hygiene.py`.
- **Where it is enforced:** `src/safety/url_safety.py`, `tests/conftest.py`, `tests/test_url_safety.py`, `pyproject.toml`, and `scripts/check_repo_hygiene.py` (`check_offline_test_network_discipline`).

### L-02: Test teardown deleted the operational database
- **Symptom:** Running Playwright E2E and a TDD startup test against an inherited `SQLITE_DB_PATH` erased `data/cache.sqlite` while leaving older backups intact.
- **Root cause:** Inherited DB environment variables flowed into test servers and an unguarded teardown `unlink()` ran against the operational database path.
- **Mechanism that prevents it:** Six-layer defense-in-depth isolation (`ADR 0030`), default-deny operational runtime grants, external `BOTTOM_POT_DATA_DIR` support across repo and OS data directories (`ADR 0032`), `SafetyError` non-swallowing invariant (`docs/exception-audit.md`), and static + AST checks blocking broad exception swallowing or `SafetyError` catching without re-raise.
- **Where it is enforced:** `src/core/exceptions.py`, `src/core/data_dir.py`, `src/safety/db_safety.py`, `playwright.config.js`, `tests/conftest.py`, `scripts/check_db_safety.py` (`check_safety_error_propagation`), `tests/test_operational_db_safety.py`, and `scripts/check_repo_hygiene.py` (`check_safety_broad_excepts`, `check_forbidden_tracked_files`).

### L-03: The same provider bug was fixed separately in several providers
- **Symptom:** Nine monitored ATS adapters in `board_adapters.py` (4,313 lines) duplicated HTTP fetches, completeness checks, hashing, ETag handling, error classification, and cache repair across separate code paths.
- **Root cause:** No shared executable provider contract or shared snapshot/fingerprint/closure primitives existed across adapters.
- **Mechanism that prevents it:** Parametrized conformance suite across all nine monitored providers (`tests/conformance/` C1–C12), shared provider primitives (`src/providers/{contract,fingerprint,http,pagination,detail_hydration}.py`, `src/core/clock.py`), per-provider module split (`src/providers/<name>.py`), unified dry-run-by-default cache repair engine (`src/monitoring/cache_repair/engine.py`), and per-module line-limit enforcement.
- **Where it is enforced:** `tests/conformance/test_provider_conformance.py`, `src/providers/contract.py`, `src/monitoring/cache_repair/engine.py`, `tests/test_cache_repair_engine.py`, and `scripts/check_repo_hygiene.py` (`check_source_module_line_limits`).

### L-04: Docs recorded their own commit SHAs, causing ~20 churn commits
- **Symptom:** Step logs and protocol docs required first/last/merge commit SHAs inside committed files, forcing repeated follow-up bookkeeping commits after merge.
- **Root cause:** `AGENTS.md`, `BUILD_PROTOCOL.md`, and `docs/agents/PROJECT_COMPENDIUM.md` mandated writing self-referential commit SHAs into committed markdown files.
- **Mechanism that prevents it:** Replace the rule so provenance is the PR number and merge commit recorded in the PR description after merge, backed by a CI regex gate rejecting commit SHAs in active docs.
- **Where it is enforced:** `AGENTS.md`, `BUILD_PROTOCOL.md`, and `scripts/check_repo_hygiene.py` (`check_no_commit_shas_in_docs`).

### L-05: A step shipped a different scope than the owner's brief
- **Symptom:** PR #56 shipped provider and catalog expansion while the owner's Step 56 brief asked for reliability work.
- **Root cause:** Nothing in repo rules or PR workflows forced the executing agent to restate the owner's assigned scope or halt unapproved provider expansion.
- **Mechanism that prevents it:** Mandatory owner-scope restatement at the top of every PR body (`AGENTS.md`) and an active **Provider Freeze** prohibiting new ATS providers or employer boards until the owner lifts it.
- **Where it is enforced:** `AGENTS.md` (Mandatory Agent Checklist & §6).

### L-06: Display strings were parsed instead of structured data (`Paystack (+N more)`)
- **Symptom:** Frontend TypeScript eligibility logic (`frontend/src/lib/eligibility.ts`) duplicated and drifted from backend extraction (`eligibility_extractor.py`), misclassifying truncated display strings despite ADR 0003.
- **Root cause:** Eligibility logic lived in both Python and TypeScript without shared cross-language test vectors or strict backend authority.
- **Mechanism that prevents it:** Backend (`src/extraction/eligibility_extractor.py`, `src/extraction/eligibility_labels.py`, `POST /api/eligibility/evaluate`) owns authoritative `objective_scope_label` and `applicant_assessment`; legacy TypeScript logic is isolated to `frontend/src/lib/legacyEligibilityFallback.ts`; shared vectors in `tests/vectors/eligibility.json` are verified by both `pytest` (`tests/test_eligibility_vectors.py`) and `vitest` (`frontend/src/lib/__tests__/eligibilityVectors.test.ts`).
- **Where it is enforced:** `ADR 0003`, `tests/vectors/eligibility.json`, `POST /api/eligibility/evaluate`, and backend/frontend vector suites.

### L-07: Stale postings were presented as current
- **Symptom:** Live audit showed 9 of 12 "worldwide" roles on Metabase and Railway were stale-but-published (162–2,384 days old), appearing alongside genuinely fresh openings.
- **Root cause:** The canonical job model had only a raw posting date and lacked freshness tiers, age visibility, and freshness-first default ranking.
- **Mechanism that prevents it:** Canonical `FreshnessTier` (`fresh <= 30d`, `recent <= 90d`, `stale > 90d`, conservative `evergreen` only on explicit ATS flag or statement), freshness-first default ordering (`src/extraction/freshness.py`, `frontend/src/lib/freshness.ts`, `frontend/src/lib/sort.ts`), visible age badges + `"Older postings"` divider before stale roles, read-only `scripts/report_freshness.py`, and Playwright E2E regression tests.
- **Where it is enforced:** `src/extraction/freshness.py`, API allowlist/SSE/registry hydration, frontend UI/sorting, `tests/test_freshness.py`, `frontend/src/lib/__tests__/freshness.test.ts`, and `tests/e2e/bottom-pot.spec.js`.

### L-08: Fixtures and comparison screenshots grew to 95+ MB of repo bloat
- **Symptom:** Tracked docs accumulated 62+ MB of unreferenced before/after screenshots (442 PNGs) and 35+ MB of third-party fixtures, plus stale root artifacts (`frontend-old/`, `urls.txt`).
- **Root cause:** No asset size budget, top-level allow-list, documentation reachability check, or third-party data ledger existed in CI.
- **Mechanism that prevents it:** Top-level allow-list, 500 KB per-image/fixture size budgets, `THIRD_PARTY_DATA.md` tracking (Phase 8), docs link & reachability checks, and CI hygiene gates.
- **Where it is enforced:** `scripts/check_repo_hygiene.py` (`check_top_level_allowlist`, `check_asset_size_budgets`, `check_docs_links`, `check_docs_reachability`, `check_forbidden_tracked_files`).

### L-09: E2E tests wrote screenshots into tracked `docs/design/after/`
- **Symptom:** Running Playwright (`tests/e2e/bottom-pot.spec.js` step 28) silently modified tracked PNGs in `docs/design/after/`, leaving a dirty working tree on every local verification run.
- **Root cause:** The test passed hardcoded tracked repo paths to `screenshot({ path: ... })` instead of Playwright's isolated `testInfo.outputPath(...)`.
- **Mechanism that prevents it:** Route all Playwright test screenshot outputs through `testInfo.outputPath(...)` inside gitignored test artifact folders.
- **Where it is enforced:** `tests/e2e/bottom-pot.spec.js` and `git status` clean-tree verification in `AGENTS.md`.

### L-10: Legacy `frontend-old/` masked a broken unbuilt-frontend assertion in backend CI
- **Symptom:** Removing legacy `frontend-old/` caused `test_frontend_assets_are_served` to pass locally (where `frontend/dist` existed) while failing in CI (where `frontend/dist` was not built before `pytest`), because the test checked `"assets/" or "styles.css"`.
- **Root cause:** `tests/test_api_endpoints.py` accepted deleted `frontend-old/styles.css` instead of explicitly testing both the compiled `frontend/dist` (`assets/`) and clean-checkout unbuilt `frontend/index.html` (`/src/main.tsx`) paths.
- **Mechanism that prevents it:** Assert both unbuilt source fallback (`/src/main.tsx`) and compiled `dist` (`assets/`) explicitly, rejecting legacy `styles.css`.
- **Where it is enforced:** `tests/test_api_endpoints.py` (`test_frontend_assets_are_served`, `test_frontend_unbuilt_source_fallback_and_compiled_dist_selection`).

### L-11: Logo fallbacks must never guess domains or leak ATS hosts
- **Symptom:** API-only ATS job listings without HTML-scraped logos fell back immediately to monograms, while naive URL host extraction or company-name guessing risks rendering ATS logos or wrong-company marks (`ADR 0001`).
- **Root cause:** No centralized public-suffix domain resolver or explicit ATS host deny-list existed between backend catalog/apply URLs and `CompanyMark.tsx`.
- **Mechanism that prevents it:** `src/extraction/domain_extractor.py` resolves `company_domain` strictly from verified catalog boards (`employer_board_catalog.py`) or non-ATS `apply_url` registrable hosts via `publicsuffixlist`, while `CompanyMark.tsx` orders `api -> Logo.dev (fallback=404) -> monogram` without backend image proxying or secret `sk_` key exposure.
- **Where it is enforced:** `ADR 0031`, `src/extraction/domain_extractor.py`, `scripts/logo_coverage.py`, `frontend/src/lib/logo.ts`, `tests/test_company_domain_and_logo_coverage.py`, and Playwright Logo.dev fallback tests.

### L-12: Operational SQLite needs external storage and WAL/SHM-safe recovery before mutations
- **Symptom:** Operational SQLite state defaulted inside the source checkout (`data/cache.sqlite`) with no backup, integrity-check, or restore-rehearsal utility, and plain file copies risk splitting live `-wal`/`-shm` transactions.
- **Root cause:** Storage settings lacked an outside-repo `BOTTOM_POT_DATA_DIR` default/override and lacked an online `sqlite3.Connection.backup()` + rehearsal CLI protected under `ADR 0030`.
- **Mechanism that prevents it:** `src/core/data_dir.py` defaults new production installs outside the repo while keeping legacy `data/cache.sqlite` working until migrated, `src/safety/db_safety.py` + `playwright.config.js` + `tests/conftest.py` extend all `ADR 0030` layers to `BOTTOM_POT_DATA_DIR`, and `src/storage/db_backup.py` / `scripts/db_backup.py` provide WAL/SHM-consistent backups, integrity checks, and disposable restore rehearsal (`docs/operations/RUNBOOK.md`).
- **Where it is enforced:** `src/core/data_dir.py`, `src/safety/db_safety.py`, `src/storage/db_backup.py`, `scripts/db_backup.py`, `scripts/check_db_safety.py`, `tests/test_data_dir_and_backup.py`, and `docs/operations/RUNBOOK.md`.

### L-13: Python `with sqlite3.connect(...)` does not close connections on exit
- **Symptom:** `tests/test_freshness.py::test_registry_hydrates_freshness_timestamps_and_orders_results` flaked on Windows CI when a read-only `report_from_sqlite()` call observed DB file bytes changing due to an asynchronous WAL checkpoint triggered during GC.
- **Root cause:** `CacheStore._get_connection()` and `CompanyBoardRegistry._get_connection()` returned raw `sqlite3.Connection` objects; Python's `with sqlite3.Connection:` commits or rolls back transactions on `__exit__` without calling `.close()`, leaving WAL connections open until GC collected them.
- **Mechanism that prevents it:** Route file-backed store and registry connections through `managed_sqlite_connection` (`src/storage/sqlite_conn.py`), a `@contextmanager` that preserves `with conn:` transaction semantics while deterministically calling `conn.close()` in `finally`.
- **Where it is enforced:** `src/storage/sqlite_conn.py`, `src/storage/cache_store.py`, `src/storage/company_board_registry.py`, and `tests/test_data_dir_and_backup.py` (`test_store_and_registry_deterministically_close_sqlite_connections_without_gc`).

### L-14: Explicit invalid token overrides must never silently fall back to configured env keys
- **Symptom:** Passing an invalid or secret (`sk_`) override token to `getConfiguredLogoDevToken(override)` fell through to `VITE_LOGO_DEV_TOKEN` whenever a local `.env.local` publishable key was set.
- **Root cause:** `getConfiguredLogoDevToken` checked `if (isValidPublishableLogoDevToken(overrideToken))` without returning `null` when a non-empty invalid override was explicitly supplied.
- **Mechanism that prevents it:** Explicit non-empty overrides are validated in isolation and return `null` on failure without env fallback; covered by Vitest regression assertion with stubbed `VITE_LOGO_DEV_TOKEN`.
- **Where it is enforced:** `frontend/src/lib/logo.ts` (`getConfiguredLogoDevToken`) and `frontend/src/lib/__tests__/companyMark.test.tsx`.

### L-15: `ruff --fix` (`F401`) stripped an implicit cross-module re-export
- **Symptom:** Running `ruff --fix` removed `from src.safety.url_safety import is_safe_public_https_url` from `src/ats/ats_url_parser.py`, breaking 33 offline tests across Teamtailor, Greenhouse, and description extraction with `AttributeError: module 'src.ats.ats_url_parser' has no attribute 'is_safe_public_https_url'`.
- **Root cause:** Cross-module callers (`src/ats/ats_page_enricher.py`, `src/discovery/search_pipeline.py`) and `monkeypatch.setattr` tests accessed `ats_url_parser.is_safe_public_https_url` as a module attribute while `ats_url_parser.py` lacked an explicit PEP-484 `as` re-export or `__all__` declaration.
- **Mechanism that prevents it:** Mark intentional cross-module re-exports explicitly with `from ... import sym as sym` (or `__all__`), verify autofix import removals against module attribute callers before committing, and guard the re-export with a regression test.
- **Where it is enforced:** `src/ats/ats_url_parser.py`, `tests/test_ats_url_parser.py`, and CI `ruff check` + `pytest` gates.

### L-16: Nigerian post-enrichment `apply_url` mutations skipped domain re-resolution and board logos
- **Symptom:** Nigerian board listings updated `listing.apply_url` to direct ATS/employer URLs or corporate `mailto:` links inside detail enrichment after Pydantic validation, leaving `company_domain` as `None`, while Jobberman `@graph` JSON-LD / `i.roamcdn.net/kazi/` and MyJobMag `li.job-logo img` logos went unextracted alongside placeholder SVG traps.
- **Root cause:** `JobListing._resolve_company_domain` ran once during initial model construction (before detail scraping), `resolve_company_domain` did not map ATS apply URLs back to curated catalog domains or corporate `mailto:` hosts, and `logo_extractor.py` gated out `jobberman` and `myjobmag`.
- **Mechanism that prevents it:** Explicitly call `refresh_listing_identity_from_apply_url()` after post-extraction `apply_url` updates, add `extract_corporate_mailto_domain()` (blocking freemail and aggregator hosts), unwrap JSON-LD `@graph` `@id` links, and extract validated Jobberman/MyJobMag logos while rejecting `anonymous-employer-logo.svg`, `dashboard-default.svg`, and `sdc-bn` ads.
- **Where it is enforced:** `src/extraction/domain_extractor.py`, `src/extraction/logo_extractor.py`, `src/discovery/nigerian_scrapers.py`, `tests/test_company_domain_and_logo_coverage.py`, and `tests/test_nigerian_enrichment_fixtures.py`.

### L-17: Base UI overlay defaults caused misaligned triggers, green menu hover floods, and clipped labels
- **Symptom:** `SelectContent` centered/overlapped its trigger via `alignItemWithTrigger={true}` and clipped labels with `w-(--anchor-width)`, while `DropdownMenuItem` used `rounded-md` and `focus:bg-accent focus:text-accent-foreground` (flooding hovered menu items dark green).
- **Root cause:** Generated Base UI primitive wrappers kept generic upstream positioning defaults and shadcn `accent` background tokens that mapped to forest green in `index.css`.
- **Mechanism that prevents it:** Default `SelectContent`, `DropdownMenuContent`, and `PopoverContent` to `align="start"`, `side="bottom"`, `sideOffset={4}`, `alignItemWithTrigger={false}`, width constrained cleanly to trigger bounds, soft-square corners (`8px` overlay containers / `4px` items per [`DESIGN.md`](../DESIGN.md) and [`frontend/src/index.css`](../frontend/src/index.css)), and neutral `var(--surface-hover)` item highlights, guarded by Vitest and Playwright popup geometry/hover checks.
- **Where it is enforced:** `frontend/src/components/ui/{select,dropdown-menu,popover}.tsx`, `frontend/src/lib/__tests__/routerAndOverlays.test.tsx`, and `tests/e2e/bottom-pot.spec.js`.

### L-18: Tailwind v4 `dark:` defaults to OS `prefers-color-scheme`, not `.dark` class
- **Symptom:** Without `@custom-variant dark (&:where(.dark, .dark *));`, hardcoded `dark:*` classes (including the Hybrid badge in `ResultsTable.tsx` and reversed logos in `BottomPotLogo.tsx`) follow OS dark mode even when Bottom Pot is switched to Light mode, yielding unreadable low-contrast text on warm cream or bright white monogram tiles on obsidian tables.
- **Root cause:** Tailwind v4 defaults the `dark:` variant to `@media (prefers-color-scheme: dark)` rather than the `.dark` class toggled on `document.documentElement`, while `MONOGRAM_PALETTES` in `storage.ts` used fixed light-mode hex values.
- **Mechanism that prevents it:** Declare `@custom-variant dark (&:where(.dark, .dark *));` at the top of `frontend/src/index.css`, style semantic badges and `CompanyMark` monogram tiles exclusively via `.dark`-aware CSS tokens verified for WCAG AA in both themes, and verify theme contrast in E2E under mismatched OS `colorScheme`.
- **Where it is enforced:** `frontend/src/index.css`, `frontend/src/lib/storage.ts`, `frontend/src/components/{ResultsTable,ResultsCards,BottomPotLogo}.tsx`, `frontend/src/lib/__tests__/promptInput.test.tsx`, and `tests/e2e/bottom-pot.spec.js`.

### L-19: Search entry CTAs must always open a fresh form without stale state or closures
- **Symptom:** Clicking `"Open search"` (`/` closing CTA or Header on subpages), `"Start searching"` (`/product`, `/sources`, `/about`), or Footer `"Search jobs"` kept `screen === 'delivery'` from restored `bp.savedResults`, dropping users back into old results; quick platform buttons on `/sources` also ran `executeSearch()` in a `setTimeout` reading a stale `selectedPlatforms` closure.
- **Root cause:** Route-level CTA links called `navigateTo('search')` without resetting `screen` and `onlySavedJobs`, and `/sources` platform launch buttons relied on deferred state reads instead of passing explicit platform overrides.
- **Mechanism that prevents it:** Route primary search entry CTAs through `handleStartNewSearch()` / `handleNewSearch()` to clear `onlySavedJobs`, `selectedJob`, active query inputs, and `screen` to `'form'`, and pass `platformsOverride` directly into `executeSearch` instead of relying on post-navigation `setTimeout` closures.
- **Where it is enforced:** `frontend/src/App.tsx`, `frontend/src/components/{Header,Footer,Workspace}.tsx`, and `tests/e2e/bottom-pot.spec.js`.

### L-20: Search relevance must be domain-agnostic and title-first across all discovery paths
- **Symptom:** Searching `"Backend"` or non-tech roles returned unrelated jobs (`"Technical Account Manager I"` mentioning `"backend"` in the body), while `_IRRELEVANT_DOMAINS` and tech-only heuristics wrongly penalized non-tech queries and bypassed monitored-store / Nigerian-scraper paths.
- **Root cause:** `classify_relevance` matched body text (`WEAK`), used substring checks (`"ai"` in `"email"`), hardcoded tech exclusion terms, and only ran on the Serper path while monitored FTS5/LIKE and Nigerian scrapers bypassed the gate.
- **Mechanism that prevents it:** Enforce one shared title-first two-tier relevance helper (`filter_and_rank_by_relevance`, with `RELEVANCE_MODE=filter|off` rollback switch) across monitored store (3x SQL fetch with title-priority ordering), Serper, and Nigerian scrapers, with body-only exclusion, domain-agnostic normalization, Tier 1 > Tier 2 > freshness ordering, and regression tests covering all three paths. (Note: `_search_direct_boards` in `src/discovery/search_pipeline.py` currently does not route through `filter_and_rank_by_relevance` or read `RELEVANCE_MODE`.)
- **Where it is enforced:** `src/extraction/relevance_classifier.py`, `src/discovery/search_pipeline.py`, `src/storage/company_board_registry.py`, `tests/test_relevance_classifier.py`, and `tests/test_search_relevance_gate.py`.

### L-21: Model field defaults on request schemas silently override raised runtime Settings caps
- **Symptom:** Raising `Settings.max_results` (or the `MAX_RESULTS` environment variable) had no effect on `/search` results, which remained silently capped at `100`.
- **Root cause:** `SearchParams.max_results` defaulted to `100` in `src/core/models.py`, `src/api/main.py` omitted `max_results` when constructing `SearchParams`, and `SearchOrchestrator.run()` computed `min(params.max_results, settings.max_results)` unconditionally without checking `"max_results" in params.model_fields_set`.
- **Mechanism that prevents it:** Resolve the effective cap through `compute_effective_max_results()` (`src/discovery/search_canonicalizer.py`), checking `"max_results" in params.model_fields_set and params.max_results is not None` so callers that omit `max_results` inherit `settings.max_results` while explicit caller caps stay bounded by `settings.max_results`, guarded by `tests/test_search_caps_and_canonical_cache.py`.
- **Where it is enforced:** `src/core/models.py`, `src/discovery/search_canonicalizer.py`, `src/discovery/search_pipeline.py`, and `tests/test_search_caps_and_canonical_cache.py`.

### L-22: User-facing surfaces never link to the repository; feedback goes by email only
- **Symptom:** Footer links, `/contact`, and `DetailSheet` fallback report links pointed product users to the GitHub issue tracker or public repository, even though Bottom Pot is presented as a standalone product whose repository is public only for CI.
- **Root cause:** Early fallbacks hardcoded GitHub repository and issue-tracker URLs whenever optional environment overrides were unset.
- **Mechanism that prevents it:** Route all user-facing contact and listing issue reports through `DEFAULT_CONTACT_EMAIL` (`mailto:richmondsogo@gmail.com` in `contactConfig.ts`, overridable via `VITE_CONTACT_EMAIL` / `VITE_REPORT_PROBLEM_URL`), remove all repository links and "open source" wording from public pages and the footer, and verify compiled production assets plus component outputs contain zero repository links.
- **Where it is enforced:** `frontend/src/lib/contactConfig.ts`, `frontend/src/lib/reportLink.ts`, `frontend/src/pages/{ContactPage,AboutPage,PrivacyPage,TermsPage}.tsx`, `frontend/src/components/Footer.tsx`, `frontend/src/lib/__tests__/{wsAContactFooterAnalytics,logoAndFooter,reportLink}.test.{ts,tsx}`, and `tests/e2e/{ws-a-marketing,bottom-pot}.spec.js`.

### L-23: Full-blob Postgres egress in background polls and silent DB error swallowing masked a Neon quota outage
- **Symptom:** Neon Free Tier exceeded its 5 GB/month public network transfer limit in 22 days (~250 MB/day with minimal human traffic), suspending compute; GitHub Actions workers still exited `0` (green) printing `{"ok": true, "skipped": "lease_busy"}`, and `/admin` rendered blank metrics with no error banner.
- **Root cause:** `BoardMonitor.check_single_board` unconditionally fetched full `description`/`requirements`/`canonical_json` rows via `get_monitored_jobs_for_board` on every 3h poll; `_recompute_rates_for_slug` streamed every company `canonical_json` into Python; `seo_sitemaps.py` fetched 2,000 `canonical_json` blobs on hub/sitemap crawls; `acquire_lease()` caught `DB_ERRORS` and returned `False`; and `AdminDashboard.tsx` ignored non-2xx responses in `fetchCore()`.
- **Mechanism that prevents it:** Use lightweight `get_monitored_job_summaries_for_board` + selective `get_monitored_jobs_by_ids` + `BoardCheckResult.present_job_ids` in `board_monitor.py` / `greenhouse.py` / `smartrecruiters.py` / `workable.py`; compute company rates, admin job eligibility columns, RSS closing dates, and hub sitemaps via SQL aggregates/`jsonb` extraction; run scheduled workers twice daily (`*/12`) with a 24h board re-check interval; propagate `DB_ERRORS` from `acquire_lease()` (HTTP `503` on cron/admin endpoints, non-zero exit in CLI workers); and surface HTTP 5xx/503 failures visibly via `fetchAdminCoreData` + an inline alert banner in `AdminDashboard.tsx`.
- **Where it is enforced:** `src/storage/{board_models,company_board_registry,companies_store,neon_retention,admin_ops_store}.py`, `src/monitoring/board_monitor.py`, `src/providers/{contract,greenhouse,smartrecruiters,workable}.py`, `src/api/{seo_sitemaps,cron_and_auth_routes,admin_routes}.py`, `.github/workflows/{board-monitor,global-feeds-sync,eligibility-enrich}.yml`, `frontend/src/components/{AdminDashboard.tsx,admin/adminApi.ts}`, `tests/test_egress_and_reliability.py`, and `frontend/src/lib/__tests__/adminApi.test.ts`.

### L-24: Restrictive RSS title regex caused `"Unknown Company"` dead-letter churn and unbounded search auto-discovery risked storage creep
- **Symptom:** `HotNigerianJobs` postings with hyphenated employer names (`Federal University Oye-Ekiti`), generic descriptor prefixes (`at a ... Company - Real Employer`), or roundup titles (`<Company> Job Recruitment (N Positions)`) fell back to `"Unknown Company"`, failing the publish gate into `dead_letter`; separately, high-traffic Serper fallback searches had no automatic board/storage cutoff.
- **Root cause:** `_split_title_company()` banned `-` in the employer group and lacked roundup/generic-descriptor handling; `observability_digest.py` counted all-time `dead_letter` rows toward `healthy`; and `register_candidates_batch()` had no board-count or DB-storage ceiling.
- **Mechanism that prevents it:** Update `_split_title_company()` against real production title patterns, bound `publish_gate_rejections` in `observability_digest.py` to a rolling 7-day window, and enforce `evaluate_auto_discovery_guard()` (`AUTO_DISCOVERY_MAX_BOARDS=120`, `AUTO_DISCOVERY_MAX_DB_USAGE_PCT=60.0`) in `register_candidates_batch()` with an automatic notice banner in `/admin` when paused.
- **Where it is enforced:** `src/discovery/universal_connectors.py`, `src/storage/company_board_registry.py`, `src/monitoring/observability_digest.py`, `src/core/settings.py`, `frontend/src/components/admin/{adminApi.ts,adminTypes.ts,AdminOverviewSection.tsx}`, `tests/test_egress_and_reliability.py`, and `frontend/src/lib/__tests__/adminApi.test.ts`.

### L-25: `httpx.Response` double-decompressed already-decoded bytes
- **Symptom:** Valid gzipped Workday CXS and HTML fallback responses failed with `httpx.DecodingError: Error -3 while decompressing data: incorrect header check`.
- **Root cause:** `fetch_public_https_bytes()` already decoded response bodies while streaming `aiter_bytes()`, but `fetch_public_https_response()` passed raw upstream `content-encoding`, `content-length`, and `transfer-encoding` headers into `httpx.Response(...)`, triggering a second decompression pass inside `httpx.Response.__init__`.
- **Mechanism that prevents it:** Strip `content-encoding`, `content-length`, and `transfer-encoding` via `multi_items()` inside `fetch_public_https_response()` before constructing `httpx.Response`, guarded by a gzipped Workday CXS regression test.
- **Where it is enforced:** `src/safety/url_safety.py`, `src/ats/clients/workday.py`, and `tests/test_simplify_myjobmag_and_og.py`.

### L-26: Full descriptions in `parse_text_salary` and unfiltered feed facets skewed live UX
- **Symptom:** Multi-paragraph descriptions dropped disclosed salaries whenever words like `"bonus"` or `"2+ years of experience"` appeared elsewhere; qualified `"CAD $"` lost its currency and stray prose `"day"` set `period="day"`; header totals (`40 of 2,750 open roles`) disagreed with category tab counts (`All 5,803`) while `Ops & Growth` and `Intern / Junior` showed no counts.
- **Root cause:** `simplify_jobs_connector.py` and `universal_connectors.py` called `parse_text_salary()` directly on full descriptions, `extract_salary()` matched bare prose words in `label_context` and missed `<ISO> $` prefixes, and `_query_facets()` ran unfiltered without emitting composite tab keys.
- **Mechanism that prevents it:** Route full descriptions through `extract_salary()` with explicit-only `_LABEL_PERIOD_PATTERNS`, qualified `<ISO> $` currency matching, impossible-rate guards, and no currencyless/periodless text ranges; scope `_query_facets()` to all non-category SQL filters and emit `ops_growth` / `intern_junior` while clearing `feedFacets` on keyword search.
- **Where it is enforced:** `src/extraction/salary_parser.py`, `src/discovery/{simplify_jobs_connector,universal_connectors}.py`, `src/storage/feed_query.py`, `frontend/src/hooks/useSearchSession.ts`, `tests/test_compact_storage_and_feed.py`, and `tests/test_simplify_myjobmag_and_og.py`.

### L-27: Board adapters emitted `<120`-char hollow shells and multi-run enrichers lacked a wall-clock cutoff
- **Symptom:** Oversized Greenhouse `metadata_only` fallbacks, Workable `widget_fallback` overflow rows, and blank Lever postings accumulated `1,102` empty active rows in Neon, while multi-run free-tier Gemini enrichment risked hitting GitHub Actions `timeout-minutes` with a shorter lease TTL.
- **Root cause:** Board adapters emitted unhydrated rows without checking `len(description) >= 120`, and `eligibility_enricher.py` ran sequentially with a 10-minute lease and no wall-clock exit check inside a 35-minute workflow.
- **Mechanism that prevents it:** Enforce `len(description) >= 120` in `greenhouse.py`, `lever.py`, and `workable.py` while returning `present_job_ids` so hydrated mega-board roles remain tracked; run `eligibility-enrich.yml` every 6h (`*/6`) with `max_runs=3`, a 28-minute graceful wall-clock cutoff, and matching 45-minute lease TTL and job timeout.
- **Where it is enforced:** `src/providers/{greenhouse,lever,workable}.py`, `src/monitoring/eligibility_enricher.py`, `.github/workflows/eligibility-enrich.yml`, `tests/test_egress_and_reliability.py`, and `tests/test_simplify_myjobmag_and_og.py`.

### L-28: Equal-bound salary formatting and raw-vs-deduped `/app` feed totals diverged across layers
- **Symptom:** Equal-bound salaries rendered as `80,000 – 80,000` on frontend views while backend formatters collapsed them; `/app` header totals, category tab counts, and pagination totals disagreed because SQL counts included blocked/duplicate rows and `DEFAULT_POST_AGE='30'` silently filtered default browsing.
- **Root cause:** `formatSalary()`/`formatSalaryParts()` lacked an equal-bounds check; `feed_query.py` deduplicated and filtered blocked slugs in Python after running raw `COUNT(*)` queries over a `pool_limit=600` slice; and frontend summaries formatted numbers inconsistently.
- **Mechanism that prevents it:** Collapse equal bounds in both structured and string formatters inside `frontend/src/lib/normalize.ts`; run blocked-slug filtering and `(company_name, title)` `DISTINCT ON` deduplication inside shared PostgreSQL CTEs for both facets and feed pages; default `DEFAULT_POST_AGE` to `'all'` with explicit `"All open roles"` controls; and centralize summary/pagination labels in `frontend/src/lib/roleCounts.ts`.
- **Where it is enforced:** `frontend/src/lib/{normalize,constants,roleCounts}.ts`, `frontend/src/components/{SearchForm,CompactSearchBar,Workspace}.tsx`, `frontend/src/hooks/useSearchSession.ts`, `src/storage/feed_query.py`, `tests/test_compact_storage_and_feed.py`, and `frontend/src/lib/__tests__/v3Transform.test.ts`.
