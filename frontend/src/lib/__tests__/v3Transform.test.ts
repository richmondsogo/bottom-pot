import { describe, expect, it } from 'vitest';
import type { JobListing } from '../../types';
import { MANUAL_TRIGGERS } from '../../components/admin/AdminOverviewSection';
import { buildQuerySignature } from '../../hooks/useSearchSession';
import {
  LOW_RESULTS_THRESHOLD,
  hasNarrowingSearchCriteria,
  shouldShowLowResultsNote,
} from '../resultsNote';
import { ALL_PLATFORMS, DEFAULT_POST_AGE, NIGERIAN_PLATFORM_IDS } from '../constants';
import { evaluateEligibilityForCountry, formatApplicantStatusLabel } from '../eligibility';
import { filterJobs } from '../filter';
import {
  formatJobType,
  formatSalary,
  formatSalaryParts,
  formatWorkModelLabel,
  hasSalary,
  normalizeJob,
} from '../normalize';
import { formatPaginationStatus, formatResultsSummary } from '../roleCounts';
import { extractReferrerHost, shouldEnableVercelAnalytics } from '../analytics';
import { resolveRoute, routeToPath } from '../router';
import {
  buildShareableSearchUrl,
  hasExplicitUrlQuery,
  resolveInitialSearchParams,
  syncStateToUrl,
} from '../urlState';

function makeJob(overrides: Partial<JobListing> = {}): JobListing {
  return {
    id: 'greenhouse:test:1',
    provider: 'greenhouse',
    data_source: 'api',
    title: 'Software Engineer',
    company: 'TestCo',
    location: 'Remote',
    work_model: 'remote',
    apply_url: 'https://boards.greenhouse.io/test/jobs/1',
    source_url: 'https://boards.greenhouse.io/test/jobs/1',
    posted_at: new Date().toISOString(),
    ...overrides,
  };
}

