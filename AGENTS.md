# Bottom Pot Agent Instructions & Operating Agreement

Authoritative working agreement for autonomous and human contributors. Read this and [`docs/LESSONS.md`](docs/LESSONS.md) before modifying code.

## Mandatory Agent Checklist

**Before you start:**
- Read [`docs/LESSONS.md`](docs/LESSONS.md) first so past mistakes do not recur.
- Restate the owner's phase/step scope at the top of every PR body (no silent scope substitution).
- Obey the **Scoped Provider Freeze** (§6): add zero new ATS providers or curated employer boards without explicit owner approval, and keep new universal RSS/Sitemap feeds disabled until permission review passes.
- Never run destructive database tests against production `DATABASE_URL` — always point `pytest` at a dedicated local Postgres DB or disposable Neon branch via `TEST_DATABASE_URL`.

**Before you finish:**
- Never write commit SHAs into any active committed doc (record PR number + merge SHA in the PR description after merge).
- Never allow real network/DNS calls in offline tests (mark true live tests `@pytest.mark.live`).
- If you fix a bug class, add a `docs/LESSONS.md` entry and an automated check in the same PR.
- Update any active docs (`README.md`, `AGENTS.md`, `SECURITY.md`, `docs/`) invalidated by your changes before finishing (keep edits minimal and factual).
- Run `ruff`, `check_secrets.py`, `pytest -v` (against real Postgres), `node scripts/lint_css_cascade.js`, and frontend `lint`/`test`/`build`.

---

## 1. PostgreSQL-Only Storage & Data Safety

