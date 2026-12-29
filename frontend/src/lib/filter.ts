import type { EligibilityFilterMode, NormalizedJob } from '../types';
import { hasSalary, normalizeWorkModelKind } from './normalize';

export interface FilterOptions {
  search?: string;
  searchQuery?: string;
  provider?: string;
  workModel?: string;
  remote?: string;
  employmentType?: string;
  employment?: string;
  salaryOnly?: boolean;
  nigerianOnly?: boolean;
  applicantCountry?: string;
  eligibilityFilter?: EligibilityFilterMode;
}

export interface ParsedSearchQuery {
  includes: string[];
  excludes: string[];
}

const NIGERIAN_SOURCES = new Set(['jobberman', 'myjobmag', 'hotnigerianjobs']);
const DIACRITICS_RE = /[\u0300-\u036f]/g;
const QUERY_TOKEN_RE = /(-?)"([^"]+)"|(\S+)/g;

/** Fold case and strip Unicode diacritics so "infirmier" matches "Infirmière". */
export function foldForSearch(value: string | null | undefined): string {
  if (!value) return '';
  return value.normalize('NFD').replace(DIACRITICS_RE, '').toLowerCase();
}

/**
 * Parse a search string into required include tokens/phrases and `-` exclusions.
 * Examples:
 *   `senior react lagos` -> includes: ['senior', 'react', 'lagos']
 *   `"product manager" -intern` -> includes: ['product manager'], excludes: ['intern']
 */
export function parseSearchQuery(rawQuery: string | null | undefined): ParsedSearchQuery {
  const trimmed = (rawQuery || '').trim();
  if (!trimmed) return { includes: [], excludes: [] };

  const includes: string[] = [];
  const excludes: string[] = [];
  QUERY_TOKEN_RE.lastIndex = 0;

  let match: RegExpExecArray | null;
  while ((match = QUERY_TOKEN_RE.exec(trimmed)) !== null) {
    const [, negFlag, quoted, bare] = match;
    if (quoted !== undefined) {
      const term = foldForSearch(quoted.trim());
      if (!term) continue;
      if (negFlag === '-') excludes.push(term);
      else includes.push(term);
    } else if (bare) {
      if (bare.startsWith('-') && bare.length > 1) {
        const term = foldForSearch(bare.slice(1).trim());
        if (term) excludes.push(term);
      } else {
        const term = foldForSearch(bare.trim());
        if (term) includes.push(term);
      }
    }
  }
  return { includes, excludes };
}

/** Evaluate a parsed or raw multi-token query against a list of searchable field values. */
export function matchesTokenQuery(
  fields: Array<string | null | undefined>,
  rawOrParsed: string | ParsedSearchQuery
): boolean {
  const parsed = typeof rawOrParsed === 'string' ? parseSearchQuery(rawOrParsed) : rawOrParsed;
  if (parsed.includes.length === 0 && parsed.excludes.length === 0) return true;

  const haystack = foldForSearch(fields.filter(Boolean).join(' '));
  for (const term of parsed.includes) {
    if (!haystack.includes(term)) return false;
  }
  for (const term of parsed.excludes) {
    if (haystack.includes(term)) return false;
  }
  return true;
}

function normalizeEmploymentKey(value: string | null | undefined): string {
  if (!value) return '';
  return value.trim().toLowerCase().replace(/[\s-]+/g, '_');
}

/**
 * Pure job filtering function.
 * Supports multi-word AND queries, quoted phrases, `-exclusions`, accent folding,
 * normalized work models (`onsite` <-> `in_person`), and normalized employment types.
 */
