import { describe, it, expect } from 'vitest';
import {
  formatSalary,
  formatJobType,
  formatWorkModel,
  formatWorkModelLabel,
  normalizeWorkModelKind,
  formatRelativeTime,
  hasSalary,
  hasAnySalary,
  extractDomain,
  openPosting,
  formatCompanyDisplayName,
  formatPostingDate,
  formatEligibility,
  normalizeJob,
  preserveMarkdownLineBreaks,
  toSafeExternalUrl,
  EMPTY_VALUE,
} from '../normalize';
import type { JobListing } from '../../types';

describe('normalize utilities', () => {
  it('formats salary with minimum and maximum correctly', () => {
    const salary = { minimum: 100000, maximum: 140000, currency: 'USD', period: 'year' };
    expect(formatSalary(salary, 'table')).toBe('USD 100,000 – 140,000 / year');
  });

  it('formats Nigerian-shaped salary objects, null currency objects, and legacy strings without throwing', () => {
    // 1. Nigerian-shaped salary object (NGN, month)
    const ngnSalary = { minimum: 150000, maximum: 250000, currency: 'NGN', period: 'month' };
    expect(formatSalary(ngnSalary, 'table')).toBe('NGN 150,000 – 250,000 / month');
    expect(formatSalary(ngnSalary, 'detail')).toBe('NGN 150,000 – 250,000 / month');

    // 2. Salary object with currency: null
    const nullCurrSalary = { minimum: 150000, maximum: 250000, currency: null, period: 'month' };
    expect(formatSalary(nullCurrSalary, 'table')).toBe('150,000 – 250,000 / month');
    expect(formatSalary(nullCurrSalary, 'detail')).toBe('150,000 – 250,000 / month');

    // 3. Legacy string salary
    const legacySalary = 'N150,000 - N250,000 monthly';
    expect(formatSalary(legacySalary as any, 'table')).toBe('N150,000 - N250,000 monthly');
    expect(formatSalary(legacySalary as any, 'detail')).toBe('N150,000 - N250,000 monthly');
  });

  it('uses unified empty value "—" for missing salary in table mode, and "Not disclosed" in detail mode', () => {
    expect(formatSalary(null, 'table')).toBe(EMPTY_VALUE);
    expect(formatSalary(null, 'detail')).toBe('Not disclosed');
    expect(formatSalary(undefined, 'table')).toBe(EMPTY_VALUE);
  });

  it('detects disclosed salary accurately with hasSalary and hasAnySalary', () => {
    expect(hasSalary(null)).toBe(false);
    expect(hasSalary('Not listed')).toBe(false);
    expect(hasSalary({ minimum: 50000, maximum: 80000 })).toBe(true);
    expect(hasSalary('NGN 500,000 / month')).toBe(true);

    expect(hasAnySalary([{ salary: null } as any, { salary: 'Unknown' } as any])).toBe(false);
    expect(hasAnySalary([{ salary: null } as any, { salary: { minimum: 75000 } } as any])).toBe(true);
  });

  it('formats work models with unified empty values in table mode and shared spelling normalization', () => {
    expect(formatWorkModel('remote', 'table')).toBe('Remote');
    expect(formatWorkModel('hybrid', 'table')).toBe('Hybrid');
    expect(formatWorkModel('in_person', 'table')).toBe('In-person');
    expect(formatWorkModel('onsite', 'table')).toBe('In-person');
    expect(formatWorkModel('on-site', 'table')).toBe('In-person');
    expect(formatWorkModel('in person', 'table')).toBe('In-person');
    expect(formatWorkModel(null, 'table')).toBe(EMPTY_VALUE);
    expect(formatWorkModel(null, 'detail')).toBe('Not specified');

    expect(normalizeWorkModelKind('REMOTE')).toBe('remote');
    expect(normalizeWorkModelKind(' Hybrid ')).toBe('hybrid');
    expect(normalizeWorkModelKind('onsite')).toBe('in_person');
    expect(normalizeWorkModelKind('on-site')).toBe('in_person');
    expect(normalizeWorkModelKind('on site')).toBe('in_person');
    expect(normalizeWorkModelKind('in person')).toBe('in_person');
    expect(normalizeWorkModelKind('in-person')).toBe('in_person');
    expect(normalizeWorkModelKind('  In   Person  ')).toBe('in_person');
    expect(normalizeWorkModelKind('unknown')).toBeNull();
    expect(normalizeWorkModelKind('')).toBeNull();
    expect(normalizeWorkModelKind(null)).toBeNull();

    expect(formatWorkModelLabel('on-site')).toBe('In-person');
    expect(formatWorkModelLabel('onsite')).toBe('In-person');
    expect(formatWorkModelLabel('in person')).toBe('In-person');
    expect(formatWorkModelLabel('flexible')).toBeNull();
  });

  it('formats job types with unified empty values in table mode', () => {
    expect(formatJobType('full_time', 'table')).toBe('Full-time');
    expect(formatJobType('contract', 'table')).toBe('Contract');
    expect(formatJobType(null, 'table')).toBe(EMPTY_VALUE);
    expect(formatJobType(null, 'detail')).toBe('Not specified');
  });

  it('formats relative time accurately', () => {
    const now = Date.now();
    expect(formatRelativeTime(now - 10000)).toBe('just now');
    expect(formatRelativeTime(now - 3600000 * 2)).toBe('2h ago');
    expect(formatRelativeTime(now - 86400000 * 3)).toBe('3d ago');
  });

  it('extracts host domain cleanly', () => {
    expect(extractDomain('https://boards.greenhouse.io/acme/jobs/123')).toBe('boards.greenhouse.io');
    expect(extractDomain('https://www.jobberman.com/listings/123')).toBe('jobberman.com');
    expect(extractDomain('')).toBe('');
  });

  it('extracts email address cleanly from mailto URIs without throwing', () => {
    expect(extractDomain('mailto:hr@avtne.com?subject=Chinese%20Translator')).toBe('hr@avtne.com');
    expect(extractDomain('mailto:careers@example.ng')).toBe('careers@example.ng');
    expect(extractDomain('mailto:recruitment.lead@domain.co.uk?subject=DevOps')).toBe('recruitment.lead@domain.co.uk');
  });

  it('dispatches openPosting with location redirect for mailto and window.open for URLs', () => {
    const visited: string[] = [];
    const markVisited = (url: string) => visited.push(url);

    // 1. Mailto target
    const mailtoRes = openPosting('mailto:hr@avtne.com?subject=Chinese%20Translator', markVisited);
    expect(mailtoRes).toEqual({
      method: 'location',
      url: 'mailto:hr@avtne.com?subject=Chinese%20Translator',
    });
    expect(visited).toContain('mailto:hr@avtne.com?subject=Chinese%20Translator');

    // 2. HTTP web URL target
    const webRes = openPosting('https://jobs.ashbyhq.com/lemfi/40eac9dd', markVisited);
    expect(webRes).toEqual({
      method: 'open',
      url: 'https://jobs.ashbyhq.com/lemfi/40eac9dd',
    });
    expect(visited).toContain('https://jobs.ashbyhq.com/lemfi/40eac9dd');
  });

  it('normalizes full job listing with fallbacks and clean text', () => {
    const raw: JobListing = {
      id: 'test:1',
      provider: 'greenhouse',
      title: '  Senior Platform Architect  ',
      company: 'Acme Corp',
      location: ' Lagos, Nigeria ',
      salary: null,
      work_model: 'remote',
      employment_type: 'full_time',
      posted_at: '2026-09-15T12:00:00Z',
      apply_url: 'https://example.com/apply',
      source_url: 'https://example.com/job',
      data_source: 'ats',
    };

    const norm = normalizeJob(raw, new Date('2026-09-15T14:00:00Z').getTime());
    expect(norm.displayTitle).toBe('Senior Platform Architect');
    expect(norm.displayLocation).toBe('Lagos, Nigeria');
    expect(norm.displaySalary).toBe(EMPTY_VALUE);
    expect(norm.displayEmployment).toBe('Full-time');
    expect(norm.displayLocationType).toBe('Remote');
    expect(norm.displayWorkModel).toBe('Remote');
    expect(norm.displayCompany).toBe('Acme Corp');
    expect(norm.relativePostedDate).toBe('Today');
  });

  it('safely formats company names without mutating raw data', () => {
    expect(formatCompanyDisplayName('HugeInc')).toEqual({
      display: 'Huge Inc',
      isModified: true,
      raw: 'HugeInc',
    });
    expect(formatCompanyDisplayName('cloud-nine')).toEqual({
      display: 'Cloud Nine',
      isModified: true,
      raw: 'cloud-nine',
    });
    expect(formatCompanyDisplayName('acme_labs')).toEqual({
      display: 'Acme Labs',
      isModified: true,
      raw: 'acme_labs',
    });
    expect(formatCompanyDisplayName('Apple')).toEqual({
      display: 'Apple',
      isModified: false,
      raw: 'Apple',
    });
    expect(formatCompanyDisplayName('Acme Corporation')).toEqual({
      display: 'Acme Corporation',
      isModified: false,
      raw: 'Acme Corporation',
    });
    expect(formatCompanyDisplayName(null)).toEqual({
      display: EMPTY_VALUE,
      isModified: false,
      raw: '',
    });
  });

  it('formats posting dates into relative and ISO labels with a fixed clock', () => {
    const fixedNow = new Date('2026-09-18T12:00:00Z').getTime();
    expect(formatPostingDate('2026-09-18T08:00:00Z', fixedNow).relative).toBe('Today');
    expect(formatPostingDate('2026-09-15T12:00:00Z', fixedNow).relative).toBe('3d ago');
    expect(formatPostingDate('2026-08-10T12:00:00Z', fixedNow).relative).toBe('Aug 10');
    expect(formatPostingDate('2025-10-01T12:00:00Z', fixedNow).relative).toBe('Oct 1, 2025');
    expect(formatPostingDate(null, fixedNow).relative).toBe(EMPTY_VALUE);
  });

  it('formats eligibility neutrally when country is unset and dynamically when selected', () => {
    expect(formatEligibility(null)).toBeNull();
    expect(
      formatEligibility({
        physical_location_country: 'Canada',
        nigeria_eligible: null,
        facts: [],
      })
    ).toBeNull();

    const authOnlyElig = {
      physical_location_country: 'United States',
      work_authorization_required: ['United States'],
      visa_sponsorship_status: 'not_available',
      nigeria_eligible: null,
      nigeria_eligibility_reason:
        'Discloses United States work authorization / no sponsorship without confirmed residence or physical attendance restriction.',
      facts: [],
    };
    const authUnset = formatEligibility(authOnlyElig);
    expect(authUnset).not.toBeNull();
    expect(authUnset?.status).toBeNull();
    expect(authUnset?.statusLabel).toBeNull();
    expect(authUnset?.nigeriaStatusLabel).toBeNull();
    expect(authUnset?.items).toEqual(
      expect.arrayContaining([
        { label: 'Work authorization', value: 'United States' },
        { label: 'Visa sponsorship', value: 'Not available' },
      ])
    );

    const tunisiaElig = {
      physical_location_country: 'Tunisia',
      allowed_residence_countries: ['Tunisia'],
      residence_restriction_confirmed: true,
      nigeria_eligible: false,
      nigeria_eligibility_reason: 'Applicant residence restricted to Tunisia.',
      facts: [],
    };
    // Without selected country -> never assumes Nigeria
    const tunisiaUnset = formatEligibility(tunisiaElig, '');
    expect(tunisiaUnset?.status).toBeNull();
    expect(tunisiaUnset?.nigeriaStatusLabel).toBeNull();
    expect(tunisiaUnset?.scopeLabel).toBe('Tunisia only');

    // Selecting NG -> restricted; selecting TN -> eligible
    const tunisiaForNg = formatEligibility(tunisiaElig, 'NG', 'remote', 'Remote');
    expect(tunisiaForNg?.status).toBe('restricted');
    expect(tunisiaForNg?.statusLabel).toBe('Not eligible from Nigeria');
    expect(tunisiaForNg?.nigeriaStatusLabel).toBe('Not eligible from Nigeria');
    expect(tunisiaForNg?.items).toEqual(
      expect.arrayContaining([{ label: 'Residence requirement', value: 'Tunisia' }])
    );

    const tunisiaForTn = formatEligibility(tunisiaElig, 'TN', 'remote', 'Remote');
    expect(tunisiaForTn?.status).toBe('eligible');
    expect(tunisiaForTn?.statusLabel).toBe('Eligible from Tunisia');
    expect(tunisiaForTn?.nigeriaStatusLabel).toBeNull();

    const globalContractor = formatEligibility(
      {
        global_remote_explicit: true,
        employment_arrangement: 'contractor',
        nigeria_eligible: true,
        nigeria_eligibility_reason: 'Explicitly open worldwide / work from anywhere.',
        facts: [],
      },
      'NG',
      'remote',
      'Worldwide'
    );
    expect(globalContractor?.status).toBe('eligible');
    expect(globalContractor?.nigeriaStatusLabel).toBe('Eligible from Nigeria');
    expect(globalContractor?.combinedLabel).toBe('Remote · Worldwide');
    expect(globalContractor?.items).toEqual(
      expect.arrayContaining([
        { label: 'Residence requirement', value: 'Global (anywhere)' },
        { label: 'Engagement', value: 'Contractor / B2B' },
      ])
    );
  });

  it('preserves single-newline prose breaks without altering lists, headings, or tables', () => {
    const input = [
      '### Job Summary',
      'Salary: ₦250,000 - ₦400,000',
      'Location: Lagos, Nigeria',
      '',
      '- Maintain APIs',
      '- Write tests',
      '',
      '| Tier | Pay |',
      '| --- | --- |',
      '| L4 | ₦300k |',
    ].join('\n');

    const out = preserveMarkdownLineBreaks(input);
    expect(out).toContain('### Job Summary\nSalary: ₦250,000 - ₦400,000  \nLocation: Lagos, Nigeria');
    expect(out).toContain('- Maintain APIs\n- Write tests');
    expect(out).toContain('| Tier | Pay |\n| --- | --- |\n| L4 | ₦300k |');
  });

  it('blocks unsafe URI schemes in toSafeExternalUrl and openPosting', () => {
    expect(toSafeExternalUrl('https://boards.greenhouse.io/acme/jobs/1')).toBe(
      'https://boards.greenhouse.io/acme/jobs/1'
    );
    expect(toSafeExternalUrl('http://example.com/jobs/1')).toBe('http://example.com/jobs/1');
    expect(toSafeExternalUrl('mailto:jobs@example.com')).toBeNull();
    expect(toSafeExternalUrl('mailto:jobs@example.com', { allowMailto: true })).toBe(
      'mailto:jobs@example.com'
    );
    expect(toSafeExternalUrl('javascript:alert(1)')).toBeNull();
    expect(toSafeExternalUrl('JAVASCRIPT:alert(1)', { allowMailto: true })).toBeNull();
    expect(toSafeExternalUrl('data:text/html,<script>alert(1)</script>')).toBeNull();
    expect(toSafeExternalUrl('vbscript:msgbox(1)')).toBeNull();
    expect(toSafeExternalUrl('https://example.com/a\nb')).toBeNull();

    const visited: string[] = [];
    const blocked = openPosting('javascript:alert(1)', (u) => visited.push(u));
    expect(blocked).toEqual({ method: 'open', url: '' });
    expect(visited).toEqual([]);
  });
});
