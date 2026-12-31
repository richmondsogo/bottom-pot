import React, { Suspense, lazy } from 'react';
import { RefreshCw } from 'lucide-react';
import { LogoSymbol } from './BottomPotLogo';
import { AdminBoardsSection } from './admin/AdminBoardsSection';
import { AdminCompaniesSection } from './admin/AdminCompaniesSection';
import { AdminAuditSection, AdminControlsSection } from './admin/AdminControlsAndAudit';
import { AdminJobsSection } from './admin/AdminJobsSection';
import { AdminOverviewSection } from './admin/AdminOverviewSection';
import { AdminReportsSection } from './admin/AdminReportsSection';

const AdminGrowthSection = lazy(() =>
  import('./admin/AdminGrowthSection').then((m) => ({ default: m.AdminGrowthSection }))
);
import {
  ADMIN_COMPANY_PAGE_SIZE,
  useAdminDashboardState,
} from './admin/useAdminDashboardState';
import { type AdminSectionId } from './admin/adminTypes';
import { Button } from './ui/button';

export interface AdminDashboardProps {
  onOpenSearchWorkspace: () => void;
  onLogout: () => void;
}

const PRIMARY_NAV_ITEMS: Array<{ id: AdminSectionId; label: string; keyHint: string }> = [
  { id: 'overview', label: 'Overview', keyHint: '1' },
  { id: 'growth', label: 'Growth', keyHint: '2' },
  { id: 'boards', label: 'Boards', keyHint: '3' },
  { id: 'jobs', label: 'Jobs', keyHint: '4' },
  { id: 'companies', label: 'Companies', keyHint: '5' },
  { id: 'reports', label: 'QA Reports', keyHint: '6' },
];

const SYSTEM_NAV_ITEMS: Array<{ id: AdminSectionId; label: string; keyHint: string }> = [
  { id: 'controls', label: 'Controls', keyHint: '7' },
  { id: 'audit', label: 'Audit Log', keyHint: '8' },
];

const NAV_ITEMS = [...PRIMARY_NAV_ITEMS, ...SYSTEM_NAV_ITEMS];

