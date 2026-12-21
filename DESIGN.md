# Design Philosophy & Design System: Bottom Pot

This document defines the design principles, visual language, and token specifications for Bottom Pot.

---

## 1. Core Principles (Restored Editorial Architecture)

**Quiet & Typography-Led.** The interface is calm, editorial, and typography-first. Hierarchy is carried by precise type scale, weight, and subtle ink tiers (ink, muted, subtle) rather than borders, boxed badges, colored cards, or visual noise.

**Unified Page Shell.** Every state (landing, loading, results, saved-results, errors) lives inside the exact same page shell (`--page-max: 1200px; --page-gutter: 32px` on desktop/tablet, `16px` on mobile). Hairlines extend full bleed to frame the viewport, while content remains strictly aligned to the shell. `scrollbar-gutter: stable` prevents page shifts.

**Semantic Fixed Table & Scannable Hierarchy.** Postings are presented in a semantic `<table>` with `table-layout: fixed; width: 100%` and explicit column widths. Headers and cells share identical padding (`py-3.5 px-3.5`) so column content and labels align to the exact pixel. On mobile (`<768px`), rows adapt into flat hairline-separated 4-line rows (`divide-y`), not floating cards.

**Soft-Square Radius Scale (ADR 0036).** Interactive controls and surfaces follow a three-token radius scale (`--radius-sm: 4px` for badges, tags, `CompanyMark`, and `<kbd>` hints; `--radius-md: 6px` for buttons, inputs, selects, comboboxes, chips, and toolbar pills; `--radius-lg: 8px` for the search card, popovers, dropdowns, command palette, dialogs, and `DetailSheet` inner cards/actions), while the results table (`table`/`tr`/`td`, hover bar), header/section hairlines, and edge-attached `DetailSheet` panel stay `0px`.

**Strict Green Usage Budget.** Calibrated neon green (`--neon: #22E568` with `#05160B` high-contrast `--neon-ink`, `#0C7834` `--neon-text` in light mode, `#54F08D` `--neon-text` in dark mode, and `--logo-symbol: #15C955` light / `#22E568` dark) is strictly budgeted. It is reserved for:
- Primary focal CTA buttons (e.g., search CTA and key page actions).
- Brand `LogoSymbol` mark and platform chip affirmative checkmarks (with neutral borders/surfaces).
- Remote work model indicator dot and marker text.
- 2px left accent bar on table row hover.
- **High-contrast keyboard focus rings (`:focus-visible` via `--ring`).**
- Links and live status indicator dots.
Green is strictly banned for non-interactive backgrounds, full borders on passive chips, or decorative boxes.

---

## 2. Visual Language & Identity

