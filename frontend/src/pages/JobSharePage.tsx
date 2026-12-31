import React, { useEffect, useMemo, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import rehypeSanitize from 'rehype-sanitize';
import { toast } from 'sonner';
import {
  ArrowLeft,
  Bookmark,
  Check,
  Clock,
  Copy,
  ExternalLink,
  Mail,
  MapPin,
} from 'lucide-react';
import type { JobListing } from '../types';
import { Header } from '../components/Header';
import { Footer } from '../components/Footer';
import { CompanyMark } from '../components/CompanyMark';
import { CountryCombobox } from '../components/CountryCombobox';
import { Button } from '../components/ui/button';
import { Toaster } from '../components/ui/sonner';
import { buildApplyAction } from '../lib/applyFlow';
import { trackProductEvent } from '../lib/analytics';
import { getCountryByCode, normalizeCountryCode } from '../lib/countries';
import { markdownComponents } from '../lib/markdownComponents';
import {
  EMPTY_VALUE,
  formatWorkModelLabel,
  hasSalary,
  normalizeJob,
  normalizeWorkModelKind,
  openPosting,
  preserveMarkdownLineBreaks,
  toSafeExternalUrl,
} from '../lib/normalize';
import { buildReportProblemUrl, submitJobReport } from '../lib/reportLink';
import { routeToPath, type AppRoute } from '../lib/router';
import {
  APPLICATION_STAGES,
  STAGE_LABELS,
  getSavedJobsMap,
  isJobSaved,
  toggleSavedJob,
  updateSavedJobStage,
  type ApplicationStage,
  type SavedJobEntry,
} from '../lib/savedJobs';
import { readStorage, writeStorage } from '../lib/storage';
import { markVisited } from '../lib/visited';

export interface SsrSimilarJob {
  id: string;
  title: string;
  company: string;
  location?: string | null;
  work_model?: string | null;
  canonical_path: string;
}

export interface SsrJobPayload {
  job: JobListing;
  is_expired?: boolean;
  similar_jobs?: SsrSimilarJob[];
  ghost_signals?: Record<string, unknown>;
}

interface JobSharePageProps {
  initialData: SsrJobPayload;
}

export const JobSharePage: React.FC<JobSharePageProps> = ({ initialData }) => {
  const [nowMs] = useState<number>(() => Date.now());
  const [theme, setTheme] = useState<'light' | 'dark'>(() => {
    if (typeof window !== 'undefined') {
      const saved = localStorage.getItem('bp.theme');
      if (saved === 'light' || saved === 'dark') return saved;
      if (window.matchMedia('(prefers-color-scheme: dark)').matches) return 'dark';
    }
    return 'light';
  });

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark');
  }, [theme]);

  const handleToggleTheme = () => {
    setTheme((prev) => {
      const next = prev === 'light' ? 'dark' : 'light';
      localStorage.setItem('bp.theme', next);
      document.documentElement.classList.toggle('dark', next === 'dark');
      return next;
    });
  };

  const [applicantCountry, setApplicantCountryState] = useState<string>(() => {
    const stored = readStorage<string>('bp.applicantCountry', 'NG');
    return normalizeCountryCode(stored) || 'NG';
  });

  const handleCountryChange = (rawCode: string) => {
    const next = normalizeCountryCode(rawCode) || '';
    setApplicantCountryState(next);
    writeStorage('bp.applicantCountry', next);
  };

  const [savedJobsMap, setSavedJobsMap] = useState<Record<string, SavedJobEntry>>(() =>
    getSavedJobsMap()
  );
  const savedCount = Object.keys(savedJobsMap).length;
  const [copiedLink, setCopiedLink] = useState(false);
  const [copiedEmail, setCopiedEmail] = useState(false);

  const job = useMemo(
    () => normalizeJob(initialData.job, nowMs, applicantCountry || null),
    [initialData.job, nowMs, applicantCountry]
  );
  const isExpired = Boolean(initialData.is_expired);
  const similarJobs = initialData.similar_jobs ?? [];

  const isSaved = isJobSaved(job, savedJobsMap);
  const savedEntry = savedJobsMap[job.id];
  const savedStage: ApplicationStage | null = savedEntry?.stage ?? null;

  const countryEntry = applicantCountry ? getCountryByCode(applicantCountry) : null;
  const workModelLabel =
    formatWorkModelLabel(job.work_model) ?? formatWorkModelLabel(job.displayWorkModel);
  const isInferredOnsite = Boolean(
    (job.work_model_inferred || job.work_model_source === 'location_inferred') &&
      normalizeWorkModelKind(job.work_model) === 'in_person'
  );
  const showPayTile =
    hasSalary(job.salary) && Boolean(job.displaySalary && job.displaySalary !== EMPTY_VALUE);

  const summaryEligStatus = job.displayEligibility?.status;
  const summaryEligText =
    summaryEligStatus === 'eligible'
      ? 'Eligible'
      : summaryEligStatus === 'likely_open'
        ? 'Likely open'
        : summaryEligStatus === 'likely_restricted'
          ? 'Likely restricted'
          : summaryEligStatus === 'restricted'
            ? 'Restricted'
            : job.displayEligibility?.scopeLabel ||
              (applicantCountry ? 'Check listing' : 'Not checked');
  const summaryEligTone =
    summaryEligStatus === 'eligible'
      ? 'text-[var(--elig-eligible-text)]'
      : summaryEligStatus === 'likely_open'
        ? 'text-[var(--elig-likely-open-text)]'
        : summaryEligStatus === 'likely_restricted'
          ? 'text-[var(--elig-likely-restricted-text)]'
          : summaryEligStatus === 'restricted'
            ? 'text-[var(--elig-restricted-text)]'
            : 'text-[var(--elig-unknown-text)]';

  const applyAction = buildApplyAction(job, job.description);

  const handleNavigate = (target: AppRoute) => {
    window.location.assign(routeToPath(target));
  };

  const handlePrimaryApply = () => {
    trackProductEvent('apply_clicked', {
      provider: job.provider || 'unknown',
      category: job.category || 'other',
      apply_kind: applyAction.kind,
    });
    if (applyAction.kind === 'email') {
      openPosting(applyAction.mailtoHref, markVisited);
      return;
    }
    if (applyAction.url) {
      openPosting(applyAction.url, markVisited);
    }
  };

  const handleCopyEmail = () => {
    if (applyAction.kind !== 'email' || !navigator.clipboard) return;
    navigator.clipboard.writeText(applyAction.email);
    setCopiedEmail(true);
    toast.success(`Copied ${applyAction.email}`);
    setTimeout(() => setCopiedEmail(false), 2000);
  };

  const handleCopyShareLink = () => {
    const sharePath = job.canonical_path || '';
    const url =
      sharePath && typeof window !== 'undefined'
        ? `${window.location.origin}${sharePath.startsWith('/') ? sharePath : `/${sharePath}`}`
        : typeof window !== 'undefined'
          ? window.location.href
          : '';
    if (url && navigator.clipboard) {
      navigator.clipboard.writeText(url);
      trackProductEvent('listing_shared', {
        provider: job.provider || 'unknown',
        surface: 'share_page',
      });
      setCopiedLink(true);
      toast.success('Shareable job link copied');
      setTimeout(() => setCopiedLink(false), 2000);
    }
  };

  const handleToggleSave = () => {
    const res = toggleSavedJob(job);
    setSavedJobsMap(res.map);
    toast.success(res.saved ? 'Saved to shortlist' : 'Removed from shortlist');
  };

  const handleChangeStage = (stage: ApplicationStage) => {
    const nextMap = updateSavedJobStage(job, stage);
    setSavedJobsMap(nextMap);
    toast.success(`Marked as ${STAGE_LABELS[stage]}`);
  };

  const metaItems: Array<{ key: string; node: React.ReactNode }> = [];
  if (job.displayLocation && job.displayLocation !== EMPTY_VALUE) {
    metaItems.push({
      key: 'location',
      node: (
        <span className="inline-flex items-center gap-1">
          <MapPin className="size-3.5 text-[var(--ink-subtle)]" aria-hidden="true" />
          <span>{job.displayLocation}</span>
        </span>
      ),
    });
  }
  if (workModelLabel) {
    metaItems.push({
      key: 'work-model',
      node: (
        <span
          title={
            isInferredOnsite
              ? 'Listed with an office location. Check listing for hybrid or remote flexibility.'
              : undefined
          }
          className={`font-medium text-[var(--ink)] ${
            isInferredOnsite ? 'underline decoration-dotted underline-offset-2 cursor-help' : ''
          }`}
        >
          {workModelLabel}
        </span>
      ),
    });
  }
  if (showPayTile) {
    metaItems.push({
      key: 'salary',
      node: <span className="font-medium text-[var(--ink)] tabular-nums">{job.displaySalary}</span>,
    });
  }
  if (job.ageBadgeLabel && job.ageBadgeLabel !== EMPTY_VALUE) {
    metaItems.push({
      key: 'age',
      node: (
        <span className="tabular-nums text-[12.5px] text-[var(--ink-subtle)]">
          {job.ageBadgeLabel}
        </span>
      ),
    });
  }

  const reportHref = buildReportProblemUrl(job);
  const isHttpsReport = reportHref?.startsWith('https://');

  return (
    <div className="min-h-screen flex flex-col bg-[var(--bg)] text-[var(--ink)] font-sans">
      <Header
        activeRoute="search"
        onNavigate={handleNavigate}
        onStartNewSearch={() => window.location.assign('/app')}
        onOpenShortcuts={() => {}}
        onOpenCommand={() => {}}
        theme={theme}
        onToggleTheme={handleToggleTheme}
        savedCount={savedCount}
        onOpenSavedShortlist={() => window.location.assign('/app?saved=1')}
      />

      <main className="flex-1 w-full">
        <div className="page-shell max-w-[740px] pt-8 sm:pt-12 pb-28 md:pb-24 flex flex-col gap-7">
          {/* Quiet top utility bar */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <a
              href="/app"
              className="inline-flex items-center gap-1.5 text-[13.5px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] transition-colors"
            >
              <ArrowLeft className="size-4" aria-hidden="true" />
              <span>All live jobs</span>
            </a>

            <div className="flex items-center gap-2">
              <span className="text-[12.5px] text-[var(--ink-subtle)] hidden sm:inline">
                Work from
              </span>
              <CountryCombobox
                value={applicantCountry}
                onChange={handleCountryChange}
                compact
                align="end"
                idPrefix="share-country"
              />
            </div>
          </div>

          {isExpired && (
            <section
              data-position-closed="true"
              role="status"
              className="rounded-lg bg-[var(--surface-subtle)] px-5 py-4 flex flex-col gap-2"
            >
              <h2 className="text-[15px] font-semibold text-[var(--ink)]">Position closed</h2>
              <p className="text-[14px] text-[var(--ink-muted)]">
                This role is no longer accepting applications.
                {similarJobs.length > 0 ? ' Here are similar live roles:' : ''}
              </p>
              {similarJobs.length > 0 && (
                <ul className="mt-1 space-y-1.5 text-[14px]">
                  {similarJobs.map((sim) => (
                    <li key={sim.id} data-similar-role="true">
                      <a
                        href={sim.canonical_path}
                        className="font-medium text-[var(--ink)] underline underline-offset-2 hover:text-[var(--ink-muted)]"
                      >
                        {sim.title}
                      </a>
                      <span className="text-[var(--ink-muted)]"> · {sim.company}</span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}

          {/* Company Mark & Title */}
          <article className="flex flex-col gap-7">
            <div className="flex flex-col gap-4">
              <div className="flex items-center gap-3 min-w-0">
                <CompanyMark
                  company={job.company}
                  logoUrl={job.company_logo_url}
                  companyDomain={job.company_domain}
                  size="lg"
                />
                <div className="text-[14px] font-medium text-[var(--ink-muted)] truncate">
                  <span className="text-[var(--ink)] font-semibold">{job.displayCompany}</span>
                  {job.displayEmployment && job.displayEmployment !== EMPTY_VALUE && (
                    <span> · {job.displayEmployment}</span>
                  )}
                </div>
              </div>

              <div className="flex flex-col gap-2.5">
                <h1 className="text-[28px] sm:text-[36px] font-semibold leading-[1.1] tracking-[-0.034em] [text-wrap:balance] text-[var(--ink)]">
                  {job.displayTitle}
                </h1>

                {metaItems.length > 0 && (
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[14px] text-[var(--ink-muted)]">
                    {metaItems.map((item, idx) => (
                      <React.Fragment key={item.key}>
                        {idx > 0 && (
                          <span className="text-[var(--border-strong)]" aria-hidden="true">
                            ·
                          </span>
                        )}
                        {item.node}
                      </React.Fragment>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {/* Warm-stone tonal key-facts band */}
            <div
              data-geo-snapshot="true"
              aria-label="Role summary"
              className="rounded-lg bg-[var(--surface-subtle)]/75 px-5 py-4 grid grid-cols-2 sm:flex sm:flex-wrap sm:items-start gap-x-9 gap-y-3.5"
            >
              <div className="min-w-0">
                <div className="text-[12px] text-[var(--ink-subtle)]">
                  {countryEntry ? countryEntry.name : 'Country fit'}
                </div>
                <div
                  className={`text-[14.5px] font-semibold tracking-[-0.01em] mt-1 ${summaryEligTone}`}
                >
                  {summaryEligText}
                </div>
              </div>

              {showPayTile && (
                <div className="min-w-0">
                  <div className="text-[12px] text-[var(--ink-subtle)]">Pay</div>
                  <div
                    className="text-[14.5px] font-semibold tracking-[-0.01em] mt-1 text-[var(--ink)] tabular-nums"
                    title={job.displaySalary}
                  >
                    {job.displaySalary}
                  </div>
                </div>
              )}

              {workModelLabel && (
                <div className="min-w-0">
                  <div className="text-[12px] text-[var(--ink-subtle)]">Setup</div>
                  <div
                    title={
                      isInferredOnsite
                        ? 'Listed with an office location. Check listing for hybrid or remote flexibility.'
                        : undefined
                    }
                    className={`text-[14.5px] font-semibold tracking-[-0.01em] text-[var(--ink)] mt-1 ${
                      isInferredOnsite
                        ? 'underline decoration-dotted underline-offset-2 cursor-help w-fit'
                        : ''
                    }`}
                  >
                    {workModelLabel}
                  </div>
                </div>
              )}

              <div className="min-w-0">
                <div className="text-[12px] text-[var(--ink-subtle)]">Posted</div>
                <div className="text-[14.5px] font-semibold tracking-[-0.01em] tabular-nums text-[var(--ink)] mt-1">
                  {job.ageBadgeLabel && job.ageBadgeLabel !== EMPTY_VALUE
                    ? job.ageBadgeLabel
                    : job.displayPostedDate || 'Recent'}
                </div>
              </div>
            </div>

            {/* Primary action bar */}
            {!isExpired && (
              <div className="flex flex-wrap items-center gap-2.5">
                <Button
                  onClick={handlePrimaryApply}
                  className="pressable group h-10 px-5 rounded-md font-semibold text-[14px] tracking-[-0.012em] transition-[opacity,transform] duration-140 ease-out hover:opacity-95 cursor-pointer"
                  style={{ backgroundColor: 'var(--accent)', color: 'var(--accent-foreground)' }}
                >
                  {applyAction.kind === 'email' ? (
                    <>
                      <Mail className="size-4 mr-2" aria-hidden="true" />
                      <span>{applyAction.label}</span>
                    </>
                  ) : (
                    <>
                      <span>{applyAction.label}</span>
                      <ExternalLink className="external-arrow size-4 ml-2" aria-hidden="true" />
                    </>
                  )}
                </Button>

                {applyAction.kind === 'email' && (
                  <Button
                    variant="outline"
                    onClick={handleCopyEmail}
                    className="pressable h-10 px-3.5 rounded-md border border-[var(--border)] bg-transparent hover:border-[var(--border-strong)] hover:bg-[var(--surface-hover)] text-[var(--ink)] text-[13.5px] font-medium cursor-pointer"
                    title={`Copy ${applyAction.email}`}
                  >
                    {copiedEmail ? (
                      <Check className="size-4 mr-1.5 text-[var(--neon-text)]" aria-hidden="true" />
                    ) : (
                      <Copy className="size-4 mr-1.5 text-[var(--ink-muted)]" aria-hidden="true" />
                    )}
                    <span>Copy email</span>
                  </Button>
                )}

                <div className="flex items-center gap-2 sm:ml-auto">
                  <Button
                    variant="outline"
                    onClick={handleToggleSave}
                    aria-pressed={isSaved}
                    className={`pressable h-10 px-4 rounded-md border text-[13.5px] font-medium cursor-pointer ${
                      isSaved
                        ? 'border-[var(--accent-border)] bg-[var(--accent-tint)] text-[var(--neon-text)] hover:opacity-95'
                        : 'border-[var(--border)] bg-transparent hover:border-[var(--border-strong)] hover:bg-[var(--surface-hover)] text-[var(--ink)]'
                    }`}
                  >
                    <Bookmark
                      className={`size-4 mr-1.5 ${
                        isSaved
                          ? 'fill-[var(--neon-text)] text-[var(--neon-text)]'
                          : 'text-[var(--ink-muted)]'
                      }`}
                      aria-hidden="true"
                    />
                    <span>{isSaved ? 'Saved' : 'Save'}</span>
                  </Button>

                  <Button
                    variant="outline"
                    onClick={handleCopyShareLink}
                    className="pressable h-10 w-10 rounded-md border border-[var(--border)] bg-transparent hover:border-[var(--border-strong)] hover:bg-[var(--surface-hover)] text-[var(--ink)] cursor-pointer"
                    title="Copy shareable job link"
                    aria-label="Copy shareable job link"
                  >
                    {copiedLink ? (
                      <Check className="size-4 text-[var(--neon-text)]" />
                    ) : (
                      <Copy className="size-4 text-[var(--ink-muted)]" />
                    )}
                  </Button>
                </div>
              </div>
            )}

            {/* Full Markdown Description & Requirements */}
            <div className="flex flex-col gap-8 pt-2 text-[15.5px] text-[var(--ink)] leading-[1.72]">
              {job.description && (
                <section className="flex flex-col gap-3">
                  <h2 className="font-semibold text-[18px] tracking-[-0.022em] text-[var(--ink)]">
                    Job overview
                  </h2>
                  <div className="markdown-preview text-[var(--ink-muted)]">
                    <ReactMarkdown
                      remarkPlugins={[remarkGfm]}
                      rehypePlugins={[rehypeSanitize]}
                      components={markdownComponents}
                    >
                      {preserveMarkdownLineBreaks(job.description)}
                    </ReactMarkdown>
                  </div>
                </section>
              )}

              {job.requirements && (
                <section className="flex flex-col gap-3">
                  <h2 className="font-semibold text-[18px] tracking-[-0.022em] text-[var(--ink)]">
                    Key requirements
                  </h2>
                  <div className="markdown-preview text-[var(--ink-muted)]">
                    <ReactMarkdown
                      remarkPlugins={[remarkGfm]}
                      rehypePlugins={[rehypeSanitize]}
                      components={markdownComponents}
                    >
                      {preserveMarkdownLineBreaks(job.requirements)}
                    </ReactMarkdown>
                  </div>
                </section>
              )}

              {(job.displayEligibility || applicantCountry) && (
                <section aria-label="Country eligibility" className="flex flex-col gap-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h2 className="font-semibold text-[18px] tracking-[-0.022em] text-[var(--ink)]">
                      Country eligibility
                    </h2>
                    {job.displayEligibility?.scopeLabel && (
                      <span className="text-[13px] text-[var(--ink-muted)]">
                        {job.displayEligibility.scopeLabel}
                      </span>
                    )}
                  </div>

                  {job.displayEligibility?.statusLabel ? (
                    <div className="flex flex-col gap-0.5">
                      <span
                        className={`text-small font-medium ${
                          job.displayEligibility.status === 'restricted'
                            ? 'text-[var(--elig-restricted-text)]'
                            : job.displayEligibility.status === 'likely_restricted'
                              ? 'text-[var(--elig-likely-restricted-text)]'
                              : job.displayEligibility.status === 'likely_open'
                                ? 'text-[var(--elig-likely-open-text)]'
                                : job.displayEligibility.status === 'eligible'
                                  ? 'text-[var(--elig-eligible-text)]'
                                  : 'text-[var(--ink)]'
                        }`}
                      >
                        {job.displayEligibility.statusLabel}
                      </span>
                      {job.displayEligibility.reason && (
                        <span className="text-caption text-[var(--ink-muted)]">
                          {job.displayEligibility.reason}
                        </span>
                      )}
                    </div>
                  ) : (
                    job.displayEligibility?.reason && (
                      <p className="text-caption text-[var(--ink-muted)]">
                        {job.displayEligibility.reason}
                      </p>
                    )
                  )}

                  {job.displayEligibility && job.displayEligibility.items.length > 0 && (
                    <dl className="grid grid-cols-[minmax(124px,auto)_1fr] max-md:grid-cols-1 gap-x-4 gap-y-2 max-md:gap-y-2.5 text-[13px] pt-1">
                      {job.displayEligibility.items.map((item) => (
                        <div
                          key={item.label}
                          className="contents max-md:flex max-md:flex-col max-md:gap-0.5"
                        >
                          <dt className="text-[var(--ink-subtle)]">{item.label}</dt>
                          <dd className="text-[var(--ink)]">{item.value}</dd>
                        </div>
                      ))}
                    </dl>
                  )}

                  {(() => {
                    const elig = job.displayEligibility;
                    const safeEvidenceUrl = toSafeExternalUrl(elig?.evidenceUrl);
                    if (!elig?.evidenceExcerpt && !safeEvidenceUrl) return null;
                    return (
                      <details className="pt-1 text-[13px]">
                        <summary className="cursor-pointer select-none font-medium text-[var(--ink-muted)] hover:text-[var(--ink)]">
                          Why this label?
                        </summary>
                        <div className="mt-1.5 flex flex-col gap-1 text-[var(--ink-muted)]">
                          {elig?.evidenceExcerpt && (
                            <blockquote className="border-l-2 border-[var(--accent)] pl-2.5 italic text-[var(--ink)]">
                              {elig.evidenceExcerpt}
                            </blockquote>
                          )}
                          {safeEvidenceUrl && (
                            <a
                              href={safeEvidenceUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="underline text-[var(--ink-muted)] hover:text-[var(--ink)] truncate"
                            >
                              View source details
                            </a>
                          )}
                        </div>
                      </details>
                    );
                  })()}
                </section>
              )}

              {isSaved && (
                <div className="flex flex-col gap-2.5">
                  <span className="text-[13px] font-medium text-[var(--ink-muted)]">
                    Application status
                  </span>
                  <div
                    className="inline-flex flex-wrap items-center gap-0.5 p-1 rounded-xl bg-[var(--surface-subtle)] w-fit"
                    role="group"
                    aria-label="Application status"
                  >
                    {APPLICATION_STAGES.map((stage) => {
                      const active = (savedStage || 'saved') === stage;
                      return (
                        <button
                          key={stage}
                          type="button"
                          onClick={() => handleChangeStage(stage)}
                          aria-pressed={active}
                          className={`h-8.5 px-3.5 rounded-lg text-[13px] transition-[background-color,color,box-shadow,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer select-none ${
                            active
                              ? 'bg-[var(--surface)] text-[var(--ink)] font-medium shadow-[0_1px_2px_rgba(14,16,14,0.08)] dark:bg-[var(--surface-raised)]'
                              : 'bg-transparent text-[var(--ink-muted)] hover:text-[var(--ink)]'
                          }`}
                        >
                          {STAGE_LABELS[stage]}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              <div className="pt-2 flex flex-wrap items-center justify-between gap-2 text-[13px] text-[var(--ink-subtle)]">
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                  <span className="inline-flex items-center gap-1">
                    <Clock className="size-3" aria-hidden="true" />
                    <span>Posted {job.postingDateFull || job.displayPostedDate}</span>
                  </span>
                  {job.last_verified_at && !Number.isNaN(Date.parse(job.last_verified_at)) && (
                    <span>
                      Last checked{' '}
                      {new Date(job.last_verified_at).toLocaleDateString('en-US', {
                        month: 'short',
                        day: 'numeric',
                        year: 'numeric',
                      })}
                    </span>
                  )}
                </div>

                {reportHref && (
                  <a
                    href={reportHref}
                    {...(isHttpsReport ? { target: '_blank', rel: 'noopener noreferrer' } : {})}
                    onClick={() => {
                      void submitJobReport({
                        jobId: job.id,
                        reason: 'other',
                        details: `Reported via shareable job page (${job.displayCompany} - ${job.displayTitle})`,
                      });
                    }}
                    className="py-1 text-xs underline underline-offset-2 text-[var(--ink-muted)] hover:text-[var(--ink)] transition-colors"
                  >
                    Report a problem with this listing
                  </a>
                )}
              </div>
            </div>
          </article>
        </div>
      </main>

      {/* Mobile pinned glass apply bar */}
      {!isExpired && (
        <div className="md:hidden fixed bottom-0 left-0 right-0 z-30 bg-[var(--surface)]/85 backdrop-blur-md supports-[backdrop-filter]:bg-[var(--surface)]/80 shadow-[0_-12px_32px_-16px_rgba(14,16,14,0.14)] px-4 py-3">
          <div className="flex items-center gap-2">
            <Button
              onClick={handlePrimaryApply}
              className="pressable flex-1 h-11 rounded-md font-semibold text-[14px] tracking-[-0.012em] cursor-pointer"
              style={{ backgroundColor: 'var(--accent)', color: 'var(--accent-foreground)' }}
            >
              {applyAction.kind === 'email' ? (
                <>
                  <Mail className="size-4 mr-2" aria-hidden="true" />
                  <span>{applyAction.label}</span>
                </>
              ) : (
                <>
                  <span>{applyAction.label}</span>
                  <ExternalLink className="external-arrow size-4 ml-2" aria-hidden="true" />
                </>
              )}
            </Button>
            {applyAction.kind === 'email' && (
              <Button
                variant="outline"
                onClick={handleCopyEmail}
                className="pressable h-11 px-3.5 rounded-md border border-[var(--border)] bg-transparent text-[var(--ink)] text-[13.5px] font-medium cursor-pointer shrink-0"
                aria-label="Copy application email"
              >
                {copiedEmail ? (
                  <Check className="size-4 text-[var(--neon-text)]" />
                ) : (
                  <Copy className="size-4 text-[var(--ink-muted)]" />
                )}
              </Button>
            )}
          </div>
        </div>
      )}

      <Footer
        activeRoute="search"
        onNavigate={handleNavigate}
        onNewSearch={() => window.location.assign('/app')}
        onOpenSavedShortlist={
          savedCount > 0 ? () => window.location.assign('/app?saved=1') : undefined
        }
      />
      <Toaster theme={theme} />
    </div>
  );
};