export function filterJobs(jobs: NormalizedJob[], options: FilterOptions): NormalizedJob[] {
  const parsedQuery = parseSearchQuery(options.search || options.searchQuery || '');
  const hasTextQuery = parsedQuery.includes.length > 0 || parsedQuery.excludes.length > 0;
  const provider = options.provider?.trim().toLowerCase() || '';
  const workModel = (options.workModel || options.remote || '').trim().toLowerCase();
  const employmentKey = normalizeEmploymentKey(options.employment || options.employmentType || '');
  const salaryOnly = !!options.salaryOnly;
  const nigerianOnly = !!options.nigerianOnly;
  const applicantCountry = options.applicantCountry?.trim() || '';
  const eligibilityFilter = applicantCountry ? options.eligibilityFilter || '' : '';

  if (
    !hasTextQuery &&
    !provider &&
    !workModel &&
    !employmentKey &&
    !salaryOnly &&
    !nigerianOnly &&
    !eligibilityFilter
  ) {
    return jobs;
  }

  return jobs.filter((job) => {
    // 1. Multi-token, accent-folded, exclusion-capable text search
    if (hasTextQuery) {
      const matched = matchesTokenQuery(
        [
          job.displayTitle,
          job.title,
          job.company,
          job.rawCompany,
          job.company_domain,
          job.displayLocation,
          job.raw_location,
          job.displaySalary,
          job.displayEmployment,
          job.displayLocationType,
          job.provider,
          job.ats_source,
          job.department,
          job.requirements,
          job.summary,
          job.description,
        ],
        parsedQuery
      );
      if (!matched) return false;
    }

    // 2. Provider / ATS source filter
    if (provider) {
      const jobProv = (job.provider || '').trim().toLowerCase();
      const jobAts = (job.ats_source || '').trim().toLowerCase();
      if (jobProv !== provider && jobAts !== provider) {
        return false;
      }
    }

    // 3. Normalized Work Model filter (bridges backend 'onsite' and UI 'in_person')
    if (workModel) {
      const kind = normalizeWorkModelKind(job.work_model);
      if (workModel === 'remote' && kind !== 'remote') return false;
      if (workModel === 'hybrid' && kind !== 'hybrid') return false;
      if ((workModel === 'in_person' || workModel === 'in-person') && kind !== 'in_person') {
        return false;
      }
      if (workModel === 'onsite' && kind === 'remote') return false;
      if ((workModel === 'not_specified' || workModel === 'unstated') && kind !== null) {
        return false;
      }
    }

    // 4. Normalized Employment Type filter ('Full-time' <-> 'full_time')
    if (employmentKey) {
      const displayKey = normalizeEmploymentKey(job.displayEmployment);
      const rawKey = normalizeEmploymentKey(job.employment_type);
      if (displayKey !== employmentKey && rawKey !== employmentKey) {
        return false;
      }
    }

    // 5. Salary filter
    if (salaryOnly && !hasSalary(job.salary)) {
      return false;
    }

    // 6. Nigerian boards filter
    if (nigerianOnly) {
      const p = (job.provider || '').trim().toLowerCase();
      if (!NIGERIAN_SOURCES.has(p)) {
        return false;
      }
    }

    // 7. Applicant-Country Eligibility filter (5-state aware)
    if (eligibilityFilter) {
      const status = job.displayEligibility?.status ?? 'unknown';
      if (
        eligibilityFilter === 'eligible_or_likely' &&
        status !== 'eligible' &&
        status !== 'likely_open'
      ) {
        return false;
      }
      if (eligibilityFilter === 'eligible_and_unknown' && status === 'restricted') {
        return false;
      }
      if (eligibilityFilter === 'eligible' && status !== 'eligible') {
        return false;
      }
      if (eligibilityFilter === 'likely_open' && status !== 'likely_open') {
        return false;
      }
      if (eligibilityFilter === 'likely_restricted' && status !== 'likely_restricted') {
        return false;
      }
      if (eligibilityFilter === 'unknown' && status !== 'unknown') {
        return false;
      }
      if (eligibilityFilter === 'restricted' && status !== 'restricted') {
        return false;
      }
    }

    return true;
  });
}