- **Canvas & Surfaces**: Crisp white (`#FFFFFF`) with subtle warm stone secondary surfaces (`#F6F6F4` / `#F5F5F3`) in light mode; rich obsidian canvas (`#0C0D0C`) with elevated dark surfaces (`#141514` / `#181A18`) in dark mode, plus always-obsidian editorial bands (`--obsidian-bg: #0C0D0C`) for high-contrast chapters and the site footer.
- **Wordmark**: Standalone `LogoSymbol` SVG (`--logo-symbol`) with a single sans `"Bottom Pot"` label (no boxed `BP` badge, no uppercase mono `ADMIN` noise on sign-in, and no developer taglines).
- **Multi-Page Navigation**: Dedicated HTML/SPA routes (`/` Home, `/app` Workspace, `/product` Product, `/sources` Sources, `/about` About, `/contact` Contact, `/changelog` Changelog, `/takedown` Listing Removal, `/privacy` Privacy, `/terms` Terms, `/admin` Admin) linked cleanly in `<Header>` and an editorial obsidian `<Footer>` (`Product`: Search, How it works, Sources, Changelog; `Company`: About, Contact, Privacy, Terms, Shortcuts (?) — alongside the left brand block and `mailto:` contact link, layered over a radial-masked `#22E568` `FooterFlickeringGrid`) with zero GitHub links, zero `#` section-separator anchors, and zero scroll-jacking.
- **Active Navigation State**: Indicate the current page in `<Header>` with a tactile active surface (`--surface-subtle`), crisp `--border-strong` frame (`--radius-md`), and high-contrast ink rather than a bare bottom underline.
- **Hairlines**: 1px translucent ink dividers (`--border: rgba(14, 16, 14, 0.095)` / `--border-subtle: rgba(14, 16, 14, 0.06)` in light, `rgba(244, 244, 239, 0.10)` / `rgba(244, 244, 239, 0.07)` in dark).
- **Overlay Alignment**: Base UI `SelectContent`, `DropdownMenuContent`, and `PopoverContent` default to `align="start"` (or `align="end"` on right-aligned card triggers like `SearchForm` country selector), `side="bottom"`, `sideOffset={4}`, `alignItemWithTrigger={false}`, and `min-w-(--anchor-width) w-max` so menus open directly below triggers without overlapping, overhanging, or green fill floods (`focus:bg-[var(--surface-hover)]`).
- **Chrome Discipline**: Keep one calm sticky result header (`CompactSearchBar`, rendering the condensed `<N> open roles` / `<N> roles · <query>` / `<N> saved roles` summary copy on both desktop and mobile in user mode, with filtered `<F> of <N> ...` variants and zero `"Saved <time> ago"` timestamp clutter while preserving `"Clear saved results"` in `...`) with immediate `New search`, collapsible inline `Edit search`, `Export`, and `...` actions (folding secondary actions into the overflow menu and hiding scope notes on mobile) above one crisp filter toolbar (`Toolbar`: single horizontal row on desktop; 2 compact rows on mobile with filter input + `Filters` on Row 1 and a scrollable Country / Work model / Saved strip on Row 2). Keep secondary options in `More filters`, omit `Recent` clutter from `/` and results, and surface `Recent searches` only in the pre-search `/app` state when non-empty.
- **Motion**: Restrained GPU-only micro-motion (`transform`, `opacity`, `120ms-240ms`: `--duration-fast: 120ms`, `--duration-press: 140ms`, `--duration-base: 180ms`, `--duration-drawer: 240ms` with `--ease-out`, `--ease-press`, and `--ease-drawer` in `frontend/src/index.css`): tactile `:active` press feedback (`scale(0.97)`), origin-aware overlay entrances (`scale(0.95) -> 1`), subtle `@starting-style` inline reveal, and view transitions. Keep routine UI motion quiet while leaving room for intentional craft in isolated surfaces (such as the interactive particle pot, easter egg canvas, and `FooterFlickeringGrid`, which pauses offscreen via `IntersectionObserver` and renders a calm static frame under `prefers-reduced-motion`).
- **Editorial Accordions, Contact, Legal, Admin Auth & Empty State Surfaces**:
  - `AboutPage.tsx` pairs open editorial founder prose directly on the canvas with a hairline Base UI `Accordion` (`ui/accordion.tsx`, `PlusIcon`/`MinusIcon`) for `"Common questions"`.
  - `ContactPage.tsx` (`/contact`) pairs a single obsidian direct-email card (`richmondsogo@gmail.com` default or `VITE_CONTACT_EMAIL` override, with mailto and copy actions) with an open hairline list of pre-filled email shortcuts and links to `/takedown` and `/changelog` (zero GitHub links, zero contact forms).
  - `ChangelogPage.tsx` (`/changelog`), `TakedownPage.tsx` (`/takedown`), `PrivacyPage.tsx` (`/privacy`), and `TermsPage.tsx` (`/terms`) present plain-language updates and policies directly on the `max-w-[780px]` editorial canvas with zero boxed prose cards, forms, legalese, or em dashes.
  - `AdminLogin.tsx` (`/admin` unauthenticated gate) places a single quiet `max-w-[380px]` sign-in column directly on the canvas beneath a minimal hairline brand top bar, with soft-square `rounded-md` password input + visibility toggle, high-contrast solid ink submit CTA (`"Sign in"`), green `:focus-visible` ring, and zero card boxes or uppercase mono `ADMIN` badges.
  - `CountryCombobox.tsx` (used in `SearchForm.tsx` and `Toolbar.tsx`) presents `"Any country"` above a single searchable alphabetical list without a `"Common markets"` section.
  - `DetailSheet.tsx` (edge-attached drawer on mobile and split-pane inspector on desktop) uses the shared `normalizeWorkModelKind` / `formatWorkModelLabel` helper (`frontend/src/lib/normalize.ts`), omits the location pin and `"—"` when location is missing, renders unknown work models as muted plain-text `"Not stated"`, preserves single-newline prose breaks, links directly via `"Open employer listing"`, and submits broken-listing reports to `POST /api/reports`.
  - `States.tsx` (`NoResultsState`) renders the diamond-miner completed zero-results state (`diamondmeme.jpg` with clean `onError` text-only fallback and neutral `--surface-selected` highlight) strictly when `mode === 'user' && !incomplete && !budgetExhausted`; busy (`incomplete`), `budgetExhausted`, and `admin` modes retain standard fallback empty states.
  - Production Vercel Web Analytics (`frontend/src/lib/analytics.ts`) runs only on public production routes (`shouldEnableVercelAnalytics()`, disabled in dev, mock mode, Playwright `navigator.webdriver`, and `/admin`).

