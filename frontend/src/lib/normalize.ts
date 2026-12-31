import type { EligibilityDisplay, JobEligibility, JobListing, JobSalary, NormalizedJob } from '../types';
import { getCountryByCode, normalizeCountryCode } from './countries';
import {
  buildCombinedWorkEligibilityLabel,
  buildObjectiveScopeLabel,
  evaluateEligibilityForCountry,
  formatApplicantStatusLabel,
} from './eligibility';
import {
  computeAgeDays,
  formatAgeBadgeLabel,
  resolveFreshnessTier,
} from './freshness';

export const EMPTY_VALUE = '—';

const MARKDOWN_BLOCK_LINE_RE = /^\s*(?:#{1,6}\s|>|\||[-*_]{3,}\s*$|[-*+]\s+|\d+[.)]\s+|```|~~~)/;

/**
 * Preserves single-newline line breaks in plain Markdown prose paragraphs without
 * mutating fenced code blocks, headings, lists, blockquotes, or GFM tables.
 */
export function preserveMarkdownLineBreaks(markdown: string): string {
  const lines = markdown.split(/\r?\n/);
  let inFence = false;
  const out: string[] = [];
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const trimmed = line.trim();
    if (trimmed.startsWith('```') || trimmed.startsWith('~~~')) {
      inFence = !inFence;
      out.push(line);
      continue;
    }
    const nextLine = i + 1 < lines.length ? lines[i + 1] : '';
    const isPlainProseBreak =
      !inFence &&
      trimmed.length > 0 &&
      nextLine.trim().length > 0 &&
      !line.endsWith('  ') &&
      !MARKDOWN_BLOCK_LINE_RE.test(line) &&
      !MARKDOWN_BLOCK_LINE_RE.test(nextLine);
    out.push(isPlainProseBreak ? `${line}  ` : line);
  }
  return out.join('\n');
}

/** Check if a job has disclosed compensation */
export function hasSalary(salary?: JobSalary | null): boolean {
  if (!salary) return false;
  if (typeof salary === 'string') {
    const trimmed = salary.trim().toLowerCase();
    return trimmed !== '' && trimmed !== 'not listed' && trimmed !== 'unknown' && trimmed !== '—';
  }
  return salary.minimum != null || salary.maximum != null;
}

/** Check if any job in a list has disclosed compensation (used to auto-hide salary column) */
export function hasAnySalary(jobs: (JobListing | NormalizedJob)[]): boolean {
  return jobs.some((job) => hasSalary(job.salary));
}

export function formatJobType(value?: string | null, mode: 'table' | 'detail' = 'table'): string {
  if (!value) return mode === 'table' ? EMPTY_VALUE : 'Not specified';
  const normalized = value.trim().toLowerCase().replace(/[\s-]+/g, '_');
  const map: Record<string, string> = {
    full_time: 'Full-time',
    fulltime: 'Full-time',
    part_time: 'Part-time',
    parttime: 'Part-time',
    internship: 'Internship',
    intern: 'Internship',
    contract: 'Contract',
    contractor: 'Contract',
    temporary: 'Temporary',
    temp: 'Temporary',
    permanent: 'Full-time',
  };
  return (
    map[normalized] ||
    normalized
      .split('_')
      .filter(Boolean)
      .map((part, idx) => (idx === 0 ? part.charAt(0).toUpperCase() + part.slice(1) : part))
      .join(' ')
  );
}

export type NormalizedWorkModel = 'remote' | 'hybrid' | 'in_person' | null;

export function normalizeWorkModelKind(value?: string | null): NormalizedWorkModel {
  const normalized = (value || '').trim().toLowerCase().replace(/[\s_-]+/g, '_');
  if (normalized === 'remote') return 'remote';
  if (normalized === 'hybrid') return 'hybrid';
  if (normalized === 'in_person' || normalized === 'onsite' || normalized === 'on_site') {
    return 'in_person';
  }
  return null;
}

export function formatWorkModelLabel(value?: string | null): string | null {
  const kind = normalizeWorkModelKind(value);
  if (kind === 'remote') return 'Remote';
  if (kind === 'hybrid') return 'Hybrid';
  if (kind === 'in_person') return 'On-site';
  return null;
}

export function formatWorkModel(value?: string | null, mode: 'table' | 'detail' = 'table'): string {
  const label = formatWorkModelLabel(value);
  if (label) return label;
  return mode === 'table' ? EMPTY_VALUE : 'Not specified';
}

