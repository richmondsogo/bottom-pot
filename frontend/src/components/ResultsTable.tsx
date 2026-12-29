import React from 'react';
import type { NormalizedJob, SortField } from '../types';
import { isVisited } from '../lib/visited';
import { buildObjectiveScopeLabel } from '../lib/eligibility';
import { formatSalaryParts, formatWorkModelLabel, normalizeWorkModelKind } from '../lib/normalize';
import { CompanyMark } from './CompanyMark';
import { STAGE_LABELS, findSavedJobEntry, type SavedJobEntry } from '../lib/savedJobs';
import { matchesJobIdentity } from '../lib/identity';
import { ArrowUp, ArrowDown, ArrowUpDown, ArrowUpRight } from 'lucide-react';

interface ResultsTableProps {
  jobs: NormalizedJob[];
  sortField: SortField;
  sortAsc: boolean;
  onSort: (field: SortField) => void;
  selectedJobId: string | null;
  onSelectJob: (job: NormalizedJob) => void;
  activeRowIndex: number;
  savedJobsMap?: Record<string, SavedJobEntry>;
  mode?: 'user' | 'admin';
  splitPane?: boolean;
}

const INFERRED_ONSITE_TOOLTIP =
  'Listed with an office location. Check listing for hybrid or remote flexibility.';

function isInferredOnsiteJob(job: NormalizedJob): boolean {
  return Boolean(
    (job.work_model_inferred || job.work_model_source === 'location_inferred') &&
      normalizeWorkModelKind(job.work_model) === 'in_person'
  );
}

function renderWorkModelTag(model: string | null | undefined, inferred = false) {
  const kind = normalizeWorkModelKind(model);
  const label = formatWorkModelLabel(model);
  if (!kind || !label) {
    return null;
  }

  if (kind === 'remote') {
    return (
      <span className="inline-flex items-center px-2 py-0.5 rounded-md text-[12px] font-medium border border-[var(--tag-remote-border)] bg-[var(--tag-remote-bg)] text-[var(--tag-remote-text)]">
        {label}
      </span>
    );
  }
  if (kind === 'hybrid') {
    return (
      <span className="inline-flex items-center px-2 py-0.5 rounded-md text-[12px] font-medium border border-[var(--tag-hybrid-border)] bg-[var(--tag-hybrid-bg)] text-[var(--tag-hybrid-text)]">
        {label}
      </span>
    );
  }
  return (
    <span
      title={inferred ? INFERRED_ONSITE_TOOLTIP : undefined}
      className={`inline-flex items-center px-2 py-0.5 rounded-md text-[12px] font-medium border border-[var(--tag-inperson-border)] bg-[var(--tag-inperson-bg)] text-[var(--tag-inperson-text)] ${
        inferred ? 'underline decoration-dotted underline-offset-2 cursor-help' : ''
      }`}
    >
      {label}
    </span>
  );
}

