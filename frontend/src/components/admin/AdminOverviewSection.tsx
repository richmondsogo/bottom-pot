import React from 'react';
import { Button } from '../ui/button';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '../ui/table';
import { getAutoDiscoveryNotice, getSourceHealthLabel } from './adminApi';
import {
  formatRelativeTs,
  type AdminSectionId,
  type AuditEntry,
  type BoardStatusTab,
  type HealthSummary,
  type JobHygieneFilter,
  type JobStatusTab,
  type RuntimeConfig,
} from './adminTypes';

const CATEGORY_DISPLAY_LABELS: Record<string, string> = {
  engineering: 'Engineering',
  data_ai: 'Data & AI',
  design: 'Design',
  product: 'Product',
  operations: 'Operations',
  marketing_sales: 'Marketing & Sales',
  finance: 'Finance',
  other: 'Other',
};

export const MANUAL_TRIGGERS: Array<[string, string]> = [
  ['Poll due boards (5)', '/api/admin/actions/monitor?max_boards=5'],
  ['Discover ATS slugs (free)', '/api/admin/actions/discover-slugs'],
  ['Clean hollow shells', '/api/admin/actions/cleanup-hygiene'],
  ['Run eligibility enricher', '/api/admin/actions/enrich'],
  ['Sync global & RSS feeds', '/api/admin/actions/sync-feeds'],
  ['Sync companies from jobs', '/api/admin/actions/sync-companies'],
  ['Sync daily FX rates', '/api/admin/actions/sync-fx'],
  ['Reap batches & prune', '/api/admin/actions/reap-prune'],
  ['Flush search cache', '/api/admin/actions/clear-cache'],
  ['Send health digest', '/api/admin/actions/send-digest'],
];

export interface SourceHealthRow {
  name: string;
  count: number;
  share: number;
  isAlarm: boolean;
  trackedBoards: number;
  polledBoards: number;
}

interface AdminOverviewSectionProps {
  summary: HealthSummary | null;
  config: RuntimeConfig | null;
  companiesCount: number;
  sortedSources: SourceHealthRow[];
  auditEntries: AuditEntry[];
  busyKey: string | null;
  lastOutput: string | null;
  onRunAction: (label: string, path: string) => Promise<void>;
  onSelectSection: (section: AdminSectionId) => void;
  onOpenBoardsFor: (opts: { status?: BoardStatusTab; provider?: string }) => void;
  onOpenJobsFor: (opts: {
    provider?: string;
    company?: string;
    status?: JobStatusTab;
    q?: string;
    eligibility?: JobHygieneFilter;
  }) => void;
  onOpenSearchWorkspace: () => void;
  onLogout: () => void;
}

