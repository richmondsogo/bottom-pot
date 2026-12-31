import React, { useState, useEffect, useRef } from 'react';
import { toast } from 'sonner';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import rehypeSanitize from 'rehype-sanitize';
import type { NormalizedJob } from '../types';
import { buildApplyAction, isAggregatorApplyUrl } from '../lib/applyFlow';
import { trackProductEvent } from '../lib/analytics';
import { markdownComponents } from '../lib/markdownComponents';
import {
  EMPTY_VALUE,
  extractDomain,
  formatWorkModelLabel,
  hasSalary,
  normalizeWorkModelKind,
  openPosting,
  preserveMarkdownLineBreaks,
  toSafeExternalUrl,
} from '../lib/normalize';
import { getCountryByCode } from '../lib/countries';
import { buildReportProblemUrl, submitJobReport } from '../lib/reportLink';
import { CompanyMark } from './CompanyMark';
import {
  APPLICATION_STAGES,
  STAGE_LABELS,
  type ApplicationStage,
} from '../lib/savedJobs';
import {
  X,
  ExternalLink,
  Copy,
  Check,
  MapPin,
  Clock,
  ShieldCheck,
  Bookmark,
  Mail,
} from 'lucide-react';
import { apiUrl } from '../lib/apiBase';
import { Button } from './ui/button';
import { Steps, StepsItem, StepsTrigger, StepsContent } from './prompt-kit/steps';
import { Source, SourceTrigger, SourceContent } from './prompt-kit/source';

interface DetailSheetProps {
  job: NormalizedJob | null;
  onClose: () => void;
  onMarkVisited: (urlOrId: string) => void;
  isSaved?: boolean;
  savedStage?: ApplicationStage | null;
  onToggleSave?: (job: NormalizedJob) => void;
  onChangeStage?: (job: NormalizedJob, stage: ApplicationStage) => void;
  applicantCountry?: string;
  mode?: 'user' | 'admin';
  variant?: 'overlay' | 'pane';
}

const jobDetailCache = new Map<string, { description?: string | null; requirements?: string | null; canonical_path?: string | null }>();