function getEligibilityLine(job: NormalizedJob): {
  text: string;
  toneClass: string;
  tooltip: string | null;
} | null {
  const elig = job.displayEligibility;
  if (!elig) {
    const objective = buildObjectiveScopeLabel(job.eligibility, job.work_model, job.location);
    if (!objective) return null;
    return {
      text: objective,
      toneClass: 'text-[var(--elig-unknown-text)]',
      tooltip: null,
    };
  }

  if (elig.status === 'restricted') {
    const text =
      elig.scopeLabel && !elig.scopeLabel.toLowerCase().includes('not eligible')
        ? `Restricted · ${elig.scopeLabel}`
        : elig.statusLabel || 'Restricted';
    return {
      text,
      toneClass: 'text-[var(--elig-restricted-text)] font-medium',
      tooltip: elig.reason || elig.statusLabel,
    };
  }

  if (elig.status === 'likely_restricted') {
    const scope = (elig.scopeLabel || '').trim();
    const isGeneric =
      !scope ||
      scope.toLowerCase() === 'check listing' ||
      scope.toLowerCase() === 'eligibility unverified' ||
      scope.toLowerCase() === (job.displayLocation || '').trim().toLowerCase();
    return {
      text: isGeneric ? 'Likely restricted' : `Likely restricted · ${scope}`,
      toneClass: 'text-[var(--elig-likely-restricted-text)] font-medium',
      tooltip: elig.reason || elig.statusLabel,
    };
  }

  if (elig.status === 'likely_open') {
    const scope = (elig.scopeLabel || '').trim();
    const isGeneric =
      !scope ||
      scope.toLowerCase() === 'check listing' ||
      scope.toLowerCase() === 'eligibility unverified';
    return {
      text: isGeneric ? 'Likely open' : `Likely open · ${scope}`,
      toneClass: 'text-[var(--elig-likely-open-text)] font-medium',
      tooltip: elig.reason || elig.statusLabel,
    };
  }

  if (elig.status === 'eligible') {
    const stripped =
      elig.combinedLabel?.replace(/^(Remote|Hybrid|Onsite|On-site)\s*·\s*/i, '') ||
      elig.scopeLabel ||
      elig.statusLabel ||
      '';
    if (!stripped) return null;
    return {
      text: stripped,
      toneClass: 'text-[var(--elig-eligible-text)] font-medium',
      tooltip: elig.reason || elig.statusLabel,
    };
  }

  const fallbackRaw = (elig.scopeLabel || '').trim();
  const fallbackLower = fallbackRaw.toLowerCase();
  const wmLower = (job.displayWorkModel || '').trim().toLowerCase();
  const isBareWorkModel =
    fallbackLower === 'remote' ||
    fallbackLower === 'hybrid' ||
    fallbackLower === 'on-site' ||
    fallbackLower === 'onsite' ||
    fallbackLower === 'in-person' ||
    (wmLower !== '' && fallbackLower === wmLower);

  const fallback = isBareWorkModel
    ? elig.applicantCountryCode
      ? 'Check listing'
      : null
    : fallbackRaw || elig.statusLabel || 'Check listing';
  if (!fallback) return null;
  return {
    text: fallback,
    toneClass: 'text-[var(--elig-unknown-text)]',
    tooltip: elig.reason || elig.statusLabel || null,
  };
}

interface ResultRowProps {
  job: NormalizedJob;
  visited: boolean;
  isSelected: boolean;
  savedEntry: SavedJobEntry | null;
  isKeyboardActive: boolean;
  showSalary: boolean;
  mode: 'user' | 'admin';
  onSelectJob: (job: NormalizedJob) => void;
}