export function formatPostedDate(value?: string | null, mode: 'table' | 'detail' = 'table'): string {
  if (!value) return mode === 'table' ? EMPTY_VALUE : 'Date not listed';
  const date = new Date(value);
  return Number.isNaN(date.valueOf())
    ? mode === 'table'
      ? EMPTY_VALUE
      : 'Date not listed'
    : date.toISOString().slice(0, 10);
}

export interface SalaryDisplayParts {
  range: string;
  period: string | null;
  full: string;
}

function collapseEqualSalaryRangeString(raw: string): string {
  const match = raw.match(
    /^((?:[A-Z]{3}\s+|[$£€₦]\s*)?)(\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?:-|–|—|\bto\b)\s*(?:[A-Z]{3}\s+|[$£€₦]\s*)?(\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)(.*)$/i
  );
  if (!match) return raw;
  const [, prefix, leftRaw, rightRaw, suffix] = match;
  const leftNum = Number(leftRaw.replace(/,/g, ''));
  const rightNum = Number(rightRaw.replace(/,/g, ''));
  if (!Number.isFinite(leftNum) || !Number.isFinite(rightNum) || leftNum !== rightNum) {
    return raw;
  }
  return `${prefix}${leftRaw}${suffix}`;
}

export function formatSalaryParts(salary?: JobSalary | null): SalaryDisplayParts | null {
  if (!salary) return null;
  if (typeof salary === 'string') {
    const trimmed = salary.trim();
    const lower = trimmed.toLowerCase();
    if (!trimmed || lower === 'not listed' || lower === 'unknown' || trimmed === '—') {
      return null;
    }
    const collapsed = collapseEqualSalaryRangeString(trimmed);
    return { range: collapsed, period: null, full: collapsed };
  }

  const currency = salary.currency ? `${salary.currency} ` : '';
  const rawPeriod = salary.period?.trim() || '';
  const period = rawPeriod ? `/ ${rawPeriod}` : null;

  const minNum = salary.minimum != null ? Number(salary.minimum) : null;
  const maxNum = salary.maximum != null ? Number(salary.maximum) : null;
  const hasMin = minNum != null && Number.isFinite(minNum);
  const hasMax = maxNum != null && Number.isFinite(maxNum);

  let range: string | null = null;
  if (hasMin && hasMax) {
    if (minNum === maxNum) {
      range = `${currency}${minNum.toLocaleString()}`;
    } else {
      const low = Math.min(minNum, maxNum);
      const high = Math.max(minNum, maxNum);
      range = `${currency}${low.toLocaleString()} – ${high.toLocaleString()}`;
    }
  } else if (hasMin) {
    range = `${currency}${minNum.toLocaleString()}+`;
  } else if (hasMax) {
    range = `Up to ${currency}${maxNum.toLocaleString()}`;
  }

  if (!range) return null;
  return {
    range,
    period,
    full: period ? `${range} ${period}` : range,
  };
}

export function formatSalary(salary?: JobSalary | null, mode: 'table' | 'detail' = 'table'): string {
  const parts = formatSalaryParts(salary);
  if (!parts) return mode === 'table' ? EMPTY_VALUE : 'Not disclosed';
  return parts.full;
}

export function formatRelativeTime(value?: string | number | null): string {
  if (!value) return '';
  const date = typeof value === 'number' ? new Date(value) : new Date(value);
  const time = date.getTime();
  if (Number.isNaN(time)) return '';

  const now = Date.now();
  const diffSec = Math.max(0, Math.floor((now - time) / 1000));

  if (diffSec < 60) return 'just now';
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHours = Math.floor(diffMin / 60);
  if (diffHours < 24) return `${diffHours}h ago`;
  const diffDays = Math.floor(diffHours / 24);
  if (diffDays < 7) return `${diffDays}d ago`;
  const diffWeeks = Math.floor(diffDays / 7);
  if (diffWeeks < 5) return `${diffWeeks}w ago`;
  const diffMonths = Math.floor(diffDays / 30);
  if (diffMonths < 12) return `${diffMonths}mo ago`;
  const diffYears = Math.floor(diffDays / 365);
  return `${diffYears}y ago`;
}