export const AdminOverviewSection: React.FC<AdminOverviewSectionProps> = ({
  summary,
  config,
  companiesCount,
  sortedSources,
  auditEntries,
  busyKey,
  lastOutput,
  onRunAction,
  onSelectSection,
  onOpenBoardsFor,
  onOpenJobsFor,
  onOpenSearchWorkspace,
  onLogout,
}) => (
  <>
    <header className="flex flex-wrap items-baseline justify-between gap-4">
      <div className="flex flex-col gap-1.5">
        <h1 className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)]">
          Operations Control Center
        </h1>
        {summary && (
          <p className="text-[14.5px] text-[var(--ink-muted)]">
            {summary.healthy ? 'Healthy' : 'Attention required'} ·{' '}
            {config?.gemini_free_tier_mode
              ? 'Gemini Free Tier'
              : summary.gemini_configured
                ? 'Gemini paid cap active'
                : 'Gemini key unset'}
          </p>
        )}
      </div>

      <div className="flex md:hidden items-center gap-3">
        <Button type="button" variant="ghost" size="sm" onClick={onOpenSearchWorkspace}>
          Search
        </Button>
        <Button type="button" variant="ghost" size="sm" onClick={onLogout}>
          Sign out
        </Button>
      </div>
    </header>

    <section aria-label="Pipeline metrics" className="grid grid-cols-2 lg:grid-cols-5 gap-x-8 gap-y-8">
      <button
        type="button"
        onClick={() => onOpenJobsFor({ status: 'active' })}
        className="group text-left flex flex-col gap-1 cursor-pointer focus-visible:outline-none"
      >
        <span className="text-[13px] font-medium text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors">
          Active jobs
        </span>
        <span className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.036em] leading-[1.04] tabular-nums text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
          {summary ? summary.total_active_jobs.toLocaleString() : '—'}
        </span>
        <span className="text-[13px] text-[var(--ink-muted)] tabular-nums">
          {summary
            ? `${summary.hydration_pct}% hydrated${
                summary.eligibility_resolved_pct !== undefined
                  ? ` · ${summary.eligibility_resolved_pct}% verified`
                  : ''
              }`
            : '—'}
        </span>
      </button>

      <button
        type="button"
        onClick={() =>
          onOpenBoardsFor({
            status: summary && (summary.failing_boards_count ?? 0) > 0 ? 'failing' : 'all',
          })
        }
        className="group text-left flex flex-col gap-1 cursor-pointer focus-visible:outline-none"
      >
        <span className="text-[13px] font-medium text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors">
          Tracked boards
        </span>
        <span className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.036em] leading-[1.04] tabular-nums text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
          {summary ? summary.total_boards.toLocaleString() : '—'}
        </span>
        <span className="text-[13px] text-[var(--ink-muted)] tabular-nums">
          {summary
            ? `${summary.due_boards} due${
                summary.failing_boards_count !== undefined
                  ? ` · ${summary.failing_boards_count} failing`
                  : ''
              }`
            : '—'}
        </span>
      </button>

      <button
        type="button"
        onClick={() => onSelectSection('controls')}
        className="group text-left flex flex-col gap-1 cursor-pointer focus-visible:outline-none"
      >
        <span className="text-[13px] font-medium text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors">
          Gemini &amp; eligibility
        </span>
        <span className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.036em] leading-[1.04] tabular-nums text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
          {summary ? `$${summary.mtd_gemini_spend_usd.toFixed(2)}` : '—'}
        </span>
        <span className="text-[13px] text-[var(--ink-muted)] tabular-nums">
          {summary
            ? summary.llm_verified_count !== undefined
              ? `${summary.llm_verified_count.toLocaleString()} LLM · ${(
                  summary.eligibility_unknown_count ?? 0
                ).toLocaleString()} pending`
              : `$${summary.month_cap_usd.toFixed(2)} cap`
            : '—'}
        </span>
      </button>

      <div className="flex flex-col gap-1">
        <span className="text-[13px] font-medium text-[var(--ink-subtle)]">
          Database storage
        </span>
        <span
          className={`text-[30px] sm:text-[34px] font-semibold tracking-[-0.036em] leading-[1.04] tabular-nums ${
            summary && (summary.db_usage_pct ?? 0) >= 80
              ? 'text-destructive'
              : 'text-[var(--ink)]'
          }`}
        >
          {summary && summary.db_size_mb !== undefined ? `${summary.db_size_mb} MB` : '—'}
        </span>
        <span className="text-[13px] text-[var(--ink-muted)] tabular-nums">
          {summary && summary.db_usage_pct !== undefined
            ? `${summary.db_usage_pct}% of ${summary.db_limit_mb ?? 512} MB`
            : '—'}
        </span>
      </div>

      <button
        type="button"
        onClick={() => onSelectSection('companies')}
        className="group text-left flex flex-col gap-1 cursor-pointer focus-visible:outline-none"
      >
        <span className="text-[13px] font-medium text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors">
          Employers
        </span>
        <span className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.036em] leading-[1.04] tabular-nums text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
          {companiesCount.toLocaleString()}
        </span>
        <span className="text-[13px] text-[var(--ink-muted)] tabular-nums">
          {summary ? `${summary.open_reports_count} open reports` : '—'}
        </span>
      </button>
    </section>

    {/* Data Hygiene & Fill-Rate Strip */}
    {summary && (
      <section aria-label="Data hygiene and fill rates" className="flex flex-col gap-4">
        <div className="flex items-baseline justify-between gap-4">
          <h2 className="text-[18px] sm:text-[20px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
            Data hygiene &amp; fill rates
          </h2>
          {summary.slug_indexer_last_run?.summary && (
            <span className="text-[12.5px] text-[var(--ink-subtle)] truncate max-w-[420px]">
              Slug indexer: {summary.slug_indexer_last_run.summary}
            </span>
          )}
        </div>
        <div className="grid grid-cols-2 lg:grid-cols-5 gap-x-8 gap-y-6 py-4 border-y border-[var(--border-subtle)]">
          <div className="flex flex-col gap-1">
            <span className="text-[12.5px] font-medium text-[var(--ink-subtle)]">Work model filled</span>
            <span className="text-[24px] font-semibold tracking-[-0.03em] tabular-nums text-[var(--ink)]">
              {summary.work_model_filled_pct !== undefined ? `${summary.work_model_filled_pct}%` : '—'}
            </span>
            <span className="text-[12.5px] text-[var(--ink-muted)] tabular-nums">
              {summary.work_model_filled_count !== undefined
                ? `${summary.work_model_filled_count.toLocaleString()} roles`
                : 'Not measured'}
            </span>
          </div>
          <div className="flex flex-col gap-1">
            <span className="text-[12.5px] font-medium text-[var(--ink-subtle)]">Pre-click eligibility</span>
            <span className="text-[24px] font-semibold tracking-[-0.03em] tabular-nums text-[var(--ink)]">
              {summary.eligibility_actionable_pct !== undefined
                ? `${summary.eligibility_actionable_pct}%`
                : summary.eligibility_resolved_pct !== undefined
                  ? `${summary.eligibility_resolved_pct}%`
                  : '—'}
            </span>
            <span className="text-[12.5px] text-[var(--ink-muted)] tabular-nums">
              Actionable signal
            </span>
          </div>
          <button
            type="button"
            onClick={() => onOpenJobsFor({ status: 'active', eligibility: 'hollow' })}
            className="group text-left flex flex-col gap-1 cursor-pointer focus-visible:outline-none"
          >
            <span className="text-[12.5px] font-medium text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors">
              Hollow shells
            </span>
            <span
              className={`text-[24px] font-semibold tracking-[-0.03em] tabular-nums transition-colors ${
                (summary.hollow_shells_count ?? 0) > 0
                  ? 'text-[var(--elig-likely-restricted-text)]'
                  : 'text-[var(--elig-eligible-text)]'
              }`}
            >
              {summary.hollow_shells_count !== undefined
                ? summary.hollow_shells_count.toLocaleString()
                : '—'}
            </span>
            <span className="text-[12.5px] text-[var(--ink-muted)]">Inspect &lt;120 chars</span>
          </button>
          <button
            type="button"
            onClick={() => onOpenJobsFor({ status: 'active', eligibility: 'leaked' })}
            className="group text-left flex flex-col gap-1 cursor-pointer focus-visible:outline-none"
          >
            <span className="text-[12.5px] font-medium text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors">
              Leaked nav chrome
            </span>
            <span
              className={`text-[24px] font-semibold tracking-[-0.03em] tabular-nums transition-colors ${
                (summary.leaked_chrome_count ?? 0) > 0
                  ? 'text-destructive'
                  : 'text-[var(--elig-eligible-text)]'
              }`}
            >
              {summary.leaked_chrome_count !== undefined
                ? summary.leaked_chrome_count.toLocaleString()
                : '—'}
            </span>
            <span className="text-[12.5px] text-[var(--ink-muted)]">Inspect RSS dumps</span>
          </button>
          <div className="flex flex-col gap-1">
            <span className="text-[12.5px] font-medium text-[var(--ink-subtle)]">Avg row size</span>
            <span className="text-[24px] font-semibold tracking-[-0.03em] tabular-nums text-[var(--ink)]">
              {summary.avg_row_kb !== undefined ? `${summary.avg_row_kb} KB` : '—'}
            </span>
            <span className="text-[12.5px] text-[var(--ink-muted)]">monitored_jobs</span>
          </div>
        </div>
        {summary.category_counts && Object.keys(summary.category_counts).length > 0 && (
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-[13px] text-[var(--ink-muted)]">
            {Object.entries(summary.category_counts)
              .sort((a, b) => b[1] - a[1])
              .map(([cat, cnt]) => (
                <span key={cat} className="inline-flex items-center gap-1.5 tabular-nums">
                  <span className="text-[var(--ink)] font-medium">
                    {CATEGORY_DISPLAY_LABELS[cat] ?? cat.replace(/_/g, ' ')}
                  </span>
                  <span className="text-[var(--ink-subtle)]">{cnt.toLocaleString()}</span>
                </span>
              ))}
          </div>
        )}
      </section>
    )}

    {summary && getAutoDiscoveryNotice(summary) && (
      <div
        role="status"
        data-testid="admin-autodiscovery-notice"
        className="px-4 py-3 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface-subtle)] flex flex-wrap items-center justify-between gap-4 text-[14px]"
      >
        <span className="text-[var(--ink)]">{getAutoDiscoveryNotice(summary)}</span>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => onOpenBoardsFor({ status: 'all' })}
          className="cursor-pointer shrink-0"
        >
          Manage boards
        </Button>
      </div>
    )}

    {summary && summary.zero_job_alarms.length > 0 && (
      <div
        role="alert"
        className="px-4 py-3 rounded-lg bg-[var(--surface-subtle)] flex flex-wrap items-center justify-between gap-4 text-[14px]"
      >
        <span className="text-[var(--ink)]">
          Zero active listings on{' '}
          <strong className="font-medium text-destructive">{summary.zero_job_alarms.join(', ')}</strong>.
        </span>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => onOpenBoardsFor({ status: 'failing', provider: summary.zero_job_alarms[0] })}
          className="cursor-pointer"
        >
          Inspect failing boards
        </Button>
      </div>
    )}

    <section className="flex flex-col gap-4">
      <h2 className="text-[18px] sm:text-[20px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
        Manual triggers
      </h2>
      <div className="flex flex-wrap gap-2.5">
        {MANUAL_TRIGGERS.map(([label, path]) => (
          <Button
            key={path}
            type="button"
            variant="outline"
            disabled={busyKey !== null}
            onClick={() => void onRunAction(label, path)}
            className="cursor-pointer"
          >
            {busyKey === path ? 'Running…' : label}
          </Button>
        ))}
      </div>
      {lastOutput && (
        <pre
          role="status"
          className="p-3.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[12.5px] font-mono text-[var(--ink-muted)] overflow-x-auto leading-relaxed"
        >
          {lastOutput}
        </pre>
      )}
    </section>

    <section className="flex flex-col gap-4">
      <h2 className="text-[18px] sm:text-[20px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
        Inventory by source
      </h2>
      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead>Source</TableHead>
            <TableHead>Active jobs</TableHead>
            <TableHead>Share</TableHead>
            <TableHead className="text-right">Health</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {sortedSources.map((src) => {
            const healthLabel = getSourceHealthLabel(src);
            return (
              <TableRow
                key={src.name}
                onClick={() => onOpenJobsFor({ provider: src.name, status: 'active' })}
                className="group cursor-pointer"
              >
                <TableCell className="text-[14.5px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                  {src.name}
                </TableCell>
                <TableCell className="text-[14px] tabular-nums text-[var(--ink)]">
                  {src.count.toLocaleString()}
                </TableCell>
                <TableCell>
                  <div className="flex items-center gap-3 min-w-[120px]">
                    <div className="h-1 w-20 rounded-full bg-[var(--border)] overflow-hidden shrink-0">
                      <div
                        className="h-full rounded-full bg-[var(--neon)]"
                        style={{ width: `${Math.min(100, src.share)}%` }}
                      />
                    </div>
                    <span className="text-[13px] tabular-nums text-[var(--ink-muted)]">{src.share}%</span>
                  </div>
                </TableCell>
                <TableCell
                  className={`text-right text-[13.5px] font-medium ${
                    healthLabel === '0-job alarm'
                      ? 'text-destructive'
                      : healthLabel === 'Healthy'
                        ? 'text-[var(--neon-text)]'
                        : 'text-[var(--ink-subtle)]'
                  }`}
                >
                  {healthLabel}
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </section>

    {auditEntries.length > 0 && (
      <section className="flex flex-col gap-3">
        <div className="flex items-center justify-between gap-4">
          <h2 className="text-[18px] sm:text-[20px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
            Recent activity
          </h2>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => onSelectSection('audit')}
            className="text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer"
          >
            View full log
          </Button>
        </div>
        <div className="flex flex-col gap-0.5">
          {auditEntries.slice(0, 5).map((entry) => (
            <div
              key={entry.id}
              className="py-2 flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 text-[13.5px]"
            >
              <div className="flex items-baseline gap-3 min-w-0">
                <span className="font-medium text-[var(--ink)] shrink-0">{entry.action}</span>
                <span className="text-[var(--ink-muted)] truncate">{entry.summary}</span>
              </div>
              <span className="text-[13px] tabular-nums text-[var(--ink-subtle)] whitespace-nowrap">
                {formatRelativeTs(entry.created_at)}
              </span>
            </div>
          ))}
        </div>
      </section>
    )}
  </>
);
