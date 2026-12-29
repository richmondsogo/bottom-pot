import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown } from 'lucide-react';
import { apiUrl } from '../lib/apiBase';
import { ALL_PLATFORMS, DEFAULT_POST_AGE } from '../lib/constants';
import { normalizeJob } from '../lib/normalize';
import { routeToPath, type AppRoute } from '../lib/router';
import { SearchForm } from '../components/SearchForm';
import { SourceLogoMark } from '../components/SourceLogoMark';
import { CompanyMark } from '../components/CompanyMark';
import { ParticlePot } from '../components/ParticlePot';
import type { JobListing, NormalizedJob, SearchParams } from '../types';

export interface HomePageProps {
  onNavigate: (route: AppRoute) => void;
  onStartNewSearch?: () => void;
  onSearchPlatforms?: (platformIds: string[]) => void;
  onQuickSearch?: (keywords: string) => void;
  searchParams?: SearchParams;
  setSearchParams?: React.Dispatch<React.SetStateAction<SearchParams>>;
  onSearchSubmit?: (e: React.FormEvent) => void;
  selectedPlatforms?: string[];
  setSelectedPlatforms?: (platforms: string[]) => void;
  applicantCountry?: string;
  onChangeApplicantCountry?: (code: string) => void;
  savedCount?: number;
  onOpenSavedShortlist?: () => void;
}

const DEFAULT_SEARCH_PARAMS: SearchParams = {
  keywords: '',
  location: '',
  workModel: 'any',
  postAge: DEFAULT_POST_AGE,
};
const DEFAULT_PLATFORMS = ALL_PLATFORMS.map((p) => p.id);
const NOOP = () => {};
const NOOP_SUBMIT = (e: React.FormEvent) => {
  e.preventDefault();
};

interface SampleRole {
  id: string;
  title: string;
  query: string;
  company: string;
  location: string;
  mode: 'Remote' | 'Hybrid' | 'On-site';
  source: string;
  age: string;
  eligible: string[];
  evidence: string;
}

const HERO_SAMPLE_ROLES: SampleRole[] = [
  {
    id: 'paystack-be',
    title: 'Senior Backend Engineer, Payments',
    query: 'Backend Engineer',
    company: 'Paystack',
    location: 'Lagos, Nigeria',
    mode: 'Remote',
    source: 'Greenhouse',
    age: '6h',
    eligible: ['NG', 'KE', 'ZA', 'GB'],
    evidence: 'Listing states Nigeria, Kenya, South Africa, and United Kingdom.',
  },
  {
    id: 'supabase-pd',
    title: 'Staff Product Designer, Core Studio',
    query: 'Product Designer',
    company: 'Supabase',
    location: 'Worldwide',
    mode: 'Remote',
    source: 'Ashby',
    age: '1d',
    eligible: ['ALL'],
    evidence: 'Explicitly open worldwide with an async team across 30+ countries.',
  },
  {
    id: 'metabase-data',
    title: 'Data Platform Engineer',
    query: 'Data Engineer',
    company: 'Metabase',
    location: 'EMEA and Africa',
    mode: 'Remote',
    source: 'Greenhouse',
    age: '2d',
    eligible: ['NG', 'KE', 'ZA', 'GB', 'DE'],
    evidence: 'Hiring across European and African timezones.',
  },
  {
    id: 'railway-infra',
    title: 'Infrastructure Engineer, Runtime',
    query: 'Infrastructure Engineer',
    company: 'Railway',
    location: 'Worldwide',
    mode: 'Remote',
    source: 'Ashby',
    age: '2d',
    eligible: ['ALL'],
    evidence: 'Worldwide remote, no single-country residency restriction listed.',
  },
  {
    id: 'kuda-ops',
    title: 'Operations & Reconciliation Lead',
    query: 'Operations',
    company: 'Kuda',
    location: 'Lagos, Nigeria',
    mode: 'Hybrid',
    source: 'Jobberman',
    age: '2d',
    eligible: ['NG'],
    evidence: 'Lagos hybrid schedule sourced from Jobberman.',
  },
  {
    id: 'affirm-ml',
    title: 'Machine Learning Systems Engineer',
    query: 'Machine Learning',
    company: 'Affirm',
    location: 'United States',
    mode: 'Remote',
    source: 'Greenhouse',
    age: '3d',
    eligible: ['US'],
    evidence: 'Listing states applicants must reside within the United States.',
  },
  {
    id: 'wikimedia-sre',
    title: 'Site Reliability Engineer',
    query: 'Site Reliability',
    company: 'Wikimedia',
    location: 'Global Remote (Select)',
    mode: 'Remote',
    source: 'Greenhouse',
    age: '4d',
    eligible: ['CHECK'],
    evidence: 'Posting mentions select payroll countries without listing them all.',
  },
];