export const DetailSheet: React.FC<DetailSheetProps> = ({
  job,
  onClose,
  onMarkVisited,
  isSaved = false,
  savedStage = null,
  onToggleSave,
  onChangeStage,
  applicantCountry = '',
  mode = 'user',
  variant = 'overlay',
}) => {
  const [copied, setCopied] = useState(false);
  const [copiedEmail, setCopiedEmail] = useState(false);
  const [hydratedDetail, setHydratedDetail] = useState<{
    id: string;
    description?: string | null;
    requirements?: string | null;
    canonical_path?: string | null;
    failed?: boolean;
  } | null>(null);
  const [detailRetryNonce, setDetailRetryNonce] = useState(0);
  const sheetRef = useRef<HTMLDivElement>(null);
  const bodyScrollRef = useRef<HTMLDivElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const isOverlay = variant === 'overlay';
  const isOpen = isOverlay && Boolean(job);

  // Lazy-hydrate full job description on demand from CDN-cached GET /api/jobs/{id}
  useEffect(() => {
    const jobId = job?.id;
    if (!jobId || job.description || job.requirements || jobDetailCache.has(jobId)) {
      return;
    }
    let active = true;
    const params = applicantCountry ? `?applicant_country=${encodeURIComponent(applicantCountry)}` : '';
    const detailUrl = apiUrl(`/api/jobs/${encodeURIComponent(jobId)}${params}`);

    const loadWithRetry = async () => {
      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          const res = await fetch(detailUrl, { headers: { Accept: 'application/json' } });
          if (!active) return;
          if (!res.ok) {
            if (res.status === 404 || res.status === 410) {
              const emptyEntry = { description: null, requirements: null };
              jobDetailCache.set(jobId, emptyEntry);
              setHydratedDetail({ id: jobId, ...emptyEntry });
              return;
            }
            if (attempt === 0) {
              await new Promise((r) => window.setTimeout(r, 500));
              continue;
            }
            setHydratedDetail({ id: jobId, description: null, requirements: null, failed: true });
            return;
          }
          const data = await res.json();
          if (!active) return;
          const entry = {
            description: data && typeof data.description === 'string' ? data.description : null,
            requirements: data && typeof data.requirements === 'string' ? data.requirements : null,
            canonical_path: data && typeof data.canonical_path === 'string' ? data.canonical_path : null,
          };
          jobDetailCache.set(jobId, entry);
          setHydratedDetail({ id: jobId, ...entry });
          return;
        } catch {
          if (!active) return;
          if (attempt === 0) {
            await new Promise((r) => window.setTimeout(r, 500));
            continue;
          }
          setHydratedDetail({ id: jobId, description: null, requirements: null, failed: true });
        }
      }
    };

    void loadWithRetry();
    return () => {
      active = false;
    };
  }, [job?.id, job?.description, job?.requirements, applicantCountry, detailRetryNonce]);

  useEffect(() => {
    if (bodyScrollRef.current) {
      bodyScrollRef.current.scrollTop = 0;
    }
  }, [job?.id]);

  useEffect(() => {
    if (!isOpen) return;
    previousFocusRef.current = document.activeElement as HTMLElement | null;
    sheetRef.current?.focus();
    return () => {
      const prev = previousFocusRef.current;
      previousFocusRef.current = null;
      if (prev && prev.isConnected) {
        prev.focus();
      }
    };
  }, [isOpen]);

  useEffect(() => {
    if (!isOverlay) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && job) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOverlay, job, onClose]);

  if (!job) return null;

  const domain = extractDomain(job.apply_url || job.source_url);
  const countryEntry = applicantCountry ? getCountryByCode(applicantCountry) : null;
  const workModelLabel =
    formatWorkModelLabel(job.work_model) ?? formatWorkModelLabel(job.displayWorkModel);
  const isInferredOnsite = Boolean(
    (job.work_model_inferred || job.work_model_source === 'location_inferred') &&
      normalizeWorkModelKind(job.work_model) === 'in_person'
  );
  const showPayTile = hasSalary(job.salary) && Boolean(job.displaySalary && job.displaySalary !== EMPTY_VALUE);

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

  const cachedEntry = hydratedDetail?.id === job.id ? hydratedDetail : jobDetailCache.get(job.id);
  const resolvedDescription = job.description || cachedEntry?.description || null;
  const resolvedRequirements = job.requirements || cachedEntry?.requirements || null;
  const isHydrating =
    typeof window !== 'undefined' &&
    Boolean(job.id) &&
    !resolvedDescription &&
    !resolvedRequirements &&
    !cachedEntry;
  const applyAction = buildApplyAction(job, resolvedDescription);
  const waitForApplyHydration =
    isHydrating && isAggregatorApplyUrl(job.apply_url || job.source_url);

  const handlePrimaryApply = () => {
    trackProductEvent('apply_clicked', {
      provider: job.provider || 'unknown',
      category: job.category || 'other',
      apply_kind: applyAction.kind,
    });
    if (applyAction.kind === 'email') {
      openPosting(applyAction.mailtoHref, onMarkVisited);
      return;
    }
    if (applyAction.url) {
      openPosting(applyAction.url, onMarkVisited);
    }
  };

  const handleCopyEmail = () => {
    if (applyAction.kind !== 'email' || !navigator.clipboard) return;
    navigator.clipboard.writeText(applyAction.email);
    setCopiedEmail(true);
    toast.success(`Copied ${applyAction.email}`);
    setTimeout(() => setCopiedEmail(false), 2000);
  };

  const handleCopyLink = () => {
    const sharePath =
      job.canonical_path ||
      (hydratedDetail?.id === job.id ? hydratedDetail.canonical_path : null) ||
      jobDetailCache.get(job.id)?.canonical_path ||
      null;
    const targetUrl =
      sharePath && typeof window !== 'undefined'
        ? `${window.location.origin}${sharePath.startsWith('/') ? sharePath : `/${sharePath}`}`
        : job.apply_url || job.source_url;
    if (targetUrl && navigator.clipboard) {
      navigator.clipboard.writeText(targetUrl);
      trackProductEvent('listing_shared', {
        provider: job.provider || 'unknown',
        surface: isOverlay ? 'detail_sheet' : 'detail_pane',
      });
      setCopied(true);
      toast.success(sharePath ? 'Shareable job link copied' : 'Employer listing link copied');
      setTimeout(() => setCopied(false), 2000);
    }
  };

  const innerContent = (
    <>
      {/* Mobile bottom-sheet pull handle (overlay only) */}
      {isOverlay && (
        <div
          className="md:hidden mx-auto mt-3 mb-1 w-10 h-1 rounded-full bg-[var(--border-strong)] shrink-0"
          aria-hidden="true"
        />
      )}

      {/* Scrollable Inspector Body */}
      <div
        ref={bodyScrollRef}
        className={`flex-1 overflow-y-auto ${
          isOverlay ? 'px-6 sm:px-7 pt-5 pb-8' : 'px-8 lg:px-12 pt-9 pb-12'
        }`}
      >
        <div className={`flex flex-col gap-7 ${isOverlay ? 'w-full' : 'max-w-[660px] mx-auto w-full'}`}>
        {/* Top Row: Company Mark + Company Name + Overlay Close Button */}
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <CompanyMark
              company={job.company}
              logoUrl={job.company_logo_url}
              companyDomain={job.company_domain}
              size={isOverlay ? 'lg' : 'md'}
            />
            <div className="min-w-0">
              <div className="text-[13.5px] font-medium text-[var(--ink-muted)] truncate">
                <span className="text-[var(--ink)] font-semibold">{job.displayCompany}</span>
                {job.displayEmployment && job.displayEmployment !== EMPTY_VALUE && (
                  <span> · {job.displayEmployment}</span>
                )}
              </div>
              {mode === 'admin' && (
                <div className="text-data text-[11px] text-[var(--ink-subtle)] truncate">
                  via {job.provider} {domain && `· ${domain}`}
                </div>
              )}
            </div>
          </div>

          {isOverlay && (
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={onClose}
              aria-label="Close detail panel"
              className="shrink-0 max-md:size-11 text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)] border border-transparent hover:border-[var(--border)] cursor-pointer"
            >
              <X className="size-4" />
            </Button>
          )}
        </div>

        {/* Role Title + Inline Metadata Subtitle */}
        <div className="flex flex-col gap-2.5 -mt-2">
          <h2
            id={isOverlay ? 'detail-title' : 'detail-pane-title'}
            className={`${
              isOverlay ? 'text-[24px] sm:text-[26px]' : 'text-[28px] sm:text-[34px]'
            } font-semibold leading-[1.1] tracking-[-0.034em] [text-wrap:balance] text-[var(--ink)]`}
          >
            {job.displayTitle}
          </h2>

          <div
            data-testid="detail-meta-header"
            className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[14px] text-[var(--ink-muted)]"
          >
            {(() => {
              const items: Array<{ key: string; node: React.ReactNode }> = [];
              if (job.displayLocation && job.displayLocation !== EMPTY_VALUE) {
                items.push({
                  key: 'location',
                  node: (
                    <span data-testid="detail-location" className="inline-flex items-center gap-1">
                      <MapPin className="size-3.5 text-[var(--ink-subtle)]" aria-hidden="true" />
                      <span>{job.displayLocation}</span>
                    </span>
                  ),
                });
              }

              if (workModelLabel) {
                items.push({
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
                items.push({
                  key: 'salary',
                  node: <span className="font-medium text-[var(--ink)]">{job.displaySalary}</span>,
                });
              }

              if (job.ageBadgeLabel && job.ageBadgeLabel !== EMPTY_VALUE) {
                items.push({
                  key: 'age',
                  node: (
                    <span
                      data-testid="detail-age-badge"
                      className="tabular-nums text-[12.5px] text-[var(--ink-subtle)]"
                    >
                      {job.ageBadgeLabel}
                    </span>
                  ),
                });
              }

              return items.map((item, idx) => (
                <React.Fragment key={item.key}>
                  {idx > 0 && (
                    <span className="text-[var(--border-strong)]" aria-hidden="true">
                      ·
                    </span>
                  )}
                  {item.node}
                </React.Fragment>
              ));
            })()}
          </div>
        </div>

        {/* Open Tonal Key Facts Band (Bug #8: omit undisclosed Pay and Setup tiles cleanly) */}
        <div
          data-testid="detail-summary-grid"
          className={`rounded-lg bg-[var(--surface-subtle)]/75 px-5 py-4 ${
            isOverlay
              ? 'grid grid-cols-2 gap-x-6 gap-y-3.5'
              : 'grid grid-cols-2 sm:flex sm:flex-wrap sm:items-start gap-x-9 gap-y-3.5'
          }`}
        >
          <div className="min-w-0">
            <div className="text-[12px] text-[var(--ink-subtle)]">
              {countryEntry ? countryEntry.name : 'Country fit'}
            </div>
            <div className={`text-[14.5px] font-semibold tracking-[-0.01em] mt-1 ${summaryEligTone}`}>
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
                  isInferredOnsite ? 'underline decoration-dotted underline-offset-2 cursor-help w-fit' : ''
                }`}
              >
                {workModelLabel}
              </div>
            </div>
          )}

          <div className="min-w-0">
            <div className="text-[12px] text-[var(--ink-subtle)]">
              {mode === 'admin' ? 'Source' : 'Posted'}
            </div>
            <div className="text-[14.5px] font-semibold tracking-[-0.01em] tabular-nums text-[var(--ink)] mt-1">
              {mode === 'admin'
                ? job.provider
                  ? job.provider.charAt(0).toUpperCase() + job.provider.slice(1)
                  : 'Direct'
                : job.ageBadgeLabel && job.ageBadgeLabel !== EMPTY_VALUE
                  ? job.ageBadgeLabel
                  : job.displayPostedDate || 'Recent'}
            </div>
          </div>
        </div>

        {/* Description & Requirements (Markdown-rendered, lazy-hydrated on demand) */}
        <div className="flex flex-col gap-8 text-[15.5px] text-[var(--ink)] leading-[1.72]">
          {resolvedDescription && (
            <div className="flex flex-col gap-3">
              <h3 className="font-semibold text-[18px] tracking-[-0.022em] text-[var(--ink)]">
                Job overview
              </h3>
              <div className="markdown-preview text-[var(--ink-muted)]">
                <ReactMarkdown
                  remarkPlugins={[remarkGfm]}
                  rehypePlugins={[rehypeSanitize]}
                  components={markdownComponents}
                >
                  {preserveMarkdownLineBreaks(resolvedDescription)}
                </ReactMarkdown>
              </div>
            </div>
          )}

          {resolvedRequirements && (
            <div className="flex flex-col gap-3">
              <h3 className="font-semibold text-[18px] tracking-[-0.022em] text-[var(--ink)]">
                Key requirements
              </h3>
              <div className="markdown-preview text-[var(--ink-muted)]">
                <ReactMarkdown
                  remarkPlugins={[remarkGfm]}
                  rehypePlugins={[rehypeSanitize]}
                  components={markdownComponents}
                >
                  {preserveMarkdownLineBreaks(resolvedRequirements)}
                </ReactMarkdown>
              </div>
            </div>
          )}

          {isHydrating && (
            <div className="flex flex-col gap-2.5 animate-pulse motion-reduce:animate-none" aria-busy="true">
              <div className="h-3.5 w-28 rounded bg-[var(--surface-raised)]" />
              <div className="h-3 w-full rounded bg-[var(--surface-subtle)]" />
              <div className="h-3 w-11/12 rounded bg-[var(--surface-subtle)]" />
              <div className="h-3 w-4/5 rounded bg-[var(--surface-subtle)]" />
            </div>
          )}

          {!isHydrating && !resolvedDescription && !resolvedRequirements && (
            <div className="flex flex-col items-start gap-2">
              <p className="text-small text-[var(--ink-muted)] leading-relaxed">
                {hydratedDetail?.id === job.id && hydratedDetail.failed
                  ? 'Connection dropped while loading full job details.'
                  : "The full job details aren't available here. Open the employer listing to read the complete posting."}
              </p>
              {hydratedDetail?.id === job.id && hydratedDetail.failed && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setHydratedDetail(null);
                    setDetailRetryNonce((n) => n + 1);
                  }}
                  className="-ml-2.5 text-xs cursor-pointer"
                >
                  Retry loading details
                </Button>
              )}
            </div>
          )}

          {(job.displayEligibility || applicantCountry) && (
            <section
              aria-label="Country eligibility"
              className="flex flex-col gap-2.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="font-semibold text-[18px] tracking-[-0.022em] text-[var(--ink)]">
                  Country eligibility
                </h3>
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
                <div className="flex flex-col gap-0.5">
                  {job.displayEligibility?.reason && (
                    <p className="text-caption text-[var(--ink-muted)]">
                      {job.displayEligibility.reason}
                    </p>
                  )}
                  <p className="text-caption text-[var(--ink-subtle)]">
                    Select &ldquo;Where can you work from?&rdquo; to check eligibility for your
                    country.
                  </p>
                </div>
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
                if (!elig?.evidenceExcerpt && !safeEvidenceUrl) {
                  return null;
                }
                return (
                  <details className="pt-1 text-[13px]">
                    <summary className="cursor-pointer select-none max-md:min-h-11 max-md:flex max-md:items-center font-medium text-[var(--ink-muted)] hover:text-[var(--ink)]">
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

          {/* Application Stage Selector (Apple segmented control, zero top divider) */}
          {onChangeStage && (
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
                  const active = isSaved && (savedStage || 'saved') === stage;
                  return (
                    <button
                      key={stage}
                      type="button"
                      onClick={() => onChangeStage(job, stage)}
                      aria-pressed={active}
                      className={`h-8.5 max-md:h-10 max-md:min-w-11 px-3.5 rounded-lg text-[13px] transition-[background-color,color,box-shadow,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer select-none ${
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

          {/* Verification & Provenance Trace (Prompt Kit Steps) (Admin only) */}
          {mode === 'admin' && (
            <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg)] p-3 space-y-2">
              <Steps defaultOpen={true}>
                <StepsTrigger leftIcon={<ShieldCheck className="size-3.5 text-[var(--neon-text)]" />}>
                  <span className="font-semibold text-xs text-[var(--ink)]">
                    5-Stage Verification Pipeline
                  </span>
                </StepsTrigger>
                <StepsContent>
                  <StepsItem>
                    <span className="font-semibold text-[var(--ink)]">1. Discovery:</span> Indexed
                    directly from employer career portal on{' '}
                    <span className="font-mono text-[11px] text-[var(--ink)]">{job.provider}</span>.
                  </StepsItem>
                  <StepsItem>
                    <span className="font-semibold text-[var(--ink)]">2. Fetch:</span> Requisition
                    fetched from{' '}
                    <Source href={job.apply_url || job.source_url}>
                      <SourceTrigger
                        label={extractDomain(job.apply_url || job.source_url)}
                        showFavicon={true}
                      />
                      <SourceContent
                        title={job.displayTitle}
                        description={`Direct job requisition hosted by ${job.displayCompany}. Verified direct to employer.`}
                        evidenceSnippet={job.work_model_evidence || undefined}
                      />
                    </Source>
                  </StepsItem>
                  <StepsItem>
                    <span className="font-semibold text-[var(--ink)]">3. Extraction:</span>{' '}
                    {job.work_model_source
                      ? `Derived from ${job.work_model_source}`
                      : 'Structured JSON-LD schema (ADR 0002)'}
                    {job.raw_location && job.raw_location !== job.location && (
                      <span className="block mt-1 text-caption text-[var(--ink-muted)]">
                        Raw location:{' '}
                        <span className="text-data text-[11px]">{job.raw_location}</span>
                      </span>
                    )}
                  </StepsItem>
                  <StepsItem>
                    <span className="font-semibold text-[var(--ink)]">4. Remote Policy:</span>{' '}
                    {job.work_model_evidence ? (
                      <span className="font-mono text-[11px] italic text-[var(--ink)]">
                        &ldquo;{job.work_model_evidence}&rdquo;
                      </span>
                    ) : (
                      <span>Policy specified by employer requisition.</span>
                    )}
                  </StepsItem>
                  <StepsItem>
                    <span className="font-semibold text-[var(--ink)]">5. Normalization:</span>{' '}
                    {job.displaySalary && job.displaySalary !== '—' ? (
                      <span>
                        Compensation normalized to{' '}
                        <strong className="font-mono text-[11px] text-[var(--ink)]">
                          {job.displaySalary}
                        </strong>{' '}
                        (ADR 0003).
                      </span>
                    ) : (
                      <span>
                        No salary range published in posting. Missing field preserved as null (ADR
                        0001).
                      </span>
                    )}
                  </StepsItem>
                </StepsContent>
              </Steps>
            </div>
          )}

          {/* Timestamp & Report Link (zero divider line) */}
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
            <div className="flex flex-wrap items-center gap-3">
              {(() => {
                const reportHref = buildReportProblemUrl(job);
                const isHttpsReport = reportHref?.startsWith('https://');
                return reportHref ? (
                  <a
                    href={reportHref}
                    {...(isHttpsReport ? { target: '_blank', rel: 'noopener noreferrer' } : {})}
                    onClick={() => {
                      void submitJobReport({
                        jobId: job.id,
                        reason: 'other',
                        details: `Reported via listing detail (${job.displayCompany} - ${job.displayTitle})`,
                      });
                    }}
                    data-testid="report-problem-link"
                    className="py-1 max-md:min-h-11 max-md:inline-flex max-md:items-center text-xs underline underline-offset-2 text-[var(--ink-muted)] hover:text-[var(--ink)] transition-colors"
                  >
                    Report a problem with this listing
                  </a>
                ) : null;
              })()}
              {mode === 'admin' && (
                <span className="text-data text-[11px] uppercase">{job.data_source}</span>
              )}
            </div>
          </div>
        </div>
        </div>
      </div>

      {/* Pinned Bottom Action Footer (Translucent Apple Glass Layer, soft ambient separation) */}
      <div
        className={`shrink-0 bg-[var(--surface)]/85 backdrop-blur-md supports-[backdrop-filter]:bg-[var(--surface)]/80 shadow-[0_-12px_32px_-16px_rgba(14,16,14,0.12)] dark:shadow-[0_-12px_32px_-16px_rgba(0,0,0,0.5)] ${
          isOverlay ? 'px-6 sm:px-7 py-4' : 'px-8 lg:px-12 py-4'
        }`}
      >
        <div
          className={
            isOverlay
              ? 'flex flex-col gap-2.5'
              : 'max-w-[660px] mx-auto w-full flex flex-wrap items-center gap-2.5'
          }
        >
          <div className={isOverlay ? 'flex items-center gap-2' : 'flex items-center gap-2 shrink-0'}>
            <Button
              onClick={handlePrimaryApply}
              disabled={waitForApplyHydration}
              className={`pressable group ${
                isOverlay ? 'flex-1 h-11' : 'h-10 px-5 shrink-0'
              } rounded-md font-semibold text-[14px] tracking-[-0.012em] transition-[opacity,transform] duration-140 ease-out hover:opacity-95 cursor-pointer disabled:opacity-65 disabled:cursor-wait`}
              style={{ backgroundColor: 'var(--accent)', color: 'var(--accent-foreground)' }}
            >
              {waitForApplyHydration ? (
                <span>Loading apply details...</span>
              ) : applyAction.kind === 'email' ? (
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

            {!waitForApplyHydration && applyAction.kind === 'email' && (
              <Button
                variant="outline"
                onClick={handleCopyEmail}
                className={`pressable ${
                  isOverlay ? 'h-11' : 'h-10'
                } px-3.5 rounded-md border border-[var(--border)] bg-transparent hover:border-[var(--border-strong)] hover:bg-[var(--surface-hover)] text-[var(--ink)] text-[13.5px] font-medium transition-[background-color,border-color,transform] duration-140 ease-out cursor-pointer shrink-0`}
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
          </div>

          <div className={isOverlay ? 'flex items-center gap-2' : 'flex items-center gap-2 ml-auto'}>
            {onToggleSave && (
              <Button
                variant="outline"
                onClick={() => onToggleSave(job)}
                aria-pressed={isSaved}
                aria-label={isSaved ? 'Remove from shortlist' : 'Save to shortlist'}
                title={isSaved ? 'Remove from shortlist (s)' : 'Save to shortlist (s)'}
                className={`pressable ${
                  isOverlay ? 'flex-1 h-10 max-md:h-11' : 'h-10'
                } px-4 rounded-md border text-[13.5px] font-medium transition-[background-color,border-color,color,transform] duration-140 ease-out cursor-pointer ${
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
            )}

            <Button
              variant="outline"
              onClick={handleCopyLink}
              className="pressable h-10 max-md:h-11 w-10 max-md:w-11 shrink-0 rounded-md border-[var(--border)] bg-transparent hover:border-[var(--border-strong)] hover:bg-[var(--surface-hover)] text-[var(--ink)] transition-[background-color,border-color,transform] duration-140 ease-out cursor-pointer"
              title="Copy shareable job link"
              aria-label="Copy shareable job link"
            >
              {copied ? (
                <Check className="size-4 text-[var(--neon-text)]" />
              ) : (
                <Copy className="size-4 text-[var(--ink-muted)]" />
              )}
            </Button>
          </div>
        </div>
      </div>
    </>
  );

  if (!isOverlay) {
    return (
      <aside
        data-testid="detail-pane"
        aria-label="Selected job details"
        className="h-full w-full flex flex-col bg-[var(--surface)] text-[var(--ink)] min-h-0 overflow-hidden"
      >
        {innerContent}
      </aside>
    );
  }

  return (
    <div
      className="detail-sheet-backdrop fixed inset-0 z-50 flex justify-end max-md:items-end max-md:justify-center backdrop-blur-[2px]"
      style={{ backgroundColor: 'rgba(0, 0, 0, 0.54)' }}
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-labelledby="detail-title"
    >
      <div
        ref={sheetRef}
        className="detail-sheet w-full max-w-[500px] h-full md:rounded-none max-md:max-w-none max-md:h-[90dvh] max-md:rounded-t-2xl max-md:border-l-0 max-md:border-t overflow-hidden flex flex-col bg-[var(--surface)] border-l border-[var(--border)] text-[var(--ink)] focus:outline-none shadow-2xl"
        onClick={(e) => e.stopPropagation()}
        tabIndex={-1}
      >
        {innerContent}
      </div>
    </div>
  );
};
