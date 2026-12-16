import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { AdminDashboard } from '../../components/AdminDashboard';
import { AdminBoardsSection, AdminJobsSection } from '../../components/admin/AdminBoardsAndJobs';
import { AdminControlsSection, AdminAuditSection } from '../../components/admin/AdminControlsAndAudit';
import { AdminSearchTelemetry } from '../../components/admin/AdminSearchTelemetry';
import { TelemetryDeck } from '../../components/TelemetryDeck';
import { Footer } from '../../components/Footer';
import { ChangelogPage } from '../../pages/ChangelogPage';
import { TakedownPage } from '../../pages/TakedownPage';
import { ContactPage } from '../../pages/ContactPage';
import { resolveRoute, routeToPath } from '../router';
import { submitJobReport } from '../reportLink';

describe('AdminDashboard, Job Reports, and Compact Mobile Footer', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders zero-noise AdminDashboard shell with 7-section left rail and manual controls', () => {
    const html = renderToStaticMarkup(
      <AdminDashboard onOpenSearchWorkspace={() => {}} onLogout={() => {}} />
    );

    expect(html).toContain('data-testid="admin-operations-dashboard"');
    expect(html).toContain('Operations Control Center');
    expect(html).toContain('Overview');
    expect(html).toContain('Boards');
    expect(html).toContain('Jobs');
    expect(html).toContain('Companies');
    expect(html).toContain('QA Reports');
    expect(html).toContain('Controls');
    expect(html).toContain('Audit Log');
    expect(html).toContain('Poll due boards (5)');
    expect(html).toContain('Run eligibility enricher');
    expect(html).toContain('Sync global &amp; RSS feeds');
    expect(html).toContain('Sync companies from jobs');
    expect(html).toContain('Flush search cache');
    expect(html).toContain('Inventory by source');
    expect(html).toContain('Sign out');
    expect(html).not.toContain('/ admin');
    expect(html).not.toContain('bg-[var(--neon)] shrink-0');
    expect(html).not.toContain('font-mono');
    expect(html).toContain('data-slot="table"');
  });

  it('renders zero-noise TelemetryDeck with real per-source counts, dropped reasons, and interactive source filter', () => {
    const html = renderToStaticMarkup(
      <TelemetryDeck
        metrics={{
          total: 2,
          search_time_ms: 420,
          pages_fetched: 6,
          serper_queries_used: 1,
          serper_cache_hits: 3,
          cached: false,
          providers_searched: ['greenhouse', 'lever', 'ashby'],
          providers_skipped: ['workday'],
          dropped_count: { stale: 9, duplicate: 4 },
        }}
        totalResults={2}
        jobs={[
          {
            id: 'gh:stripe:1',
            title: 'Frontend Engineer',
            company: 'Stripe',
            apply_url: 'https://boards.greenhouse.io/stripe/jobs/1',
            source_url: 'https://boards.greenhouse.io/stripe/jobs/1',
            provider: 'greenhouse',
            data_source: 'api',
          },
          {
            id: 'gh:paystack:2',
            title: 'Backend Engineer',
            company: 'Paystack',
            apply_url: 'https://boards.greenhouse.io/paystack/jobs/2',
            source_url: 'https://boards.greenhouse.io/paystack/jobs/2',
            provider: 'greenhouse',
            data_source: 'api',
          },
        ]}
        activeProvider="greenhouse"
        onSelectProvider={() => {}}
        isOpen={true}
        showSummaryStrip={false}
      />
    );

    expect(html).toContain('data-testid="telemetry-deck"');
    expect(html).toContain('0.42s');
    expect(html).toContain('greenhouse');
    expect(html).toContain('100%');
    expect(html).toContain('Skipped');
    expect(html).toContain('stale');
    expect(html).toContain('Clear source filter');
    expect(html).toContain('View raw payload');
    expect(html).not.toContain('SQLite Persistent Cache');
    expect(html).not.toContain('ATS nodes');
  });

  it('renders minimal AdminSearchTelemetry with single header, Results/Telemetry tabs, and zero public nav clutter', () => {
    const html = renderToStaticMarkup(
      <AdminSearchTelemetry
        onBackToDashboard={() => {}}
        onLogout={() => {}}
        searchParams={{ keywords: 'Frontend', location: '', workModel: 'any', postAge: '7' }}
        setSearchParams={() => {}}
        onSubmit={() => {}}
        onCancelSearch={() => {}}
        isStreaming={false}
        loadingMessage=""
        errorMessage=""
        applicantCountry="NG"
        onChangeApplicantCountry={() => {}}
        rawResults={[]}
        filteredResults={[]}
        metrics={{ total: 0, search_time_ms: 380, providers_searched: ['greenhouse'] }}
        tableSearch=""
        setTableSearch={() => {}}
        providerFilter=""
        setProviderFilter={() => {}}
        remoteFilter=""
        setRemoteFilter={() => {}}
        eligibilityFilter=""
        setEligibilityFilter={() => {}}
        availableProviders={['greenhouse']}
        onClearFilters={() => {}}
      />
    );

    expect(html).toContain('data-testid="admin-search-telemetry"');
    expect(html).toContain('Operations');
    expect(html).toContain('Search &amp; telemetry');
    expect(html).toContain('Results');
    expect(html).toContain('Telemetry');
    expect(html).toContain('0.38s');
    expect(html).not.toContain('How it works');
    expect(html).not.toContain('divide-y');
    expect(html).not.toContain('font-mono');
    expect(html).toContain('data-slot="tabs"');
    expect(html).toContain('data-slot="table"');
  });

  it('renders Boards, Jobs, Controls, and Audit sub-sections cleanly', () => {
    const boardsHtml = renderToStaticMarkup(
      <AdminBoardsSection
        boards={[
          {
            id: 1,
            company_name: 'Stripe',
            company_slug: 'stripe',
            ats_provider: 'greenhouse',
            board_token: 'stripe',
            board_url: 'https://boards.greenhouse.io/stripe',
            verification_status: 'verified',
            monitoring_capability: 'supported',
            active_job_count: 142,
            failure_count: 0,
            last_successful_check: 1730000000,
            next_scheduled_check: 1730003600,
            is_due: false,
          },
        ]}
        boardQuery=""
        boardFilter="all"
        busyKey={null}
        onChangeQuery={() => {}}
        onChangeFilter={() => {}}
        onSearch={() => {}}
        onBoardAction={() => {}}
        onAddBoard={async () => true}
      />
    );
    expect(boardsHtml).toContain('Tracked Boards');
    expect(boardsHtml).toContain('Stripe');
    expect(boardsHtml).toContain('Add board');
    expect(boardsHtml).toContain('data-slot="tabs"');
    expect(boardsHtml).toContain('data-slot="table"');
    expect(boardsHtml).not.toContain('font-mono');

    const jobsHtml = renderToStaticMarkup(
      <AdminJobsSection
        jobs={[
          {
            job_id: 'gh:stripe:1',
            title: 'Staff Frontend Engineer',
            company: 'Stripe',
            location: 'Remote',
            provider: 'greenhouse',
            work_model: 'remote',
            salary: '$180k',
            status: 'active',
            enrichment_state: 'published',
            eligibility: 'worldwide',
            llm_checked: true,
            posted_at: '2026-12-01T00:00:00Z',
            first_discovered_at: 1730000000,
            last_checked_at: 1730000000,
          },
        ]}
        totalCount={50090}
        jobQuery="frontend"
        jobCompany="Stripe"
        jobProvider="greenhouse"
        jobWorkModel="remote"
        jobStatus="all"
        jobOffset={0}
        jobLimit={100}
        busyKey={null}
        onChangeQuery={() => {}}
        onChangeStatus={() => {}}
        onChangeCompany={() => {}}
        onChangeProvider={() => {}}
        onChangeWorkModel={() => {}}
        onChangeEnrichment={() => {}}
        onChangeSort={() => {}}
        onChangeOffset={() => {}}
        onChangeLimit={() => {}}
        onSearch={() => {}}
        onFilterCompany={() => {}}
        onFilterProvider={() => {}}
        onClearFilters={() => {}}
        onSetJobStatus={() => {}}
        onRequeueJob={() => {}}
        onBatchAction={async () => {}}
      />
    );
    expect(jobsHtml).toContain('Jobs Inspector');
    expect(jobsHtml).toContain('Staff Frontend Engineer');
    expect(jobsHtml).toContain('50,090');
    expect(jobsHtml).toContain('Company: Stripe');
    expect(jobsHtml).toContain('Clear filters');
    expect(jobsHtml).toContain('greenhouse');
    expect(jobsHtml).not.toContain('divide-y');
    expect(jobsHtml).not.toContain('font-mono');
    expect(jobsHtml).toContain('data-slot="checkbox"');

    const controlsHtml = renderToStaticMarkup(
      <AdminControlsSection
        config={{
          enforce_hard_publish_gate: false,
          gemini_free_tier_mode: true,
          gemini_model: 'gemini-3.5-flash-lite',
          gemini_fallback_models: 'gemini-3.1-flash-lite',
          gemini_free_call_interval_seconds: 7.0,
          gemini_free_max_calls_per_run: 30,
          gemini_monthly_budget_usd: 8.0,
          gemini_daily_budget_usd: 0.26,
          jobberman_enabled: true,
          simplify_jobs_enabled: true,
          stapply_parquet_enabled: true,
          universal_feeds_enabled: true,
          serper_mode: 'fallback',
          relevance_mode: 'filter',
          block_ai_training_crawlers: false,
          gemini_configured: true,
          google_indexing_configured: false,
          indexnow_configured: false,
          discord_configured: false,
          telegram_configured: false,
        }}
        fxRates={[{ currency: 'NGN', usd_per_unit: 0.000645, source: 'ecb', updated_at: 1730000000 }]}
        busyKey={null}
        onPatchConfig={async () => {}}
        onPushIndex={async () => {}}
        onSyncFx={async () => {}}
      />
    );
    expect(controlsHtml).toContain('Runtime Controls');
    expect(controlsHtml).toContain('Hard publish gate');
    expect(controlsHtml).toContain('Gemini Free Tier mode');
    expect(controlsHtml).toContain('Push indexing ping');
    expect(controlsHtml).toContain('NGN');
    expect(controlsHtml).toContain('data-slot="switch"');
    expect(controlsHtml).not.toContain('font-mono');

    const auditHtml = renderToStaticMarkup(
      <AdminAuditSection
        entries={[
          {
            id: '1',
            created_at: 1730000000,
            action: 'sync_companies',
            target: 'companies',
            summary: 'Backfilled 258 companies from active monitored jobs',
          },
        ]}
      />
    );
    expect(auditHtml).toContain('Audit Log');
    expect(auditHtml).toContain('sync_companies');
    expect(auditHtml).toContain('Backfilled 258 companies');
    expect(auditHtml).toContain('data-slot="table"');
    expect(auditHtml).not.toContain('font-mono');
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

  it('routes and renders plain-English ChangelogPage with zero commit counts or dev jargon', () => {
    expect(resolveRoute('/changelog')).toBe('changelog');
    expect(routeToPath('changelog')).toBe('/changelog');

    const html = renderToStaticMarkup(<ChangelogPage onNavigate={() => {}} />);
    expect(html).toContain('data-testid="changelog-page"');
    expect(html).toContain('Changelog');
    expect(html).toContain('Last updated:');
    expect(html).toContain('Start searching');
    expect(html).not.toMatch(/\bcommits?\b/i);
    expect(html).not.toMatch(/\b(?:feat|fix|perf|chore|refactor)\(/i);
    expect(html).not.toContain('\u2014');
    expect(html).not.toMatch(/github/i);
  });

  it('routes and renders TakedownPage matching Privacy/Terms editorial design', () => {
    expect(resolveRoute('/takedown')).toBe('takedown');
    expect(routeToPath('takedown')).toBe('/takedown');

    const html = renderToStaticMarkup(<TakedownPage onNavigate={() => {}} />);
    expect(html).toContain('data-testid="takedown-page"');
    expect(html).toContain('Listing removal');
    expect(html).toContain('Last updated:');
    expect(html).toContain('In plain words');
    expect(html).toContain('What to include in your email');
    expect(html).toContain('What happens next');
    expect(html).toContain('href="mailto:richmondsogo@gmail.com');
    expect(html).toContain('href="/contact"');
    expect(html).not.toContain('<form');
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
