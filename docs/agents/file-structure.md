# Repository File Structure: Bottom Pot

This document defines directory conventions and file placement rules for Bottom Pot.

---

## Directory Conventions

```text
bottom-pot/
├── .agents/                 # Local agent skill definitions
├── .codex/                  # Codex CLI MCP endpoint config
├── .github/
│   ├── workflows/
│   │   ├── ci.yml                  # CI pipeline (ruff, secret scan, real Postgres pytest, CSS cascade lint, frontend lint/test/build)
│   │   ├── board-monitor.yml       # Twice daily (`17 */12 * * *`) board refresh with 24h board re-check interval
│   │   ├── eligibility-enrich.yml  # Twice daily (`23 */12 * * *`) Gemini eligibility enricher
│   │   ├── global-feeds-sync.yml   # Twice daily (`43 */12 * * *`) Stage 2/4 Nigerian RSS, SimplifyJobs & Stapply feed sync
│   │   ├── daily-fx-sync.yml       # Daily (`13 5 * * *`) FX normalization sync
│   │   └── daily-health-digest.yml # Daily (`37 7 * * *`) observability digest & webhook alert
│   └── dependabot.yml       # Weekly pip, npm, and GitHub Actions dependency updates
├── api/                     # Vercel serverless FastAPI ASGI entrypoint (`api/index.py`)
├── docs/                    # Active current-state documentation & ADRs
│   ├── adr/                 # Architecture Decision Records (`README.md`, `0000`–`0037`)
│   ├── agents/              # Focused agent workspace guides
│   ├── design/              # UI screenshots (`after/`) & reference notes (`reference/`)
│   ├── history/             # Archived step execution logs (formerly `docs/steps/`)
│   ├── operations/          # Operational runbooks (`RUNBOOK.md`)
│   ├── providers/           # Monitored provider contract matrix + 9 per-provider docs
│   ├── architecture.md      # Backend & frontend current-state module map & runtime behavior
│   ├── BETA.md              # Beta usability tasks, analytics status & deploy options
│   ├── exception-audit.md   # SafetyError propagation contract & exception audit
│   ├── FRONTEND.md          # React/Vite components, state/storage & Tailwind v4 CSS layer contract
│   ├── job-source-catalog.md # Evaluated job source lifecycle ledger & 28 curated boards
│   ├── LESSONS.md           # Institutional memory of bug classes & prevention mechanisms
│   ├── README.md            # Documentation index (all active docs must be reachable here)
│   └── repo-inventory.md    # Historical Phase 1 top-level audit & baseline snapshot
├── frontend/                # React 19 + Vite + TypeScript + Tailwind v4 SPA (`frontend/src/`, `frontend/vercel.json`)
├── scripts/                 # Repo verification scripts (`check_secrets.py`, `lint_css_cascade.js`)
├── src/                     # Backend Python packages (`api`, `ats`, `core`, `discovery`, `extraction`, `monitoring`, `providers`, `safety`, `storage`)
├── tests/                   # Real PostgreSQL integration & invariant suites (`conftest.py`, `test_*.py`)
├── .dockerignore            # Docker build context exclusions
├── .editorconfig            # Editor formatting defaults
├── .env.example             # Backend environment template
├── .gitattributes           # Git line-ending rules
├── .vercelignore            # Vercel deployment exclusions
├── AGENTS.md                # Authoritative agent rules & checklist
├── BUILD_PROTOCOL.md        # 10-stage PR workflow
├── CHANGELOG.md             # Chronological repository changelog
├── CONTEXT.md               # Domain definitions, constraints & non-goals
├── CONTRIBUTING.md          # Maintainer & authorized contributor workflow guide
├── DESIGN.md                # Soft-square visual system (`frontend/src/index.css` tokens & square table/panel rules)
├── Dockerfile               # Container image definition for backend/self-hosting
├── LICENSE                  # Proprietary source-available license (All Rights Reserved)
├── package.json             # Root npm package metadata
├── pyproject.toml           # Project metadata (proprietary license), Ruff, pytest markers, mypy
├── README.md                # Project overview, quickstarts & status tables
├── requirements.txt         # Production Python dependencies
├── requirements-dev.txt     # Development & test Python dependencies
├── SECURITY.md              # Vulnerability disclosure & security boundary overview
├── skills-lock.json         # Installed skill lockfile
├── THIRD_PARTY_DATA.md      # Fixture personal-data audit, secret-rotation policy & >500 KB ledger
└── vercel.json              # Unified Vercel build, routes & daily cron (`/api/cron/monitor`) config
```

---

## Directory Placement Rules

1. **Root (`/`):** Core project entrypoints (`README.md`, `AGENTS.md`, `BUILD_PROTOCOL.md`, `CHANGELOG.md`, `CONTEXT.md`, `DESIGN.md`, `CONTRIBUTING.md`, `SECURITY.md`, `THIRD_PARTY_DATA.md`, `LICENSE`) and build manifests. No loose scratch scripts.
2. **`frontend/`:** React/Vite SPA components (`frontend/src/components/`, `frontend/src/pages/`) and pure modules (`frontend/src/lib/`). Local keys (`frontend/.env.local`) stay gitignored.
3. **`src/`:** Domain subpackages (`api`, `ats`, `core`, `discovery`, `extraction`, `monitoring`, `providers`, `safety`, `storage`). Split large modules cohesively by responsibility rather than letting monoliths grow (`AGENTS.md` §7).
4. **`docs/`:** Every active markdown file under `docs/` must be reachable from `docs/README.md` with zero broken relative links and zero commit SHAs. Historical step logs live in `docs/history/`.
5. **`scripts/`:** Cross-platform static verification scripts (`scripts/check_secrets.py`, `scripts/lint_css_cascade.js`).
