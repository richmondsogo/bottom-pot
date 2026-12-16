import { describe, it, expect } from 'vitest';
import { filterJobs } from '../filter';
import { normalizeJob } from '../normalize';
import type { JobListing } from '../../types';

describe('filterJobs', () => {
  const sampleJobs: JobListing[] = [
    {
      id: '1',
      provider: 'greenhouse',
      title: 'Senior Backend Engineer',
      company: 'Acme Global',
      location: 'Lagos, Nigeria',
      work_model: 'remote',
      employment_type: 'full_time',
      salary: { minimum: 120000, maximum: 150000 },
      description: 'Go, Kubernetes, microservices.',
      apply_url: 'https://example.com/apply/1',
      source_url: 'https://example.com/job/1',
      data_source: 'ats',
    },
    {
      id: '2',
      provider: 'lever',
      title: 'Product Designer',
      company: 'Orbit Design',
      location: 'London, UK',
      work_model: 'in_person',
      employment_type: 'contract',
      salary: null,
      description: 'Figma, UI systems, user research.',
      apply_url: 'https://example.com/apply/2',
      source_url: 'https://example.com/job/2',
      data_source: 'ats',
    },
    {
      id: '3',
      provider: 'jobberman',
      title: 'DevOps Intern',
      company: 'Cloud Nine Tech',
      location: 'Abuja, Nigeria',
      work_model: 'hybrid',
      employment_type: 'internship',
      salary: 'NGN 200,000 / month',
      description: 'Linux, Docker, CI/CD pipelines.',
      apply_url: 'https://example.com/apply/3',
      source_url: 'https://example.com/job/3',
      data_source: 'ats',
    },
  ];

  const normalized = sampleJobs.map((j) => normalizeJob(j));

  it('returns all jobs when no filters are set', () => {
    expect(filterJobs(normalized, {})).toHaveLength(3);
  });

  it('filters by search query matching title, company, or description', () => {
    const byTitle = filterJobs(normalized, { searchQuery: 'backend' });
    expect(byTitle).toHaveLength(1);
    expect(byTitle[0].displayTitle).toBe('Senior Backend Engineer');

    const byDesc = filterJobs(normalized, { searchQuery: 'Figma' });
    expect(byDesc).toHaveLength(1);
    expect(byDesc[0].company).toBe('Orbit Design');
  });

  it('filters by provider', () => {
    const greenhouseJobs = filterJobs(normalized, { provider: 'greenhouse' });
    expect(greenhouseJobs).toHaveLength(1);
    expect(greenhouseJobs[0].provider).toBe('greenhouse');
  });

  it('filters by work model', () => {
    const remote = filterJobs(normalized, { workModel: 'remote' });
    expect(remote).toHaveLength(1);
    expect(remote[0].work_model).toBe('remote');

    const hybrid = filterJobs(normalized, { workModel: 'hybrid' });
    expect(hybrid).toHaveLength(1);
    expect(hybrid[0].work_model).toBe('hybrid');
  });

  it('treats unknown and null work models as not specified without ghosting', () => {
    const jobsWithUnknown: JobListing[] = [
      ...sampleJobs,
      {
        id: '4',
        provider: 'ashby',
        title: 'QA Engineer',
        company: 'Testing Co',
        location: 'Remote, US',
        work_model: 'unknown',
        employment_type: 'full_time',
        salary: null,
        description: 'Automated testing and QA.',
        apply_url: 'https://example.com/apply/4',
        source_url: 'https://example.com/job/4',
        data_source: 'ats',
      },
      {
        id: '5',
        provider: 'workable',
        title: 'Support Specialist',
        company: 'Helpdesk HQ',
        location: 'Berlin, Germany',
        work_model: null,
        employment_type: 'full_time',
        salary: null,
        description: 'Customer support specialist.',
        apply_url: 'https://example.com/apply/5',
        source_url: 'https://example.com/job/5',
        data_source: 'ats',
      },
    ];
    const normalizedWithUnknown = jobsWithUnknown.map((j) => normalizeJob(j));

    // 1. Proving unknown and null jobs are not treated as remote, hybrid, or in-person
    const remote = filterJobs(normalizedWithUnknown, { workModel: 'remote' });
    expect(remote.some((j) => j.id === '4' || j.id === '5')).toBe(false);

    const hybrid = filterJobs(normalizedWithUnknown, { workModel: 'hybrid' });
    expect(hybrid.some((j) => j.id === '4' || j.id === '5')).toBe(false);

    const inPerson = filterJobs(normalizedWithUnknown, { workModel: 'in_person' });
    expect(inPerson.some((j) => j.id === '4' || j.id === '5')).toBe(false);

    // 2. Proving unknown and null jobs are still visible under not_specified filter
    const notSpecified = filterJobs(normalizedWithUnknown, { workModel: 'not_specified' });
    const notSpecifiedIds = notSpecified.map((j) => j.id);
    expect(notSpecifiedIds).toContain('4');
    expect(notSpecifiedIds).toContain('5');
    expect(notSpecifiedIds).not.toContain('1'); // remote
    expect(notSpecifiedIds).not.toContain('2'); // in_person
    expect(notSpecifiedIds).not.toContain('3'); // hybrid
  });

  it('supports multi-token AND search, quoted phrases, -exclusions, accent folding, and onsite/in_person normalization', () => {
    const richJobs: JobListing[] = [
      ...sampleJobs,
      {
        id: '6',
        provider: 'simplify',
        ats_source: 'greenhouse',
        title: 'Infirmière Clinique Senior',
        company: 'Santé Zürich',
        location: 'Paris, France',
        work_model: 'onsite',
        employment_type: 'Full-time',
        salary: null,
        description: 'Soins hospitaliers et coordination.',
        apply_url: 'https://example.com/apply/6',
        source_url: 'https://example.com/job/6',
        data_source: 'ats',
      },
    ];
    const rich = richJobs.map((j) => normalizeJob(j));

    // Non-adjacent multi-word AND search across title + location + description
    const multi = filterJobs(rich, { searchQuery: 'senior lagos kubernetes' });
    expect(multi.map((j) => j.id)).toEqual(['1']);

    // Exclusion syntax drops matching jobs
    const excl = filterJobs(rich, { searchQuery: 'nigeria -intern' });
    expect(excl.map((j) => j.id)).toEqual(['1']);

    // Accent-insensitive multilingual search
    const accented = filterJobs(rich, { searchQuery: 'infirmiere zurich' });
    expect(accented.map((j) => j.id)).toEqual(['6']);

    // Backend 'onsite' matches UI 'in_person' filter
    const onsite = filterJobs(rich, { workModel: 'in_person' });
    expect(onsite.map((j) => j.id)).toEqual(['2', '6']);

    // Normalized employment type ('Full-time' <-> 'full_time')
    const fullTime = filterJobs(rich, { employmentType: 'full_time' });
    expect(fullTime.map((j) => j.id)).toEqual(['1', '6']);

    // Provider filter also matches ats_source
    const gh = filterJobs(rich, { provider: 'greenhouse' });
    expect(gh.map((j) => j.id)).toEqual(['1', '6']);
  });

  it('filters by salary only', () => {
    const withSalary = filterJobs(normalized, { salaryOnly: true });
    expect(withSalary).toHaveLength(2);
    expect(withSalary.map((j) => j.id)).toEqual(['1', '3']);
  });

  it('filters by Nigerian boards only', () => {
    const nigerian = filterJobs(normalized, { nigerianOnly: true });
    expect(nigerian).toHaveLength(1);
    expect(nigerian[0].provider).toBe('jobberman');
  });

  it('filters by applicant-country eligibility while preserving unknown when requested', () => {
    const mixedJobs: JobListing[] = [
      {
        ...sampleJobs[0],
        id: 'elig-worldwide',
        eligibility: { classification: 'worldwide', global_remote_explicit: true },
      },
      {
        ...sampleJobs[0],
        id: 'elig-us-only',
        eligibility: {
          classification: 'country_restricted',
          allowed_country_codes: ['US'],
          residence_restriction_confirmed: true,
        },
      },
      {
        ...sampleJobs[0],
        id: 'elig-unknown',
        eligibility: { classification: 'unknown' },
      },
    ];

    const forNigeria = mixedJobs.map((j) => normalizeJob(j, Date.now(), 'NG'));
    expect(
      filterJobs(forNigeria, { applicantCountry: 'NG', eligibilityFilter: 'eligible_and_unknown' }).map((j) => j.id)
    ).toEqual(['elig-worldwide', 'elig-unknown']);
    expect(
      filterJobs(forNigeria, { applicantCountry: 'NG', eligibilityFilter: 'eligible' }).map((j) => j.id)
    ).toEqual(['elig-worldwide']);
    expect(
      filterJobs(forNigeria, { applicantCountry: 'NG', eligibilityFilter: 'unknown' }).map((j) => j.id)
    ).toEqual(['elig-unknown']);
    expect(
      filterJobs(forNigeria, { applicantCountry: 'NG', eligibilityFilter: 'restricted' }).map((j) => j.id)
    ).toEqual(['elig-us-only']);

    // Re-evaluating same raw list for US flips elig-us-only to eligible
    const forUs = mixedJobs.map((j) => normalizeJob(j, Date.now(), 'US'));
    expect(
      filterJobs(forUs, { applicantCountry: 'US', eligibilityFilter: 'eligible' }).map((j) => j.id)
    ).toEqual(['elig-worldwide', 'elig-us-only']);
  });
});
