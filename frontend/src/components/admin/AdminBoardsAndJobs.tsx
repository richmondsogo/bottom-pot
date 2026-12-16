import React, { useState } from 'react';
import { X } from 'lucide-react';
import { apiUrl } from '../../lib/apiBase';
import {
  formatRelativeTs,
  type AdminJobDetail,
  type AdminJobRow,
  type BoardRow,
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

interface AdminBoardsSectionProps {
  boards: BoardRow[];
  boardQuery: string;
  boardFilter: 'all' | 'due' | 'failing' | 'paused';
  busyKey: string | null;
  onChangeQuery: (q: string) => void;
  onChangeFilter: (f: 'all' | 'due' | 'failing' | 'paused') => void;
  onSearch: () => void;
  onBoardAction: (boardId: number, action: 'reset_failures' | 'force_due' | 'pause' | 'resume') => void;
  onAddBoard: (provider: string, token: string, companyName: string) => Promise<boolean>;
  onViewBoardJobs?: (board: BoardRow) => void;
}

export const AdminBoardsSection: React.FC<AdminBoardsSectionProps> = ({
  boards,
  boardQuery,
  boardFilter,
  busyKey,
  onChangeQuery,
  onChangeFilter,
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

  return (
    <div className="flex flex-col gap-10">
      <header className="flex flex-wrap items-end justify-between gap-6">
        <div className="flex flex-col gap-3">
          <h1 className="text-[28px] sm:text-[36px] font-semibold tracking-[-0.032em] leading-[1.08] text-[var(--ink)] [text-wrap:balance]">
            Tracked Boards
          </h1>
          <p className="text-[15.5px] sm:text-[16.5px] text-[var(--ink-muted)] leading-relaxed max-w-[58ch] [text-wrap:pretty]">
            Inspect polling health, reset stuck failure counters, or register a direct employer board.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setShowAdd((v) => !v)}
          className="h-10 sm:h-11 px-5 rounded-full bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] text-[14px] font-semibold transition-[background-color,transform] duration-140 active:scale-[0.97] cursor-pointer shrink-0"
        >
          {showAdd ? 'Cancel' : 'Add board'}
        </button>
      </header>

      {showAdd && (
        <form
          onSubmit={(e) => void handleSubmitNew(e)}
          className="py-6 border-y border-[var(--border)] flex flex-wrap items-end gap-4"
        >
          <label className="flex flex-col gap-1.5 text-[13.5px] text-[var(--ink-muted)]">
            <span>Provider</span>
            <select
              value={newProvider}
              onChange={(e) => setNewProvider(e.target.value)}
              className="h-10 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[14px] text-[var(--ink)]"
            >
              {MONITORABLE_PROVIDERS.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1.5 text-[13.5px] text-[var(--ink-muted)]">
            <span>Board slug or token</span>
            <input
              type="text"
              required
              placeholder="e.g. stripe"
              value={newToken}
              onChange={(e) => setNewToken(e.target.value)}
              className="h-10 px-3.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[14px] text-[var(--ink)] w-52"
            />
          </label>
          <label className="flex flex-col gap-1.5 text-[13.5px] text-[var(--ink-muted)]">
            <span>Company name</span>
            <input
              type="text"
              placeholder="e.g. Stripe"
              value={newCompany}
              onChange={(e) => setNewCompany(e.target.value)}
              className="h-10 px-3.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[14px] text-[var(--ink)] w-56"
            />
          </label>
          <button
            type="submit"
            disabled={busyKey === 'board:add'}
            className="h-10 px-5 rounded-full bg-[var(--ink)] text-[var(--bg)] hover:opacity-90 text-[14px] font-medium transition-[opacity,transform] duration-140 active:scale-[0.97] cursor-pointer disabled:opacity-50"
          >
            {busyKey === 'board:add' ? 'Saving…' : 'Register board'}
          </button>
        </form>
      )}

      <div className="flex flex-col gap-6">
        {/* Filter underline tabs + inline search */}
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border)]">
          <div className="flex items-center gap-7" role="tablist" aria-label="Filter boards">
            {(['all', 'due', 'failing', 'paused'] as const).map((tab) => (
              <button
                key={tab}
                type="button"
                role="tab"
                aria-selected={boardFilter === tab}
                onClick={() => onChangeFilter(tab)}
                className={`pb-3.5 text-[14px] font-medium capitalize border-b-2 -mb-px transition-colors cursor-pointer ${
                  boardFilter === tab
                    ? 'border-[var(--ink)] text-[var(--ink)]'
                    : 'border-transparent text-[var(--ink-subtle)] hover:text-[var(--ink)]'
                }`}
              >
                {tab}
              </button>
            ))}
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              onSearch();
            }}
            className="pb-3 flex items-center gap-2.5"
          >
            <input
              type="search"
              value={boardQuery}
              onChange={(e) => onChangeQuery(e.target.value)}
              placeholder="Filter boards…"
              aria-label="Filter boards"
              className="h-10 px-3.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[14px] text-[var(--ink)] w-60 focus:outline-none focus:border-[var(--border-strong)]"
            />
            <button
              type="submit"
              className="h-10 px-4 rounded-lg border border-[var(--border)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-[14px] font-medium text-[var(--ink)] cursor-pointer"
            >
              Search
            </button>
          </form>
        </div>

        {/* Crisp Hairline Table */}
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-[var(--border)] text-[13px] text-[var(--ink-subtle)]">
                <th className="py-3.5 pr-6 font-medium">Company</th>
                <th className="py-3.5 pr-6 font-medium">Provider</th>
                <th className="py-3.5 pr-6 font-medium">Jobs</th>
                <th className="py-3.5 pr-6 font-medium">Failures</th>
                <th className="py-3.5 pr-6 font-medium">Last check</th>
                <th className="py-3.5 pr-6 font-medium">Status</th>
                <th className="py-3.5 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border)]">
              {boards.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-10 text-[15px] text-[var(--ink-muted)]">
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
                      className="group cursor-pointer hover:bg-[var(--surface-hover)]/55 transition-colors"
                    >
                      <td className="py-4 pr-6">
                        <div className="text-[15px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                          {b.company_name || b.board_token}
                        </div>
                        <a
                          href={b.board_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          onClick={(e) => e.stopPropagation()}
                          className="font-mono text-[13px] text-[var(--ink-subtle)] hover:text-[var(--ink)] hover:underline underline-offset-4 mt-0.5 inline-block"
                        >
                          {b.board_token}
                        </a>
                      </td>
                      <td className="py-4 pr-6 text-[14px] text-[var(--ink-muted)]">{b.ats_provider}</td>
                      <td className="py-4 pr-6 font-mono text-[14px] tabular-nums text-[var(--ink)]">
                        {b.active_job_count.toLocaleString()}
                      </td>
                      <td
                        className={`py-4 pr-6 font-mono text-[14px] tabular-nums ${
                          b.failure_count > 0 ? 'text-destructive font-semibold' : 'text-[var(--ink-muted)]'
                        }`}
                      >
                        {b.failure_count}
                      </td>
                      <td className="py-4 pr-6 font-mono text-[13.5px] text-[var(--ink-muted)] whitespace-nowrap">
                        {formatRelativeTs(b.last_successful_check)}
                      </td>
                      <td
                        className={`py-4 pr-6 text-[14px] font-medium ${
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
                        className="py-4 text-right whitespace-nowrap space-x-4"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <button
                          type="button"
                          disabled={busyKey === `board:${b.id}`}
                          onClick={() => onBoardAction(b.id, 'force_due')}
                          className="text-[13.5px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
                        >
                          Queue now
                        </button>
                        {b.failure_count > 0 && (
                          <button
                            type="button"
                            disabled={busyKey === `board:${b.id}`}
                            onClick={() => onBoardAction(b.id, 'reset_failures')}
                            className="text-[13.5px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
                          >
                            Reset
                          </button>
                        )}
                        <button
                          type="button"
                          disabled={busyKey === `board:${b.id}`}
                          onClick={() => onBoardAction(b.id, paused ? 'resume' : 'pause')}
                          className="text-[13.5px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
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
      </div>
    </div>
  );
};

interface AdminJobsSectionProps {
  jobs: AdminJobRow[];
  jobQuery: string;
  jobProvider?: string;
  jobStatus: 'all' | 'active' | 'flagged_review' | 'closed';
  busyKey: string | null;
  onChangeQuery: (q: string) => void;
  onChangeStatus: (s: 'all' | 'active' | 'flagged_review' | 'closed') => void;
  onSearch: () => void;
  onFilterCompany?: (company: string) => void;
  onFilterProvider?: (provider: string) => void;
  onClearFilters?: () => void;
  onSetJobStatus: (jobId: string, status: 'active' | 'closed' | 'flagged_review') => void;
  onRequeueJob: (jobId: string) => void;
}

export const AdminJobsSection: React.FC<AdminJobsSectionProps> = ({
  jobs,
  jobQuery,
  jobProvider = '',
  jobStatus,
  busyKey,
  onChangeQuery,
  onChangeStatus,
  onSearch,
  onFilterCompany,
  onFilterProvider,
  onClearFilters,
  onSetJobStatus,
  onRequeueJob,
}) => {
  const [inspectDetail, setInspectDetail] = useState<AdminJobDetail | null>(null);
  const [inspectLoading, setInspectLoading] = useState(false);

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

  return (
    <div className="flex flex-col gap-10">
      <header className="flex flex-col gap-3">
        <h1 className="text-[28px] sm:text-[36px] font-semibold tracking-[-0.032em] leading-[1.08] text-[var(--ink)] [text-wrap:balance]">
          Jobs Inspector
        </h1>
        <p className="text-[15.5px] sm:text-[16.5px] text-[var(--ink-muted)] leading-relaxed max-w-[58ch] [text-wrap:pretty]">
          Search across indexed listings, inspect extracted JSON, re-queue for Gemini, or moderate live visibility.
        </p>
      </header>

      <div className="flex flex-col gap-6">
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border)]">
          <div className="flex items-center gap-7" role="tablist" aria-label="Filter jobs by status">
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
                className={`pb-3.5 text-[14px] font-medium border-b-2 -mb-px transition-colors cursor-pointer ${
                  jobStatus === key
                    ? 'border-[var(--ink)] text-[var(--ink)]'
                    : 'border-transparent text-[var(--ink-subtle)] hover:text-[var(--ink)]'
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
            className="pb-3 flex items-center gap-2.5"
          >
            <input
              type="search"
              value={jobQuery}
              onChange={(e) => onChangeQuery(e.target.value)}
              placeholder="Title, company, or job ID…"
              aria-label="Search jobs"
              className="h-10 px-3.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[14px] text-[var(--ink)] w-64 focus:outline-none focus:border-[var(--border-strong)]"
            />
            <button
              type="submit"
              className="h-10 px-4 rounded-lg border border-[var(--border)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-[14px] font-medium text-[var(--ink)] cursor-pointer"
            >
              Search
            </button>
          </form>
        </div>

        {(jobProvider || jobQuery.trim()) && (
          <div className="flex flex-wrap items-center justify-between gap-3 py-2 text-[13.5px] text-[var(--ink-muted)]">
            <div className="flex flex-wrap items-center gap-3">
              <span className="tabular-nums">{jobs.length} matching listings</span>
              {jobProvider && (
                <span>
                  · Source: <strong className="font-medium text-[var(--ink)]">{jobProvider}</strong>
                </span>
              )}
              {jobQuery.trim() && (
                <span>
                  · Query: <strong className="font-medium text-[var(--ink)]">{jobQuery.trim()}</strong>
                </span>
              )}
            </div>
            {onClearFilters && (
              <button
                type="button"
                onClick={onClearFilters}
                className="text-[13.5px] font-medium text-[var(--ink)] hover:text-[var(--neon-text)] underline underline-offset-4 cursor-pointer"
              >
                Clear filters
              </button>
            )}
          </div>
        )}

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-[var(--border)] text-[13px] text-[var(--ink-subtle)]">
                <th className="py-3.5 pr-6 font-medium">Role</th>
                <th className="py-3.5 pr-6 font-medium">Source</th>
                <th className="py-3.5 pr-6 font-medium">Eligibility</th>
                <th className="py-3.5 pr-6 font-medium">Pipeline</th>
                <th className="py-3.5 pr-6 font-medium">Status</th>
                <th className="py-3.5 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border)]">
              {jobs.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-10 text-[15px] text-[var(--ink-muted)]">
                    No jobs found.
                  </td>
                </tr>
              ) : (
                jobs.map((j) => (
                  <tr
                    key={j.job_id}
                    onClick={() => void openInspector(j.job_id)}
                    className="group cursor-pointer hover:bg-[var(--surface-hover)]/55 transition-colors"
                  >
                    <td className="py-4 pr-6 max-w-[320px]">
                      <div className="text-[15px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors truncate">
                        {j.title}
                      </div>
                      <div className="text-[13.5px] text-[var(--ink-muted)] truncate mt-0.5">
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
                    <td className="py-4 pr-6 text-[14px] text-[var(--ink-muted)]">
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
                    <td className="py-4 pr-6 text-[14px] text-[var(--ink-muted)] whitespace-nowrap">
                      {j.eligibility}
                      {j.llm_checked ? ' · AI' : ''}
                    </td>
                    <td className="py-4 pr-6 font-mono text-[13px] text-[var(--ink-subtle)]">
                      {j.enrichment_state}
                    </td>
                    <td
                      className={`py-4 pr-6 text-[14px] font-medium capitalize ${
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
                      className="py-4 text-right whitespace-nowrap space-x-4"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <button
                        type="button"
                        onClick={() => void openInspector(j.job_id)}
                        className="text-[13.5px] font-medium text-[var(--ink)] hover:text-[var(--neon-text)] underline underline-offset-4 cursor-pointer"
                      >
                        Inspect
                      </button>
                      <button
                        type="button"
                        disabled={busyKey === `job:${j.job_id}`}
                        onClick={() => onRequeueJob(j.job_id)}
                        className="text-[13.5px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
                      >
                        Re-queue
                      </button>
                      <button
                        type="button"
                        disabled={busyKey === `job:${j.job_id}`}
                        onClick={() => onSetJobStatus(j.job_id, j.status === 'active' ? 'closed' : 'active')}
                        className="text-[13.5px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
                      >
                        {j.status === 'active' ? 'Hide' : 'Restore'}
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Edge-attached Job Inspector Drawer */}
      {(inspectDetail || inspectLoading) && (
        <div
          className="fixed inset-0 z-50 flex justify-end bg-black/45"
          onClick={() => setInspectDetail(null)}
          role="dialog"
          aria-modal="true"
          aria-label="Job JSON inspector"
        >
          <div
            className="w-full max-w-[580px] h-full bg-[var(--surface)] border-l border-[var(--border)] p-7 sm:p-8 overflow-y-auto flex flex-col gap-6"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-4 pb-5 border-b border-[var(--border)]">
              <div className="min-w-0">
                <h2 className="text-[20px] font-semibold tracking-[-0.02em] leading-snug text-[var(--ink)]">
                  {inspectLoading ? 'Loading listing…' : inspectDetail?.title}
                </h2>
                {inspectDetail && (
                  <p className="text-[13.5px] text-[var(--ink-muted)] font-mono mt-1.5 break-all">
                    {onFilterCompany ? (
                      <button
                        type="button"
                        onClick={() => {
                          const co = inspectDetail.company;
                          setInspectDetail(null);
                          onFilterCompany(co);
                        }}
                        className="hover:text-[var(--ink)] hover:underline underline-offset-4 cursor-pointer"
                      >
                        {inspectDetail.company}
                      </button>
                    ) : (
                      inspectDetail.company
                    )}{' '}
                    · {inspectDetail.job_id}
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => setInspectDetail(null)}
                aria-label="Close inspector"
                className="p-2 text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer"
              >
                <X className="size-5" />
              </button>
            </div>

            {inspectDetail && (
              <>
                <div className="grid grid-cols-2 gap-5 text-[14px] border-b border-[var(--border)] pb-6">
                  <div>
                    <div className="text-[13px] text-[var(--ink-subtle)]">Provider</div>
                    <div className="font-medium text-[var(--ink)] mt-1">{inspectDetail.provider}</div>
                  </div>
                  <div>
                    <div className="text-[13px] text-[var(--ink-subtle)]">Status</div>
                    <div className="font-medium capitalize text-[var(--ink)] mt-1">{inspectDetail.status}</div>
                  </div>
                  <div>
                    <div className="text-[13px] text-[var(--ink-subtle)]">Work model</div>
                    <div className="font-medium text-[var(--ink)] mt-1">{inspectDetail.work_model || 'Not stated'}</div>
                  </div>
                  <div>
                    <div className="text-[13px] text-[var(--ink-subtle)]">Salary</div>
                    <div className="font-mono text-[13.5px] text-[var(--ink)] mt-1">
                      {inspectDetail.salary || 'Not stated'}
                    </div>
                  </div>
                </div>

                {inspectDetail.source_url && (
                  <a
                    href={inspectDetail.source_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-[14px] font-medium text-[var(--neon-text)] underline underline-offset-4 break-all"
                  >
                    {inspectDetail.source_url}
                  </a>
                )}

                <div className="flex flex-col gap-2">
                  <h3 className="text-[15px] font-semibold text-[var(--ink)]">Description preview</h3>
                  <p className="text-[14.5px] text-[var(--ink-muted)] leading-relaxed whitespace-pre-wrap">
                    {inspectDetail.description_preview || 'No description stored.'}
                  </p>
                </div>

                <div className="flex flex-col gap-2">
                  <h3 className="text-[15px] font-semibold text-[var(--ink)]">Canonical JSON</h3>
                  <pre className="p-4 rounded-lg border border-[var(--border)] bg-[var(--bg)] text-[12.5px] font-mono text-[var(--ink-muted)] overflow-x-auto leading-relaxed">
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
