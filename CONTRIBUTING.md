# Maintainer & Authorized Contributor Guide

Bottom Pot is proprietary, source-available software (see [`LICENSE`](LICENSE)). This repository is publicly visible on GitHub solely for viewing, automated CI, and portfolio review. Unsolicited external pull requests are not accepted without prior written permission and a signed contributor agreement.

This guide defines the workflow and verification standards for the repository owner, authorized collaborators, and autonomous coding agents.

## Before You Start

1. Read [`AGENTS.md`](AGENTS.md) and [`docs/LESSONS.md`](docs/LESSONS.md) to understand the repository invariants, scoped **Provider Freeze** (`AGENTS.md` §6), and PostgreSQL test isolation rules (`AGENTS.md` §1).
2. Follow the setup instructions in [`README.md`](README.md) using a dedicated local Postgres database or disposable Neon branch via `TEST_DATABASE_URL`—never point `pytest` at production `DATABASE_URL`.

## Workflow Rules

- **Branching:** Never commit directly to `main`. Work on a dedicated feature/step branch and merge cleanly with a standard merge commit (`--no-ff`) only after all checks pass, then delete the merged branch locally and on `origin`.
- **Scoped provider freeze:** Do not add new ATS provider adapters or new curated employer boards (`AGENTS.md` §6) without explicit owner approval; any new universal RSS or Sitemap URL still requires a per-board permission review before enabling.
- **Keep docs synchronized:** Update active docs (`README.md`, `AGENTS.md`, `SECURITY.md`, `docs/`) in the same PR whenever behavior, routes, config, schemas, or workflows change.
- **No commit SHAs in active docs:** Never write commit SHAs inside committed active markdown files; PR descriptions record merge SHAs (`docs/LESSONS.md` `L-04`).
- **Offline tests only:** All unit/integration tests must run without real external ATS/Serper network calls (`@pytest.mark.live` is required for any opt-in live test; backend tests run against real PostgreSQL via `TEST_DATABASE_URL`).
- **Large fixtures & third-party data:** Keep fixtures minimal and real. Any tracked image or fixture above `500 KB` must be justified and recorded in [`THIRD_PARTY_DATA.md`](THIRD_PARTY_DATA.md).
- **UI geometry:** Preserve the soft-square radius scale (`4px`/`6px`/`8px`) and square (`0px`) desktop table, hairlines, and edge-attached detail panel defined in [`DESIGN.md`](DESIGN.md) and [`frontend/src/index.css`](frontend/src/index.css), along with CSS cascade layers in [`docs/FRONTEND.md`](docs/FRONTEND.md).

## Verification Checklist

Run these checks locally before merging (pointing `TEST_DATABASE_URL` at a dedicated test Postgres database, never production):

```powershell
python -m ruff check src/ tests/ scripts/
python scripts/check_secrets.py
python -m pytest -v
node scripts/lint_css_cascade.js
npm --prefix frontend run lint
npm --prefix frontend run test
npm --prefix frontend run build
```