const ResultRow = React.memo<ResultRowProps>(
  ({ job, visited, isSelected, savedEntry, isKeyboardActive, showSalary, mode, onSelectJob }) => {
    const workModelTag = renderWorkModelTag(job.work_model, isInferredOnsiteJob(job));
    const eligibilityLine = getEligibilityLine(job);
    const salaryParts = formatSalaryParts(job.salary);
    const verifiedDate =
      job.last_verified_at && !Number.isNaN(Date.parse(job.last_verified_at))
        ? new Date(job.last_verified_at).toLocaleDateString('en-US', {
            month: 'short',
            day: 'numeric',
            year: 'numeric',
          })
        : null;
    const ageTooltip = verifiedDate
      ? `Posted ${job.postingDateFull || job.displayPostedDate} · Last checked ${verifiedDate}`
      : `Posted ${job.postingDateFull || job.displayPostedDate}`;

    return (
      <tr
        data-freshness-tier={job.freshnessTier}
        className={`job-row bp-row-virtual group cursor-pointer transition-[background-color,box-shadow] duration-120 ease-out active:bg-[var(--surface-raised)] hover:shadow-[inset_2px_0_0_0_var(--accent)] focus-visible:outline-2 focus-visible:outline-[var(--accent)] focus-visible:outline-offset-[-2px] ${
          isSelected
            ? 'bg-[var(--surface-selected)] shadow-[inset_2px_0_0_0_var(--accent)]'
            : 'hover:bg-[var(--surface-hover)]/70'
        } ${
          isKeyboardActive
            ? 'keyboard-active shadow-[inset_2px_0_0_0_var(--accent)] outline-2 outline-[var(--accent)] outline-offset-[-2px]'
            : ''
        }`}
        onClick={() => onSelectJob(job)}
        tabIndex={0}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            onSelectJob(job);
          }
        }}
      >
        {/* Role Column */}
        <td className="py-3.5 px-3.5 align-middle">
          <div className="flex items-center gap-1.5 min-w-0">
            <span
              className={`line-clamp-2 text-sm font-medium leading-snug transition-colors ${
                visited ? 'title-visited' : 'text-[var(--ink)]'
              }`}
              title={job.title}
            >
              {job.displayTitle}
            </span>
            {savedEntry && (
              <span className="inline-flex items-center px-1.5 py-0.5 rounded-sm text-[11px] font-medium border border-[var(--border-strong)] bg-[var(--surface-subtle)] text-[var(--ink)] shrink-0">
                {STAGE_LABELS[savedEntry.stage]}
              </span>
            )}
            <ArrowUpRight
              className="external-arrow size-3.5 text-[var(--ink-muted)] opacity-0 group-hover:opacity-100 group-focus-within:opacity-100 shrink-0"
              aria-hidden="true"
            />
          </div>
        </td>

        {/* Company Column */}
        <td className="py-3.5 px-3.5 align-middle">
          <div className="flex items-center gap-2.5 min-w-0">
            <CompanyMark
              company={job.company}
              logoUrl={job.company_logo_url}
              companyDomain={job.company_domain}
              size="md"
            />

            <div className="min-w-0 flex-1">
              <div
                className={`font-medium text-sm text-[var(--ink)] leading-snug line-clamp-2 break-words ${
                  job.companyIsModified ? 'underline decoration-dotted decoration-[var(--ink-subtle)] underline-offset-2 cursor-help' : ''
                }`}
                title={job.companyIsModified ? `Listed as: ${job.rawCompany}` : job.company}
              >
                {job.displayCompany}
              </div>
              {mode === 'admin' && (
                <div
                  className="font-mono text-xs text-[var(--ink-subtle)] lowercase truncate"
                  title={`Source: ${job.provider}`}
                >
                  {job.provider || 'ats'}
                </div>
              )}
            </div>
          </div>
        </td>

        {/* Location Column */}
        <td className="py-3.5 px-3.5 text-sm text-[var(--ink-muted)] truncate align-middle">
          <span className="truncate block" title={job.location || undefined}>
            {job.displayLocation === '—' ? '' : job.displayLocation}
          </span>
        </td>

        {/* Salary Column */}
        {showSalary && (
          <td data-testid="salary-cell" className="py-4 px-3.5 align-middle">
            {salaryParts ? (
              salaryParts.period ? (
                <div className="flex flex-col min-w-0" title={salaryParts.full}>
                  <span className="text-[13.5px] font-medium tabular-nums text-[var(--ink)] leading-snug break-words">
                    {salaryParts.range}
                  </span>
                  <span className="text-[11.5px] tabular-nums text-[var(--ink-subtle)] leading-tight">
                    {salaryParts.period}
                  </span>
                </div>
              ) : (
                <span
                  className="text-[13.5px] font-medium tabular-nums text-[var(--ink)] leading-snug line-clamp-2 break-words block"
                  title={salaryParts.full}
                >
                  {salaryParts.range}
                </span>
              )
            ) : null}
          </td>
        )}

        {/* Work & eligibility Column */}
        <td className="py-3.5 px-3.5 text-sm align-middle">
          <div className="flex flex-col items-start gap-1 min-w-0">
            {workModelTag}
            {eligibilityLine && (
              <span
                className={`text-xs leading-tight line-clamp-1 ${
                  eligibilityLine.tooltip ? 'cursor-help ' : ''
                }${eligibilityLine.toneClass}`}
                title={eligibilityLine.tooltip || undefined}
              >
                {eligibilityLine.text}
              </span>
            )}
          </div>
        </td>

        {/* Posted Date & Age Column */}
        <td className="py-4 px-3.5 text-left text-sm text-[var(--ink-muted)] whitespace-nowrap align-middle">
          <span
            data-testid="job-age-badge"
            data-freshness-tier={job.freshnessTier}
            title={ageTooltip}
            className="inline-flex items-center rounded-sm tabular-nums text-[12.5px] font-normal cursor-help"
            style={
              job.freshnessTier === 'evergreen'
                ? {
                    color: 'var(--neon-text)',
                  }
                : job.freshnessTier === 'stale'
                  ? {
                      color: 'var(--ink-subtle)',
                    }
                  : {
                      color: 'var(--ink-muted)',
                    }
            }
          >
            {job.ageBadgeLabel}
          </span>
        </td>
      </tr>
    );
  }
);

ResultRow.displayName = 'ResultRow';