---

## 3. Typography System

- **Font Family**:
  - Primary Sans: Self-hosted Geist Variable (`--font-sans: 'Geist Variable', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif`). Used for all headings, body text, form controls, and labels.
  - Monospace: Self-hosted Geist Mono Variable (`--font-mono: 'Geist Mono Variable', ui-monospace, SFMono-Regular, Menlo, monospace`). Used ONLY for machine slugs (`lever`, `greenhouse` in lowercase), keyboard shortcut hints (`/`, `⌘K`), and tabular counts. Slugs must be lowercase, never uppercase.
- **Headings**:
  - Route Headlines:
    - `/` (`HomePage.tsx`): `"Find jobs you can actually apply to."` with tight display tracking and balanced wrap (`text-wrap: balance`).
    - `/app` (`SearchForm.tsx` user mode): `"What role are you looking for?"`.
    - `/admin` unauthenticated (`AdminLogin.tsx`): `"Admin sign in"`; authenticated dashboard (`AdminDashboard.tsx`): `"Operations Control Center"`.
  - Section Titles: Sentence case, semibold weight, crisp contrast.
- **Body & UI**:
  - Body text: 15.5px (`--text-body: 15.5px`) / 1.55–1.66 line-height.
  - UI controls & inputs: Unified 14px (`--text-small: 14px`) / 1.4 line-height across inputs, selects, and buttons.
  - Data, numbers, timestamps, and codes: 12.5px (`--text-data: 12.5px`) monospace with `font-variant-numeric: tabular-nums`.
- **Text Tiers (Light / Dark)**:
  - Primary ink: `#0E100E` light / `#F4F4EF` dark (high contrast, readable).
  - Muted ink: `#5A5D59` light / `#B0B2AB` dark (WCAG AA contrast for secondary labels and prose).
  - Subtle ink: `#666964` light / `#8C8F88` dark (WCAG AA contrast for indicators and metadata).

---

## 4. Spacing Recipes & Tokens Reference

### Page Shell
- `--page-max: 1200px`
- `--page-gutter: 32px` (desktop/tablet >= 768px)
- `--page-gutter: 16px` (mobile < 768px)
- `scrollbar-gutter: stable` on `:root`

### Hero Rhythm
- Behavior-level layout (`frontend/src/pages/HomePage.tsx` and `frontend/src/components/SearchForm.tsx`): centered editorial hero on desktop (`>= 768px`) with balanced headline, constrained lead copy, and embedded `SearchForm`; left-aligned hero with tighter vertical spacing on mobile (`< 768px`).
- Dedicated workspace `/app` (`SearchForm.tsx`) centers the route headline and search composer cleanly above optional `Recent searches`.

### Form Panel & Controls
- Form container (`frontend/src/components/SearchForm.tsx`): constrained centered `PromptInput` card (`max-w-[760px] mx-auto`) with 1px hairline border and soft-square `--radius-lg` (`8px`) corners.
- Control sizing behavior: comfortable `44px` touch targets on mobile (`< 768px`) and compact `36px` control height on desktop (`>= 768px`), sharing a unified `14px` UI control type size (`text-sm`).
- Primary card anatomy (`SearchForm`):
  - **Desktop (`>= 768px`)**: Clean 2-row card. Row 1 splits horizontally with a single 1px vertical hairline (`65%` `Role or keyword` on the left, `35%` `"Where can you work from?"` `CountryCombobox` with `align="end"` on the right). Row 2 action dock aligns `[Work model]`, `[Filters]`, and `[Search jobs]` cleanly across one horizontal bar.
  - **Mobile (`< 768px`)**: Clean 4-row vertical stack: Role input → Country combobox → side-by-side 50/50 Work model & Filters row → full-width `Search jobs`.
  - **On `/app` pre-search only**: A quiet muted scope line and conditional local `Recent searches` strip (max 5 unique presets, rendered only when >= 1 exists) appear below the form.
- Optional city refinement (`City or office hub (optional)`) lives cleanly inside the expandable `Filters` drawer below the card alongside `Posted within`, Nigerian boards toggle, and 13 platform chips (4-column desktop / 2-column mobile, neutral selected state with green check).
- Primary search CTA: Green `"Search jobs"` CTA button, with a saved shortlist banner underneath when postings are saved.
- "How it works": Visible in Admin mode below a top hairline rule (`3` columns, muted copy).

