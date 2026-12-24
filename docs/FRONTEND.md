# Frontend Architecture & Developer Guide

Welcome to the Bottom Pot frontend! This guide explains how the React/Vite + TypeScript UI under `frontend/` is structured across public editorial routes, the candidate search workspace, admin telemetry mode, client-side state, and verification commands.

Visual rules, soft-square radius tokens, typography scale, and `.page-shell` layout metrics live in [`DESIGN.md`](../DESIGN.md) and [`frontend/src/index.css`](../frontend/src/index.css).

---

## 1. How the Frontend Is Organized

The entire frontend lives inside `frontend/` (`package.json` includes React, Vite, TypeScript, Tailwind CSS v4, `@base-ui/react`, `cmdk`, `sonner`, `lucide-react`, `motion`, `@vercel/analytics`, `react-markdown`, `rehype-sanitize`, `remark-gfm`, `next-themes`, and `class-variance-authority`):

- `frontend/index.html` & `frontend/src/main.tsx`: Pre-hydration dark/light theme script, React entrypoint, and self-hosted `@fontsource-variable/geist` + `@fontsource-variable/geist-mono` imports.
- `frontend/src/index.css`: Single source of truth for CSS theme variables, soft-square radius scale (`--radius-sm` / `--radius-md` / `--radius-lg`), typography scale, `@layer base`, motion durations, accordion animations, and `.page-shell`.
- `frontend/src/App.tsx` & `frontend/src/types.ts`: Multi-page SPA router (`resolveRoute`), fast-first `/api/search/cards` lookup + progressive SSE search lifecycle, theme state, view transitions, production-only `<Analytics />` mount (`shouldEnableVercelAnalytics()`), and shared TypeScript contracts.
- `frontend/src/pages/`: Dedicated editorial routes (`HomePage.tsx` at `/` with desktop-centered / mobile-left-aligned hero, embedded `SearchForm`, interactive eligibility widget, and `ParticlePot`; `ProductPage.tsx` at `/product`; `SourcesPage.tsx` at `/sources`; `AboutPage.tsx` at `/about` with open editorial founder prose and Base UI FAQ `Accordion`; `ContactPage.tsx` at `/contact` with obsidian direct-email card and pre-filled mailto shortcuts; `ChangelogPage.tsx` at `/changelog`; `TakedownPage.tsx` at `/takedown`; `PrivacyPage.tsx` at `/privacy`; and `TermsPage.tsx` at `/terms`).
- `frontend/src/components/`: Core application UI:
  - `Header.tsx`, `Footer.tsx`, & `FooterFlickeringGrid.tsx`: Sticky route navigation with `BottomPotLogo` (`LogoSymbol` + `"Bottom Pot"`), bordered active route indicator, `"Search jobs"` CTA on editorial subpages, and obsidian 2-column editorial footer (`Product`: Search, How it works, Sources, Changelog; `Company`: About, Contact, Privacy, Terms, Shortcuts (?) — alongside the brand summary and `mailto:` contact link, Logo.dev attribution) layered over `FooterFlickeringGrid` (`#22E568` radial-masked canvas, `IntersectionObserver` pause, and `prefers-reduced-motion` static frame).
  - `Workspace.tsx`, `AdminLogin.tsx`, `AdminDashboard.tsx`, `admin/*`, `AdminSearchTelemetry.tsx`, & `TelemetryDeck.tsx`: Candidate search workspace (`/app`), zero-noise admin sign-in screen (`/admin` unauthenticated), Operations Control Center dashboard (`Overview`, `Boards`, `Jobs`, `Companies`, `QA Reports`, `Controls`, `Audit Log` — surfacing inline API 5xx error banners, live Neon DB size/usage `%`, failing-board counts, eligibility coverage, accurate unpolled-vs-alarm source health, and a conditional high-traffic auto-discovery pause notice), and admin search telemetry view.
  - `SearchForm.tsx`, `CountryCombobox.tsx`, & `SourceLogoMark.tsx`: Framed 2-row desktop / 4-row mobile search composer with searchable flat country selector (`"Any country"` + full list, zero `"Common markets"` group), expandable `Filters` drawer, and `/app` pre-search `Recent searches` strip.
  - `CompactSearchBar.tsx` & `Toolbar.tsx`: Sticky search summary header (rendering concise `<N> open roles` / `<N> roles · <query>` / `<N> saved roles` and filtered `<F> of <N> ...` summary on desktop and mobile in user mode without `"Saved <time> ago"` timestamp clutter, while keeping `"Clear saved results"` in overflow and folding scope notes on mobile) above the desktop/mobile filter toolbar.
  - `ResultsTable.tsx`, `ResultsCards.tsx`, & `CompanyMark.tsx`: Fixed-layout desktop `<table>` (square `0px` table/rows with conditional `Salary` column and 2px green hover bar), flat hairline-separated 4-line mobile rows (`<768px`), and `CompanyMark` (`4px` softly rounded API / Logo.dev / initials monogram tiles). Platform source slugs render only when `mode === 'admin'`. All views share `normalizeWorkModelKind` / `formatWorkModelLabel` (`normalize.ts`).
  - `DetailSheet.tsx`: Lazy-loaded desktop split-pane inspector and mobile edge-attached square side reader (`role="dialog"`) opened by row click, hydrating full descriptions on demand via `GET /api/jobs/{id}`, omitting missing location icons/dashes, showing muted plain-text `"Not stated"` when work model is unknown, preserving single-newline prose breaks via `preserveMarkdownLineBreaks`, 4-stage shortlist selector, broken-listing issue reporting (`POST /api/reports` plus `mailto:` / `VITE_REPORT_PROBLEM_URL` fallback), `"Open employer listing"` external link, and admin-only `via <provider>` source metadata.
  - `CommandPalette.tsx`, `ShortcutsModal.tsx`, `BottomPotEasterEgg.tsx`, `ParticlePot.tsx`, & `States.tsx`: Admin-only `Cmd+K` / `Ctrl+K` command palette (`mode === 'admin'`), keyboard shortcuts dialog, lazy-loaded Easter egg canvas, interactive homepage pot canvas, and fixed-width loading skeleton / empty (`NoResultsState` diamond-miner empty state for `mode === 'user' && !incomplete && !budgetExhausted` with `diamondmeme.jpg` + `onError` fallback) / error states.