function renderInlineWorkModel(model: string | null | undefined, inferred = false) {
  const kind = normalizeWorkModelKind(model);
  const label = formatWorkModelLabel(model);
  if (!kind || !label) {
    return null;
  }
  if (kind === 'remote') {
    return <span className="text-[12.5px] font-medium text-[var(--neon-text)]">{label}</span>;
  }
  if (kind === 'hybrid') {
    return <span className="text-[12.5px] font-medium text-[var(--ink)]">{label}</span>;
  }
  return (
    <span
      title={inferred ? INFERRED_ONSITE_TOOLTIP : undefined}
      className={`text-[12.5px] text-[var(--ink-muted)] ${
        inferred ? 'underline decoration-dotted decoration-[var(--ink-subtle)] underline-offset-2 cursor-help' : ''
      }`}
    >
      {label}
    </span>
  );
}

const MasterListItem = React.memo<Omit<ResultRowProps, 'showSalary'>>(
  ({ job, visited, isSelected, savedEntry, isKeyboardActive, mode, onSelectJob }) => {
    const eligibilityLine = getEligibilityLine(job);
    const salaryParts = formatSalaryParts(job.salary);
    const wmNorm = (job.displayWorkModel || '').trim().toLowerCase();
    const locNorm = (job.displayLocation || '').trim().toLowerCase();
    const hasLocation = Boolean(
      job.displayLocation &&
        job.displayLocation !== '—' &&
        locNorm !== wmNorm
    );
    const showEligibilityLine = Boolean(
      eligibilityLine &&
        !(
          !job.displayEligibility?.applicantCountryCode &&
          eligibilityLine.text.trim().toLowerCase() === locNorm
        ) &&
        !(
          wmNorm !== '' &&
          eligibilityLine.text.trim().toLowerCase() === wmNorm
        )
    );
    const ageTooltip =
      job.last_verified_at && !Number.isNaN(Date.parse(job.last_verified_at))
        ? `Posted ${job.postingDateFull || job.displayPostedDate} · Last checked ${new Date(
            job.last_verified_at
          ).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })}`
        : `Posted ${job.postingDateFull || job.displayPostedDate}`;

    return (
      <div
        role="listitem"
        data-testid="master-job-item"
        data-freshness-tier={job.freshnessTier}
        onClick={() => onSelectJob(job)}
        tabIndex={0}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            onSelectJob(job);
          }
        }}
        className={`job-row bp-row-virtual group rounded-lg px-4 py-3.5 flex flex-col gap-1.5 cursor-pointer select-none transition-[background-color,box-shadow,transform] duration-140 ease-out active:scale-[0.992] motion-reduce:transform-none focus-visible:outline-2 focus-visible:outline-[var(--accent)] focus-visible:outline-offset-[-2px] ${
          isSelected
            ? 'bg-[var(--surface)] shadow-[0_1px_3px_rgba(14,16,14,0.08),0_1px_2px_rgba(14,16,14,0.04)] dark:bg-[var(--surface-raised)] dark:shadow-[0_1px_3px_rgba(0,0,0,0.45)]'
            : 'hover:bg-[var(--surface)]/70 dark:hover:bg-[var(--surface-hover)]'
        } ${
          isKeyboardActive
            ? 'keyboard-active outline-2 outline-[var(--accent)] outline-offset-[-2px]'
            : ''
        }`}
      >
        {/* Row 1: Company mark + name + age */}
        <div className="flex items-center justify-between gap-2 min-w-0">
          <div className="flex items-center gap-2 min-w-0">
            <CompanyMark
              company={job.company}
              logoUrl={job.company_logo_url}
              companyDomain={job.company_domain}
              size="sm"
            />
            <span
              className={`text-[13px] font-medium text-[var(--ink-muted)] truncate ${
                job.companyIsModified
                  ? 'underline decoration-dotted decoration-[var(--ink-subtle)] underline-offset-2'
                  : ''
              }`}
              title={job.companyIsModified ? `Listed as: ${job.rawCompany}` : job.company}
            >
              {job.displayCompany}
            </span>
            {savedEntry && (
              <span className="inline-flex items-center px-1.5 py-0.5 rounded-md text-[11px] font-medium bg-[var(--surface-subtle)] text-[var(--ink)] shrink-0">
                {STAGE_LABELS[savedEntry.stage]}
              </span>
            )}
            {mode === 'admin' && (
              <span
                className="font-mono text-[11px] text-[var(--ink-subtle)] lowercase truncate"
                title={`Source: ${job.provider}`}
              >
                {job.provider || 'ats'}
              </span>
            )}
          </div>
          <span
            data-testid="job-age-badge"
            data-freshness-tier={job.freshnessTier}
            title={ageTooltip}
            className="text-[12px] tabular-nums text-[var(--ink-subtle)] shrink-0"
          >
            {job.ageBadgeLabel}
          </span>
        </div>

        {/* Row 2: Role title */}
        <div
          className={`text-[15.5px] font-semibold tracking-[-0.02em] leading-[1.3] line-clamp-2 ${
            visited ? 'title-visited' : 'text-[var(--ink)]'
          }`}
          title={job.title}
        >
          {job.displayTitle}
        </div>

        {/* Row 3: Scannable inline facts (Work model · Location · Salary) */}
        <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[13px] text-[var(--ink-muted)] leading-snug">
          {renderInlineWorkModel(job.work_model, isInferredOnsiteJob(job))}
          {hasLocation && (
            <>
              {normalizeWorkModelKind(job.work_model) && (
                <span className="text-[var(--border-strong)]" aria-hidden="true">
                  ·
                </span>
              )}
              <span className="truncate max-w-[240px]" title={job.location || undefined}>
                {job.displayLocation}
              </span>
            </>
          )}
          {salaryParts && (
            <>
              <span className="text-[var(--border-strong)]" aria-hidden="true">
                ·
              </span>
              <span
                data-testid="salary-cell"
                className="text-[13px] font-medium tabular-nums text-[var(--ink)]"
                title={salaryParts.full}
              >
                {salaryParts.range}
                {salaryParts.period ? ` ${salaryParts.period}` : ''}
              </span>
            </>
          )}
        </div>

        {/* Row 4 (optional): Eligibility line */}
        {showEligibilityLine && eligibilityLine && (
          <div
            className={`text-[12px] leading-tight truncate ${
              eligibilityLine.tooltip ? 'cursor-help ' : ''
            }${eligibilityLine.toneClass}`}
            title={eligibilityLine.tooltip || undefined}
          >
            {eligibilityLine.text}
          </div>
        )}
      </div>
    );
  }
);