const DEMO_COUNTRIES = [
  { code: 'NG', label: 'Nigeria' },
  { code: 'GB', label: 'United Kingdom' },
  { code: 'US', label: 'United States' },
  { code: 'DE', label: 'Germany' },
] as const;

const DEMO_WIDGET_ROLES = [
  {
    id: 'demo-paystack',
    title: 'Senior Backend Engineer, Payments',
    co: 'Paystack',
    loc: 'Lagos · Remote',
    eligible: ['NG', 'GB'],
    evidence: 'Listing states: "Hiring remotely in Nigeria, Kenya, South Africa, and the UK."',
  },
  {
    id: 'demo-supabase',
    title: 'Staff Product Designer',
    co: 'Supabase',
    loc: 'Worldwide Remote',
    eligible: ['NG', 'GB', 'US', 'DE'],
    evidence: 'Listing states: "Work from anywhere in the world."',
  },
  {
    id: 'demo-affirm',
    title: 'Machine Learning Systems Engineer',
    co: 'Affirm',
    loc: 'United States Remote',
    eligible: ['US'],
    evidence: 'Listing states: "Must reside and be authorized to work in the United States."',
  },
  {
    id: 'demo-wikimedia',
    title: 'Site Reliability Engineer',
    co: 'Wikimedia',
    loc: 'Global Remote (Select)',
    eligible: ['CHECK'],
    evidence: 'Listing mentions select payroll countries without publishing the full list.',
  },
];

const UNIFIED_FEED_ITEMS = [
  {
    title: 'Senior Backend Engineer',
    query: 'Backend Engineer',
    sub: 'Paystack · Lagos, Nigeria · Remote',
    source: 'Greenhouse',
    highlight: true,
  },
  {
    title: 'Staff Product Designer',
    query: 'Product Designer',
    sub: 'Supabase · Worldwide · Remote',
    source: 'Ashby',
    highlight: false,
  },
  {
    title: 'Operations & Reconciliation Lead',
    query: 'Operations',
    sub: 'Kuda · Lagos · Hybrid',
    source: 'HotNigerianJobs',
    highlight: false,
  },
  {
    title: 'Finance Controller, Commercial',
    query: 'Finance',
    sub: 'Interswitch · Lagos · On-site',
    source: 'MyJobMag',
    highlight: false,
  },
];

type DemoStage = 'Saved' | 'Applied' | 'Interview';
const DEMO_STAGE_CYCLE: DemoStage[] = ['Saved', 'Applied', 'Interview'];

const SHORTLIST_PREVIEW_ROWS: Array<{
  id: string;
  title: string;
  meta: string;
  initialStage: DemoStage;
}> = [
  {
    id: 'sl-metabase',
    title: 'Data Platform Engineer',
    meta: 'Metabase · $120k to $150k',
    initialStage: 'Applied',
  },
  {
    id: 'sl-moniepoint',
    title: 'Senior iOS Engineer',
    meta: 'Moniepoint · Lagos',
    initialStage: 'Saved',
  },
  {
    id: 'sl-railway',
    title: 'Infrastructure Engineer',
    meta: 'Railway · $150k to $190k',
    initialStage: 'Interview',
  },
  {
    id: 'sl-fairmoney',
    title: 'Senior Credit Risk Analyst',
    meta: 'FairMoney · Remote',
    initialStage: 'Saved',
  },
];

function evaluateSampleRole(role: SampleRole, countryCode: string): {
  kind: 'ok' | 'no' | 'maybe';
  label: string;
} {
  if (!countryCode) return { kind: 'ok', label: 'Open' };
  if (role.eligible.includes('ALL') || role.eligible.includes(countryCode)) {
    return { kind: 'ok', label: 'Eligible' };
  }
  if (role.eligible.includes('CHECK')) {
    return { kind: 'maybe', label: 'Unverified' };
  }
  return { kind: 'no', label: 'Restricted' };
}

