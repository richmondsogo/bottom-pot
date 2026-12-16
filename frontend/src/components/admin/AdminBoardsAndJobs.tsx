import React, { useMemo, useState } from 'react';
import { X } from 'lucide-react';
import { toast } from 'sonner';
import { apiUrl } from '../../lib/apiBase';
import {
  formatRelativeTs,
  type AdminJobDetail,
  type AdminJobRow,
  type BoardRow,
  type BoardSortKey,
  type BoardStatusTab,
  type BoardTabCounts,
  type JobEnrichmentFilter,
  type JobSortKey,
  type JobStatusTab,
  type JobWorkModelFilter,
} from './adminTypes';

const MONITORABLE_PROVIDERS = [
  'greenhouse',
  'lever',
  'ashby',
  'workable',
  'smartrecruiters',
  'teamtailor',
  'recruitee',
  'personio',
  'pinpointhq',
];

const ALL_JOB_SOURCES = [
  'greenhouse',
  'lever',
  'ashby',
  'workable',
  'smartrecruiters',
  'teamtailor',
  'recruitee',
  'personio',
  'pinpointhq',
  'myjobmag',
  'hotnigerianjobs',
  'jobberman',
  'simplify',
  'stapply',
];

interface PaginationBarProps {
  total: number;
  offset: number;
  limit: number;
  shownCount: number;
  onChangeOffset: (nextOffset: number) => void;
  onChangeLimit?: (nextLimit: number) => void;
}

const PaginationBar: React.FC<PaginationBarProps> = ({
  total,
  offset,
  limit,
  shownCount,
  onChangeOffset,
  onChangeLimit,
}) => {
  if (total === 0) return null;
  const start = offset + 1;
  const end = Math.min(total, offset + shownCount);
  const currentPage = Math.floor(offset / limit) + 1;
  const totalPages = Math.max(1, Math.ceil(total / limit));

  return (
    <div className="pt-6 flex flex-wrap items-center justify-between gap-4 text-[13.5px] text-[var(--ink-muted)]">
      <div className="flex items-center gap-4">
        <span className="tabular-nums">
          Showing <strong className="font-medium text-[var(--ink)]">{start.toLocaleString()}–{end.toLocaleString()}</strong> of{' '}
          <strong className="font-medium text-[var(--ink)]">{total.toLocaleString()}</strong>
        </span>
        {onChangeLimit && (
          <select
            aria-label="Rows per page"
            value={limit}
            onChange={(e) => onChangeLimit(Number(e.target.value))}
            className="h-8 px-2.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13px] text-[var(--ink)]"
          >
            <option value={50}>50 / page</option>
            <option value={100}>100 / page</option>
            <option value={200}>200 / page</option>
          </select>
        )}
      </div>

      {totalPages > 1 && (
        <div className="flex items-center gap-3">
          <button
            type="button"
            disabled={offset <= 0}
            onClick={() => onChangeOffset(Math.max(0, offset - limit))}
            className="h-8 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-[13px] font-medium text-[var(--ink)] cursor-pointer disabled:opacity-40 disabled:cursor-default"
          >
            Previous
          </button>
          <span className="font-mono text-[12.5px] tabular-nums text-[var(--ink-subtle)]">
            {currentPage.toLocaleString()} / {totalPages.toLocaleString()}
          </span>
          <button
            type="button"
            disabled={offset + limit >= total}
            onClick={() => onChangeOffset(offset + limit)}
            className="h-8 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-[13px] font-medium text-[var(--ink)] cursor-pointer disabled:opacity-40 disabled:cursor-default"
          >
            Next
          </button>
        </div>
      )}
    </div>
  );
};

interface AdminBoardsSectionProps {
  boards: BoardRow[];
  totalCount?: number;
  counts?: BoardTabCounts;
  boardQuery: string;
  boardFilter: BoardStatusTab;
  boardProvider?: string;
  boardSort?: BoardSortKey;
  boardOffset?: number;
  boardLimit?: number;
  busyKey: string | null;
  searchInputRef?: React.RefObject<HTMLInputElement | null>;
  onChangeQuery: (q: string) => void;
  onChangeFilter: (f: BoardStatusTab) => void;
  onChangeProvider?: (p: string) => void;
  onChangeSort?: (s: BoardSortKey) => void;
  onChangeOffset?: (offset: number) => void;
  onChangeLimit?: (limit: number) => void;
  onSearch: () => void;
  onBoardAction: (boardId: number, action: 'reset_failures' | 'force_due' | 'pause' | 'resume') => void;
  onAddBoard: (provider: string, token: string, companyName: string) => Promise<boolean>;
  onViewBoardJobs?: (board: BoardRow) => void;
}