MasterListItem.displayName = 'MasterListItem';

export const ResultsTable: React.FC<ResultsTableProps> = ({
  jobs,
  sortField,
  sortAsc,
  onSort,
  selectedJobId,
  onSelectJob,
  activeRowIndex,
  savedJobsMap,
  mode = 'user',
  splitPane = false,
}) => {
  const showSalary = jobs.some((j) => j.displaySalary && j.displaySalary !== '—');
  const showOlderDivider = sortField === null;
  const firstStaleIndex = showOlderDivider
    ? jobs.findIndex((j) => j.freshnessTier === 'stale')
    : -1;
  const staleCount =
    showOlderDivider && firstStaleIndex !== -1
      ? jobs.filter((j) => j.freshnessTier === 'stale').length
      : 0;

  const getSortIndicator = (field: SortField) => {
    if (sortField !== field) {
      return <ArrowUpDown className="size-3 opacity-30 ml-1 inline shrink-0" aria-hidden="true" />;
    }
    return sortAsc ? (
      <ArrowUp className="size-3 text-[var(--neon-text)] ml-1 inline shrink-0" aria-hidden="true" />
    ) : (
      <ArrowDown className="size-3 text-[var(--neon-text)] ml-1 inline shrink-0" aria-hidden="true" />
    );
  };

  const getAriaSort = (field: SortField): 'ascending' | 'descending' | 'none' => {
    if (sortField !== field) return 'none';
    return sortAsc ? 'ascending' : 'descending';
  };

  if (splitPane) {
    const sortOptions: Array<{ field: SortField; label: string }> = [
      { field: null, label: 'Relevant' },
      { field: 'date', label: 'Newest' },
      ...(showSalary ? [{ field: 'salary' as SortField, label: 'Salary' }] : []),
      { field: 'company', label: 'Company' },
    ];

    return (
      <div className="w-full pb-4">
        <select
          id="sort-select"
          name="sortField"
          value={sortField || 'default'}
          onChange={(e) => {
            const val = e.target.value;
            onSort(val === 'default' ? null : (val as SortField));
          }}
          aria-label="Sort job results"
          className="sr-only"
        >
          <option value="default">Default order</option>
          <option value="date">Date posted</option>
          <option value="title">Role title</option>
          <option value="company">Company</option>
          <option value="salary">Salary</option>
        </select>

        {/* Quiet Apple-style translucent sort bar (zero divider line) */}
        <div className="sticky top-0 z-10 flex items-center justify-between gap-2 px-4 pt-3.5 pb-2 bg-[var(--surface-subtle)]/90 backdrop-blur-md supports-[backdrop-filter]:bg-[var(--surface-subtle)]/80">
          <span className="text-[12px] font-medium text-[var(--ink-subtle)] select-none">Sort</span>
          <div className="inline-flex items-center gap-0.5 p-0.5 rounded-lg bg-[var(--surface-raised)]/75 dark:bg-[var(--surface)]/70" role="group" aria-label="Sort roles">
            {sortOptions.map((opt) => {
              const isActive = sortField === opt.field;
              return (
                <button
                  key={opt.label}
                  type="button"
                  onClick={() => onSort(opt.field)}
                  aria-pressed={isActive}
                  className={`h-7 px-2.5 rounded-md text-[12px] inline-flex items-center gap-1 cursor-pointer select-none transition-[background-color,color,box-shadow,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none ${
                    isActive
                      ? 'bg-[var(--surface)] text-[var(--ink)] font-medium shadow-[0_1px_2px_rgba(14,16,14,0.08)] dark:bg-[var(--surface-raised)]'
                      : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                  }`}
                >
                  <span>{opt.label}</span>
                  {isActive && opt.field !== null && (
                    sortAsc ? (
                      <ArrowUp className="size-3 text-[var(--ink-muted)]" aria-hidden="true" />
                    ) : (
                      <ArrowDown className="size-3 text-[var(--ink-muted)]" aria-hidden="true" />
                    )
                  )}
                </button>
              );
            })}
          </div>
        </div>

        {/* Breathable tactile Master-Detail job list */}
        <div className="px-3 pt-1 pb-2 flex flex-col gap-1.5" role="list" aria-label="Job search results">
          {jobs.map((job, index) => {
            const visited = isVisited(job.apply_url || job.id);
            const isSelected = selectedJobId ? matchesJobIdentity(job, selectedJobId) : false;
            const savedEntry = savedJobsMap ? findSavedJobEntry(job, savedJobsMap) : null;
            const isKeyboardActive = activeRowIndex === index;

            return (
              <React.Fragment key={job.id}>
                {index === firstStaleIndex && staleCount > 0 && (
                  <div
                    data-testid="older-postings-divider"
                    role="separator"
                    className="older-postings-divider mx-1 my-2 px-2.5 py-1.5 rounded-lg text-[11.5px] font-medium text-[var(--ink-subtle)] bg-[var(--surface-subtle)]"
                  >
                    Older postings ({staleCount}) · Posted over 90 days ago
                  </div>
                )}
                <MasterListItem
                  job={job}
                  visited={visited}
                  isSelected={isSelected}
                  savedEntry={savedEntry}
                  isKeyboardActive={isKeyboardActive}
                  mode={mode}
                  onSelectJob={onSelectJob}
                />
              </React.Fragment>
            );
          })}
        </div>
      </div>
    );
  }

  return (
    <div className={`w-full ${splitPane ? 'pb-4' : 'pb-20'} overflow-x-auto`}>
      {/* Hidden accessible sort select for assistive tech */}
      <select
        id="sort-select"
        name="sortField"
        value={sortField || 'default'}
        onChange={(e) => {
          const val = e.target.value;
          onSort(val === 'default' ? null : (val as SortField));
        }}
        aria-label="Sort job results"
        className="sr-only"
      >
        <option value="default">Default order</option>
        <option value="date">Date posted</option>
        <option value="title">Role title</option>
        <option value="company">Company</option>
        <option value="salary">Salary</option>
      </select>

      {/* Semantic fixed-layout table with rigorous column alignment */}
      <table
        className="results-table w-full border-collapse"
        style={{ tableLayout: 'fixed' }}
        aria-label="Job search results"
      >
        <colgroup>
          <col style={{ width: 'auto', minWidth: splitPane ? '200px' : '220px' }} />
          <col style={{ width: splitPane ? '160px' : '195px' }} />
          <col style={{ width: splitPane ? '140px' : '165px' }} />
          {showSalary && <col style={{ width: splitPane ? '155px' : '195px' }} />}
          <col style={{ width: splitPane ? '170px' : '195px' }} />
          <col style={{ width: splitPane ? '80px' : '90px' }} />
        </colgroup>

        <thead className="sticky top-0 z-10 bg-[var(--bg)]">
          <tr className="border-b border-[var(--border)] text-left text-[12.5px] font-medium text-[var(--ink-subtle)]">
            <th
              scope="col"
              className="p-0 font-medium"
              aria-sort={getAriaSort('title')}
            >
              <button
                type="button"
                onClick={() => onSort('title')}
                className="flex w-full h-11 items-center px-3.5 cursor-pointer select-none whitespace-nowrap text-left hover:text-[var(--ink)] transition-colors duration-140 ease-out focus-visible:outline-2 focus-visible:outline-[var(--accent)] focus-visible:outline-offset-[-2px]"
              >
                <span>Role</span>
                {getSortIndicator('title')}
              </button>
            </th>

            <th
              scope="col"
              className="p-0 font-medium"
              aria-sort={getAriaSort('company')}
            >
              <button
                type="button"
                onClick={() => onSort('company')}
                className="flex w-full h-11 items-center px-3.5 cursor-pointer select-none whitespace-nowrap text-left hover:text-[var(--ink)] transition-colors duration-140 ease-out focus-visible:outline-2 focus-visible:outline-[var(--accent)] focus-visible:outline-offset-[-2px]"
              >
                <span>Company</span>
                {getSortIndicator('company')}
              </button>
            </th>

            <th scope="col" className="py-3.5 px-3.5 font-medium select-none">
              <span>Location</span>
            </th>

            {showSalary && (
              <th
                scope="col"
                className="p-0 font-medium"
                aria-sort={getAriaSort('salary')}
              >
                <button
                  type="button"
                  onClick={() => onSort('salary')}
                  className="flex w-full h-11 items-center px-3.5 cursor-pointer select-none whitespace-nowrap text-left hover:text-[var(--ink)] transition-colors duration-140 ease-out focus-visible:outline-2 focus-visible:outline-[var(--accent)] focus-visible:outline-offset-[-2px]"
                >
                  <span>Salary</span>
                  {getSortIndicator('salary')}
                </button>
              </th>
            )}

            <th scope="col" className="py-3.5 px-3.5 font-medium select-none">
              <span>Work arrangement &amp; eligibility</span>
            </th>

            <th
              scope="col"
              className="p-0 font-medium"
              aria-sort={getAriaSort('date')}
            >
              <button
                type="button"
                onClick={() => onSort('date')}
                className="flex w-full h-11 items-center px-3.5 cursor-pointer select-none whitespace-nowrap text-left hover:text-[var(--ink)] transition-colors duration-140 ease-out focus-visible:outline-2 focus-visible:outline-[var(--accent)] focus-visible:outline-offset-[-2px]"
              >
                <span>Posted</span>
                {getSortIndicator('date')}
              </button>
            </th>
          </tr>
        </thead>

        <tbody>
          {jobs.map((job, index) => {
            const visited = isVisited(job.apply_url || job.id);
            const isSelected = selectedJobId ? matchesJobIdentity(job, selectedJobId) : false;
            const savedEntry = savedJobsMap ? findSavedJobEntry(job, savedJobsMap) : null;
            const isKeyboardActive = activeRowIndex === index;

            return (
              <React.Fragment key={job.id}>
                {index === firstStaleIndex && staleCount > 0 && (
                  <tr
                    data-testid="older-postings-divider"
                    className="older-postings-divider bg-[var(--surface-subtle)] border-b border-[var(--border)]"
                  >
                    <td
                      colSpan={showSalary ? 6 : 5}
                      className="py-2 px-3.5 text-[11px] font-medium text-[var(--ink-muted)] uppercase tracking-wider"
                    >
                      Older postings ({staleCount}) · Posted over 90 days ago
                    </td>
                  </tr>
                )}
                <ResultRow
                  job={job}
                  visited={visited}
                  isSelected={isSelected}
                  savedEntry={savedEntry}
                  isKeyboardActive={isKeyboardActive}
                  showSalary={showSalary}
                  mode={mode}
                  onSelectJob={onSelectJob}
                />
              </React.Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
};