describe('Bottom Pot v3 frontend transformation invariants', () => {
  it('Bug #1: buildQuerySignature distinguishes direct URL queries from stale saved queries', () => {
    const pmSig = buildQuerySignature({
      keywords: 'Project Manager',
      location: '',
      workModel: 'any',
      postAge: DEFAULT_POST_AGE,
      platforms: ALL_PLATFORMS.map((p) => p.id),
      applicantCountry: 'NG',
    });
    const qaSig = buildQuerySignature({
      keywords: 'QA Tester',
      location: '',
      workModel: 'any',
      postAge: DEFAULT_POST_AGE,
      platforms: ALL_PLATFORMS.map((p) => p.id),
      applicantCountry: 'NG',
    });
    expect(pmSig).not.toBe(qaSig);

    const reorderedPlatforms = [...ALL_PLATFORMS.map((p) => p.id)].reverse();
    const qaSameSig = buildQuerySignature({
      keywords: ' qa tester ',
      location: '',
      workModel: 'any',
      postAge: DEFAULT_POST_AGE,
      platforms: reorderedPlatforms,
      applicantCountry: 'ng',
    });
    expect(qaSig).toBe(qaSameSig);
  });

  it('Bug #1b: direct category or search URLs never inherit stale localStorage keywords or filters', () => {
    const staleStored = {
      keywords: 'QA Tester',
      location: 'Lagos',
      workModel: 'remote',
      postAge: '7',
    };
    expect(hasExplicitUrlQuery({ feedCategory: 'engineering', applicantCountry: 'NG' })).toBe(true);
    expect(
      resolveInitialSearchParams({ feedCategory: 'engineering', applicantCountry: 'NG' }, staleStored)
    ).toEqual({
      keywords: '',
      location: '',
      workModel: 'any',
      postAge: DEFAULT_POST_AGE,
    });
    expect(
      resolveInitialSearchParams(
        { searchParams: { keywords: 'Backend Engineer' }, applicantCountry: 'NG' },
        staleStored
      )
    ).toEqual({
      keywords: 'Backend Engineer',
      location: '',
      workModel: 'any',
      postAge: DEFAULT_POST_AGE,
    });
    expect(hasExplicitUrlQuery({ applicantCountry: 'NG' })).toBe(false);
    expect(resolveInitialSearchParams(null, staleStored)).toEqual(staleStored);
  });

  it('routes unknown paths to not_found instead of defaulting to home', () => {
    expect(resolveRoute('/does-not-exist')).toBe('not_found');
    expect(resolveRoute('/bad/nested', '?q=engineer')).toBe('not_found');
    expect(resolveRoute('/')).toBe('home');
    expect(resolveRoute('/', '?q=engineer')).toBe('search');
    expect(resolveRoute('/app')).toBe('search');
    expect(routeToPath('not_found')).toBe('/404');
  });

  it('Bug #8: formats employment types and On-site label cleanly, hides undisclosed salary', () => {
    expect(formatJobType('full-time')).toBe('Full-time');
    expect(formatJobType('FULL_TIME')).toBe('Full-time');
    expect(formatJobType('internship')).toBe('Internship');
    expect(formatJobType('contract')).toBe('Contract');
    expect(formatWorkModelLabel('in_person')).toBe('On-site');
    expect(formatWorkModelLabel('onsite')).toBe('On-site');
    expect(hasSalary(null)).toBe(false);
    expect(hasSalary(undefined)).toBe(false);
    expect(hasSalary('')).toBe(false);
    expect(hasSalary({ minimum: 100000, maximum: 130000, currency: 'USD', period: 'year' })).toBe(true);
  });

  it('Bug #9: syncStateToUrl preserves ?q and ?cat while loading or on error, clears only on form', () => {
    const prevWindow = (globalThis as { window?: unknown }).window;
    let currentUrl = new URL('http://localhost:5173/app?q=QA+Tester&cc=NG&cat=engineering');
    (globalThis as { window?: unknown }).window = {
      get location() {
        return {
          href: currentUrl.href,
          pathname: currentUrl.pathname,
          search: currentUrl.search,
          origin: currentUrl.origin,
        };
      },
      history: {
        replaceState: (_state: unknown, _title: string, nextUrl: string) => {
          currentUrl = new URL(nextUrl, currentUrl.origin);
        },
      },
    };
    try {
      syncStateToUrl(
        'loading',
        {
          searchParams: { keywords: 'QA Tester', location: '', workModel: 'any', postAge: DEFAULT_POST_AGE },
          selectedPlatforms: ALL_PLATFORMS.map((p) => p.id),
          applicantCountry: 'NG',
          eligibilityFilter: '',
          feedCategory: 'engineering',
          tableSearch: '',
          providerFilter: '',
          remoteFilter: '',
          employmentFilter: '',
          onlySalaryListed: false,
          onlySavedJobs: false,
        },
        true
      );
      expect(currentUrl.search).toContain('q=QA+Tester');
      expect(currentUrl.search).toContain('cat=engineering');

      const shareUrl = buildShareableSearchUrl({
        searchParams: { keywords: 'QA Tester', location: '', workModel: 'any', postAge: DEFAULT_POST_AGE },
        selectedPlatforms: ALL_PLATFORMS.map((p) => p.id),
        applicantCountry: 'NG',
        eligibilityFilter: 'eligible_or_likely',
        feedCategory: 'engineering',
        tableSearch: '',
        providerFilter: '',
        remoteFilter: '',
        employmentFilter: '',
        onlySalaryListed: false,
        onlySavedJobs: false,
      });
      expect(shareUrl).toContain('cat=engineering');
      expect(shareUrl).toContain('elig=eligible_or_likely');

      syncStateToUrl(
        'form',
        {
          searchParams: { keywords: '', location: '', workModel: 'any', postAge: DEFAULT_POST_AGE },
          tableSearch: '',
          providerFilter: '',
          remoteFilter: '',
          employmentFilter: '',
          onlySalaryListed: false,
          onlySavedJobs: false,
        },
        true
      );
      expect(currentUrl.search).toBe('');
    } finally {
      if (prevWindow === undefined) {
        delete (globalThis as { window?: unknown }).window;
      } else {
        (globalThis as { window?: unknown }).window = prevWindow;
      }
    }
  });

  it('Bug #11: excludes unconfigured jobberman from active platform lists', () => {
    expect(ALL_PLATFORMS.some((p) => p.id === 'jobberman')).toBe(false);
    expect([...NIGERIAN_PLATFORM_IDS]).toEqual(['myjobmag', 'hotnigerianjobs']);
  });

  it('supports 5-state eligibility, foreign hybrid restriction, and eligible_or_likely filter', () => {
    expect(formatApplicantStatusLabel('likely_open', 'Nigeria')).toBe('Likely open from Nigeria');
    expect(formatApplicantStatusLabel('likely_restricted', 'Nigeria')).toBe(
      'Likely restricted for Nigeria'
    );
    expect(formatApplicantStatusLabel('unknown', 'Nigeria')).toBe('Check listing for Nigeria');

    const hybridUk = evaluateEligibilityForCountry(
      { physical_location_country: 'United Kingdom', physical_location_country_code: 'GB' },
      'NG',
      'hybrid',
      'Bedford, United Kingdom'
    );
    expect(hybridUk?.status).toBe('restricted');

    const now = Date.now();
    const list = [
      normalizeJob(
        makeJob({
          id: 'elig',
          eligibility: {
            global_remote_explicit: true,
            applicant_assessment: {
              applicant_country_code: 'NG',
              applicant_country_name: 'Nigeria',
              status: 'eligible',
            },
          },
        }),
        now,
        'NG'
      ),
      normalizeJob(
        makeJob({
          id: 'likely-open',
          eligibility: {
            global_friendly_clues: true,
            applicant_assessment: {
              applicant_country_code: 'NG',
              applicant_country_name: 'Nigeria',
              status: 'likely_open',
            },
          },
        }),
        now,
        'NG'
      ),
      normalizeJob(
        makeJob({
          id: 'likely-rest',
          eligibility: {
            us_benefits_clues: true,
            applicant_assessment: {
              applicant_country_code: 'NG',
              applicant_country_name: 'Nigeria',
              status: 'likely_restricted',
            },
          },
        }),
        now,
        'NG'
      ),
    ];

    const openOrLikely = filterJobs(list, {
      applicantCountry: 'NG',
      eligibilityFilter: 'eligible_or_likely',
    });
    expect(openOrLikely.map((j) => j.id)).toEqual(['elig', 'likely-open']);
  });

  it('exposes slug discovery and hygiene cleanup triggers in /admin overview', () => {
    const paths = MANUAL_TRIGGERS.map(([, path]) => path);
    expect(paths).toContain('/api/admin/actions/discover-slugs');
    expect(paths).toContain('/api/admin/actions/cleanup-hygiene');
  });

  it('emits full Open Graph image dimensions, type, and alt tags on static routes', async () => {
    const { renderRouteMetadataTags } = await import('../routeMetadata');
    const tags = renderRouteMetadataTags('home', 'https://bottom-pot-puce.vercel.app');
    expect(tags).toContain('property="og:image:width" content="1200"');
    expect(tags).toContain('property="og:image:height" content="630"');
    expect(tags).toContain('property="og:image:type" content="image/png"');
    expect(tags).toContain('property="og:image:alt"');
    expect(tags).toContain('name="twitter:image:alt"');
  });

  it('builds zero-leakage Apply actions for email, direct ATS, and aggregator fallback roles', async () => {
    const { buildApplyAction, extractApplicationEmail } = await import('../applyFlow');
    const now = Date.now();

    const mjmEmailJob = normalizeJob(
      makeJob({
        id: 'myjobmag_ng:1',
        provider: 'myjobmag',
        title: 'Account Officer',
        apply_url: 'https://www.myjobmag.com/jobs/account-officer',
        source_url: 'https://www.myjobmag.com/jobs/account-officer',
        description:
          'Questions: press@company.ng\n\n### Method of Application\n\nSend CV to info@myjobmag.com or **hr@citiresidence.ng**',
      }),
      now,
      'NG'
    );
    expect(extractApplicationEmail('Contact press@company.ng\n\n### Requirements\n- Excel')).toBeNull();
    const emailAction = buildApplyAction(mjmEmailJob, mjmEmailJob.description);
    expect(emailAction).toEqual({
      kind: 'email',
      email: 'hr@citiresidence.ng',
      mailtoHref: 'mailto:hr@citiresidence.ng?subject=Application%20for%20Account%20Officer',
      label: 'Apply by email',
    });

    const directJob = normalizeJob(
      makeJob({
        id: 'myjobmag_ng:2',
        provider: 'myjobmag',
        title: 'Home Driver',
        apply_url: 'https://jobs.smartrecruiters.com/ThePlace1/744',
        source_url: 'https://www.myjobmag.com/jobs/home-driver',
        description: '### Method of Application\n\nGo to SmartRecruiters.',
      }),
      now,
      'NG'
    );
    expect(buildApplyAction(directJob, directJob.description)).toEqual({
      kind: 'direct',
      url: 'https://jobs.smartrecruiters.com/ThePlace1/744',
      label: 'Open employer listing',
    });

    const fallbackJob = normalizeJob(
      makeJob({
        id: 'myjobmag_ng:3',
        provider: 'myjobmag',
        title: 'Operations Lead',
        apply_url: 'https://www.myjobmag.com/jobs/ops-lead',
        source_url: 'https://www.myjobmag.com/jobs/ops-lead',
        description: '### Method of Application\n\nApply online.',
      }),
      now,
      'NG'
    );
    expect(buildApplyAction(fallbackJob, fallbackJob.description)).toEqual({
      kind: 'fallback',
      url: 'https://www.myjobmag.com/jobs/ops-lead',
      label: 'Open listing',
    });
  });

  it('controls low-results note visibility and detects narrowing criteria accurately', () => {
    expect(
      shouldShowLowResultsNote({
        visibleCount: 1,
        hasMore: false,
        isStreaming: false,
        onlySavedJobs: false,
        mode: 'user',
      })
    ).toBe(true);
    expect(
      shouldShowLowResultsNote({
        visibleCount: LOW_RESULTS_THRESHOLD,
        hasMore: false,
        isStreaming: false,
        onlySavedJobs: false,
        mode: 'user',
      })
    ).toBe(true);
    expect(
      shouldShowLowResultsNote({
        visibleCount: 0,
        hasMore: false,
        isStreaming: false,
        onlySavedJobs: false,
        mode: 'user',
      })
    ).toBe(false);
    expect(
      shouldShowLowResultsNote({
        visibleCount: LOW_RESULTS_THRESHOLD + 1,
        hasMore: false,
        isStreaming: false,
        onlySavedJobs: false,
        mode: 'user',
      })
    ).toBe(false);
    expect(
      shouldShowLowResultsNote({
        visibleCount: 5,
        hasMore: true,
        isStreaming: false,
        onlySavedJobs: false,
        mode: 'user',
      })
    ).toBe(false);
    expect(
      shouldShowLowResultsNote({
        visibleCount: 5,
        hasMore: false,
        isStreaming: true,
        onlySavedJobs: false,
        mode: 'user',
      })
    ).toBe(false);
    expect(
      shouldShowLowResultsNote({
        visibleCount: 5,
        hasMore: false,
        isStreaming: false,
        onlySavedJobs: true,
        mode: 'user',
      })
    ).toBe(false);
    expect(
      shouldShowLowResultsNote({
        visibleCount: 5,
        hasMore: false,
        isStreaming: false,
        onlySavedJobs: false,
        mode: 'admin',
      })
    ).toBe(false);

    const baseCriteria = {
      keywords: '',
      location: '',
      workModel: 'any',
      postAge: DEFAULT_POST_AGE,
      selectedPlatformsCount: ALL_PLATFORMS.length,
      feedCategory: 'all' as const,
      tableSearch: '',
      providerFilter: '',
      remoteFilter: '',
      employmentFilter: '',
      applicantCountry: 'NG',
      eligibilityFilter: '' as const,
      onlySalaryListed: false,
    };

    expect(hasNarrowingSearchCriteria(baseCriteria)).toBe(false);
    expect(hasNarrowingSearchCriteria({ ...baseCriteria, keywords: 'Python' })).toBe(true);
    expect(hasNarrowingSearchCriteria({ ...baseCriteria, feedCategory: 'design' })).toBe(true);
    expect(hasNarrowingSearchCriteria({ ...baseCriteria, location: 'Lagos' })).toBe(true);
    expect(hasNarrowingSearchCriteria({ ...baseCriteria, workModel: 'remote' })).toBe(true);
    expect(hasNarrowingSearchCriteria({ ...baseCriteria, postAge: '7' })).toBe(true);
    expect(
      hasNarrowingSearchCriteria({
        ...baseCriteria,
        selectedPlatformsCount: ALL_PLATFORMS.length - 1,
      })
    ).toBe(true);
    expect(hasNarrowingSearchCriteria({ ...baseCriteria, tableSearch: 'staff' })).toBe(true);
    expect(hasNarrowingSearchCriteria({ ...baseCriteria, providerFilter: 'greenhouse' })).toBe(true);
    expect(hasNarrowingSearchCriteria({ ...baseCriteria, remoteFilter: 'remote' })).toBe(true);
    expect(hasNarrowingSearchCriteria({ ...baseCriteria, employmentFilter: 'contract' })).toBe(true);
    expect(
      hasNarrowingSearchCriteria({ ...baseCriteria, eligibilityFilter: 'eligible_or_likely' })
    ).toBe(true);
    expect(hasNarrowingSearchCriteria({ ...baseCriteria, onlySalaryListed: true })).toBe(true);
  });

  it('collapses equal-bound salaries to a single figure across structured and string inputs', () => {
    expect(
      formatSalary({ minimum: 80000, maximum: 80000, currency: 'USD', period: 'year' }, 'table')
    ).toBe('USD 80,000 / year');
    expect(
      formatSalaryParts({ minimum: 80000, maximum: 80000, currency: 'USD', period: 'year' })
    ).toEqual({
      range: 'USD 80,000',
      period: '/ year',
      full: 'USD 80,000 / year',
    });
    expect(
      formatSalary({ minimum: 80000, maximum: 120000, currency: 'USD', period: 'year' }, 'table')
    ).toBe('USD 80,000 – 120,000 / year');
    expect(
      formatSalary({ minimum: 80000, maximum: null, currency: 'USD', period: 'year' }, 'table')
    ).toBe('USD 80,000+ / year');
    expect(
      formatSalary({ minimum: null, maximum: 120000, currency: 'USD', period: 'year' }, 'table')
    ).toBe('Up to USD 120,000 / year');
    expect(formatSalary('USD 80,000 – 80,000 / year', 'table')).toBe('USD 80,000 / year');
    expect(formatSalary('$80,000 - $80,000', 'table')).toBe('$80,000');
    expect(formatSalary('$80,000 - $120,000', 'table')).toBe('$80,000 - $120,000');
  });

  it('formats /app role count summaries and pagination captions consistently', () => {
    expect(
      formatResultsSummary({
        onlySavedJobs: false,
        keywords: '',
        totalLoaded: 40,
        visibleCount: 40,
        totalAvailable: 2750,
        hasActiveClientFilters: false,
      })
    ).toBe('40 of 2,750 open roles');

    expect(
      formatResultsSummary({
        onlySavedJobs: false,
        keywords: '',
        totalLoaded: 40,
        visibleCount: 18,
        totalAvailable: 2750,
        hasActiveClientFilters: true,
      })
    ).toBe('18 matching (40 loaded of 2,750)');

    expect(
      formatResultsSummary({
        onlySavedJobs: false,
        keywords: '',
        totalLoaded: 1250,
        visibleCount: 1250,
        totalAvailable: 1250,
        hasActiveClientFilters: false,
      })
    ).toBe('1,250 open roles');

    expect(
      formatResultsSummary({
        onlySavedJobs: false,
        keywords: 'Backend',
        totalLoaded: 40,
        visibleCount: 40,
        totalAvailable: 120,
        hasActiveClientFilters: false,
      })
    ).toBe('40 of 120 roles · Backend');

    expect(
      formatResultsSummary({
        onlySavedJobs: true,
        keywords: '',
        totalLoaded: 1,
        visibleCount: 1,
        totalAvailable: null,
        hasActiveClientFilters: false,
      })
    ).toBe('1 saved role');

    expect(
      formatPaginationStatus({
        totalLoaded: 40,
        visibleCount: 40,
        totalAvailable: 2750,
        hasActiveClientFilters: false,
      })
    ).toBe('Showing 40 of 2,750 roles');

    expect(
      formatPaginationStatus({
        totalLoaded: 40,
        visibleCount: 18,
        totalAvailable: 2750,
        hasActiveClientFilters: true,
      })
    ).toBe('Showing 18 matching (40 loaded of 2,750 roles)');

    expect(
      formatPaginationStatus({
        totalLoaded: 40,
        visibleCount: 40,
        totalAvailable: 40,
        hasActiveClientFilters: false,
      })
    ).toBeNull();
  });

  it('sanitizes referrer hosts and keeps analytics strictly gated to public prod routes', () => {
    expect(extractReferrerHost('https://www.google.com/search?q=jobs', 'bottompot.com')).toBe(
      'google.com'
    );
    expect(extractReferrerHost('https://bottompot.com/app', 'bottompot.com')).toBe('direct');
    expect(extractReferrerHost('http://localhost:5173/app', 'localhost')).toBe('direct');
    expect(extractReferrerHost('')).toBe('direct');

    expect(
      shouldEnableVercelAnalytics({
        isProd: true,
        isMock: false,
        isWebdriver: false,
        pathname: '/app',
      })
    ).toBe(true);
    expect(
      shouldEnableVercelAnalytics({
        isProd: true,
        isMock: false,
        isWebdriver: false,
        pathname: '/admin',
      })
    ).toBe(false);
    expect(
      shouldEnableVercelAnalytics({
        isProd: false,
        isMock: false,
        isWebdriver: false,
        pathname: '/app',
      })
    ).toBe(false);
  });
});
