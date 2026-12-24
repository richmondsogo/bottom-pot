# Bottom Pot Beta Guide: Tester Tasks, Telemetry & Deploy Options

Guide for running structured usability testing, checking analytics/telemetry status, and deploying or hosting builds for tester sessions.

---

## 1. Five Beta Tester Tasks & Observation Rubric

Do **not** coach testers through clicks before they attempt each task. Record outcomes in blank session logs (never fabricate results).

| # | Tester Task | What Success Looks Like | What to Observe |
|---|---|---|---|
| **1** | **Find a relevant role** | Tester enters a role keyword (e.g., `Backend Engineer`), optionally refines city/work model inside `Filters`, submits a search, opens a matching posting, and explains why it matches. | Search latency perception, clarity of progressive streaming and filters, whether stale vs. fresh roles or error states confuse expectations. |
| **2** | **Check eligibility for your country** | Tester selects their country in `"Where can you work from?"` (search form or toolbar) and accurately identifies whether a role is `Eligible`, `Restricted`, or `Unverified` and why (`Evidence details`). | Discoverability of `"Where can you work from?"`, trust in reason explanations, whether remote vs. worldwide distinctions are understood. |
| **3** | **Find a worldwide-remote role** | Tester uses Remote filter + country selection to locate an explicitly worldwide-remote role distinct from country-restricted remote listings. | Whether testers confuse generic `"Remote"` labels with `"Worldwide"`, usefulness of work-model badges + eligibility scope labels. |
| **4** | **Find an early-career role** | Tester locates an intern, graduate, or junior technical opening (using search terms/filters) and distinguishes it from senior roles. | Clarity of role titles, posting dates, freshness badges, and `"Older postings"` divider behavior. |
| **5** | **Reach the original application page** | Tester opens the job detail sheet (`DetailSheet`), inspects description/compensation/freshness timestamps, locates the direct employer ATS apply button, and notes how to flag bad data (`Report a problem with this listing`, if configured). | Confidence in apply link destination (`"Open application"`), copy/shortlist usability, mobile `390px` comfort and readability. |

### Metrics to Record per Session (Template: Record Actual Observations Only)

| Metric | Tester 1 | Tester 2 | Tester 3 | Tester 4 | Tester 5 |
|---|---|---|---|---|---|
| Tasks completed unassisted (`/5`) | | | | | |
| Time to first opened relevant role (sec) | | | | | |
| False-eligibility misunderstandings (`count`) | | | | | |
| UI blockers on desktop or `390px` mobile | | | | | |
| Broken/stale/mislabeled listings reported (`count`) | | | | | |

---

## 2. Analytics & Telemetry Status (`Vercel Web Analytics` vs. Optional `TelemetryDeck`)

### Current Repository Audit

- **Production page-view analytics (`@vercel/analytics`):** `@vercel/analytics/react` (`<Analytics />`) is mounted once in `frontend/src/App.tsx` and strictly gated by `shouldEnableVercelAnalytics()` in `frontend/src/lib/analytics.ts`. It runs **only** in production builds on public routes (`/`, `/app`, `/product`, `/sources`, `/about`, `/contact`) to record aggregate page views (minimal aggregated data per Vercel Web Analytics, without user accounts, cookies, raw search queries, or listing clicks), and is disabled in development (`!import.meta.env.PROD`), mock mode (`isMockModeActive()`), automated browser tests (`navigator.webdriver`), and `/admin`. (`vercel.json` excludes `/_vercel/` and `/easter/` from SPA fallback rewrites.)
- **Product event SDK status (`@telemetrydeck/sdk`):** `@telemetrydeck/sdk` is **not installed or configured** in `frontend/package.json` or `frontend/src/`.
- **Existing `TelemetryDeck.tsx` & `CompactSearchBar.tsx` note:** `frontend/src/components/TelemetryDeck.tsx` is strictly an internal **admin-only** SSE diagnostic drawer (`mode === 'admin'`) rendering request counters (`cached`, `pages_fetched`, `search_time_ms`, `serper_cache_hits`, `budget_exhausted`, `providers_searched`). In admin mode, `CompactSearchBar.tsx` also shows inline timing/usage telemetry (`search_time_ms`, `serper_queries_used`, `cached`, `providers_searched`). Neither component sends external analytics events.

### Exact Configuration Steps (If/When Owner Enables TelemetryDeck)

Do **not** install `@telemetrydeck/sdk` without owner rollout approval. When enabling TelemetryDeck for custom beta funnel events alongside or instead of page-view analytics, follow these steps strictly:

1. **Install the official Web SDK** inside `frontend/`:
   ```bash
   npm --prefix frontend install @telemetrydeck/sdk
   ```
2. **Add public client App ID** via gitignored `frontend/.env.local` (and document a placeholder in `frontend/.env.example`):
   ```env
   VITE_TELEMETRYDECK_APP_ID=<your-telemetrydeck-app-uuid>
   ```
3. **Add a strict allowlisted wrapper** (extending or keeping a separate module alongside `frontend/src/lib/analytics.ts`) using an anonymous ephemeral per-session client ID (no cookies, no email, **no raw search query string `keywords`**, no listing titles/URLs, no IP logging).
4. **Emit strictly these 7 events (exact names + safe payload keys only):**
   - `search_submitted`: `{ has_location: boolean, work_model, post_age, applicant_country_set: boolean, platform_count: number }` (NEVER include raw keyword text)
   - `results_shown`: `{ total_results: number, incomplete: boolean, has_country: boolean }`
   - `applicant_country_selected`: `{ country_code: string, surface: 'form' | 'toolbar' }`
   - `eligibility_filter_applied`: `{ filter_mode: string }`
   - `job_opened`: `{ provider: string, freshness_tier: string, eligibility_status: string }`
   - `application_link_clicked`: `{ provider: string, work_model: string }`
   - `search_zero_results`: `{ incomplete: boolean, post_age: string, has_country: boolean }`