export function formatFreshness(scrapedAt?: string | null): string {
  if (!scrapedAt) return 'Checked recently';
  const rel = formatRelativeTime(scrapedAt);
  return rel ? `Checked ${rel}` : 'Checked recently';
}

const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/**
 * Safe, conservative company display name formatter.
 * Inserts spaces into PascalCase/CamelCase names (e.g., HugeInc -> Huge Inc)
 * or converts slugs with hyphens/underscores to Title Case (cloud-nine -> Cloud Nine).
 * Returns the raw name if ambiguous. Never alters the underlying data model.
 */
export function formatCompanyDisplayName(company?: string | null): {
  display: string;
  isModified: boolean;
  raw: string;
} {
  if (!company) {
    return { display: EMPTY_VALUE, isModified: false, raw: '' };
  }
  const raw = company.trim();
  if (!raw) {
    return { display: EMPTY_VALUE, isModified: false, raw: '' };
  }

  // Already contains spaces
  if (raw.includes(' ')) {
    return { display: raw, isModified: false, raw };
  }

  // Handles slugs like cloud-nine, acme_labs
  if (raw.includes('-') || raw.includes('_')) {
    const cleaned = raw
      .replace(/[-_]+/g, ' ')
      .split(' ')
      .filter(Boolean)
      .map((part) => part.charAt(0).toUpperCase() + part.slice(1).toLowerCase())
      .join(' ');
    return { display: cleaned, isModified: cleaned !== raw, raw };
  }

  // Handles PascalCase / CamelCase like HugeInc, AcmeLabs, OrbitWorks
  const pascalSplit = raw.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/([A-Z]+)([A-Z][a-z])/g, '$1 $2');
  if (pascalSplit !== raw && pascalSplit.trim().length > 0) {
    return { display: pascalSplit, isModified: true, raw };
  }

  return { display: raw, isModified: false, raw };
}

/**
 * Formats posting date with relative Brian-Lovin-style label ("Today", "3d ago", "Oct 15")
 * along with ISO string and formatted full date for tooltip inspection.
 */
export function formatPostingDate(value?: string | null, nowMs = Date.now()): {
  relative: string;
  full: string;
  iso: string;
} {
  if (!value) {
    return { relative: '—', full: 'Date not listed', iso: '' };
  }
  const date = new Date(value);
  const time = date.getTime();
  if (Number.isNaN(time)) {
    return { relative: '—', full: 'Date not listed', iso: '' };
  }

  const iso = date.toISOString();
  const full = date.toLocaleDateString('en-US', {
    weekday: 'short',
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  });

  const nowDate = new Date(nowMs);
  const diffMs = Math.max(0, nowMs - time);
  const diffDays = Math.floor(diffMs / (1000 * 60 * 60 * 24));

  let relative = '';
  if (diffDays === 0) {
    relative = 'Today';
  } else if (diffDays < 7) {
    relative = `${diffDays}d ago`;
  } else if (date.getFullYear() === nowDate.getFullYear()) {
    relative = `${MONTH_NAMES[date.getMonth()]} ${date.getDate()}`;
  } else {
    relative = `${MONTH_NAMES[date.getMonth()]} ${date.getDate()}, ${date.getFullYear()}`;
  }

  return { relative, full, iso };
}

export function extractDomain(url?: string | null): string {
  if (!url) return '';
  if (url.startsWith('mailto:')) {
    const emailPart = url.slice(7).split('?')[0];
    return emailPart || '';
  }
  try {
    const parsed = new URL(url);
    return parsed.hostname.replace(/^www\./, '');
  } catch {
    return '';
  }
}

export function toSafeExternalUrl(
  raw?: string | null,
  options?: { allowMailto?: boolean }
): string | null {
  if (!raw || typeof raw !== 'string') return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  for (let i = 0; i < trimmed.length; i += 1) {
    const code = trimmed.charCodeAt(i);
    if (code < 32 || code === 127) return null;
  }
  try {
    const parsed = new URL(trimmed);
    const proto = parsed.protocol.toLowerCase();
    if (proto === 'https:' || proto === 'http:') return trimmed;
    if (options?.allowMailto && proto === 'mailto:') return trimmed;
    return null;
  } catch {
    return null;
  }
}

/**
 * Dispatches opening a job posting.
 * Uses window.location.href for mailto: URIs to avoid blank browser tabs.
 * Uses window.open with security attributes for validated http(s) URLs.
 */