1. **Single storage backend:** PostgreSQL (`DATABASE_URL` / `POSTGRES_URL`) is the sole database backend. SQLite and CSV operational fallbacks have been removed.
2. **Test isolation:** Run `pytest` only against a dedicated local Postgres instance or disposable Neon branch via explicit `TEST_DATABASE_URL`, never production `DATABASE_URL`. `tests/conftest.py` enforces this by refusing implicit `.env` fallback and blocking remote hosts without `ALLOW_REMOTE_TEST_DB=1` (and unconditionally blocking any remote host matching `.env`'s `DATABASE_URL`).
3. **Never swallow `SafetyError`:** `SafetyError` must always propagate uncaught. `UnsafeRedirectError` converts fail-closed at explicit network boundary adapters.

---

## 2. Precedence, Hosting Scope & Git Workflow

1. **Precedence:** Active user prompt -> `AGENTS.md` & [`BUILD_PROTOCOL.md`](BUILD_PROTOCOL.md) -> [`CONTEXT.md`](CONTEXT.md) & [`DESIGN.md`](DESIGN.md) -> `.agents/skills/` -> defaults.
2. **Hosting scope (Unified Vercel + Neon Postgres, optional container self-host):** Production deploys inside **one Vercel project** ([`vercel.json`](vercel.json), `frontend/dist` static SPA with real HTTP `404.html` + [`api/index.py`](api/index.py) FastAPI entrypoint) backed by serverless **Neon PostgreSQL** (`DATABASE_URL`, `512 MB` Free Tier safety cap), two daily Vercel Hobby crons (`/api/cron/monitor` and `/api/cron/enrich-eligibility`), off-the-hour GitHub Actions workers running directly against Neon `DATABASE_URL` ([`.github/workflows/board-monitor.yml`](.github/workflows/board-monitor.yml) every 12h `:17` with 24h board re-check interval, [`.github/workflows/eligibility-enrich.yml`](.github/workflows/eligibility-enrich.yml) every 12h `:23` defaulting to free-tier mode, [`.github/workflows/global-feeds-sync.yml`](.github/workflows/global-feeds-sync.yml) every 12h `:43`, weekly [`.github/workflows/slug-discovery.yml`](.github/workflows/slug-discovery.yml), daily FX sync `:13`, and strict health digest `:37`), plus optional external `cron-job.org` triggers for exact-time dead-man monitoring and FX sync. Local development and self-hosted containers also connect directly to PostgreSQL via `DATABASE_URL`.
3. **Primary branch protection:** Never commit directly to `main`. Work on isolated step/feature branches and merge via standard merge commits (`--no-ff`) only after CI is green. Delete merged branches locally and on `origin` immediately after merging.
4. **Provenance tracking:** Git history and merged PRs own provenance. Never write commit SHAs inside committed active markdown files outside `docs/history/`.

---

## 3. Product Direction & Extraction Invariants

- **Global by design (`CONTEXT.md`):** Serve applicants worldwide while treating Nigeria and wider Africa as first-class validation markets. Never assume every applicant is Nigerian or convert `"Remote"` / missing eligibility into `"Worldwide"`.
- **Index-first discovery (`SERPER_MODE=fallback`) & high-traffic auto-discovery cutoff:** Production runs prefer `SERPER_MODE=fallback`, querying the indexed PostgreSQL store first in Phase 1 before falling back to Serper below `serper_fallback_min_results` (unless `live_discovery=true`). Live HTML scraping is never executed in the `/search` request path; Nigerian job boards (`MyJobMag`, `HotNigerianJobs`) are hydrated in the background via `global-feeds-sync.yml`. Search-driven board auto-discovery (`register_candidates_batch`) stays active for small traffic and automatically switches off with a notice in `/admin` once tracked supported boards reach `AUTO_DISCOVERY_MAX_BOARDS` (default `1500`) or PostgreSQL storage reaches `AUTO_DISCOVERY_MAX_DB_USAGE_PCT` (default `50%` of the `512 MB` Neon Free Tier limit).
- **Keep four dimensions separate:** `Work arrangement` (`onsite`/`hybrid`/`remote`/`unknown`), `Source geography`, `Job geography`, and `Applicant eligibility` (`eligible`/`restricted`/`unknown` per ISO-2 country).
- **Unknown beats wrong (`ADR 0001`) & backend owns parsing (`ADR 0003`, `ADR 0034`):** Structured data precedes DOM heuristics (zero LLMs when deterministic data exists). Frontend consumes backend `FreshnessTier`, `company_domain` (including post-enrichment `apply_url`/corporate `mailto:` refreshes), and `POST /api/eligibility/evaluate` without re-parsing raw snippets.
- **Real fixtures & budgets:** Parser changes require real fixtures; tracked images or fixtures exceeding `500 KB` must be justified in [`THIRD_PARTY_DATA.md`](THIRD_PARTY_DATA.md).

---

## 4. Soft-Square Design System (`DESIGN.md`, `docs/FRONTEND.md`, `ADR 0036`)

- Enforce the three-token soft-square radius scale (`--radius-sm: 4px` badges/tags/`CompanyMark`/`kbd`; `--radius-md: 6px` buttons/inputs/selects/combobox/chips/toolbar pills; `--radius-lg: 8px` search card/popovers/dropdowns/command palette/dialogs/`DetailSheet` inner cards and actions) while keeping the results table (`table`/`tr`/`td`, row hover bar), header/section hairlines, and edge-attached `DetailSheet` panel at `0px`.
- Dedicated multi-page routes (`/`, `/app`, `/product`, `/sources`, `/about`, `/contact`, `/changelog`, `/takedown`, `/privacy`, `/terms`, `/admin`) with unified `<Header>`, editorial obsidian `<Footer>` (2 link columns beside brand block), neutral menu hover surfaces (`var(--surface-hover)`), fast-first `/api/search/cards` hydration + progressive SSE delivery; no `#` separator anchors or scroll-jacking.
- Palette: crisp white (`#FFFFFF`) / obsidian (`#0C0D0C`) / calibrated neon green accent (`#22E568`), tabular figures, sentence case UI labels, restrained 120 to 240ms ease-out motion (120–180ms micro-interactions, 240ms drawers/entrances per `frontend/src/index.css`) by default, no developer jargon on user routes (`/app`).
- **Candidate-first copy with editorial judgment:** Write plainly for serious job seekers (direct employer apply links, clear country eligibility, real dates, no account walls). Keep competitor names, backend jargon (`ATS adapters`, `career tenants`, `JSON/XML`, `GraphQL`, `mailto domains`), and prose em dashes out of public copy. Treat style guidelines with judgment rather than rigid dogma: adapt tone naturally to context, and let isolated playful moments (such as easter eggs) stay in character without forcing product pitches.
- **Calm workspace chrome & fresh CTA intent:** Default to clean, uncluttered search controls with optional city refinement inside the expandable `Filters` drawer below `"Where can you work from?"`, make `New search` immediately visible above results, and ensure every route CTA (`"Search jobs"` in `<Header>`, `/product`, `/sources`, and `SearchForm`, `"Start searching"` on `/`, `/about`, and `/changelog`, and `"Search"` in `<Footer>`) opens a clean search form rather than restoring stale `bp.savedResults`.
- **Theme-safe Tailwind v4 contrast (hard invariant):** Declare `@custom-variant dark (&:where(.dark, .dark *));` in `frontend/src/index.css` and style semantic badges (including Hybrid) and `CompanyMark` monogram tiles exclusively via `.dark`-aware CSS tokens verified for WCAG AA in both themes, never hardcoded `dark:` hex overrides.
- Logo resolution (`ADR 0031`): `verified board/ATS logo -> Logo.dev on verified company_domain (pk_ only, fallback=404) -> monogram`. Never put `sk_*` keys anywhere in the repository or frontend bundle.

---

## 5. Verification Gates Before Completion

Run `python -m ruff check src/ tests/ scripts/`, `python scripts/check_secrets.py`, `python -m pytest -v` (against real PostgreSQL), `node scripts/lint_css_cascade.js`, `npm --prefix frontend run lint`, `npm --prefix frontend run test`, and `npm --prefix frontend run build`, then review `git status` and `git diff`. Configuration reference lives in [`src/core/settings.py`](src/core/settings.py) and [`docs/operations/RUNBOOK.md`](docs/operations/RUNBOOK.md).

---

## 6. Source Lifecycle Policy & Scoped Provider Freeze

1. **ATS & Curated Board Freeze (in effect until the owner lifts it):** Add **no** new ATS provider adapters (`src/providers/`, `ATS_PLATFORMS`) and **no** new curated employer boards (`src/monitoring/employer_board_catalog.py`) without explicit owner approval.
2. **Approved Stage 2 & Stage 4 Background Feeds (scoped exception):** Background RSS ingestion for existing Nigerian boards (`MyJobMag`, `HotNigerianJobs`), `SimplifyJobs` JSON feeds, the `Stapply` Parquet cohort, and config-driven universal RSS / Sitemap + JSON-LD connectors ([`src/discovery/universal_feed_configs.py`](src/discovery/universal_feed_configs.py), [`src/monitoring/global_feeds_runner.py`](src/monitoring/global_feeds_runner.py)) are approved in scope. Template entries in `GLOBAL_RSS_FEEDS` / `GLOBAL_SITEMAP_FEEDS` must remain `enabled=False` until each external URL passes §6.3 below.
3. **Permission gate before enabling any new source or feed URL:** Public HTTP access is not permission to republish. Investigate and verify redistribution terms, `robots.txt` rules, direct employer apply links, snapshot completeness, canonical IDs, and bounded offline conformance/unit specs one source at a time.
4. **Rejected-provider cleanup:** When a source is `Rejected` or `Retired`, remove active code and UI registrations while retaining justified shared helpers, `HISTORICAL_FULL_INVENTORIES`, [`docs/history/`](docs/history/), and [`docs/job-source-catalog.md`](docs/job-source-catalog.md).

---

## 7. Opportunistic Module-Splitting Queue

Whenever actively modifying any of the remaining large modules below, split out cohesive sub-modules by responsibility in the same change instead of appending more code to them:

- `src/storage/company_board_registry.py` (~1,158 lines) — split board lifecycle/scheduling, monitored-job read/write queries, and lease management.
- `src/ats/ats_url_parser.py` (~1,141 lines) — split provider-specific URL parsers/patterns cleanly.
- `src/ats/ats_page_enricher.py` (~1,039 lines) — split page fetch/hydration vs provider-specific parsers.
- `src/ats/direct_board_router.py` (~1,034 lines) — split company/board resolution heuristics from live probe dispatch.
- `src/discovery/search_pipeline.py` (~995 lines) — split query planning/filtering helpers from the SSE orchestrator.
- `frontend/src/components/AdminDashboard.tsx` (~975 lines) — extract admin API fetch/mutation hooks from the shell layout.
