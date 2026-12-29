# Bottom Pot

**Find jobs you can actually apply to.**

Bottom Pot searches company hiring pages and Nigerian job boards in one place, links straight to the employer's application page, and tells you whether your country qualifies before you spend twenty minutes on an application.

**[Try Bottom Pot Live →](https://bottom-pot-puce.vercel.app)**

![Bottom Pot — Find jobs you can actually apply to](docs/design/after/hero.png)

---

## Why It Exists

Job hunting—especially from Nigeria or anywhere outside the US/EU—wastes hours on dead ends: "Remote" roles that quietly require US work authorization, reposted aggregator listings that closed weeks ago, and sites that force you to create an account just to bookmark a link.

Bottom Pot cuts that out:

- **Straight to the company.** Every listing links directly to the employer's career page or ATS portal—no middleman sign-up walls or recycled tracking links.
- **Work style separated from country rules.** `Remote`, `Hybrid`, and `In-person` describe how you work. **Your country** checks where you can actually apply (`Open` / `Eligible`, `Restricted`, or `Unverified`) so you spot closed doors before clicking.
- **Two-tier eligibility checks.** Fast deterministic rules evaluate structured ATS fields, residence restrictions, and on-site locations at ingest. A separate background enricher verifies remaining ambiguous listings using verbatim quotes from the job description.
- **Real dates and honest blanks.** Fresh roles from the last 90 days appear first; older postings sit below an *"Older postings"* divider. If an employer didn't publish a salary or work model, it stays blank instead of being guessed.
- **Zero-account workspace.** Split-pane desktop table + live detail inspector, light and dark themes, keyboard triage (`j`/`k` to navigate, `s` to save, `/` to filter), private browser-only shortlist with application stages, and one-click CSV/JSON export.

---

## Sources (`12` Active Hiring Platforms & Boards + Background Discovery Feeds)

| Category | Sources | How It Works |
|---|---|---|
| **Monitored Company ATS Engines (9)** | Greenhouse, Lever, Ashby, Workable, Recruitee, SmartRecruiters, Teamtailor, Personio, Pinpoint | Polled twice daily (24h per-board interval) into a full-text Postgres index for instant search |
| **Enterprise ATS (1)** | Workday | On-demand live discovery and page enrichment |
| **Nigerian Job Boards (2 RSS)** | MyJobMag, HotNigerianJobs | Background RSS ingestion and detail hydration into the Postgres index via `global-feeds-sync.yml` (zero live HTML scraping during `/search`; Jobberman is currently unconfigured pending robots/terms review) |
| **Background Global Feeds (Stage 4)** | SimplifyJobs, Stapply, Himalayas (zero-proxy direct-ATS lead resolver via `himalayas.app` JSON API; never emits `himalayas.app` proxy URLs), config-driven RSS / Sitemap + JSON-LD templates | Scheduled twice-daily ingestion via `global-feeds-sync.yml` (`src/monitoring/global_feeds_runner.py`); new external RSS/Sitemap URLs stay disabled until per-board permission review |
| **Zero-Credit ATS Slug Discovery** | Common Crawl CDX, `crt.sh`, DB apply URLs, curated remote/Africa seeds | Weekly discovery via `slug-discovery.yml` (`src/discovery/slug_indexer.py`), bounded by the `512 MB` Neon Free Tier safety cap |

See [`docs/job-source-catalog.md`](docs/job-source-catalog.md) for the full source catalog and lifecycle policy.

---

## Tech Stack

- **Frontend:** React, TypeScript, Vite, Tailwind CSS (`frontend/`)
- **Backend:** FastAPI, Python 3.12, Server-Sent Events streaming (`src/`, `api/index.py`)
- **Storage:** PostgreSQL (Neon in production; weighted `tsvector` + `pg_trgm` + `unaccent` GIN) via `DATABASE_URL`
- **Deployment:** Single Vercel project serving both the SPA (including real HTTP `404` page) and FastAPI serverless API, with Vercel Crons (daily board poll + daily eligibility enrich), scheduled GitHub Actions, and optional `cron-job.org` external triggers + strict dead-man's switch

For module layout and architecture decisions, see [`docs/architecture.md`](docs/architecture.md) and [`docs/adr/README.md`](docs/adr/README.md).

---

## Local Development (Owner & Authorized CI Only)

> **Proprietary notice:** The commands below are documented for the repository owner, automated CI, and authorized reviewers with written permission under [`LICENSE`](LICENSE). No license is granted to run, modify, host, or redistribute this software without prior written consent.

**Prerequisites:** Python 3.10+ (3.12 recommended), Node.js 20+, Git.

```bash
git clone https://github.com/richmondsogo/bottom-pot.git
cd bottom-pot

# Backend
python -m venv .venv
# Windows: .\.venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt

# Frontend
npm --prefix frontend ci
npm --prefix frontend run build

# Environment
cp .env.example .env
cp frontend/.env.example frontend/.env.local
```

Set `DATABASE_URL` in `.env` (a local PostgreSQL instance or Neon branch), then start the server:

```bash
python -m uvicorn src.api.main:app --host 127.0.0.1 --port 8000
```

- `http://127.0.0.1:8000/` — Home
- `http://127.0.0.1:8000/app` — Search workspace (`?mock=1` runs fully offline with sample data)

### Running Tests

Backend integration tests run against real PostgreSQL and require explicit `TEST_DATABASE_URL` (never falling back to `.env`'s `DATABASE_URL`; remote hosts require `ALLOW_REMOTE_TEST_DB=1` and may never match `.env`'s host):

```bash
python -m ruff check src/ tests/ scripts/
python scripts/check_secrets.py
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/bottom_pot_test python -m pytest -v
node scripts/lint_css_cascade.js
npm --prefix frontend run lint
npm --prefix frontend run test
npm --prefix frontend run build
```

Full environment variable reference, deployment guide, and operations runbook: [`docs/operations/RUNBOOK.md`](docs/operations/RUNBOOK.md).

---

## Documentation & Policies

- **Docs index:** [`docs/README.md`](docs/README.md)
- **Contributing:** [`CONTRIBUTING.md`](CONTRIBUTING.md)
- **Security:** [`SECURITY.md`](SECURITY.md)
- **Third-party data & logos:** [`THIRD_PARTY_DATA.md`](THIRD_PARTY_DATA.md) · Logos provided by [Logo.dev](https://logo.dev)

---

## License

**Copyright (c) 2026 Richmond Olorunsogo. All Rights Reserved.**

This repository is proprietary and source-available solely for viewing, automated CI, and portfolio review. No license is granted to use, run, copy, modify, redistribute, or deploy this software without prior written permission. Unsolicited external pull requests are not accepted without a separate written contributor agreement. See [`LICENSE`](LICENSE) for full terms or contact `richmondsogo@gmail.com`.