export function openPosting(
  targetUrl: string,
  onMarkVisited?: (urlOrId: string) => void
): { method: 'location' | 'open'; url: string } {
  const safeUrl = toSafeExternalUrl(targetUrl, { allowMailto: true });
  if (!safeUrl) {
    return { method: 'open', url: '' };
  }
  if (onMarkVisited) {
    onMarkVisited(safeUrl);
  }
  if (safeUrl.toLowerCase().startsWith('mailto:')) {
    if (typeof window !== 'undefined' && window.location) {
      window.location.href = safeUrl;
    }
    return { method: 'location', url: safeUrl };
  }
  if (typeof window !== 'undefined' && typeof window.open === 'function') {
    window.open(safeUrl, '_blank', 'noopener,noreferrer');
  }
  return { method: 'open', url: safeUrl };
}

export function formatEligibility(
  eligibility?: JobEligibility | null,
  applicantCountryCode?: string | null,
  workModel?: string | null,
  location?: string | null
): EligibilityDisplay | null {
  const normCountry = normalizeCountryCode(applicantCountryCode);
  const countryName = normCountry ? getCountryByCode(normCountry)?.name || normCountry : null;
  const assessment = normCountry
    ? evaluateEligibilityForCountry(eligibility, normCountry, workModel, location)
    : null;
  const scopeLabel = buildObjectiveScopeLabel(eligibility, workModel, location);

  if (!eligibility && !assessment) return null;

  const items: Array<{ label: string; value: string }> = [];

  if (eligibility) {
    if (eligibility.allowed_residence_countries && eligibility.allowed_residence_countries.length > 0) {
      items.push({
        label: 'Residence requirement',
        value: eligibility.allowed_residence_countries.join(', '),
      });
    } else if (
      (eligibility.allowed_country_codes && eligibility.allowed_country_codes.length > 0) ||
      (eligibility.allowed_regions && eligibility.allowed_regions.length > 0)
    ) {
      const vals = [
        ...(eligibility.allowed_country_codes || []).map((c) => getCountryByCode(c)?.name || c),
        ...(eligibility.allowed_regions || []),
      ];
      items.push({
        label: 'Residence requirement',
        value: vals.join(', '),
      });
    } else if (eligibility.global_remote_explicit) {
      items.push({
        label: 'Residence requirement',
        value: 'Global (anywhere)',
      });
    }

    const excludedLabels =
      eligibility.excluded_residence_countries && eligibility.excluded_residence_countries.length > 0
        ? eligibility.excluded_residence_countries
        : [
            ...(eligibility.excluded_country_codes || []).map((c) => getCountryByCode(c)?.name || c),
            ...(eligibility.excluded_regions || []),
          ];
    if (excludedLabels.length > 0) {
      items.push({
        label: 'Excluded locations',
        value: excludedLabels.join(', '),
      });
    }

    if (eligibility.work_authorization_required && eligibility.work_authorization_required.length > 0) {
      items.push({
        label: 'Work authorization',
        value: eligibility.work_authorization_required.join(', '),
      });
    }

    if (eligibility.visa_sponsorship_status && eligibility.visa_sponsorship_status !== 'undisclosed') {
      const visaMap: Record<string, string> = {
        available: 'Available',
        not_available: 'Not available',
        case_by_case: 'Case by case',
        conditional: 'Conditional',
      };
      const visaLabel = visaMap[eligibility.visa_sponsorship_status];
      if (visaLabel) {
        items.push({ label: 'Visa sponsorship', value: visaLabel });
      }
    }

    if (eligibility.citizenship_requirements && eligibility.citizenship_requirements.length > 0) {
      items.push({
        label: 'Citizenship',
        value: eligibility.citizenship_requirements.join(', '),
      });
    }

    if (eligibility.security_clearance_required) {
      items.push({
        label: 'Security clearance',
        value: eligibility.security_clearance_required,
      });
    }

    if (eligibility.payroll_requirements && eligibility.payroll_requirements.length > 0) {
      items.push({
        label: 'Payroll restriction',
        value: eligibility.payroll_requirements.join(', '),
      });
    }

    if (eligibility.relocation_required === true) {
      items.push({ label: 'Relocation', value: 'Required' });
    } else if (eligibility.relocation_assistance === true) {
      items.push({ label: 'Relocation', value: 'Assistance available' });
    }

    if (eligibility.employment_arrangement) {
      const arrMap: Record<string, string> = {
        employee: 'Direct employee',
        contractor: 'Contractor / B2B',
        eor: 'Employer of record (EOR)',
      };
      const arrLabel = arrMap[eligibility.employment_arrangement];
      if (arrLabel) {
        items.push({ label: 'Engagement', value: arrLabel });
      }
    }

    if (eligibility.timezone_requirements) {
      items.push({ label: 'Timezone', value: eligibility.timezone_requirements });
    }
  }

  const status = assessment ? assessment.status : null;
  const statusLabel =
    assessment && countryName ? formatApplicantStatusLabel(assessment.status, countryName) : null;
  const nigeriaStatusLabel =
    normCountry === 'NG' && assessment
      ? assessment.status === 'eligible'
        ? 'Eligible from Nigeria'
        : assessment.status === 'likely_open'
          ? 'Likely open from Nigeria'
          : assessment.status === 'likely_restricted'
            ? 'Likely restricted for Nigeria'
            : assessment.status === 'restricted'
              ? 'Not eligible from Nigeria'
              : null
      : null;

  if (eligibility?.physical_location_country && (items.length > 0 || statusLabel !== null || scopeLabel !== null)) {
    items.push({ label: 'Physical location', value: eligibility.physical_location_country });
  }

  if (eligibility?.verified_at) {
    const formattedVerified = formatPostedDate(eligibility.verified_at, 'table');
    if (formattedVerified !== EMPTY_VALUE && (items.length > 0 || statusLabel !== null || scopeLabel !== null)) {
      items.push({ label: 'Verified', value: formattedVerified });
    }
  }

  if (!assessment && items.length === 0 && !scopeLabel) {
    return null;
  }

  const ngLegacyReasonMatches =
    normCountry === 'NG' &&
    eligibility?.nigeria_eligibility_reason?.trim() &&
    ((assessment?.status === 'eligible' && eligibility.nigeria_eligible === true) ||
      (assessment?.status === 'restricted' && eligibility.nigeria_eligible === false));

  const reason = assessment
    ? (ngLegacyReasonMatches ? eligibility?.nigeria_eligibility_reason?.trim() : assessment.reason) || null
    : null;

  const combinedLabel = buildCombinedWorkEligibilityLabel(workModel, scopeLabel, assessment);

  return {
    applicantCountryCode: normCountry,
    applicantCountryName: countryName,
    status,
    statusLabel,
    nigeriaStatusLabel,
    scopeLabel,
    combinedLabel,
    reason,
    evidenceExcerpt: eligibility?.evidence_excerpt?.trim() || null,
    evidenceUrl: eligibility?.evidence_url?.trim() || null,
    items,
  };
}