export const HomePage: React.FC<HomePageProps> = ({
  onNavigate,
  onStartNewSearch,
  onSearchPlatforms,
  onQuickSearch,
  searchParams,
  setSearchParams,
  onSearchSubmit,
  selectedPlatforms,
  setSelectedPlatforms,
  applicantCountry = '',
  onChangeApplicantCountry,
  savedCount = 0,
  onOpenSavedShortlist,
}) => {
  const effectiveSearchParams = searchParams ?? DEFAULT_SEARCH_PARAMS;
  const effectiveSetSearchParams = setSearchParams ?? NOOP;
  const effectiveOnSubmit = onSearchSubmit ?? NOOP_SUBMIT;
  const effectiveSelectedPlatforms = selectedPlatforms ?? DEFAULT_PLATFORMS;
  const effectiveSetSelectedPlatforms = setSelectedPlatforms ?? NOOP;

  const [demoCountry, setDemoCountry] = useState<string>('NG');
  const [expandedDemoId, setExpandedDemoId] = useState<string>('demo-paystack');
  const [demoStages, setDemoStages] = useState<Record<string, DemoStage>>(() =>
    Object.fromEntries(SHORTLIST_PREVIEW_ROWS.map((row) => [row.id, row.initialStage]))
  );
  const [liveJobs, setLiveJobs] = useState<JobListing[] | null>(null);
  const [liveLoading, setLiveLoading] = useState<boolean>(false);
  const particleSectionRef = useRef<HTMLElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    const qs = new URLSearchParams({ limit: '7' });
    if (applicantCountry) qs.set('applicant_country', applicantCountry);
    setLiveLoading(true);
    fetch(apiUrl(`/api/jobs/feed?${qs.toString()}`), {
      signal: controller.signal,
      headers: { Accept: 'application/json' },
    })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!data) return;
        const rows = Array.isArray(data.items)
          ? data.items
          : Array.isArray(data.jobs)
            ? data.jobs
            : [];
        if (rows.length > 0) setLiveJobs(rows as JobListing[]);
      })
      .catch(() => {
        // Silent fallback to empty / search prompt if offline
      })
      .finally(() => {
        if (!controller.signal.aborted) setLiveLoading(false);
      });
    return () => controller.abort();
  }, [applicantCountry]);

  const liveNormalized: NormalizedJob[] = useMemo(() => {
    if (!liveJobs || liveJobs.length === 0) return [];
    const nowMs = Date.now();
    const q = effectiveSearchParams.keywords.trim().toLowerCase();
    const wm = effectiveSearchParams.workModel;
    return liveJobs
      .map((j) => normalizeJob(j, nowMs, applicantCountry))
      .filter((job) => {
        if (wm === 'remote' && job.work_model !== 'remote') return false;
        if (wm === 'onsite' && job.work_model === 'remote') return false;
        if (q) {
          const hay = `${job.displayTitle} ${job.displayCompany} ${job.displayLocation} ${job.provider}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      })
      .slice(0, 6);
  }, [liveJobs, effectiveSearchParams.keywords, effectiveSearchParams.workModel, applicantCountry]);

  const previewRoles = useMemo(() => {
    const q = effectiveSearchParams.keywords.trim().toLowerCase();
    const wm = effectiveSearchParams.workModel;
    return HERO_SAMPLE_ROLES.filter((role) => {
      if (wm === 'remote' && role.mode !== 'Remote') return false;
      if (wm === 'onsite' && role.mode === 'Remote') return false;
      if (q) {
        const hay = `${role.title} ${role.company} ${role.location} ${role.source}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    }).slice(0, 5);
  }, [effectiveSearchParams.keywords, effectiveSearchParams.workModel]);

  const handleStartClick = (e: React.MouseEvent<HTMLAnchorElement | HTMLButtonElement>) => {
    if ('metaKey' in e && (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)) return;
    e.preventDefault();
    if (onStartNewSearch) {
      onStartNewSearch();
    } else {
      onNavigate('search');
    }
  };

  const handleQuickRoleClick = (keywords: string) => {
    if (onQuickSearch) {
      onQuickSearch(keywords);
      return;
    }
    if (setSearchParams) {
      setSearchParams({ ...effectiveSearchParams, keywords });
    }
    onNavigate('search');
  };

  const handleCycleStage = (id: string) => {
    setDemoStages((prev) => {
      const current = prev[id] ?? 'Saved';
      const idx = DEMO_STAGE_CYCLE.indexOf(current);
      const next = DEMO_STAGE_CYCLE[(idx + 1) % DEMO_STAGE_CYCLE.length];
      return { ...prev, [id]: next };
    });
  };

  const marqueeItems = [...ALL_PLATFORMS, ...ALL_PLATFORMS];

  return (
    <div className="w-full">
      {/* ===================================================================
          CHAPTER 1: FULL-VIEWPORT HERO + REAL SEARCH COMPOSER + LIVE PREVIEW
         =================================================================== */}
      <section className="pt-16 pb-20 sm:pt-24 sm:pb-28 md:min-h-[calc(100vh-var(--header-height))] flex flex-col justify-center">
        <div className="page-shell flex flex-col items-center">
          <div className="max-w-[820px] text-center bp-fade-up">
            <h1 className="text-display">Find jobs you can actually apply to.</h1>
            <p className="text-lead mt-6 max-w-[56ch] mx-auto [text-wrap:balance]">
              We pull live roles from company hiring pages and local job boards, and check if your
              country fits before you click.
            </p>
          </div>

          <div className="w-full max-w-[940px] mt-12 sm:mt-16 bp-fade-up bp-delay-1">
            <SearchForm
              variant="embedded"
              autoFocus={false}
              searchParams={effectiveSearchParams}
              setSearchParams={effectiveSetSearchParams}
              onSubmit={effectiveOnSubmit}
              selectedPlatforms={effectiveSelectedPlatforms}
              setSelectedPlatforms={effectiveSetSelectedPlatforms}
              applicantCountry={applicantCountry}
              onChangeApplicantCountry={onChangeApplicantCountry}
              savedCount={savedCount}
              onOpenSavedShortlist={onOpenSavedShortlist}
            />

            {/* Live Preview Feed fetched directly from GET /api/jobs/feed */}
            <div className="mt-5 rounded-lg border border-[var(--border)] bg-[var(--surface)] overflow-hidden">
              <div className="hidden sm:grid grid-cols-[2.2fr_1.2fr_0.95fr_0.45fr] gap-4 px-6 py-3 bg-[var(--surface-subtle)] border-b border-[var(--border)] text-xs font-medium text-[var(--ink-muted)]">
                <span>Role</span>
                <span>Location</span>
                <span>Your country</span>
                <span className="text-right">Posted</span>
              </div>

              <div className="divide-y divide-[var(--border-subtle)]">
                {liveLoading && !liveJobs ? (
                  Array.from({ length: 5 }).map((_, idx) => (
                    <div
                      key={idx}
                      className="px-6 py-4 flex items-center justify-between gap-4 animate-pulse motion-reduce:animate-none"
                    >
                      <div className="h-4 w-56 rounded-sm bg-[var(--surface-raised)]" />
                      <div className="h-3.5 w-32 rounded-sm bg-[var(--surface-subtle)]" />
                      <div className="h-3.5 w-20 rounded-sm bg-[var(--surface-subtle)]" />
                    </div>
                  ))
                ) : liveNormalized.length > 0 ? (
                  liveNormalized.map((job) => {
                    const status = job.displayEligibility?.status;
                    const eligLabel = !applicantCountry
                      ? 'Pick country'
                      : status === 'eligible'
                        ? 'Eligible'
                        : status === 'likely_open'
                          ? 'Likely open'
                          : status === 'likely_restricted'
                            ? 'Likely restricted'
                            : status === 'restricted'
                              ? 'Restricted'
                              : 'Check listing';
                    const eligColor =
                      !applicantCountry
                        ? 'text-[var(--ink-subtle)]'
                        : status === 'eligible'
                          ? 'text-[var(--elig-eligible-text)]'
                          : status === 'likely_open'
                            ? 'text-[var(--elig-likely-open-text)]'
                            : status === 'likely_restricted'
                              ? 'text-[var(--elig-likely-restricted-text)]'
                              : status === 'restricted'
                                ? 'text-[var(--elig-restricted-text)]'
                                : 'text-[var(--elig-unknown-text)]';
                    const isInferredOnsite =
                      (job.work_model_inferred || job.work_model_source === 'location_inferred') &&
                      job.displayWorkModel === 'On-site';

                    return (
                      <button
                        key={job.id}
                        type="button"
                        onClick={() => handleQuickRoleClick(job.displayTitle)}
                        className="group w-full text-left grid grid-cols-[1fr_auto] sm:grid-cols-[2.2fr_1.2fr_0.95fr_0.45fr] gap-y-1 gap-x-4 items-center px-5 sm:px-6 py-3.5 hover:bg-[var(--surface-hover)] transition-colors duration-140 cursor-pointer"
                      >
                        <div className="flex items-center gap-3 min-w-0">
                          <CompanyMark
                            company={job.company}
                            logoUrl={job.company_logo_url}
                            companyDomain={job.company_domain}
                            size="sm"
                          />
                          <div className="min-w-0 truncate">
                            <span className="font-medium text-[14.5px] text-[var(--ink)]">
                              {job.displayTitle}
                            </span>
                            <span className="text-[13px] text-[var(--ink-muted)] ml-2 max-sm:block max-sm:ml-0 max-sm:mt-0.5">
                              {job.displayCompany}
                            </span>
                          </div>
                        </div>
                        <div className="text-[13px] text-[var(--ink-muted)] truncate max-sm:col-start-1 max-sm:row-start-2">
                          <span>{job.displayLocation !== '—' ? job.displayLocation : ''}</span>
                          {job.displayWorkModel && (
                            <span
                              title={
                                isInferredOnsite
                                  ? 'Listed with an office location. Check listing for hybrid or remote flexibility.'
                                  : undefined
                              }
                              className={
                                isInferredOnsite
                                  ? ' underline decoration-dotted decoration-[var(--ink-subtle)] underline-offset-2'
                                  : ''
                              }
                            >
                              {job.displayLocation !== '—' ? ' · ' : ''}
                              {job.displayWorkModel}
                            </span>
                          )}
                        </div>
                        <div
                          title={job.displayEligibility?.reason || undefined}
                          className={`text-[12.5px] font-medium whitespace-nowrap max-sm:col-start-2 max-sm:row-start-1 max-sm:text-right ${eligColor}`}
                        >
                          {eligLabel}
                        </div>
                        <div className="text-right text-xs font-mono tabular-nums text-[var(--ink-subtle)] max-sm:col-start-2 max-sm:row-start-2">
                          {job.ageBadgeLabel}
                        </div>
                      </button>
                    );
                  })
                ) : liveJobs === null && previewRoles.length > 0 ? (
                  previewRoles.map((role) => {
                    const elig = evaluateSampleRole(role, applicantCountry);
                    return (
                      <button
                        key={role.id}
                        type="button"
                        onClick={() => handleQuickRoleClick(role.query)}
                        className="w-full text-left grid grid-cols-[1fr_auto] sm:grid-cols-[2.2fr_1.2fr_0.95fr_0.45fr] gap-y-1 gap-x-4 items-center px-5 sm:px-6 py-4 hover:bg-[var(--surface-hover)] transition-colors duration-140 cursor-pointer"
                      >
                        <div className="min-w-0 truncate">
                          <span className="font-medium text-[14.5px] text-[var(--ink)]">
                            {role.title}
                          </span>
                          <span className="text-[13.5px] text-[var(--ink-muted)] ml-2 max-sm:block max-sm:ml-0 max-sm:mt-0.5">
                            {role.company}
                          </span>
                        </div>
                        <div className="text-[13.5px] text-[var(--ink-muted)] truncate max-sm:col-start-1 max-sm:row-start-2">
                          {role.location} · {role.mode}
                        </div>
                        <div
                          className={`text-[13px] font-medium whitespace-nowrap max-sm:col-start-2 max-sm:row-start-1 max-sm:text-right ${
                            elig.kind === 'ok'
                              ? 'text-[var(--elig-eligible-text)]'
                              : elig.kind === 'no'
                                ? 'text-[var(--elig-restricted-text)]'
                                : 'text-[var(--elig-unknown-text)]'
                          }`}
                        >
                          {elig.label}
                        </div>
                        <div className="text-right text-xs font-mono tabular-nums text-[var(--ink-subtle)] max-sm:col-start-2 max-sm:row-start-2">
                          {role.age}
                        </div>
                      </button>
                    );
                  })
                ) : (
                  <div className="px-6 py-7 text-center text-sm text-[var(--ink-muted)]">
                    Press <strong className="text-[var(--ink)] font-medium">Search jobs</strong> to
                    run a live search for &ldquo;{effectiveSearchParams.keywords.trim()}&rdquo;.
                  </div>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 px-5 sm:px-6 py-3.5 bg-[var(--surface-subtle)] border-t border-[var(--border)] text-[13.5px] text-[var(--ink-muted)]">
                <span>
                  {liveJobs ? 'Live open roles from tracked boards' : 'Click any role to run a live search'}
                </span>
                <a
                  href={routeToPath('search')}
                  onClick={handleStartClick}
                  className="font-semibold text-[var(--ink)] hover:text-[var(--neon-text)] transition-colors cursor-pointer"
                >
                  Browse all open jobs
                </a>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* ===================================================================
          LOGO MARQUEE (Where we get jobs from)
         =================================================================== */}
      <section
        aria-label="Where we get jobs from"
        className="py-14 sm:py-16 bg-[var(--surface-subtle)] overflow-hidden"
      >
        <div className="text-center text-sm font-medium text-[var(--ink-muted)] mb-8 px-6">
          Where we get jobs from
        </div>
        <div className="bp-ticker-viewport">
          <div className="bp-ticker-track">
            {marqueeItems.map((platform, idx) => (
              <button
                key={`${platform.id}-${idx}`}
                type="button"
                onClick={() => {
                  if (onSearchPlatforms) {
                    onSearchPlatforms([platform.id]);
                  } else {
                    onNavigate('sources');
                  }
                }}
                className="inline-flex items-center gap-2.5 text-[15.5px] font-semibold tracking-[-0.02em] text-[var(--ink-muted)] hover:text-[var(--ink)] opacity-90 hover:opacity-100 transition-[color,opacity] duration-150 whitespace-nowrap select-none cursor-pointer"
              >
                <SourceLogoMark id={platform.id} name={platform.name} className="size-6 shrink-0" />
                <span>{platform.name}</span>
              </button>
            ))}
          </div>
        </div>
      </section>

      {/* ===================================================================
          CHAPTER 2: INTERACTIVE COUNTRY ELIGIBILITY WIDGET (Full viewport)
         =================================================================== */}
      <section className="py-24 sm:py-36 md:min-h-[88vh] flex items-center">
        <div className="page-shell">
          <div className="grid grid-cols-1 lg:grid-cols-[0.92fr_1.08fr] gap-12 lg:gap-24 items-center">
            <div className="flex flex-col items-start">
              <h2 className="text-section">
                Most &ldquo;remote&rdquo; listings still only hire in one country.
              </h2>
              <p className="text-lead mt-6 max-w-[44ch]">
                You usually don&apos;t find out until you&apos;re halfway through an application
                form and the location dropdown only lists US states. Pick a country below, then
                click any role to inspect what we pulled from the listing text.
              </p>

              <div className="mt-9 flex flex-wrap gap-2.5" role="group" aria-label="Sample country">
                {DEMO_COUNTRIES.map((country) => {
                  const active = demoCountry === country.code;
                  return (
                    <button
                      key={country.code}
                      type="button"
                      onClick={() => setDemoCountry(country.code)}
                      aria-pressed={active}
                      className={`pressable h-10 max-md:h-11 px-5 rounded-md text-sm font-medium border transition-[background-color,border-color,color,transform] duration-140 ease-out cursor-pointer select-none ${
                        active
                          ? 'bg-[var(--ink)] text-[var(--bg)] border-[var(--ink)]'
                          : 'bg-[var(--surface-subtle)] text-[var(--ink-muted)] border-[var(--border)] hover:border-[var(--border-strong)] hover:text-[var(--ink)]'
                      }`}
                    >
                      {country.label}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Immersive expandable dark listing sheet */}
            <div
              data-testid="home-eligibility-widget"
              className="rounded-lg bg-[var(--obsidian-bg)] text-[var(--obsidian-ink)] border border-[var(--obsidian-border)] overflow-hidden shadow-[var(--shadow-elevated)]"
            >
              <div className="divide-y divide-[var(--obsidian-border)]">
                {DEMO_WIDGET_ROLES.map((job) => {
                  const isCheck = job.eligible.includes('CHECK');
                  const ok = job.eligible.includes(demoCountry);
                  const kind = isCheck ? 'maybe' : ok ? 'ok' : 'no';
                  const label = isCheck ? 'Unverified' : ok ? 'Eligible' : 'Restricted';
                  const isExpanded = expandedDemoId === job.id;

                  return (
                    <div
                      key={job.id}
                      className={`transition-opacity duration-200 ${kind === 'no' && !isExpanded ? 'opacity-45' : 'opacity-100'}`}
                    >
                      <button
                        type="button"
                        onClick={() => setExpandedDemoId(isExpanded ? '' : job.id)}
                        aria-expanded={isExpanded}
                        className="w-full text-left px-6 sm:px-7 py-5 sm:py-6 flex items-center justify-between gap-4 hover:bg-white/[0.03] transition-colors cursor-pointer"
                      >
                        <div className="min-w-0">
                          <div className="text-[16px] font-medium tracking-[-0.012em] text-[var(--obsidian-ink)]">
                            {job.title}
                          </div>
                          <div className="text-[13.5px] text-[var(--obsidian-subtle)] mt-1">
                            {job.co} · {job.loc}
                          </div>
                        </div>

                        <div className="flex items-center gap-2.5 shrink-0">
                          <span
                            className={`text-[13px] font-semibold px-3 py-1.5 rounded-lg whitespace-nowrap ${
                              kind === 'ok'
                                ? 'bg-[#22E568]/12 text-[#54F08D]'
                                : kind === 'no'
                                  ? 'bg-[#D89B5A]/15 text-[#E2AA6B]'
                                  : 'bg-white/8 text-[var(--obsidian-muted)]'
                            }`}
                          >
                            {label}
                          </span>
                          <ChevronDown
                            className={`size-4 text-[var(--obsidian-subtle)] transition-transform duration-180 ease-out ${
                              isExpanded ? 'rotate-180 text-white' : ''
                            }`}
                            aria-hidden="true"
                          />
                        </div>
                      </button>

                      {isExpanded && (
                        <div className="px-6 sm:px-7 pb-5 pt-0 text-[13.5px] text-[var(--obsidian-muted)] leading-relaxed flex flex-wrap items-center justify-between gap-3">
                          <span className="border-l-2 border-[var(--neon)]/60 pl-3">
                            {job.evidence}
                          </span>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* ===================================================================
          CHAPTER 3: UNIFIED SOURCES SPLIT (Full viewport on soft surface)
         =================================================================== */}
      <section className="py-24 sm:py-36 md:min-h-[85vh] bg-[var(--surface-subtle)] flex items-center">
        <div className="page-shell">
          <div className="grid grid-cols-1 lg:grid-cols-[1.08fr_0.92fr] gap-12 lg:gap-24 items-center">
            <div className="order-2 lg:order-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] overflow-hidden divide-y divide-[var(--border-subtle)]">
              {UNIFIED_FEED_ITEMS.map((item) => (
                <button
                  key={item.title}
                  type="button"
                  onClick={() => handleQuickRoleClick(item.query)}
                  className="w-full text-left px-6 sm:px-7 py-5 sm:py-6 flex items-center justify-between gap-4 hover:bg-[var(--surface-hover)] transition-colors cursor-pointer"
                >
                  <div className="min-w-0">
                    <div className="text-[16px] font-medium tracking-[-0.012em] text-[var(--ink)]">
                      {item.title}
                    </div>
                    <div className="text-[13.5px] text-[var(--ink-muted)] mt-1">{item.sub}</div>
                  </div>
                  <span
                    className={`text-xs font-medium px-3 py-1.5 rounded-lg border shrink-0 ${
                      item.highlight
                        ? 'bg-[var(--accent-tint)] border-[var(--accent-border)] text-[var(--neon-text)] font-semibold'
                        : 'bg-[var(--surface-subtle)] border-[var(--border)] text-[var(--ink-muted)]'
                    }`}
                  >
                    {item.source}
                  </span>
                </button>
              ))}
            </div>

            <div className="order-1 lg:order-2 flex flex-col items-start">
              <h2 className="text-section">
                Company hiring pages and local boards in one place.
              </h2>
              <p className="text-lead mt-6 max-w-[44ch]">
                We bring global hiring pages and local boards into a single search, so you
                don&apos;t spend your evening switching between a dozen open tabs.
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* ===================================================================
          CHAPTER 4: HONEST PAY & INTERACTIVE SHORTLIST (Full viewport)
         =================================================================== */}
      <section className="py-24 sm:py-36 md:min-h-[85vh] flex items-center">
        <div className="page-shell">
          <div className="grid grid-cols-1 lg:grid-cols-[0.92fr_1.08fr] gap-12 lg:gap-24 items-center">
            <div className="flex flex-col items-start">
              <h2 className="text-section">
                If an employer didn&apos;t list a salary, we hide the pay field.
              </h2>
              <p className="text-lead mt-6 max-w-[44ch]">
                We don&apos;t fabricate pay estimates or make you create an account just to
                bookmark a listing. Click any status tag on the right to see how fast you can track
                roles in your browser.
              </p>
            </div>

            <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] overflow-hidden divide-y divide-[var(--border-subtle)]">
              {SHORTLIST_PREVIEW_ROWS.map((row) => {
                const stage = demoStages[row.id] ?? row.initialStage;
                return (
                  <div
                    key={row.id}
                    className="px-6 sm:px-7 py-5 sm:py-6 flex items-center justify-between gap-4"
                  >
                    <div className="min-w-0">
                      <div className="text-[16px] font-medium tracking-[-0.012em] text-[var(--ink)]">
                        {row.title}
                      </div>
                      <div className="text-[13.5px] text-[var(--ink-muted)] mt-1">{row.meta}</div>
                    </div>
                    <button
                      type="button"
                      onClick={() => handleCycleStage(row.id)}
                      title="Click to cycle stage"
                      className={`h-8 max-md:h-10 px-3.5 rounded-lg text-xs font-medium border transition-[background-color,border-color,color,transform] duration-140 ease-out active:scale-[0.95] cursor-pointer shrink-0 select-none ${
                        stage === 'Applied'
                          ? 'bg-[var(--accent-tint)] border-[var(--accent-border)] text-[var(--neon-text)] font-semibold'
                          : stage === 'Interview'
                            ? 'bg-[var(--ink)] border-[var(--ink)] text-[var(--bg)] font-semibold'
                            : 'bg-[var(--surface-subtle)] border-[var(--border)] text-[var(--ink-muted)] hover:text-[var(--ink)]'
                      }`}
                    >
                      {stage}
                    </button>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </section>

      {/* ===================================================================
          CHAPTER 5: FULL-VIEWPORT DARK COMPARISON
         =================================================================== */}
      <section className="py-24 sm:py-36 md:min-h-[92vh] bg-[var(--obsidian-bg)] text-[var(--obsidian-ink)] flex items-center">
        <div className="page-shell">
          <div className="flex flex-wrap items-end justify-between gap-8 mb-14 sm:mb-20">
            <h2 className="text-section text-white max-w-[15ch]">How a normal search compares.</h2>
            <p className="text-lead text-[var(--obsidian-muted)] max-w-[34ch]">
              Same public listings, far less wasted time.
            </p>
          </div>

          <div className="hidden sm:grid grid-cols-2 gap-16 pb-5 border-b border-[var(--obsidian-border-strong)] text-sm font-semibold">
            <span className="text-[var(--obsidian-subtle)]">Doing it manually</span>
            <span className="text-[var(--neon)]">With Bottom Pot</span>
          </div>

          <div className="divide-y divide-[var(--obsidian-border)]">
            {[
              [
                "Spending twenty minutes on an application before discovering it's US-only.",
                'Seeing Eligible, Restricted, or Unverified before you even open the tab.',
              ],
              [
                'Bouncing between company career pages, HotNigerianJobs, and MyJobMag every morning.',
                'Searching company career pages and local boards from one box, sorted by newest.',
              ],
              [
                'Creating another password just to keep track of three roles.',
                'Saving listings and marking Applied or Interview directly in your browser.',
              ],
              [
                'Reading guessed salary ranges that the hiring company never actually published.',
                'Showing exact pay when disclosed, and hiding empty pay fields instead of guessing.',
              ],
            ].map(([manual, withBp]) => (
              <div
                key={manual}
                className="grid grid-cols-1 sm:grid-cols-2 gap-3 sm:gap-16 py-7 sm:py-9 text-[16.5px] sm:text-[18.5px] leading-relaxed"
              >
                <div className="text-[var(--obsidian-subtle)]">{manual}</div>
                <div className="text-[var(--obsidian-ink)] font-medium">{withBp}</div>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* ===================================================================
          CHAPTER 6: FULL-VIEWPORT INTERACTIVE PARTICLE POT CTA
         =================================================================== */}
      <section
        ref={particleSectionRef}
        className="py-24 sm:py-36 md:min-h-[88vh] bg-[#101210] text-[var(--obsidian-ink)] border-t border-[var(--obsidian-border)] flex items-center overflow-hidden"
      >
        <div className="page-shell">
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-12 lg:gap-16 items-center">
            <div className="flex flex-col items-start">
              <h2 className="text-display text-white max-w-[14ch]">
                See what&apos;s open where you live.
              </h2>
              <p className="text-lead text-[var(--obsidian-muted)] mt-6 max-w-[40ch]">
                No signup and no profile to fill out. Just type a role and pick your country.
              </p>
              <a
                href={routeToPath('search')}
                onClick={handleStartClick}
                className="pressable mt-10 h-12 px-8 rounded-md inline-flex items-center justify-center text-[15.5px] font-semibold bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] transition-[background-color,transform] duration-140 ease-out cursor-pointer select-none"
              >
                Browse live jobs
              </a>
            </div>

            <ParticlePot sectionRef={particleSectionRef} />
          </div>
        </div>
      </section>
    </div>
  );
};
