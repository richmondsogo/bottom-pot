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

## Sources (`13` Hiring Platforms & Boards + Background Discovery Feeds)

| Category | Sources | How It Works |
|---|---|---|
| **Monitored Company ATS Engines (9)** | Greenhouse, Lever, Ashby, Workable, Recruitee, SmartRecruiters, Teamtailor, Personio, Pinpoint | Continuously polled into a full-text index for instant search |
| **Enterprise ATS (1)** | Workday | On-demand live discovery and page enrichment |
| **Nigerian Job Boards (3)** | Jobberman, MyJobMag, HotNigerianJobs | Direct extraction preserving company domains, logos, and descriptions (plus background RSS hydration for MyJobMag and HotNigerianJobs) |
| **Background Global Feeds (Stage 4)** | SimplifyJobs, Stapply, config-driven RSS / Sitemap + JSON-LD templates | Scheduled background ingestion via `global-feeds-sync.yml` (`src/monitoring/global_feeds_runner.py`); new external RSS/Sitemap URLs stay disabled until per-board permission review |

See [`docs/job-source-catalog.md`](docs/job-source-catalog.md) for the full source catalog and lifecycle policy.

---

## Tech Stack

- **Frontend:** React, TypeScript, Vite, Tailwind CSS (`frontend/`)
- **Backend:** FastAPI, Python 3.12, Server-Sent Events streaming (`src/`, `api/index.py`)
- **Storage:** Neon PostgreSQL (weighted `tsvector` + `pg_trgm` + `unaccent` GIN) in production; SQLite FTS5 locally
- **Deployment:** Single Vercel project serving both the SPA and FastAPI serverless API, with scheduled GitHub Actions for board polling and eligibility enrichment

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

Run the offline smoke check (uses a disposable DB, zero external API calls):

```bash
python scripts/smoke.py
```

Start the local server:

```powershell
# Windows (PowerShell)
.\scripts\run_prod.ps1
```

```bash
# macOS / Linux
BOTTOM_POT_ALLOW_OPERATIONAL_DB=1 python -m uvicorn src.api.main:app --host 127.0.0.1 --port 8000
```

- `http://127.0.0.1:8000/` — Home
- `http://127.0.0.1:8000/app` — Search workspace (`?mock=1` runs fully offline with sample data)

### Running Tests

All unit and integration tests run 100% offline with network access blocked by default:

```bash
python -m ruff check src/ tests/ scripts/
python -m pytest -q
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