export function normalizeJob(
  job: JobListing,
  nowMs = Date.now(),
  applicantCountryCode?: string | null
): NormalizedJob {
  const displayTitle = job.title?.trim() || 'Untitled role';
  const displayLocation = job.location?.trim() || EMPTY_VALUE;
  const displaySalary = formatSalary(job.salary, 'table');
  const displayEmployment = formatJobType(job.employment_type, 'table');
  const displayLocationType = formatWorkModel(job.work_model, 'table');
  const displayWorkModel = formatWorkModelLabel(job.work_model);
  const dateInfo = formatPostingDate(job.posted_at, nowMs);
  const freshnessTier = resolveFreshnessTier(job, nowMs);
  const ageDays = computeAgeDays(job.posted_at, job.first_seen_at, nowMs);
  const ageBadgeLabel = formatAgeBadgeLabel(ageDays, freshnessTier);
  const companyInfo = formatCompanyDisplayName(job.company);
  const displayEligibility = formatEligibility(
    job.eligibility,
    applicantCountryCode,
    job.work_model,
    job.location
  );

  return {
    ...job,
    displayTitle,
    displayCompany: companyInfo.display,
    companyIsModified: companyInfo.isModified,
    rawCompany: companyInfo.raw,
    displayLocation,
    displaySalary,
    displayEmployment,
    displayLocationType,
    displayWorkModel,
    displayPostedDate: dateInfo.full,
    relativePostedDate: dateInfo.relative,
    postingDateIso: dateInfo.iso,
    postingDateFull: dateInfo.full,
    freshnessTier,
    ageBadgeLabel,
    ageDays,
    displayEligibility,
  };
}
