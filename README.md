# Bottom Pot

**Find live jobs you can actually apply to.**

Bottom Pot searches 13 company hiring boards and Nigerian job sites in one place. Every listing links straight to the employer's application page, with real posting dates, blank-when-missing salary fields, and clear applicant-country eligibility without sign-up walls.

![Bottom Pot Search Workspace: Results Table](docs/design/after/results_view.png)

<details>
<summary>More product views: Home, Search Form, Dark Mode, and Job Detail Reader</summary>

| View | Preview |
|---|---|
| **Home Overview (`/`)** | ![Home overview](docs/design/after/home_view.png) |
| **Calm Search Form (`/app`)** | ![Search form](docs/design/after/search_form.png) |
| **Dark Mode Results (`/app`)** | ![Dark mode results](docs/design/after/results_view_dark.png) |
| **Job Detail Side Reader** | ![Job detail sheet](docs/design/after/detail_sheet.png) |

</details>

---

## Why Bottom Pot Exists

- **Direct-to-company application links:** Every opening points straight to the employer's own career page or hiring portal rather than aggregator account walls or recycled tracking links.
- **Work style separated from country rules:** `Remote`, `Hybrid`, and `In-person` classify day-to-day attendance, while `"Where can you work from?"` checks where an applicant can legally apply (`Eligible`, `Restricted`, or `Unverified`) via ISO 3166-1 alpha-2 country evaluation (`POST /api/eligibility/evaluate`).
- **Two-tier eligibility resolution (0ms search overhead):** Deterministic rules handle structured ATS fields, residence restrictions, and single-city on-site roles at ingest. A separate background enricher (`/api/cron/enrich-eligibility`) sends remaining `unknown` descriptions to Gemini (`gemini-3.5-flash-lite`), accepting answers only when they quote the listing verbatim and caching results by content fingerprint in `eligibility_llm_cache`.
- **Real dates & honest unknown states:** Fresh roles from the last 90 days appear first; older evergreen listings move beneath an `"Older postings"` divider. Missing salaries stay blank, and unstated work arrangements display as `"Not stated"` instead of being guessed (`ADR 0001`, `ADR 0035`).
- **Zero-account split-pane workspace:** Full-bleed desktop table + live detail inspector (`/app`) with light/dark themes, keyboard triage (`j`/`k` with live inspector sync, `s` to shortlist, `/` to filter), private browser shortlist with application stages, and one-click CSV/JSON export.

---

## Source Coverage (`13` Verified Hiring Sources)

Bottom Pot separates continuously monitored company hiring engines, on-demand enterprise portals, and curated Nigerian boards (`AGENTS.md` §6 **Provider Freeze** governs new additions):

| Group | Active Sources | Count | How It Runs |
|---|---:|---:|---|
| **Continuously Monitored Company Engines** (`BOARD_ADAPTERS`) | `greenhouse`, `lever`, `ashby`, `workable`, `recruitee`, `smartrecruiters`, `teamtailor`, `personio`, `pinpointhq` | **9** | Background `BoardMonitor` polling + FTS5 local lookup ([`docs/providers/inventory.md`](docs/providers/inventory.md)) |
| **Enterprise On-Demand Portal** (`ATS_PLATFORMS`) | `workday` | **1** | Phase 2 fallback / explicit live discovery via Serper `site:` & page enrichment |
| **Nigerian Job Boards** (`NIGERIAN_SCRAPERS`) | `jobberman`, `myjobmag`, `hotnigerianjobs` | **3** | Direct HTML/JSON-LD extraction preserving verified logos, corporate mailto/apply domains, and full descriptions |
| **Curated Employer Board Catalog** (`VERIFIED_EMPLOYER_BOARDS`) | Cloud `/api/cron/monitor` (`seed=true` default): auto-seeds `28`; Local non-cron SQLite starts at `0` until seeded | **28** | Cloud crons seed by default (`max_boards` `1..28`); local SQLite requires explicit seeding ([`docs/operations/RUNBOOK.md`](docs/operations/RUNBOOK.md)) |

See [`docs/job-source-catalog.md`](docs/job-source-catalog.md) for the complete lifecycle status of active and retired sources.

---

## Quick Start (Local Development & Testing)

Prerequisites: **Python 3.10+** (`pyproject.toml` target; CI and `Dockerfile` run `3.12`), **Node.js 20+** (`npm`), and **Git**.

### Windows (PowerShell)

```powershell
# 1. Clone repository
git clone https://github.com/richmondsogo/bottom-pot.git
cd bottom-pot

# 2. Create Python virtual environment and install dependencies
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt -r requirements-dev.txt

# 3. Install frontend dependencies and build the React + Vite UI
npm --prefix frontend ci
npm --prefix frontend run build

# 4. Copy environment templates (keep real keys out of git)
Copy-Item .env.example .env
Copy-Item frontend\.env.example frontend\.env.local

# 5. Run offline beta smoke check (disposable DB, zero Serper credits)
python scripts/smoke.py
```

