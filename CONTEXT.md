# Project Context: Bottom Pot

Authoritative domain summary and non-negotiable constraints. Architectural rationales live in [`docs/adr/`](docs/adr/README.md) and module layout in [`docs/architecture.md`](docs/architecture.md).

---

## Product & Problem

**Bottom Pot is global by design. Nigeria and wider Africa are priority validation markets, not hard-coded boundaries.**

Bottom Pot is a global, ATS-first job discovery web app built with FastAPI (`src/`) and React/Vite (`frontend/`). It bypasses aggregator reposts and stale ghost listings by:

1. Searching **10 active public ATS platforms** (9 continuously monitored engines plus Workday on demand, `ATS_PLATFORMS` in `src/core/settings.py`) plus **3 Nigerian job boards** (`jobberman`, `myjobmag`, `hotnigerianjobs`) via fast-first CDN-cached cards (`GET /api/search/cards` + lazy `GET /api/jobs/{id}` detail hydration) and two-phase monitored-first lookup + budgeted Google `site:` queries (`Serper.dev`) streamed over Server-Sent Events (`GET /search`).
2. Polling monitored direct employer boards across **9 monitored ATS adapters** (`BOARD_ADAPTERS` under `src/providers/`, all governed by one shared C1–C12 snapshot/closure contract) stored in SQLite FTS5 locally or Neon PostgreSQL (weighted `tsvector` + `pg_trgm` + `unaccent` GIN) when `DATABASE_URL` is configured.
3. Evaluating job-level **applicant eligibility** (`eligible`, `restricted`, or `unknown`) against a user-selectable ISO 3166-1 alpha-2 country via backend-authoritative rules (`POST /api/eligibility/evaluate`), clearly ranking posting freshness (`fresh`, `recent`, `stale`, `evergreen`). Under `ADR 0037` (refining `ADR 0001`), postings from the active Nigerian job boards (`jobberman`, `myjobmag`, `hotnigerianjobs`) are evaluated as `eligible` for `"NG"` unless the posting explicitly excludes Nigeria, while non-`"NG"` countries and all other providers retain strict `ADR 0001` semantics.

---

## Domain Terms & Strict 4-Dimension Separation

Maintain strict separation across all extraction, storage, API, and UI code:

1. **Work arrangement:** `remote`, `hybrid`, `in_person` (`onsite`), or `unknown` (`ADR 0002`).
2. **Source geography:** Where an ATS platform or job board is operated.
3. **Job geography:** Physical location, city, country, or region named on the requisition.
4. **Applicant eligibility:** Where an applicant may legally reside/work from (`worldwide`, explicit allowed/excluded countries/regions, visa/work-authorization, payroll, timezone, or `unknown`). Never infer worldwide eligibility from `"Remote"` or missing evidence on global boards (`ADR 0001`); only active Nigerian job boards (`jobberman`, `myjobmag`, `hotnigerianjobs`) imply `"NG"` eligibility when unexcluded (`ADR 0037`).

| Term | Meaning |
|---|---|
| **Serper Daily Budget** | Hard cap of `SERPER_DAILY_BUDGET` (`500`/UTC day) outbound Serper requests; sets `budget_exhausted` (`incomplete: true` for anonymous callers) when hit. |
| **FreshnessTier (`ADR 0034`)** | `fresh` (`<=30d`), `recent` (`31–90d`), `stale` (`>90d`), or explicit `evergreen`; stale rows render below an `"Older postings"` divider in default order. |
| **Logo Fallback (`ADR 0031`)** | Browser hotlink chain via `CompanyMark` (`frontend/src/components/CompanyMark.tsx`): native ATS API logo -> optional Logo.dev (`fallback=404` with domain-restricted `pk_*` key) -> deterministic theme-aware initials monogram inside a `4px` softly rounded tile (per [`DESIGN.md`](DESIGN.md)). Zero backend image caching or guessing. |
| **External Data Dir (`ADR 0032`)** | Fresh production installs store `cache.sqlite` and `subscriptions.csv` outside git (`BOTTOM_POT_DATA_DIR`); legacy `<repo>/data/` installs stay protected under `ADR 0030`. |

---

## Constraints & Non-Goals

- **Soft-Square Design System ([`DESIGN.md`](DESIGN.md)):** Three-token radius scale (`4px`/`6px`/`8px` in [`frontend/src/index.css`](frontend/src/index.css)) while the desktop results table, section hairlines, and edge-attached detail panel stay square (`0px`), with crisp white (`#FFFFFF`), obsidian (`#0C0D0C`), and calibrated neon green (`#22E568`), WCAG AA contrast, and responsiveness down to `390px`.
- **Backend API & Parsing Authority (`ADR 0003`):** Backend owns parsing, freshness tiers, domain resolution, and eligibility vectors (`tests/vectors/eligibility.json`). Anonymous SSE and card/detail endpoints strip admin metadata (`src/api/allowlist.py`).
- **Offline Testing & Operational Safety (`ADR 0030`):** Live Serper searches are never run in tests. `tests/conftest.py` blocks real DNS unless `@pytest.mark.live` is set, and tests/E2E/smoke always isolate to disposable directories.
- **Platform Compatibility:** Commands and scripts must work on Windows PowerShell 5.1 as well as Linux/macOS.
- **Deployment Architecture:** Vercel serves both the React/Vite SPA (`frontend/`) and the FastAPI serverless entrypoint (`api/index.py`) via root `vercel.json`, backed by Neon PostgreSQL (`DATABASE_URL`), `/api/cron/monitor`, and scheduled GitHub Actions workers (`board-monitor.yml`, `eligibility-enrich.yml`, `global-feeds-sync.yml`, `daily-fx-sync.yml`, `daily-health-digest.yml`). Local development, tests, and self-hosted containers default cleanly to SQLite + `subscriptions.csv` (`BOTTOM_POT_DATA_DIR`).
- **Non-Goals / Out of Scope:**
  - User accounts or hosted multi-tenant auth.
  - Automated job application submission or resume parsing.
  - Adding a 10th ATS provider or unapproved employer boards during the active **Scoped Provider Freeze** (`AGENTS.md` §6).

---

## Source Discovery & Lifecycle Policy

See [`docs/job-source-catalog.md`](docs/job-source-catalog.md) for the authoritative status of every evaluated source (`Implemented`, `Constrained`, `Discovery-only`, `Permission pending`, `Rejected`, `Retired`). Whenever a source is rejected or retired, remove active configuration, parsers, routers, and frontend references while preserving shared helpers, `HISTORICAL_FULL_INVENTORIES`, [`docs/history/`](docs/history/), and operational SQLite data.