---

## 3. Deployment Guide for Beta Testers

### Pre-Flight Checklist Before Any External Beta Run

1. Provision PostgreSQL (`DATABASE_URL` — Neon in production or a local/managed Postgres instance for container/local runs) and seed curated boards (`python -m src.monitoring.board_monitor --seed-catalog`), plus generate high-entropy secrets (`CRON_SECRET`, `ADMIN_PASSWORD`, 32+ char `ADMIN_SESSION_SECRET`). See [`docs/operations/RUNBOOK.md`](operations/RUNBOOK.md).
2. Configure public frontend env vars if needed (`VITE_LOGO_DEV_TOKEN=pk_...`, optional `VITE_REPORT_PROBLEM_URL=https://...`, optional `VITE_CONTACT_EMAIL=...`). Leave `VITE_API_BASE_URL` **unset** on unified Vercel deploys so API calls stay same-origin.
3. Confirm `VITE_LOGO_DEV_TOKEN` (public `pk_` token only) and keep `"Logos provided by Logo.dev"` footer attribution visible. (Domain allowlist restrictions in Logo.dev are optional.)
4. Configure runtime secrets in Vercel Project Settings (never commit): `DATABASE_URL`, `CRON_SECRET`, `SERPER_API_KEY`, `SERPER_MODE=fallback`, strong `ADMIN_PASSWORD`, `ADMIN_SESSION_SECRET`, and `TRUST_PROXY_HEADERS=true`. (Default discovery caps in `Settings` / `.env.example` are `MAX_RESULTS=300`, `MONITORED_STORE_MAX_RESULTS=200`, `MAX_SERPER_QUERIES_PER_SEARCH=60`, `SERPER_MAX_PAGES=5`, `SERPER_DAILY_BUDGET=500`, `SERPER_FALLBACK_MIN_RESULTS=25`, `AUTO_DISCOVERY_MAX_BOARDS=120`, and `AUTO_DISCOVERY_MAX_DB_USAGE_PCT=60.0`.)

### Option 1 (Recommended): 100% Vercel (SPA + FastAPI) + Neon Postgres

Import the repository root in **Vercel** (`Root Directory = .`). Root `vercel.json` builds `frontend/` into `frontend/dist` (`VERCEL_SPA_ROUTING=1` emits hidden `_spa/*.html` shells so dynamic `/robots.txt`, `/sitemap.xml`, AI-crawler, and Markdown rewrites run before static files), deploys the FastAPI ASGI app via `api/index.py`, routes `/api/*`, `/health`, `/subscribe`, `/jobs/*`, `/roles/*`, `/companies/*`, and SSE `/search` to Python, and configures a daily Hobby-plan cron (`11 6 * * *`) hitting `/api/cron/monitor`.

```bash
# Vercel Project Environment Variables (all confidential values set in dashboard)
DATABASE_URL=postgresql://.../neondb?sslmode=require
CRON_SECRET=<32+-char-random-secret>
SERPER_API_KEY=<your-serper-key>
SERPER_MODE=fallback
ADMIN_PASSWORD=<strong-password>
ADMIN_SESSION_SECRET=<32+-char-random-secret>
TRUST_PROXY_HEADERS=true
# Optional public frontend build vars (leave VITE_API_BASE_URL unset for same-origin):
VITE_LOGO_DEV_TOKEN=pk_...
```

For scheduled refreshes beyond Vercel Hobby's once-daily safety cron, set repository secret `DATABASE_URL` (preferred, direct Neon runner) or `BOTTOM_POT_URL` + `CRON_SECRET` so `.github/workflows/board-monitor.yml` runs twice daily (`17 */12 * * *`, with a 24h per-board re-check interval), alongside `eligibility-enrich.yml` (`23 */12 * * *`), `global-feeds-sync.yml` (`43 */12 * * *`), `daily-fx-sync.yml` (`13 5 * * *`), and `daily-health-digest.yml` (`37 7 * * *`).

### Option 2: Split Host (Vercel Frontend + Persistent Container Backend)

If you prefer an always-on Docker container backend connected to PostgreSQL, deploy static `frontend/` on Vercel (`Root Directory = frontend`, `VITE_API_BASE_URL=https://your-backend.example`) and run the root `Dockerfile` pointed at `DATABASE_URL`:

```bash
# Backend container environment
DATABASE_URL=postgresql://.../neondb?sslmode=require
MONITORING_ENABLED=true
SERPER_MODE=fallback
TRUST_PROXY_HEADERS=true
CORS_ALLOW_ORIGINS=https://your-app.vercel.app
ADMIN_COOKIE_SAMESITE=none
```

Take a PostgreSQL backup or Neon branch snapshot before schema migrations.

### Option 3: Single-Machine Local Run + HTTPS Tunnel

Suitable for short moderated tester sessions from an owner machine connected to a local or Neon PostgreSQL `DATABASE_URL` in `.env`:

```powershell
# Terminal 1: build UI + launch API bound to loopback only
npm --prefix frontend run build
python -m uvicorn src.api.main:app --host 127.0.0.1 --port 8000
```

In a second terminal, point an HTTPS tunnel you control (for example, `cloudflared tunnel --url http://127.0.0.1:8000`) at `127.0.0.1:8000`, verify `GET /api/health` returns `{"status": "ok", "db": "ok"}`, and tear down the tunnel when tester sessions end.