- `frontend/src/components/ui/`: shadcn / Base UI (`base-nova`) primitives (`accordion`, `badge`, `button`, `checkbox`, `collapsible`, `command`, `dialog`, `dropdown-menu`, `empty`, `field`, `flickering-grid`, `hover-card`, `input`, `input-group`, `kbd`, `label`, `pointer`, `popover`, `select`, `separator`, `sheet`, `sonner`, `switch`, `table`, `tabs`, `textarea`, `tooltip`).
- `frontend/src/components/prompt-kit/`: Prompt-kit composer primitives (`prompt-input.tsx` and supporting message/tool primitives) used by `SearchForm` and `DetailSheet`.
- `frontend/src/lib/`: Pure helper modules covering API base/admin auth (`apiBase.ts`, `adminAuth.ts`), routing and metadata (`router.ts`, `routeMetadata.ts`, `applyRouteMetadata.ts`, `urlState.ts`), client analytics & contact config (`analytics.ts`, `contactConfig.ts`), persistence (`storage.ts`, `platformMigration.ts`, `savedJobs.ts`, `visited.ts`), normalization/logos/countries/sources (`normalize.ts`, `logo.ts`, `countries.ts`, `constants.ts`, `nigerianPlatforms.ts`, `identity.ts`, `mobileCardMeta.ts`, `reportLink.ts`, `utils.ts`, `viewTransition.ts`), freshness/eligibility (`freshness.ts`, `eligibility.ts`, `legacyEligibilityFallback.ts`), filtering/sorting/export (`filter.ts`, `sort.ts`, `export.ts`), and offline mock fixtures (`mock.ts`).
- `frontend/src/lib/__tests__/`: Vitest unit and component test suite (`npm --prefix frontend run test`).

---

## 2. Component Architecture: shadcn / Base UI Primitives

All UI components in Bottom Pot are composed from primitives located in `frontend/src/components/ui/`.

