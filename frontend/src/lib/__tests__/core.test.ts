import { describe, expect, it } from 'vitest';
import type { JobListing } from '../../types';
import { filterJobs } from '../filter';
import { normalizeJob, toSafeExternalUrl } from '../normalize';
import { sortJobs } from '../sort';

function makeRawJob(overrides: Partial<JobListing> = {}): JobListing {
  return {
    id: 'greenhouse:acme:1',
    provider: 'greenhouse',
    data_source: 'monitored_board',
    title: 'Senior Backend Engineer',
    company: 'Acme',
    location: 'Remote (Worldwide)',
    work_model: 'remote',
    apply_url: 'https://boards.greenhouse.io/acme/jobs/1',
    source_url: 'https://boards.greenhouse.io/acme/jobs/1',
    posted_at: new Date().toISOString(),
    eligibility: {
      classification: 'worldwide_remote',
      objective_scope_label: 'Worldwide',
      global_remote_explicit: true,
      applicant_assessment: {
        applicant_country_code: 'NG',
        applicant_country_name: 'Nigeria',
        status: 'eligible',
        summary_label: 'Remote · Worldwide',
      },
    },
    ...overrides,
  };
}

describe('frontend core search & safety invariants', () => {
  it('blocks dangerous URL schemes in toSafeExternalUrl', () => {
    expect(toSafeExternalUrl('https://boards.greenhouse.io/acme/jobs/1')).toBe(
      'https://boards.greenhouse.io/acme/jobs/1'
    );
    expect(toSafeExternalUrl('javascript:alert(1)')).toBeNull();
    expect(toSafeExternalUrl('data:text/html,<script>alert(1)</script>')).toBeNull();
  });

  it('normalizes, filters by country eligibility + salary, and sorts jobs', () => {
    const now = Date.now();
    const jobs = [
      normalizeJob(
        makeRawJob({
          id: 'j-eligible',
          title: 'Backend Engineer',
          salary: { minimum: 120000, maximum: 150000, currency: 'USD', period: 'year' },
        }),
        now,
        'NG'
      ),
      normalizeJob(
        makeRawJob({
          id: 'j-restricted',
          title: 'US Backend Engineer',
          location: 'Remote - US Only',
          eligibility: {
            classification: 'country_restricted',
            objective_scope_label: 'US only',
            allowed_country_codes: ['US'],
            residence_restriction_confirmed: true,
            applicant_assessment: {
              applicant_country_code: 'NG',
              applicant_country_name: 'Nigeria',
              status: 'restricted',
              summary_label: 'Remote · US only',
            },
          },
        }),
        now,
        'NG'
      ),
    ];

    const eligibleOnly = filterJobs(jobs, {
      search: 'backend',
      provider: '',
      remote: 'remote',
      employment: '',
      salaryOnly: true,
      applicantCountry: 'NG',
      eligibilityFilter: 'eligible',
    });
    expect(eligibleOnly.map((j) => j.id)).toEqual(['j-eligible']);

    const sortedByTitle = sortJobs(jobs, 'title', true);
    expect(sortedByTitle.map((j) => j.id)).toEqual(['j-eligible', 'j-restricted']);
  });
});