Start the production-style local server (outside test/smoke mode; set `SERPER_MODE=cache_only` if running without a `SERPER_API_KEY`):

```powershell
.\scripts\run_prod.ps1
```

### Linux / macOS (bash)

```bash
git clone https://github.com/richmondsogo/bottom-pot.git
cd bottom-pot

python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt -r requirements-dev.txt

npm --prefix frontend ci
npm --prefix frontend run build

cp .env.example .env
cp frontend/.env.example frontend/.env.local
python scripts/smoke.py

BOTTOM_POT_ALLOW_OPERATIONAL_DB=1 python -m uvicorn src.api.main:app --host 127.0.0.1 --port 8000
```

Routes:
- `http://127.0.0.1:8000/` : Editorial home overview
- `http://127.0.0.1:8000/app` : Candidate search workspace (`?mock=1` runs fully offline; also supports `?mock=empty`, `?mock=error`, and `?mock=slow`)
- `http://127.0.0.1:8000/product`, `/sources`, `/about`, `/contact`, `/privacy`, `/terms` : Dedicated multi-page guides, email-only contact (`richmondsogo@gmail.com` default; overridable via `VITE_CONTACT_EMAIL` / `VITE_REPORT_PROBLEM_URL`), and plain-language legal pages
- `http://127.0.0.1:8000/admin` : Administrator search & telemetry (requires `ADMIN_PASSWORD`)
- `http://127.0.0.1:8000/health` : Read-only API status & active provider summary
- API endpoints (`src/api/main.py`): `GET /search` (`text/html` SPA or `text/event-stream` SSE via `Accept`), `GET /api/search`, `POST /api/eligibility/evaluate`, `POST /subscribe`, `GET`/`POST /api/cron/monitor`, `GET`/`POST /api/cron/enrich-eligibility`, `POST /api/admin/login`, `POST /api/admin/logout`, `GET /api/admin/verify`