export const AdminBoardsSection: React.FC<AdminBoardsSectionProps> = ({
  boards,
  totalCount,
  counts,
  boardQuery,
  boardFilter,
  boardProvider = '',
  boardSort = 'failures',
  boardOffset = 0,
  boardLimit = 100,
  busyKey,
  searchInputRef,
  onChangeQuery,
  onChangeFilter,
  onChangeProvider,
  onChangeSort,
  onChangeOffset,
  onChangeLimit,
  onSearch,
  onBoardAction,
  onAddBoard,
  onViewBoardJobs,
}) => {
  const [showAdd, setShowAdd] = useState(false);
  const [newProvider, setNewProvider] = useState('greenhouse');
  const [newToken, setNewToken] = useState('');
  const [newCompany, setNewCompany] = useState('');

  const handleSubmitNew = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newToken.trim()) return;
    const ok = await onAddBoard(newProvider, newToken.trim(), newCompany.trim());
    if (ok) {
      setNewToken('');
      setNewCompany('');
      setShowAdd(false);
    }
  };

  const resolvedTotal = totalCount ?? boards.length;
  const hasFilters = Boolean(boardQuery.trim() || boardProvider || boardFilter !== 'all');

  return (
    <div className="flex flex-col gap-10">
      <header className="flex flex-wrap items-end justify-between gap-6">
        <div className="flex flex-col gap-2.5">
          <h1 className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)] [text-wrap:balance]">
            Tracked Boards
          </h1>
          <p className="text-[15.5px] text-[var(--ink-muted)] leading-[1.6] max-w-[60ch] [text-wrap:pretty]">
            Inspect polling health, reset failure counters, or register a direct employer board. Click any board to view its jobs.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setShowAdd((v) => !v)}
          className="h-10 px-5 rounded-full bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] text-[13.5px] font-semibold transition-[background-color,transform] duration-140 active:scale-[0.97] cursor-pointer shrink-0"
        >
          {showAdd ? 'Cancel' : 'Add board'}
        </button>
      </header>

      {showAdd && (
        <form
          onSubmit={(e) => void handleSubmitNew(e)}
          className="p-5 rounded-xl bg-[var(--surface-subtle)] flex flex-wrap items-end gap-4"
        >
          <label className="flex flex-col gap-1.5 text-[13px] text-[var(--ink-muted)]">
            <span>Provider</span>
            <select
              value={newProvider}
              onChange={(e) => setNewProvider(e.target.value)}
              className="h-9 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)]"
            >
              {MONITORABLE_PROVIDERS.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1.5 text-[13px] text-[var(--ink-muted)]">
            <span>Board slug or token</span>
            <input
              type="text"
              required
              placeholder="e.g. stripe"
              value={newToken}
              onChange={(e) => setNewToken(e.target.value)}
              className="h-9 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)] w-48"
            />
          </label>
          <label className="flex flex-col gap-1.5 text-[13px] text-[var(--ink-muted)]">
            <span>Company name</span>
            <input
              type="text"
              placeholder="e.g. Stripe"
              value={newCompany}
              onChange={(e) => setNewCompany(e.target.value)}
              className="h-9 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)] w-52"
            />
          </label>
          <button
            type="submit"
            disabled={busyKey === 'board:add'}
            className="h-9 px-4 rounded-full bg-[var(--ink)] text-[var(--bg)] hover:opacity-90 text-[13.5px] font-medium transition-[opacity,transform] duration-140 active:scale-[0.97] cursor-pointer disabled:opacity-50"
          >
            {busyKey === 'board:add' ? 'Saving…' : 'Register board'}
          </button>
        </form>
      )}

      {/* Calm Filter Bar (Tabs + Search + Provider + Sort, zero border cage) */}
      <div className="flex flex-col gap-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-6" role="tablist" aria-label="Filter boards">
            {(['all', 'due', 'failing', 'paused'] as const).map((tab) => {
              const tabCount = counts?.[tab];
              return (
                <button
                  key={tab}
                  type="button"
                  role="tab"
                  aria-selected={boardFilter === tab}
                  onClick={() => onChangeFilter(tab)}
                  className={`pb-2 text-[14px] capitalize border-b-2 transition-colors cursor-pointer flex items-center gap-2 ${
                    boardFilter === tab
                      ? 'border-[var(--ink)] text-[var(--ink)] font-semibold'
                      : 'border-transparent text-[var(--ink-subtle)] hover:text-[var(--ink)] font-normal'
                  }`}
                >
                  <span>{tab}</span>
                  {tabCount !== undefined && (
                    <span className="font-mono text-[12px] tabular-nums text-[var(--ink-subtle)]">
                      {tabCount}
                    </span>
                  )}
                </button>
              );
            })}
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              onSearch();
            }}
            className="flex flex-wrap items-center gap-2.5"
          >
            <input
              ref={searchInputRef}
              type="search"
              value={boardQuery}
              onChange={(e) => onChangeQuery(e.target.value)}
              placeholder="Search company, slug, -exclude…"
              aria-label="Filter boards"
              className="h-9 max-md:h-11 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)] w-60 focus:outline-none focus:border-[var(--border-strong)]"
            />
            {onChangeProvider && (
              <select
                aria-label="Filter boards by provider"
                value={boardProvider}
                onChange={(e) => onChangeProvider(e.target.value)}
                className="h-9 max-md:h-11 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)]"
              >
                <option value="">All providers</option>
                {MONITORABLE_PROVIDERS.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            )}
            {onChangeSort && (
              <select
                aria-label="Sort boards"
                value={boardSort}
                onChange={(e) => onChangeSort(e.target.value as BoardSortKey)}
                className="h-9 max-md:h-11 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)]"
              >
                <option value="failures">Sort: Failures</option>
                <option value="jobs">Sort: Most jobs</option>
                <option value="name">Sort: Name A–Z</option>
                <option value="stale">Sort: Oldest check</option>
              </select>
            )}
            {hasFilters && (
              <button
                type="button"
                onClick={() => {
                  onChangeQuery('');
                  onChangeProvider?.('');
                  onChangeFilter('all');
                }}
                className="text-[13px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 px-1 cursor-pointer"
              >
                Reset
              </button>
            )}
          </form>
        </div>

        {/* Open Table (Single header rule, zero row-to-row divider clutter) */}
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-[var(--border)] text-[12.5px] text-[var(--ink-subtle)]">
                <th className="py-3 pr-6 font-medium">Company</th>
                <th className="py-3 pr-6 font-medium">Provider</th>
                <th className="py-3 pr-6 font-medium">Jobs</th>
                <th className="py-3 pr-6 font-medium">Failures</th>
                <th className="py-3 pr-6 font-medium">Last check</th>
                <th className="py-3 pr-6 font-medium">Status</th>
                <th className="py-3 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody>
              {boards.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-12 text-[14.5px] text-[var(--ink-muted)]">
                    No tracked boards match this filter.
                  </td>
                </tr>
              ) : (
                boards.map((b) => {
                  const paused = b.verification_status === 'rejected';
                  return (
                    <tr
                      key={b.id}
                      onClick={() => onViewBoardJobs?.(b)}
                      className="group cursor-pointer hover:bg-[var(--surface-hover)]/65 transition-colors"
                    >
                      <td className="py-3.5 pr-6">
                        <div className="text-[14.5px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                          {b.company_name || b.board_token}
                        </div>
                        <a
                          href={b.board_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          onClick={(e) => e.stopPropagation()}
                          className="font-mono text-[12.5px] text-[var(--ink-subtle)] hover:text-[var(--ink)] hover:underline underline-offset-4 mt-0.5 inline-block"
                        >
                          {b.board_token}
                        </a>
                      </td>
                      <td className="py-3.5 pr-6 text-[13.5px] text-[var(--ink-muted)]">{b.ats_provider}</td>
                      <td className="py-3.5 pr-6 font-mono text-[13.5px] tabular-nums text-[var(--ink)]">
                        {b.active_job_count.toLocaleString()}
                      </td>
                      <td
                        className={`py-3.5 pr-6 font-mono text-[13.5px] tabular-nums ${
                          b.failure_count > 0 ? 'text-destructive font-semibold' : 'text-[var(--ink-muted)]'
                        }`}
                      >
                        {b.failure_count}
                      </td>
                      <td className="py-3.5 pr-6 font-mono text-[13px] text-[var(--ink-muted)] whitespace-nowrap">
                        {formatRelativeTs(b.last_successful_check)}
                      </td>
                      <td
                        className={`py-3.5 pr-6 text-[13.5px] font-medium ${
                          paused
                            ? 'text-[var(--ink-subtle)]'
                            : b.is_due
                              ? 'text-[var(--ink)]'
                              : 'text-[var(--neon-text)]'
                        }`}
                      >
                        {paused ? 'Paused' : b.is_due ? 'Due' : 'Healthy'}
                      </td>
                      <td
                        className="py-3.5 text-right whitespace-nowrap space-x-4"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <button
                          type="button"
                          disabled={busyKey === `board:${b.id}`}
                          onClick={() => onBoardAction(b.id, 'force_due')}
                          className="text-[13px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
                        >
                          Queue now
                        </button>
                        {b.failure_count > 0 && (
                          <button
                            type="button"
                            disabled={busyKey === `board:${b.id}`}
                            onClick={() => onBoardAction(b.id, 'reset_failures')}
                            className="text-[13px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
                          >
                            Reset
                          </button>
                        )}
                        <button
                          type="button"
                          disabled={busyKey === `board:${b.id}`}
                          onClick={() => onBoardAction(b.id, paused ? 'resume' : 'pause')}
                          className="text-[13px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
                        >
                          {paused ? 'Resume' : 'Pause'}
                        </button>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {onChangeOffset && (
          <PaginationBar
            total={resolvedTotal}
            offset={boardOffset}
            limit={boardLimit}
            shownCount={boards.length}
            onChangeOffset={onChangeOffset}
            onChangeLimit={onChangeLimit}
          />
        )}
      </div>
    </div>
  );
};

interface AdminJobsSectionProps {
  jobs: AdminJobRow[];
  totalCount?: number;
  jobQuery: string;
  jobCompany?: string;
  jobProvider?: string;
  jobWorkModel?: JobWorkModelFilter;
  jobEnrichment?: JobEnrichmentFilter;
  jobSort?: JobSortKey;
  jobStatus: JobStatusTab;
  jobOffset?: number;
  jobLimit?: number;
  busyKey: string | null;
  searchInputRef?: React.RefObject<HTMLInputElement | null>;
  onChangeQuery: (q: string) => void;
  onChangeStatus: (s: JobStatusTab) => void;
  onChangeCompany?: (company: string) => void;
  onChangeProvider?: (provider: string) => void;
  onChangeWorkModel?: (wm: JobWorkModelFilter) => void;
  onChangeEnrichment?: (state: JobEnrichmentFilter) => void;
  onChangeSort?: (sort: JobSortKey) => void;
  onChangeOffset?: (offset: number) => void;
  onChangeLimit?: (limit: number) => void;
  onSearch: () => void;
  onFilterCompany?: (company: string) => void;
  onFilterProvider?: (provider: string) => void;
  onClearFilters?: () => void;
  onSetJobStatus: (jobId: string, status: 'active' | 'closed' | 'flagged_review') => void;
  onRequeueJob: (jobId: string) => void;
  onBatchAction?: (jobIds: string[], action: 'hide' | 'restore' | 'requeue') => Promise<void>;
}

export const AdminJobsSection: React.FC<AdminJobsSectionProps> = ({
  jobs,
  totalCount,
  jobQuery,
  jobCompany = '',
  jobProvider = '',
  jobWorkModel = '',
  jobEnrichment = '',
  jobSort = 'checked',
  jobStatus,
  jobOffset = 0,
  jobLimit = 100,
  busyKey,
  searchInputRef,
  onChangeQuery,
  onChangeStatus,
  onChangeCompany,
  onChangeProvider,
  onChangeWorkModel,
  onChangeEnrichment,
  onChangeSort,
  onChangeOffset,
  onChangeLimit,
  onSearch,
  onFilterCompany,
  onFilterProvider,
  onClearFilters,
  onSetJobStatus,
  onRequeueJob,
  onBatchAction,
}) => {
  const [inspectDetail, setInspectDetail] = useState<AdminJobDetail | null>(null);
  const [inspectLoading, setInspectLoading] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());

  const visibleIdSet = useMemo(() => new Set(jobs.map((j) => j.job_id)), [jobs]);
  const activeSelectedIds = useMemo(
    () => Array.from(selectedIds).filter((id) => visibleIdSet.has(id)),
    [selectedIds, visibleIdSet]
  );
  const allOnPageSelected = jobs.length > 0 && activeSelectedIds.length === jobs.length;

  const toggleRowSelection = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleSelectAll = () => {
    if (allOnPageSelected) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(jobs.map((j) => j.job_id)));
    }
  };

  const runBatch = async (action: 'hide' | 'restore' | 'requeue') => {
    if (!onBatchAction || activeSelectedIds.length === 0) return;
    await onBatchAction(activeSelectedIds, action);
    setSelectedIds(new Set());
  };

  const openInspector = async (jobId: string) => {
    setInspectLoading(true);
    try {
      const res = await fetch(apiUrl(`/api/admin/jobs/${encodeURIComponent(jobId)}/detail`), {
        credentials: 'include',
      });
      if (res.ok) {
        setInspectDetail((await res.json()) as AdminJobDetail);
      }
    } finally {
      setInspectLoading(false);
    }
  };

  const resolvedTotal = totalCount ?? jobs.length;
  const activeChips: Array<{ label: string; onRemove: () => void }> = [];
  if (jobCompany) {
    activeChips.push({
      label: `Company: ${jobCompany}`,
      onRemove: () => onChangeCompany?.(''),
    });
  }
  if (jobProvider) {
    activeChips.push({
      label: `Source: ${jobProvider}`,
      onRemove: () => onChangeProvider?.(''),
    });
  }
  if (jobWorkModel) {
    activeChips.push({
      label: `Model: ${jobWorkModel}`,
      onRemove: () => onChangeWorkModel?.(''),
    });
  }
  if (jobEnrichment) {
    activeChips.push({
      label: `Pipeline: ${jobEnrichment}`,
      onRemove: () => onChangeEnrichment?.(''),
    });
  }
  if (jobQuery.trim()) {
    activeChips.push({
      label: `Query: "${jobQuery.trim()}"`,
      onRemove: () => onChangeQuery(''),
    });
  }

  return (
    <div className="flex flex-col gap-10">
      <header className="flex flex-wrap items-end justify-between gap-6">
        <div className="flex flex-col gap-2.5">
          <h1 className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)] [text-wrap:balance]">
            Jobs Inspector
          </h1>
          <p className="text-[15.5px] text-[var(--ink-muted)] leading-[1.6] max-w-[60ch] [text-wrap:pretty]">
            Browse all {resolvedTotal.toLocaleString()} matching listings. Combine multi-word search, exclusions like <span className="font-mono text-[13.5px]">-intern</span>, company, source, and work model filters.
          </p>
        </div>
      </header>

      <div className="flex flex-col gap-5">
        {/* Status Tabs + Composable Multi-Facet Controls */}
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-6" role="tablist" aria-label="Filter jobs by status">
            {([
              ['all', 'All'],
              ['active', 'Active'],
              ['flagged_review', 'Flagged'],
              ['closed', 'Closed'],
            ] as const).map(([key, label]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={jobStatus === key}
                onClick={() => onChangeStatus(key)}
                className={`pb-2 text-[14px] border-b-2 transition-colors cursor-pointer ${
                  jobStatus === key
                    ? 'border-[var(--ink)] text-[var(--ink)] font-semibold'
                    : 'border-transparent text-[var(--ink-subtle)] hover:text-[var(--ink)] font-normal'
                }`}
              >
                {label}
              </button>
            ))}
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              onSearch();
            }}
            className="flex flex-wrap items-center gap-2.5"
          >
            <input
              ref={searchInputRef}
              type="search"
              value={jobQuery}
              onChange={(e) => onChangeQuery(e.target.value)}
              placeholder='Search title, location, -exclude…'
              aria-label="Search jobs"
              className="h-9 max-md:h-11 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)] w-64 focus:outline-none focus:border-[var(--border-strong)]"
            />
            {onChangeProvider && (
              <select
                aria-label="Filter jobs by source"
                value={jobProvider}
                onChange={(e) => onChangeProvider(e.target.value)}
                className="h-9 max-md:h-11 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)]"
              >
                <option value="">All sources</option>
                {ALL_JOB_SOURCES.map((src) => (
                  <option key={src} value={src}>
                    {src}
                  </option>
                ))}
              </select>
            )}
            {onChangeWorkModel && (
              <select
                aria-label="Filter jobs by work model"
                value={jobWorkModel}
                onChange={(e) => onChangeWorkModel(e.target.value as JobWorkModelFilter)}
                className="h-9 max-md:h-11 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)]"
              >
                <option value="">All work models</option>
                <option value="remote">Remote</option>
                <option value="hybrid">Hybrid</option>
                <option value="onsite">On-site</option>
                <option value="unstated">Unstated</option>
              </select>
            )}
            {onChangeEnrichment && (
              <select
                aria-label="Filter jobs by pipeline state"
                value={jobEnrichment}
                onChange={(e) => onChangeEnrichment(e.target.value as JobEnrichmentFilter)}
                className="h-9 max-md:h-11 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)]"
              >
                <option value="">All pipeline states</option>
                <option value="published">Published</option>
                <option value="hydrated">Hydrated</option>
                <option value="in_batch">In batch</option>
                <option value="retryable">Retryable</option>
                <option value="dead_letter">Dead letter</option>
                <option value="untracked">Untracked</option>
              </select>
            )}
            {onChangeSort && (
              <select
                aria-label="Sort jobs"
                value={jobSort}
                onChange={(e) => onChangeSort(e.target.value as JobSortKey)}
                className="h-9 max-md:h-11 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)]"
              >
                <option value="checked">Sort: Recently checked</option>
                <option value="posted">Sort: Recently posted</option>
                <option value="company">Sort: Company A–Z</option>
                <option value="title">Sort: Title A–Z</option>
              </select>
            )}
          </form>
        </div>

        {/* Removable Composable Filter Summary */}
        {activeChips.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-3 text-[13px] text-[var(--ink-muted)]">
            <div className="flex flex-wrap items-center gap-2">
              <span className="tabular-nums mr-1">{resolvedTotal.toLocaleString()} matches</span>
              {activeChips.map((chip) => (
                <button
                  key={chip.label}
                  type="button"
                  onClick={chip.onRemove}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-[var(--surface-subtle)] hover:bg-[var(--surface-hover)] text-[var(--ink)] cursor-pointer transition-colors"
                >
                  <span>{chip.label}</span>
                  <X className="size-3 text-[var(--ink-subtle)]" aria-hidden="true" />
                </button>
              ))}
            </div>
            {onClearFilters && (
              <button
                type="button"
                onClick={onClearFilters}
                className="font-medium text-[var(--ink)] hover:text-[var(--neon-text)] underline underline-offset-4 cursor-pointer"
              >
                Clear filters
              </button>
            )}
          </div>
        )}

        {/* Quiet Bulk Action Bar when rows are selected */}
        {activeSelectedIds.length > 0 && onBatchAction && (
          <div className="px-4 py-3 rounded-lg bg-[var(--surface-subtle)] flex flex-wrap items-center justify-between gap-4 text-[13.5px]">
            <span className="font-medium text-[var(--ink)] tabular-nums">
              {activeSelectedIds.length} selected
            </span>
            <div className="flex flex-wrap items-center gap-5">
              <button
                type="button"
                disabled={busyKey === 'jobs:batch'}
                onClick={() => void runBatch('requeue')}
                className="font-medium text-[var(--ink)] hover:text-[var(--neon-text)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
              >
                Re-queue selected
              </button>
              <button
                type="button"
                disabled={busyKey === 'jobs:batch'}
                onClick={() => void runBatch('hide')}
                className="font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
              >
                Hide selected
              </button>
              <button
                type="button"
                disabled={busyKey === 'jobs:batch'}
                onClick={() => void runBatch('restore')}
                className="font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
              >
                Restore selected
              </button>
              <button
                type="button"
                onClick={() => setSelectedIds(new Set())}
                className="text-[var(--ink-subtle)] hover:text-[var(--ink)] cursor-pointer"
              >
                Cancel
              </button>
            </div>
          </div>
        )}

        {/* Open Table (Single header hairline, zero body dividers) */}
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-[var(--border)] text-[12.5px] text-[var(--ink-subtle)]">
                {onBatchAction && (
                  <th className="py-3 pr-3 w-8">
                    <input
                      type="checkbox"
                      aria-label="Select all jobs on this page"
                      checked={allOnPageSelected}
                      onChange={toggleSelectAll}
                      className="size-4 accent-[var(--ink)] cursor-pointer"
                    />
                  </th>
                )}
                <th className="py-3 pr-6 font-medium">Role</th>
                <th className="py-3 pr-6 font-medium">Source</th>
                <th className="py-3 pr-6 font-medium">Model</th>
                <th className="py-3 pr-6 font-medium">Eligibility</th>
                <th className="py-3 pr-6 font-medium">Status</th>
                <th className="py-3 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody>
              {jobs.length === 0 ? (
                <tr>
                  <td colSpan={onBatchAction ? 7 : 6} className="py-12 text-[14.5px] text-[var(--ink-muted)]">
                    No jobs match these filters.
                  </td>
                </tr>
              ) : (
                jobs.map((j) => {
                  const checked = selectedIds.has(j.job_id);
                  return (
                    <tr
                      key={j.job_id}
                      onClick={() => void openInspector(j.job_id)}
                      className={`group cursor-pointer transition-colors ${
                        checked ? 'bg-[var(--surface-selected)]' : 'hover:bg-[var(--surface-hover)]/65'
                      }`}
                    >
                      {onBatchAction && (
                        <td className="py-3.5 pr-3" onClick={(e) => e.stopPropagation()}>
                          <input
                            type="checkbox"
                            aria-label={`Select ${j.title}`}
                            checked={checked}
                            onChange={() => toggleRowSelection(j.job_id)}
                            className="size-4 accent-[var(--ink)] cursor-pointer"
                          />
                        </td>
                      )}
                      <td className="py-3.5 pr-6 max-w-[340px]">
                        <div className="text-[14.5px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors truncate">
                          {j.title}
                        </div>
                        <div className="text-[13px] text-[var(--ink-muted)] truncate mt-0.5">
                          {onFilterCompany ? (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                onFilterCompany(j.company);
                              }}
                              className="hover:text-[var(--ink)] hover:underline underline-offset-4 cursor-pointer"
                            >
                              {j.company}
                            </button>
                          ) : (
                            j.company
                          )}
                          {j.location ? ` · ${j.location}` : ''}
                        </div>
                      </td>
                      <td className="py-3.5 pr-6 text-[13.5px] text-[var(--ink-muted)]">
                        {onFilterProvider ? (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              onFilterProvider(j.provider);
                            }}
                            className="hover:text-[var(--ink)] hover:underline underline-offset-4 cursor-pointer"
                          >
                            {j.provider}
                          </button>
                        ) : (
                          j.provider
                        )}
                      </td>
                      <td className="py-3.5 pr-6 text-[13.5px] capitalize text-[var(--ink-muted)] whitespace-nowrap">
                        {(j.work_model || 'unstated').replace('_', ' ')}
                      </td>
                      <td className="py-3.5 pr-6 text-[13.5px] text-[var(--ink-muted)] whitespace-nowrap">
                        {j.eligibility}
                        {j.llm_checked ? ' · AI' : ''}
                      </td>
                      <td
                        className={`py-3.5 pr-6 text-[13.5px] font-medium capitalize whitespace-nowrap ${
                          j.status === 'active'
                            ? 'text-[var(--neon-text)]'
                            : j.status === 'flagged_review'
                              ? 'text-destructive'
                              : 'text-[var(--ink-subtle)]'
                        }`}
                      >
                        {j.status.replace('_', ' ')}
                      </td>
                      <td
                        className="py-3.5 text-right whitespace-nowrap space-x-4"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <button
                          type="button"
                          disabled={busyKey === `job:${j.job_id}`}
                          onClick={() => onRequeueJob(j.job_id)}
                          className="text-[13px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
                        >
                          Re-queue
                        </button>
                        <button
                          type="button"
                          disabled={busyKey === `job:${j.job_id}`}
                          onClick={() => onSetJobStatus(j.job_id, j.status === 'active' ? 'closed' : 'active')}
                          className="text-[13px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
                        >
                          {j.status === 'active' ? 'Hide' : 'Restore'}
                        </button>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {onChangeOffset && (
          <PaginationBar
            total={resolvedTotal}
            offset={jobOffset}
            limit={jobLimit}
            shownCount={jobs.length}
            onChangeOffset={onChangeOffset}
            onChangeLimit={onChangeLimit}
          />
        )}
      </div>

      {/* Edge-attached Actionable Job Inspector Drawer */}
      {(inspectDetail || inspectLoading) && (
        <div
          className="fixed inset-0 z-50 flex justify-end bg-black/45"
          onClick={() => setInspectDetail(null)}
          role="dialog"
          aria-modal="true"
          aria-label="Job JSON inspector"
        >
          <div
            className="w-full max-w-[600px] h-full bg-[var(--surface)] border-l border-[var(--border)] p-7 sm:p-9 overflow-y-auto flex flex-col gap-7"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-4">
              <div className="min-w-0">
                <h2 className="text-[20px] font-semibold tracking-[-0.02em] leading-snug text-[var(--ink)]">
                  {inspectLoading ? 'Loading listing…' : inspectDetail?.title}
                </h2>
                {inspectDetail && (
                  <p className="text-[13.5px] text-[var(--ink-muted)] mt-1.5 break-all">
                    {onFilterCompany ? (
                      <button
                        type="button"
                        onClick={() => {
                          const co = inspectDetail.company;
                          setInspectDetail(null);
                          onFilterCompany(co);
                        }}
                        className="font-medium text-[var(--ink)] hover:text-[var(--neon-text)] hover:underline underline-offset-4 cursor-pointer"
                      >
                        {inspectDetail.company}
                      </button>
                    ) : (
                      inspectDetail.company
                    )}{' '}
                    · <span className="font-mono text-[12.5px]">{inspectDetail.job_id}</span>
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => setInspectDetail(null)}
                aria-label="Close inspector"
                className="p-2 text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer shrink-0"
              >
                <X className="size-5" />
              </button>
            </div>

            {inspectDetail && (
              <>
                {/* Direct Actions inside Drawer */}
                <div className="flex flex-wrap items-center gap-3">
                  <button
                    type="button"
                    onClick={() => onRequeueJob(inspectDetail.job_id)}
                    className="h-9 px-4 rounded-full bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] text-[13px] font-semibold cursor-pointer"
                  >
                    Re-queue for Gemini
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      onSetJobStatus(
                        inspectDetail.job_id,
                        inspectDetail.status === 'active' ? 'closed' : 'active'
                      )
                    }
                    className="h-9 px-4 rounded-full border border-[var(--border-strong)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-[13px] font-medium text-[var(--ink)] cursor-pointer"
                  >
                    {inspectDetail.status === 'active' ? 'Hide listing' : 'Restore listing'}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      if (navigator.clipboard) {
                        navigator.clipboard.writeText(inspectDetail.job_id).catch(() => {});
                      }
                      toast.success('Copied job ID');
                    }}
                    className="text-[13px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer"
                  >
                    Copy ID
                  </button>
                </div>

                <div className="grid grid-cols-2 gap-y-4 gap-x-6 text-[14px]">
                  <div>
                    <div className="text-[12.5px] text-[var(--ink-subtle)]">Provider</div>
                    <div className="font-medium text-[var(--ink)] mt-0.5">{inspectDetail.provider}</div>
                  </div>
                  <div>
                    <div className="text-[12.5px] text-[var(--ink-subtle)]">Status</div>
                    <div className="font-medium capitalize text-[var(--ink)] mt-0.5">{inspectDetail.status}</div>
                  </div>
                  <div>
                    <div className="text-[12.5px] text-[var(--ink-subtle)]">Work model</div>
                    <div className="font-medium text-[var(--ink)] mt-0.5">
                      {inspectDetail.work_model || 'Not stated'}
                    </div>
                  </div>
                  <div>
                    <div className="text-[12.5px] text-[var(--ink-subtle)]">Salary</div>
                    <div className="font-mono text-[13px] text-[var(--ink)] mt-0.5">
                      {inspectDetail.salary || 'Not stated'}
                    </div>
                  </div>
                </div>

                {inspectDetail.source_url && (
                  <a
                    href={inspectDetail.source_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-[13.5px] font-medium text-[var(--neon-text)] underline underline-offset-4 break-all"
                  >
                    {inspectDetail.source_url}
                  </a>
                )}

                <div className="flex flex-col gap-2">
                  <h3 className="text-[15px] font-semibold text-[var(--ink)]">Description preview</h3>
                  <p className="text-[14px] text-[var(--ink-muted)] leading-relaxed whitespace-pre-wrap">
                    {inspectDetail.description_preview || 'No description stored.'}
                  </p>
                </div>

                <div className="flex flex-col gap-2">
                  <h3 className="text-[15px] font-semibold text-[var(--ink)]">Canonical JSON</h3>
                  <pre className="p-4 rounded-xl bg-[var(--bg)] text-[12.5px] font-mono text-[var(--ink-muted)] overflow-x-auto leading-relaxed">
                    {JSON.stringify(inspectDetail.canonical, null, 2)}
                  </pre>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
