import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { AdminDashboard } from '../../components/AdminDashboard';
import { Footer } from '../../components/Footer';
import { ChangelogPage } from '../../pages/ChangelogPage';
import { parseChangelog } from '../changelogParser';
import { ContactPage } from '../../pages/ContactPage';
import { resolveRoute, routeToPath } from '../router';
import { submitJobReport } from '../reportLink';

describe('AdminDashboard, Job Reports, and Compact Mobile Footer', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders AdminDashboard operations controls, panels, and navigation', () => {
    const html = renderToStaticMarkup(
      <AdminDashboard onOpenSearchWorkspace={() => {}} onLogout={() => {}} />
    );

    expect(html).toContain('data-testid="admin-operations-dashboard"');
    expect(html).toContain('ADMIN');
    expect(html).toContain('Operations Control Center');
    expect(html).toContain('Search &amp; telemetry');
    expect(html).toContain('Sign out');
    expect(html).toContain('Manual triggers');
    expect(html).toContain('Run board monitor (5 boards)');
    expect(html).toContain('Run eligibility enricher');
    expect(html).toContain('Sync daily FX rates');
    expect(html).toContain('Reap 48h batches &amp; prune Neon');
    expect(html).toContain('User QA reports queue');
    expect(html).toContain('Export golden eval JSON');
    expect(html).toContain('Employer directory &amp; takedown kill-switch');
  });

  it('submits user job reports to /api/reports and returns parsed auto-hide status', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ ok: true, report_count: 2, auto_hidden: true }),
    });
    vi.stubGlobal('fetch', fetchMock);

    const result = await submitJobReport({
      jobId: 'job-123',
      reason: 'broken_link',
      details: 'Employer page returned 404',
    });

    expect(result).toEqual({ ok: true, reportCount: 2, autoHidden: true });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain('/api/reports');
    expect(init.method).toBe('POST');
    expect(JSON.parse(init.body)).toEqual({
      job_id: 'job-123',
      reason: 'broken_link',
      details: 'Employer page returned 404',
    });
  });

  it('renders Footer with tight mobile spacing, clean UTF-8 copyright, and 44px mobile touch targets', () => {
    const html = renderToStaticMarkup(
      <Footer onNavigate={() => {}} onOpenSavedShortlist={() => {}} onOpenShortcuts={() => {}} />
    );

    expect(html).toContain('© 2026 Bottom Pot');
    expect(html).not.toContain('Â©');
    expect(html).not.toContain('Â·');
    expect(html).toContain('href="/changelog"');
    expect(html).toContain('Changelog');
    expect(html).toContain('py-6 md:py-24 flex flex-col gap-4 md:gap-16');
    expect(html).toContain('max-md:-my-1.5');
    expect(html).toContain('max-md:min-h-11');
  });

  it('routes and renders ChangelogPage from CHANGELOG.md with zero em dashes or GitHub links', () => {
    expect(resolveRoute('/changelog')).toBe('changelog');
    expect(routeToPath('changelog')).toBe('/changelog');

    const parsed = parseChangelog('## 2026-12-15 (2 commits)\n### Features\n- Added search\n');
    expect(parsed).toHaveLength(1);
    expect(parsed[0].sections[0].items).toEqual(['Added search']);

    const html = renderToStaticMarkup(<ChangelogPage onNavigate={() => {}} />);
    expect(html).toContain('data-testid="changelog-page"');
    expect(html).toContain('Changelog');
    expect(html).toContain('Product updates');
    expect(html).toContain('Full history');
    expect(html).toContain('Start searching');
    expect(html).not.toContain('\u2014');
    expect(html).not.toMatch(/github/i);
  });

  it('renders clean editorial ContactPage with pre-filled shortcuts, takedown link, and all compliance invariants', () => {
    const html = renderToStaticMarkup(<ContactPage onNavigate={() => {}} />);
    expect(html).toContain('data-testid="contact-page"');
    expect(html).toContain('data-testid="contact-direct-email"');
    expect(html).toContain('Get in touch.');
    expect(html).toContain('Common reasons to write');
    expect(html).toContain('Report a broken link');
    expect(html).toContain('Wrong country label');
    expect(html).toContain('Suggest a hiring board');
    expect(html).toContain('Employer listing removal');
    expect(html).toContain('href="/takedown"');
    expect(html).toContain('href="/changelog"');
    expect(html).not.toContain('<form');
    expect(html).not.toContain('\u2014');
    expect(html).not.toMatch(/github/i);
  });
});
