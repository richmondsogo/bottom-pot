# Maintainer & Authorized Contributor Guide

Bottom Pot is proprietary, source-available software (see [`LICENSE`](LICENSE)). This repository is publicly visible on GitHub solely for viewing, automated CI, and portfolio review. Unsolicited external pull requests are not accepted without prior written permission and a signed contributor agreement.

This guide defines the workflow and verification standards for the repository owner, authorized collaborators, and autonomous coding agents.

## Before You Start

1. Read [`AGENTS.md`](AGENTS.md) and [`docs/LESSONS.md`](docs/LESSONS.md) to understand the repository invariants, scoped **Provider Freeze** (`AGENTS.md` §6), and operational DB protections (`ADR 0030` / `ADR 0032`).
2. Follow the setup instructions in [`README.md`](README.md) using a disposable test environment—never point tests or manual scripts at `data/cache.sqlite` or `subscriptions.csv`.

## Workflow Rules

- **Branching:** Never commit directly to `main`. Work on a dedicated feature/step branch and merge cleanly with a standard merge commit (`--no-ff`) only after all checks pass.
- **Scoped provider freeze:** Do not add new ATS provider adapters or new curated employer boards (`AGENTS.md` §6) without explicit owner approval; any new universal RSS or Sitemap URL still requires a per-board permission review before enabling.
- **Keep docs synchronized:** Update active docs (`README.md`, `AGENTS.md`, `SECURITY.md`, `docs/`) in the same PR whenever behavior, routes, config, schemas, or workflows change.
- **No commit SHAs in active docs:** Never write commit SHAs inside committed active markdown files; PR descriptions record merge SHAs (`docs/LESSONS.md` `L-04`).
- **Offline tests only:** All unit/integration tests must run offline (`@pytest.mark.live` is required for any opt-in live test; `tests/conftest.py` blocks real `socket.getaddrinfo` by default).
- **Large fixtures & third-party data:** Keep fixtures minimal and real. Any tracked image or fixture above `500 KB` must be justified and recorded in [`THIRD_PARTY_DATA.md`](THIRD_PARTY_DATA.md).
- **UI geometry:** Preserve the soft-square radius scale (`4px`/`6px`/`8px`) and square (`0px`) desktop table, hairlines, and edge-attached detail panel defined in [`DESIGN.md`](DESIGN.md) and [`frontend/src/index.css`](frontend/src/index.css), along with CSS cascade layers in [`docs/FRONTEND.md`](docs/FRONTEND.md).

## Verification Checklist

Run these checks locally before merging:

```powershell
python -m ruff check src/ tests/ scripts/
python scripts/check_secrets.py
python scripts/check_db_safety.py
python scripts/check_repo_hygiene.py
python scripts/smoke.py
python -m pytest -q
node scripts/lint_css_cascade.js
npm --prefix frontend run lint
npm --prefix frontend run test
npm --prefix frontend run build
```

On Windows, `powershell -ExecutionPolicy Bypass -File scripts/verify.ps1` runs the full suite end-to-end (including Playwright E2E).