The full environment-variable matrix (including code defaults vs. `.env.example` overrides and `VITE_*` build flags) lives in [`docs/operations/RUNBOOK.md`](docs/operations/RUNBOOK.md#8-configuration-reference).

---

## Deploying for Testers (100% Vercel + Neon Postgres)

Bottom Pot deploys cleanly inside **one Vercel Hobby project** backed by serverless **Neon PostgreSQL**:

1. **Unified Vercel Project (root `vercel.json` + `api/index.py` + `frontend/`):**
   - Import the repository in Vercel with **Root Directory** set to `.`. `vercel.json` builds `frontend/` to `frontend/dist`, deploys FastAPI at `api/index.py`, and serves same-origin `/api/*`, `/health`, `/subscribe`, and SSE `/search` alongside all SPA routes.
   - Configure runtime secrets in Vercel: `DATABASE_URL` (Neon Postgres), `CRON_SECRET`, `SERPER_API_KEY`, `SERPER_MODE=fallback`, `RELEVANCE_MODE=filter` (set `RELEVANCE_MODE=off` to disable title-first relevance filtering without redeploying), `ADMIN_PASSWORD`, `ADMIN_SESSION_SECRET`, `TRUST_PROXY_HEADERS=true`, and optionally `GEMINI_API_KEY` (plus `GEMINI_MODEL`, default `gemini-3.5-flash-lite`) for background eligibility enrichment. Leave `VITE_API_BASE_URL` unset so API requests and admin cookies stay same-origin.
2. **Scheduled Board Refreshes & Eligibility Enrichment:**
   - `vercel.json` runs one daily Hobby-tier cron (`0 6 * * *`) against `/api/cron/monitor?max_boards=20`.
   - For 2-hour board polling (`17 */2 * * *`), add GitHub repository variable `BOTTOM_POT_URL` (`https://your-app.vercel.app`) and secret `CRON_SECRET` for [`.github/workflows/board-monitor.yml`](.github/workflows/board-monitor.yml).
   - [`.github/workflows/eligibility-enrich.yml`](.github/workflows/eligibility-enrich.yml) runs on a separate 3-hour offset (`47 */3 * * *`, `continue-on-error: true`) against `/api/cron/enrich-eligibility` with its own DB lease, so upstream model outages or free-tier quota limits never affect board polling.
3. **Optional Container Self-Hosting (`Dockerfile`):**
   - When `DATABASE_URL` is unset, Bottom Pot stores WAL SQLite and `subscriptions.csv` in `BOTTOM_POT_DATA_DIR` with an in-process `BoardMonitor` loop (see [`docs/BETA.md`](docs/BETA.md)).

See [`docs/BETA.md`](docs/BETA.md) for the tester observation rubric and pre-flight checklist.

---

## Testing & Verification

All unit and integration tests run **100% offline** with an autouse DNS/socket tripwire (`tests/conftest.py`) and isolated disposable SQLite storage (`ADR 0030` / `ADR 0032`):

```powershell
# Static, lint, secret, DB-safety, hygiene & smoke gates
python -m ruff check src/ tests/ scripts/
python scripts/check_secrets.py
python scripts/check_db_safety.py
python scripts/check_repo_hygiene.py
python scripts/smoke.py

# Backend offline test suite + C1-C12 provider conformance
python -m pytest -q

# Frontend cascade lint, oxlint, Vitest unit tests, TypeScript & Vite build
node scripts/lint_css_cascade.js
npm --prefix frontend run lint
npm --prefix frontend run test
npm --prefix frontend run build

# Full suite including Playwright E2E (Windows PowerShell)
powershell -ExecutionPolicy Bypass -File scripts/verify.ps1
```

---

## Architecture Overview

```mermaid
flowchart TB
  SPA["React + Vite SPA on Vercel (frontend/)"] -->|"GET /search (SSE) & POST /api/eligibility/evaluate"| API["FastAPI API Layer (src/api/ & api/index.py)"]
  API --> DISC["Search Orchestration (src/discovery/)"]
  DISC -->|"FTS5 / Postgres tsvector & Cache"| STOR["Dual Storage Layer (src/storage/)"]
  DISC -->|"Direct ATS Enrichment"| ATS["ATS URL & Page Enrichers (src/ats/)"]
  MON["Board Monitor & /api/cron/monitor (src/monitoring/)"] -->|"Shared C1-C12 Contract"| PROV["9 Monitored Adapters (src/providers/)"]
  ENR["Eligibility Enricher & /api/cron/enrich-eligibility"] -->|"Batched Verbatim-Quote Check"| GEM["Gemini API (Background Only)"]
  ENR <-->|"eligibility_llm_cache"| STOR
  DISC --> EXT["Extraction, Freshness, Domain & Eligibility (src/extraction/)"]
  ATS --> EXT
  PROV --> EXT
  EXT --> STOR
  CORE["Settings, DataDir, Models, Resilience, Clock (src/core/)"] -.-> API
  CORE -.-> PROV
  SAFE["SSRF DnsResolver & ADR 0030/0032 Guards (src/safety/)"] --> PROV
  SAFE --> STOR
  STOR <-->|"DATABASE_URL (Neon Postgres) or BOTTOM_POT_DATA_DIR (SQLite + CSV)"| DATA["Operational Store & Subscriptions"]
  SPA -->|"Browser hotlink (pk_* only)"| LOGODEV["Logo.dev CDN"]
```

Detailed module responsibilities and flows live in [`docs/architecture.md`](docs/architecture.md) and [`docs/adr/README.md`](docs/adr/README.md).

---

## Safety, Security & Logo Attribution

- **SSRF & HTTP hardening (`src/safety/url_safety.py`, `src/api/main.py`):** Public-IP-only DNS pinning (`follow_redirects=False`), bounded response streams (`MAX_RESPONSE_BYTES`), configurable `CORS_ALLOW_ORIGINS`, security response headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`), CSV formula neutralization on `/subscribe`, and proxy-aware `slowapi` rate limits.
- **Anonymous SSE redaction (`src/api/allowlist.py`):** Admin search telemetry and scraping provenance are stripped unless an HMAC-signed admin session cookie is verified; user-mode tables, cards, and detail panels omit internal platform slugs while production public pages use aggregate-only Vercel Web Analytics (disabled in dev, mock mode, Playwright, and `/admin`).
- **Operational DB safety (`ADR 0030`, `ADR 0032`):** Tests and smoke runs isolate cleanly into disposable temp workspaces and fail closed (`SafetyError`) on protected paths; backups and restore rehearsals run via [`scripts/db_backup.py`](scripts/db_backup.py) ([`docs/operations/RUNBOOK.md`](docs/operations/RUNBOOK.md)).
- **Logo resolution (`ADR 0031`):** `verified board/ATS logo -> Logo.dev (pk_* only, fallback=404) -> theme-aware soft-square monogram`. Optional domain restrictions can be managed in Logo.dev; attribution: [Logos provided by Logo.dev](https://logo.dev).

---

## Documentation, License & Third-Party Data

- **Documentation index:** [`docs/README.md`](docs/README.md) (historical execution logs live in [`docs/history/`](docs/history/))
- **Beta usability tasks & deployment guide:** [`docs/BETA.md`](docs/BETA.md)
- **Contributing & Security:** [`CONTRIBUTING.md`](CONTRIBUTING.md) · [`SECURITY.md`](SECURITY.md)
- **License:** MIT License ([`LICENSE`](LICENSE))
- **Third-Party Data:** Offline test fixtures are public employer/ATS captures governed by [`THIRD_PARTY_DATA.md`](THIRD_PARTY_DATA.md)