export const AdminDashboard: React.FC<AdminDashboardProps> = ({
  onOpenSearchWorkspace,
  onLogout,
}) => {
  const s = useAdminDashboardState(NAV_ITEMS, onLogout);

  const navCounts: Partial<Record<AdminSectionId, number>> = {
    boards: s.summary?.total_boards ?? (s.boardsTotal > 0 ? s.boardsTotal : undefined),
    companies: s.companies.length > 0 ? s.companies.length : undefined,
    reports: s.summary && s.summary.open_reports_count > 0 ? s.summary.open_reports_count : undefined,
  };

  const renderNavButton = (item: { id: AdminSectionId; label: string; keyHint: string }) => {
    const active = s.section === item.id;
    const badgeCount = navCounts[item.id];
    return (
      <button
        key={item.id}
        type="button"
        onClick={() => s.setSection(item.id)}
        aria-current={active ? 'page' : undefined}
        title={`${item.label} (${item.keyHint})`}
        className={`h-9 max-md:h-11 px-3 rounded-md text-[14px] flex items-center justify-between gap-4 whitespace-nowrap transition-colors duration-140 cursor-pointer ${
          active
            ? 'bg-[var(--surface-hover)] text-[var(--ink)] font-medium'
            : 'text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]/60 font-normal'
        }`}
      >
        <span>{item.label}</span>
        {badgeCount !== undefined && (
          <span className="text-[12.5px] tabular-nums text-[var(--ink-subtle)]">
            {badgeCount.toLocaleString()}
          </span>
        )}
      </button>
    );
  };

  const toggleTheme = () => {
    const isDark = document.documentElement.classList.toggle('dark');
    try {
      localStorage.setItem('bp.theme', isDark ? 'dark' : 'light');
    } catch {
      // ignore storage errors
    }
  };

  return (
    <div
      data-testid="admin-operations-dashboard"
      className="min-h-screen w-full bg-[var(--bg)] text-[var(--ink)] font-sans flex flex-col md:flex-row"
    >
      {/* Left Navigation Rail */}
      <aside className="w-full md:w-[244px] shrink-0 border-b md:border-b-0 md:border-r border-[var(--border)] bg-[var(--bg)] flex flex-col justify-between md:sticky md:top-0 md:h-screen">
        <div className="flex flex-col">
          <div className="h-[64px] md:h-[72px] px-5 md:px-6 flex items-center justify-between gap-3">
            <div className="flex items-center gap-2.5 select-none">
              <LogoSymbol
                className="h-5 w-auto text-[var(--logo-symbol)] shrink-0"
                aria-hidden="true"
              />
              <span className="text-[15.5px] font-semibold tracking-[-0.024em] text-[var(--ink)] whitespace-nowrap">
                Bottom Pot
              </span>
            </div>
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              onClick={() => void s.refreshAll()}
              disabled={s.loading}
              aria-label="Refresh data"
              title="Refresh data (r)"
              className="text-[var(--ink-subtle)] hover:text-[var(--ink)] cursor-pointer shrink-0"
            >
              <RefreshCw className={`size-3.5 ${s.loading ? 'animate-spin' : ''}`} aria-hidden="true" />
            </Button>
          </div>

          <nav
            aria-label="Admin sections"
            className="px-4 pb-3 md:px-3.5 md:pt-2 flex md:flex-col gap-1 overflow-x-auto"
          >
            <div className="flex md:flex-col gap-0.5">{PRIMARY_NAV_ITEMS.map(renderNavButton)}</div>
            <div className="flex md:flex-col gap-0.5 md:mt-6">
              {SYSTEM_NAV_ITEMS.map(renderNavButton)}
            </div>
          </nav>
        </div>

        <div className="hidden md:flex flex-col gap-0.5 px-3.5 pb-6 pt-6">
          <button
            type="button"
            onClick={onOpenSearchWorkspace}
            className="h-9 px-3 rounded-md text-left text-[13.5px] text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]/60 transition-colors cursor-pointer"
          >
            Search &amp; telemetry
          </button>
          <button
            type="button"
            onClick={toggleTheme}
            className="h-9 px-3 rounded-md text-left text-[13.5px] text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]/60 transition-colors cursor-pointer"
          >
            Toggle theme
          </button>
          <button
            type="button"
            onClick={onLogout}
            className="h-9 px-3 rounded-md text-left text-[13.5px] text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]/60 transition-colors cursor-pointer"
          >
            Sign out
          </button>
        </div>
      </aside>

      {/* Main Content Canvas */}
      <main className="flex-1 min-w-0 px-6 sm:px-10 lg:px-14 pt-10 sm:pt-12 lg:pt-14 pb-24">
        <div className="max-w-[1040px] mx-auto flex flex-col gap-14">
          {s.loadError && (
            <div
              role="alert"
              data-testid="admin-error-banner"
              className="rounded-lg border border-[var(--destructive)]/40 bg-[var(--surface-subtle)] px-5 py-4 flex flex-wrap items-center justify-between gap-4"
            >
              <div className="flex flex-col gap-1 min-w-0">
                <p className="text-[14px] font-medium text-[var(--destructive)]">
                  Admin data could not be loaded
                </p>
                <p className="text-[13.5px] text-[var(--ink-muted)] break-words">
                  {s.loadError}
                </p>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={s.loading}
                onClick={() => void s.refreshAll()}
                className="shrink-0 cursor-pointer"
              >
                Retry
              </Button>
            </div>
          )}

          {s.section === 'overview' && (
            <AdminOverviewSection
              summary={s.summary}
              config={s.config}
              companiesCount={s.companies.length}
              sortedSources={s.sortedSources}
              auditEntries={s.auditEntries}
              busyKey={s.busyKey}
              lastOutput={s.lastOutput}
              onRunAction={s.runAction}
              onSelectSection={s.setSection}
              onOpenBoardsFor={s.openBoardsFor}
              onOpenJobsFor={s.openJobsFor}
              onOpenSearchWorkspace={onOpenSearchWorkspace}
              onLogout={onLogout}
            />
          )}

          {s.section === 'growth' && (
            <Suspense
              fallback={
                <p className="text-[14px] text-[var(--ink-subtle)] py-12">
                  Loading growth analytics…
                </p>
              }
            >
              <AdminGrowthSection onUnauthorized={onLogout} />
            </Suspense>
          )}

          {s.section === 'boards' && (
            <AdminBoardsSection
              boards={s.boards}
              totalCount={s.boardsTotal}
              counts={s.boardCounts}
              boardQuery={s.boardQuery}
              boardFilter={s.boardFilter}
              boardProvider={s.boardProvider}
              boardSort={s.boardSort}
              boardOffset={s.boardOffset}
              boardLimit={s.boardLimit}
              busyKey={s.busyKey}
              searchInputRef={s.searchInputRef}
              onChangeQuery={(q) => { s.setBoardQuery(q); s.setBoardOffset(0); }}
              onChangeFilter={(f) => { s.setBoardFilter(f); s.setBoardOffset(0); void s.loadBoards({ status: f, offset: 0 }); }}
              onChangeProvider={(p) => { s.setBoardProvider(p); s.setBoardOffset(0); void s.loadBoards({ provider: p, offset: 0 }); }}
              onChangeSort={(sort) => { s.setBoardSort(sort); s.setBoardOffset(0); void s.loadBoards({ sort, offset: 0 }); }}
              onChangeOffset={(off) => { s.setBoardOffset(off); void s.loadBoards({ offset: off }); }}
              onChangeLimit={(lim) => { s.setBoardLimit(lim); s.setBoardOffset(0); void s.loadBoards({ limit: lim, offset: 0 }); }}
              onSearch={() => void s.loadBoards({ offset: 0 })}
              onBoardAction={(id, action) => void s.handleBoardAction(id, action)}
              onAddBoard={s.handleAddBoard}
              onViewBoardJobs={(board) =>
                s.openJobsFor({
                  company: board.company_name || board.board_token,
                  provider: board.ats_provider,
                  status: 'all',
                })
              }
            />
          )}

          {s.section === 'jobs' && (
            <AdminJobsSection
              jobs={s.jobs}
              totalCount={s.jobsTotal}
              jobQuery={s.jobQuery}
              jobCompany={s.jobCompany}
              jobProvider={s.jobProvider}
              jobWorkModel={s.jobWorkModel}
              jobEnrichment={s.jobEnrichment}
              jobCategory={s.jobCategory}
              jobHygiene={s.jobHygiene}
              jobSort={s.jobSort}
              jobStatus={s.jobStatus}
              jobOffset={s.jobOffset}
              jobLimit={s.jobLimit}
              busyKey={s.busyKey}
              searchInputRef={s.searchInputRef}
              onChangeQuery={(q) => { s.setJobQuery(q); s.setJobOffset(0); }}
              onChangeStatus={(st) => { s.setJobStatus(st); s.setJobOffset(0); void s.loadJobs({ status: st, offset: 0 }); }}
              onChangeCompany={(co) => { s.setJobCompany(co); s.setJobOffset(0); void s.loadJobs({ company: co, offset: 0 }); }}
              onChangeProvider={(prov) => { s.setJobProvider(prov); s.setJobOffset(0); void s.loadJobs({ provider: prov, offset: 0 }); }}
              onChangeWorkModel={(wm) => { s.setJobWorkModel(wm); s.setJobOffset(0); void s.loadJobs({ workModel: wm, offset: 0 }); }}
              onChangeEnrichment={(enr) => { s.setJobEnrichment(enr); s.setJobOffset(0); void s.loadJobs({ enrichment: enr, offset: 0 }); }}
              onChangeCategory={(cat) => { s.setJobCategory(cat); s.setJobOffset(0); void s.loadJobs({ category: cat, offset: 0 }); }}
              onChangeHygiene={(hyg) => { s.setJobHygiene(hyg); s.setJobOffset(0); void s.loadJobs({ eligibility: hyg, offset: 0 }); }}
              onChangeSort={(sort) => { s.setJobSort(sort); s.setJobOffset(0); void s.loadJobs({ sort, offset: 0 }); }}
              onChangeOffset={(off) => { s.setJobOffset(off); void s.loadJobs({ offset: off }); }}
              onChangeLimit={(lim) => { s.setJobLimit(lim); s.setJobOffset(0); void s.loadJobs({ limit: lim, offset: 0 }); }}
              onSearch={() => void s.loadJobs({ offset: 0 })}
              onFilterCompany={(company) => s.openJobsFor({ company, status: 'all' })}
              onFilterProvider={(provider) =>
                s.openJobsFor({
                  q: s.jobQuery,
                  company: s.jobCompany,
                  provider,
                  workModel: s.jobWorkModel,
                  enrichment: s.jobEnrichment,
                  category: s.jobCategory,
                  eligibility: s.jobHygiene,
                  status: s.jobStatus,
                })
              }
              onClearFilters={() => s.openJobsFor({})}
              onSetJobStatus={(id, st) => void s.handleSetJobStatus(id, st)}
              onRequeueJob={(id) => void s.handleRequeueJob(id)}
              onBatchAction={s.handleBatchJobs}
            />
          )}

          {s.section === 'companies' && (
            <AdminCompaniesSection
              companiesCount={s.companies.length}
              visibleCompanies={s.visibleCompanies}
              pagedCompanies={s.pagedCompanies}
              companyFilter={s.companyFilter}
              setCompanyFilter={s.setCompanyFilter}
              companyQuery={s.companyQuery}
              setCompanyQuery={s.setCompanyQuery}
              companyProvider={s.companyProvider}
              setCompanyProvider={s.setCompanyProvider}
              companyProviders={s.companyProviders}
              companySort={s.companySort}
              setCompanySort={s.setCompanySort}
              safeCompanyPage={s.safeCompanyPage}
              companyTotalPages={s.companyTotalPages}
              companyPageSize={ADMIN_COMPANY_PAGE_SIZE}
              setCompanyPage={s.setCompanyPage}
              busyKey={s.busyKey}
              searchInputRef={s.searchInputRef}
              onRunAction={s.runAction}
              onToggleCompanyBlock={s.handleToggleCompanyBlock}
              onOpenJobsFor={s.openJobsFor}
            />
          )}

          {s.section === 'reports' && (
            <AdminReportsSection
              visibleReports={s.visibleReports}
              reportFilter={s.reportFilter}
              setReportFilter={s.setReportFilter}
              busyKey={s.busyKey}
              onExportEval={s.handleExportEval}
              onResolveReport={s.handleResolveReport}
              onOpenJobsFor={s.openJobsFor}
            />
          )}

          {s.section === 'controls' && (
            <AdminControlsSection
              key={
                s.config
                  ? `${s.config.gemini_model}|${s.config.gemini_fallback_models}|${s.config.serper_mode}|${s.config.relevance_mode}|${s.config.auto_discovery_max_boards}|${s.config.auto_discovery_max_db_usage_pct}|${s.config.per_board_max_active_jobs}`
                  : 'loading'
              }
              config={s.config}
              fxRates={s.fxRates}
              busyKey={s.busyKey}
              onPatchConfig={s.handlePatchConfig}
              onPushIndex={s.handlePushIndex}
              onSyncFx={() => s.runAction('Sync daily FX rates', '/api/admin/actions/sync-fx')}
            />
          )}

          {s.section === 'audit' && (
            <AdminAuditSection entries={s.auditEntries} searchInputRef={s.searchInputRef} />
          )}
        </div>
      </main>
    </div>
  );
};