| UI Component | shadcn Primitive | Purpose |
| :--- | :--- | :--- |
| `Header` | `Button`, `DropdownMenu`, `Kbd` | Sticky top navigation with `LogoSymbol`, bordered active route indicator, `"Search jobs"` CTA, theme & help triggers |
| `Footer` & `FooterFlickeringGrid` | `FlickeringGrid`, `LogoSymbol` | Obsidian footer with brand summary + `mailto:` contact email, `Product` & `Company` columns (`/changelog`, `/privacy`, `/terms`, `Shortcuts (?)`), Logo.dev attribution, radial-masked `#22E568` grid |
| `AboutPage` | `Accordion` | Open founder prose paired with hairline Base UI `"Common questions"` FAQ accordion (`PlusIcon`/`MinusIcon`) |
| `ContactPage`, `ChangelogPage`, `TakedownPage`, `PrivacyPage`, `TermsPage` | Native HTML + `lucide-react` | Obsidian direct-email card + pre-filled shortcuts on `/contact`, plain-English release notes on `/changelog`, employer removal guide on `/takedown`, and plain-language Privacy & Terms pages |
| `AdminLogin` & `AdminDashboard` | `FieldSet`, `Input`, `Button`, `Table`, `Tabs`, `Select`, `Switch`, `Sheet` | Zero-noise admin sign-in column and Operations Control Center (`Overview`, `Boards`, `Jobs`, `Companies`, `QA Reports`, `Controls`, `Audit Log`) |
| `CommandPalette` | `Command`, `Dialog`, `Kbd` | Admin-mode only (`mode === 'admin'`) keyboard command palette (`Cmd+K` / `Ctrl+K`) |
| `SearchForm` | `PromptInput`, `CountryCombobox`, `Select`, `Collapsible`, `Button`, `Badge` | 2-row desktop (Role + Country over Work model / Filters / Search jobs) and 4-row mobile composer + `/app` recent searches |
| `CompactSearchBar` | `Input`, `Select`, `Popover`, `DropdownMenu` | Sticky summary bar rendering concise user-mode counts (`<N> open roles`, `<N> roles · <query>`, `<N> saved roles`, plus `<F> of <N> ...`) without `"Saved <time> ago"` clutter, immediate `New search`, collapsible `Edit search`, and mobile overflow actions |
| `Toolbar` | `Input`, `Kbd`, `Button`, `Select`, `Popover` | 36px desktop bar; 2-row mobile bar (Row 1 filter + `Filters`, Row 2 horizontal Country/Work model/Saved strip) |
| `ResultsTable` | Memoized `<table>` rows | Desktop fixed-layout `<table>` with explicit `<col>` widths, theme-aware monogram tiles, 2px green hover bar, admin-only source slugs |
| `ResultsCards` | Flat 4-line mobile rows | Hairline-separated rows (<768px) with Company+age+quick-save, title, salary line, and deduplicated metadata (admin-only trailing source slug) |
| `DetailSheet` | Side sheet (`role="dialog"`) | Side reader with sanitized Markdown preview, shortlist stage pipeline, and admin-only `via <provider>` evidence |
| `ShortcutsModal` | Dialog (`role="dialog"`) + `Kbd` | Accessible keyboard shortcuts reference modal (`?` / `Esc`) |
| `States` | `Empty`, `Button` | Table skeleton with matching column widths, tabular timer, diamond-miner zero-results user empty state (`diamondmeme.jpg` + `onError` fallback), and standard busy/budget/admin/error states |

---

## 3. Where to Change Colors, Fonts, Spacing, and Tokens

**Rule**: All tokens are declared in `frontend/src/index.css` (using `@custom-variant dark (&:where(.dark, .dark *));` so `dark:` follows `.dark` on `<html>`, never OS `prefers-color-scheme`). Never use ad-hoc hex values or hardcoded `dark:` color overrides in components.

### CSS Cascade & Layer Rules (MANDATORY)
- All base element resets (`*`, `html`, `body`, `button`, `input`, `select`, `textarea`) MUST live inside `@layer base`.
- Universal `* { margin: 0; padding: 0 }` is STRICTLY FORBIDDEN as it overrides Tailwind `@layer utilities` regardless of class specificity.
- Enforced by `node scripts/lint_css_cascade.js` in CI and pre-merge verification.

### Colors and Theme Modes
In `frontend/src/index.css`:
- **Light Theme (`:root`)**:
  - Background: `--bg: #FFFFFF;` (crisp white)
  - Surface / Subtle: `--surface: #FFFFFF;` / `--surface-subtle: #F6F6F4;`
  - High ink: `--ink: #0E100E;`
  - Muted ink: `--ink-muted: #5A5D59;` (WCAG AA contrast)
  - Subtle ink: `--ink-subtle: #666964;` (WCAG AA contrast)
  - Neon green accent: `--neon: #22E568;` (`--neon-ink: #05160B;`, `--neon-text: #0C7834;`, `--logo-symbol: #15C955;`)