### Results Table Metrics (Desktop >= 768px)
- Semantic `<table>` with `table-layout: fixed; width: 100%`.
- Cell padding: Identical `py-3.5 px-3.5` (14px) for all `<th>` and `<td>`.
- Row height: 56px to 64px.
- Column width budget:
  - Role: Flexible (`min-width: 220px`, `w-auto`). Clamped to 2 lines, full title in tooltip.
  - Company: Fixed `195px`. `CompanyMark` (`--radius-sm` `4px` softly rounded tile, `frontend/src/components/CompanyMark.tsx`) resolves native API logo -> optional Logo.dev fallback -> deterministic theme-aware initials monogram (`--mono-0-*`..`--mono-6-*`), paired with company name (`font-medium`), plus lowercase mono platform slug on line 2 in `mode === 'admin'` only (omitted in user mode).
  - Location: Fixed `165px`. Muted ink, clamped 1 line.
  - Salary: Fixed `195px`. Rendered conditionally: present in `<colgroup>`, `<thead>`, and `<tbody>` only when at least one row has compensation data.
  - Work & eligibility: Fixed `195px`. Tokenized `Remote` / `Hybrid` / `In-person` badge when known, or muted plain-text `"Not stated"` (`--ink-subtle`) when unknown (`ADR 0035`), plus objective country eligibility scope below.
  - Posted: Fixed `90px`. Left-aligned relative date with tabular numerals and exact date tooltip.
- Table Row Interactions: 2px green hover bar on left border, surface tint on hover, visible high-contrast outline on keyboard focus. Clicking a row opens `DetailSheet` (desktop split-pane inspector or mobile edge-attached drawer, `frontend/src/components/ResultsTable.tsx`, `frontend/src/components/Workspace.tsx`), where `"Open employer listing"` opens the external posting URL (`frontend/src/components/DetailSheet.tsx`, `frontend/src/lib/normalize.ts`) and `via <provider>` metadata is shown only in `mode === 'admin'`.
- Mobile adaptation (`< 768px`): Flat hairline-separated 4-line rows (`ResultsCards.tsx`, zero floating cards or drop shadows): Line 1 (`CompanyMark` + company name · freshness + 44×44px quick-save bookmark), Line 2 (2-line clamped role title without trailing arrow icon), Line 3 (full-width salary line when disclosed), and Line 4 (work-model tag or muted `Not stated` + deduplicated location/eligibility, with trailing `· <provider>` shown only in `mode === 'admin'`). Row click opens `DetailSheet`, where `"Open employer listing"` launches the external URL.

---

## 5. Banned Patterns

1. **Unlayered Global CSS**:
   - Universal or element resets (`*`, `button`, `input`, `select`, `h1`..`h6`, `p`, `table`) outside `@layer base` are strictly prohibited.
2. **Off-Scale Border Radii**:
   - Any hardcoded pixel radius or off-scale Tailwind class (`rounded-full`, `rounded-xl`, `rounded-4xl`, `rounded-[...]`), or rounded corners on the results table (`table`/`tr`/`td`), hairlines, or edge-attached `DetailSheet` panel. Only `--radius-sm` (`4px`), `--radius-md` (`6px`), `--radius-lg` (`8px`), and `0px` are permitted (`ADR 0036`).
3. **Uppercase Monospace**:
   - Uppercase tracked platform names or slugs (`GREENHOUSE`, `LEVER`). Slugs must be lowercase (`greenhouse`, `lever`).
4. **Native Unstyled Selects**:
   - Raw browser `<select>` controls exposed in the UI. All visible selectors must use styled shadcn/Base UI components.
5. **Off-Scale Typography & Unequal Control Metrics**:
   - Buttons, inputs, or selects in the same bar with disparate heights or font sizes.
6. **Green Overuse**:
   - Green outlines on unselected or all 13 platform chips; green hover fills (`focus:bg-accent`) on dropdown items; green backgrounds on non-interactive banners; green decorative strokes.
7. **Synthetic Unknown Values**:
   - Rendering `"-"`, `"—"`, `"N/A"`, or guessed tags when data is missing (`ADR 0001`: Unknown beats wrong). Missing salary/location cells remain empty; unstated work models render explicitly as muted plain-text `"Not stated"` (`ADR 0035`).
8. **Hardcoded Theme Hexes & Missing Tailwind v4 Dark Variant**:
   - Using `dark:*` utilities without `@custom-variant dark (&:where(.dark, .dark *));` or hardcoding hex badge/monogram colors (e.g., Hybrid orange tags or light-only `CompanyMark` tiles) instead of AA-verified CSS theme tokens.

---

## 6. Verification

Every visual change must be verified against:
- Five core viewports: 1920x1080, 1440x900, 1024x768, 768x1024, 390x844.
- WCAG AA color contrast (automated axe-core checks).
- Zero console errors and zero layout shifts.