- **Dark Theme (`.dark`)**:
  - Background: `--bg: #0C0D0C;` (rich obsidian)
  - Surface / Subtle: `--surface: #141514;` / `--surface-subtle: #181A18;`
  - High ink: `--ink: #F4F4EF;`
  - Muted ink: `--ink-muted: #B0B2AB;`
  - Subtle ink: `--ink-subtle: #8C8F88;` (WCAG AA contrast)
  - Neon green accent: `--neon: #22E568;` (`--neon-ink: #05160B;`, `--neon-text: #54F08D;`, `--logo-symbol: #22E568;`)

### Geometry, Typography & Page Shell
Visual design tokens are owned by [`DESIGN.md`](../DESIGN.md) and defined in [`frontend/src/index.css`](../frontend/src/index.css):
- **Soft-square radius scale (`ADR 0036`):** `--radius-sm` (`4px` — badges, tags, `CompanyMark`, `<kbd>` hints, menu items), `--radius-md` (`6px` — buttons, inputs, selects, comboboxes, chips, toolbar pills), `--radius-lg` (`8px` — search card, popovers, dropdowns, command palette, dialogs, `DetailSheet` inner cards/actions), while results table (`table`/`tr`/`td`, hover bar), hairlines, flat mobile rows, and the edge-attached `DetailSheet` panel stay `0px`.
- **Typography & page shell:** Self-hosted `Geist Variable` (`--font-sans`) and `Geist Mono Variable` (`--font-mono`, `tabular-nums`), type scale tokens (`--text-display` through `--text-data`), and the `.page-shell` container (`--page-max: 1200px`, responsive `--page-gutter`, `scrollbar-gutter: stable`) are all read from [`frontend/src/index.css`](../frontend/src/index.css) and specified in [`DESIGN.md`](../DESIGN.md).

---

## 4. Client State, Persistence & Sorting (`frontend/src/lib/`)

### URL State, Contact Config & Analytics (`urlState.ts`, `router.ts`, `contactConfig.ts`, `analytics.ts`)
- **Routes:** `/`, `/app`, `/product`, `/sources`, `/about`, `/contact`, `/changelog`, `/takedown`, `/privacy`, `/terms`, `/admin` (query-driven workspace entry parameters `view`, `role`, `k`, `q`, `saved`, and `mock` also resolve into `/app` workspace behavior). Opening `/app?q=...` auto-runs the search.
- **Public build flags (`VITE_*`):** `DEFAULT_CONTACT_EMAIL` (`richmondsogo@gmail.com` in `contactConfig.ts`) supplies the default `mailto:` address on `/contact`, `/takedown`, `/privacy`, `/terms`, the footer, and the `DetailSheet` report link fallback (`reportLink.ts`). `VITE_CONTACT_EMAIL`, `VITE_REPORT_PROBLEM_URL`, and `VITE_SITE_URL` act as optional validated overrides, alongside `VITE_API_BASE_URL`, `VITE_LOGO_DEV_TOKEN`, and `VITE_ENABLE_MOCK`.
- **Production analytics (`analytics.ts`):** `App.tsx` mounts `@vercel/analytics/react` `<Analytics />` once at the root strictly when `shouldEnableVercelAnalytics()` returns `true` (production builds only; disabled in Vite dev, mock mode, Playwright `navigator.webdriver`, and `/admin`).
- **Shareable workspace query params (`urlState.ts`):** `q` (keywords), `loc` (location), `wm` (work model), `age` (post age days), `ng` (`0`/`1` Nigerian boards toggle), `cc` (applicant country ISO-2 code), `elig` (`eligible_and_unknown` | `eligible` | `unknown` | `restricted`), `flt` (table filter text), `prov` (provider filter), `rem` (remote filter), `emp` (employment filter), `sal` (`1` for salary-only), `saved` (`1` for saved-only).

### `localStorage` Keys by Prefix & Purpose
All keys live under the `bp.` namespace (`storage.ts`, `urlState.ts`, `savedJobs.ts`, `platformMigration.ts`, `visited.ts`, `mock.ts`, `App.tsx`):
- `bp.theme`: Active UI theme (`light` / `dark`).
- `bp.searchParams`, `bp.applicantCountry`: Last submitted form parameters and selected applicant country.
- `bp.selectedPlatforms` + `bp.platforms.version`: Selected ATS/board platform IDs with versioned migration preserving custom user subsets and empty selections.
- `bp.filter.*` (`search`, `provider`, `remote`, `employment`, `eligibility`, `salaryOnly`) and `bp.sort.*` (`field`, `asc`): Workspace toolbar filters and active column sort.
- `bp.savedResults`: Cached last search results for reload recovery (capped at `3 MB` with an undo action when cleared).
- `bp.shortlist.v1` (`savedJobs.ts`): Persistent user shortlist keyed by job identity/aliases across four stages (`saved`, `applied`, `interviewing`, `archived`).
- `bp.recentSearches.v1` (`urlState.ts`): Up to `5` deduplicated recent search presets rendered on `/app` pre-search.
- `bp.visited` (`visited.ts`): Tracked clicked posting URLs (capped at `1,000` entries) used to dim visited rows.
- `bp.mock` (`mock.ts`): Client mock toggle, active only in Vite `DEV` builds or when `VITE_ENABLE_MOCK=true` (or `?mock=...`).

### Structured Salary Sorting (`sort.ts`)
- Default order (`field` unset) sorts by `freshnessTier` so postings <= 90 days precede `"Older postings"` (`stale`).
- When sorting explicitly by `salary`, `sort.ts` groups records with structured salary objects by `currency:period`, picks the highest-frequency `currency:period` group (ties broken by first seen), and sorts only that dominant group numerically (`minimum`, falling back to `maximum`) without performing cross-currency conversion. Postings in other currencies/periods, legacy unparsed string salaries, and missing salaries remain after the dominant group in stable order.

---

## 5. How to Add an Admin Command (`CommandPalette.tsx`)

`CommandPalette` is rendered only in admin mode (`mode === 'admin'`, triggered via `Cmd+K` / `Ctrl+K`):

1. Open `frontend/src/components/CommandPalette.tsx`.
2. Locate the relevant `<CommandGroup>` (e.g., "Actions", "Preferences", or "Navigation").
3. Add a new `<CommandItem>`:
   ```tsx
   <CommandItem
     onSelect={() => {
       runAction(() => {
         // Your logic here (e.g., window.open(...), state setter)
       });
     }}
   >
     <YourIcon className="mr-2 size-4 text-[var(--ink-muted)]" />
     <span>Action Label</span>
     <Kbd className="ml-auto">⌘Shift+X</Kbd>
   </CommandItem>
   ```

---

## 6. How to Add a New Filter

To add a new filter (e.g. "Seniority Level"):
1. In `frontend/src/types.ts`: add `seniority?: string` to `SearchParams` or filter state.
2. In `frontend/src/lib/filter.ts`: add the filtering predicate.
3. In `frontend/src/components/Toolbar.tsx`: add a styled shadcn/Base UI `Select` (`frontend/src/components/ui/select.tsx`) or toggle `Button` (never expose a raw visible `<select>`, per `DESIGN.md` §5).
4. Add a unit test under `frontend/src/lib/__tests__/` asserting that filtering correctly reduces the displayed row count.

---

## 7. How to Run Mock Data Mode

Mock mode runs completely client-side without making external Serper calls or consuming credits.
- Query parameter: `http://127.0.0.1:8000/?mock=1` (in production builds without `?mock=...`, `bp.mock` requires `VITE_ENABLE_MOCK=true`)
- Presets:
  - `?mock=empty` (or `?mock=no_results`, `?mock=0`) : Inspect empty results state
  - `?mock=error` (or `?mock=500`) : Inspect server error state
  - `?mock=slow` : Inspect skeleton loading state

---

## 8. Verification Commands

Run from PowerShell (or bash) at the repository root:

```powershell
# 1. CSS cascade layer lint
node scripts/lint_css_cascade.js

# 2. Frontend linting (oxlint)
npm --prefix frontend run lint

# 3. Frontend unit tests (vitest)
npm --prefix frontend run test

# 4. Frontend production build (tsc + vite)
npm --prefix frontend run build
```
