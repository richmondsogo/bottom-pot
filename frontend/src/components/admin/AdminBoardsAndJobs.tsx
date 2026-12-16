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
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[22px] font-semibold tracking-[-0.025em] text-[var(--ink)]">
            Tracked Boards
          </h1>
          <p className="text-sm text-[var(--ink-muted)] mt-1">
            Inspect polling health, reset stuck failure counters, or register a direct employer board.
          </p>
        </div>
        <button
          type="button"
          onClick={() => setShowAdd((v) => !v)}
          className="h-9 px-4 rounded-[var(--radius-md)] bg-[var(--ink)] text-[var(--bg)] text-xs font-medium hover:opacity-90 active:scale-[0.98] transition-[opacity,transform] duration-140 cursor-pointer"
        >
          {showAdd ? 'Cancel' : 'Add board'}
        </button>
      </div>

      {showAdd && (
        <form
          onSubmit={(e) => void handleSubmitNew(e)}
          className="py-4 border-y border-[var(--border)] flex flex-wrap items-end gap-3"
        >
          <label className="flex flex-col gap-1 text-xs text-[var(--ink-muted)]">
            <span>Provider</span>
            <select
              value={newProvider}
              onChange={(e) => setNewProvider(e.target.value)}
              className="h-9 px-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] text-xs text-[var(--ink)]"
            >
              {MONITORABLE_PROVIDERS.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs text-[var(--ink-muted)]">
            <span>Board slug / token</span>
            <input
              type="text"
              required
              placeholder="e.g. stripe"
              value={newToken}
              onChange={(e) => setNewToken(e.target.value)}
              className="h-9 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] text-xs text-[var(--ink)] w-44"
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-[var(--ink-muted)]">
            <span>Company name</span>
            <input
              type="text"
              placeholder="e.g. Stripe"
              value={newCompany}
              onChange={(e) => setNewCompany(e.target.value)}
              className="h-9 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] text-xs text-[var(--ink)] w-48"
            />
          </label>
          <button
            type="submit"
            disabled={busyKey === 'board:add'}
            className="h-9 px-4 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-xs font-medium text-[var(--ink)] cursor-pointer disabled:opacity-50"
          >
            {busyKey === 'board:add' ? 'Saving...' : 'Register'}
          </button>
        </form>
      )}

      {/* Filter underline tabs + inline search */}
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border)]">
        <div className="flex items-center gap-5" role="tablist" aria-label="Filter boards">
          {(['all', 'due', 'failing', 'paused'] as const).map((tab) => (
            <button
              key={tab}
              type="button"
              role="tab"
              aria-selected={boardFilter === tab}
              onClick={() => onChangeFilter(tab)}
              className={`pb-2.5 text-xs font-medium capitalize border-b-2 -mb-px cursor-pointer ${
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
          className="pb-2 flex items-center gap-2"
        >
          <input
            type="search"
            value={boardQuery}
            onChange={(e) => onChangeQuery(e.target.value)}
            placeholder="Filter boards..."
            aria-label="Filter boards"
            className="h-8 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] text-xs text-[var(--ink)] w-52 focus:outline-none focus:border-[var(--border-strong)]"
          />
          <button
            type="submit"
            className="h-8 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-xs text-[var(--ink)] cursor-pointer"
          >
            Search
          </button>
        </form>
      </div>

      {/* Crisp Hairline Table */}
      <div className="overflow-x-auto">
        <table className="w-full text-left border-collapse text-xs">
          <thead>
            <tr className="border-b border-[var(--border)] text-[var(--ink-subtle)]">
              <th className="py-2.5 pr-4 font-medium">Company</th>
              <th className="py-2.5 pr-4 font-medium">Provider</th>
              <th className="py-2.5 pr-4 font-medium">Jobs</th>
              <th className="py-2.5 pr-4 font-medium">Failures</th>
              <th className="py-2.5 pr-4 font-medium">Last check</th>
              <th className="py-2.5 pr-4 font-medium">Status</th>
              <th className="py-2.5 text-right font-medium">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--border)]">
            {boards.length === 0 ? (
              <tr>
                <td colSpan={7} className="py-8 text-[var(--ink-muted)]">
                  No tracked boards match this filter.
                </td>
              </tr>
            ) : (
              boards.map((b) => {
                const paused = b.verification_status === 'rejected';
                return (
                  <tr key={b.id} className="hover:bg-[var(--surface-hover)]/50">
                    <td className="py-3 pr-4">
                      <div className="font-medium text-[var(--ink)]">{b.company_name || b.board_token}</div>
                      <div className="font-mono text-[11px] text-[var(--ink-subtle)]">{b.board_token}</div>
                    </td>
                    <td className="py-3 pr-4 font-mono text-[var(--ink-muted)]">{b.ats_provider}</td>
                    <td className="py-3 pr-4 font-mono tabular-nums text-[var(--ink)]">{b.active_job_count}</td>
                    <td
                      className={`py-3 pr-4 font-mono tabular-nums ${
                        b.failure_count > 0 ? 'text-destructive font-semibold' : 'text-[var(--ink-muted)]'
                      }`}
                    >
                      {b.failure_count}
                    </td>
                    <td className="py-3 pr-4 font-mono text-[var(--ink-muted)]">
                      {formatRelativeTs(b.last_successful_check)}
                    </td>
                    <td className="py-3 pr-4 text-[var(--ink-muted)]">
                      {paused ? 'Paused' : b.is_due ? 'Due' : 'Healthy'}
                    </td>
                    <td className="py-3 text-right whitespace-nowrap space-x-2">
                      <button
                        type="button"
                        disabled={busyKey === `board:${b.id}`}
                        onClick={() => onBoardAction(b.id, 'force_due')}
                        className="text-xs text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-2 cursor-pointer disabled:opacity-50"
                      >
                        Queue now
                      </button>
                      {b.failure_count > 0 && (
                        <button
                          type="button"
                          disabled={busyKey === `board:${b.id}`}
                          onClick={() => onBoardAction(b.id, 'reset_failures')}
                          className="text-xs text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-2 cursor-pointer disabled:opacity-50"
                        >
                          Reset
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={busyKey === `board:${b.id}`}
                        onClick={() => onBoardAction(b.id, paused ? 'resume' : 'pause')}
                        className="text-xs text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-2 cursor-pointer disabled:opacity-50"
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
  );
};

interface AdminJobsSectionProps {
  jobs: AdminJobRow[];
  jobQuery: string;
  jobStatus: 'all' | 'active' | 'flagged_review' | 'closed';
  busyKey: string | null;
  onChangeQuery: (q: string) => void;
  onChangeStatus: (s: 'all' | 'active' | 'flagged_review' | 'closed') => void;
  onSearch: () => void;
  onSetJobStatus: (jobId: string, status: 'active' | 'closed' | 'flagged_review') => void;
  onRequeueJob: (jobId: string) => void;
}

export const AdminJobsSection: React.FC<AdminJobsSectionProps> = ({
  jobs,
  jobQuery,
  jobStatus,
  busyKey,
  onChangeQuery,
  onChangeStatus,
  onSearch,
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
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-[22px] font-semibold tracking-[-0.025em] text-[var(--ink)]">
          Jobs Inspector
        </h1>
        <p className="text-sm text-[var(--ink-muted)] mt-1">
          Search across indexed listings, inspect extracted JSON, re-queue for Gemini, or moderate live status.
        </p>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border)]">
        <div className="flex items-center gap-5" role="tablist" aria-label="Filter jobs by status">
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
              className={`pb-2.5 text-xs font-medium border-b-2 -mb-px cursor-pointer ${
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
          className="pb-2 flex items-center gap-2"
        >
          <input
            type="search"
            value={jobQuery}
            onChange={(e) => onChangeQuery(e.target.value)}
            placeholder="Title, company, or job ID..."
            aria-label="Search jobs"
            className="h-8 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] text-xs text-[var(--ink)] w-60 focus:outline-none focus:border-[var(--border-strong)]"
          />
          <button
            type="submit"
            className="h-8 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-xs text-[var(--ink)] cursor-pointer"
          >
            Search
          </button>
        </form>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-left border-collapse text-xs">
          <thead>
            <tr className="border-b border-[var(--border)] text-[var(--ink-subtle)]">
              <th className="py-2.5 pr-4 font-medium">Role</th>
              <th className="py-2.5 pr-4 font-medium">Source</th>
              <th className="py-2.5 pr-4 font-medium">Eligibility</th>
              <th className="py-2.5 pr-4 font-medium">Pipeline</th>
              <th className="py-2.5 pr-4 font-medium">Status</th>
              <th className="py-2.5 text-right font-medium">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--border)]">
            {jobs.length === 0 ? (
              <tr>
                <td colSpan={6} className="py-8 text-[var(--ink-muted)]">
                  No jobs found.
                </td>
              </tr>
            ) : (
              jobs.map((j) => (
                <tr key={j.job_id} className="hover:bg-[var(--surface-hover)]/50">
                  <td className="py-3 pr-4 max-w-[300px]">
                    <div className="font-medium text-[var(--ink)] truncate">{j.title}</div>
                    <div className="text-[11px] text-[var(--ink-muted)] truncate">
                      {j.company} {j.location ? `· ${j.location}` : ''}
                    </div>
                  </td>
                  <td className="py-3 pr-4 font-mono text-[var(--ink-muted)]">{j.provider}</td>
                  <td className="py-3 pr-4 font-mono text-[var(--ink-muted)]">
                    {j.eligibility}
                    {j.llm_checked ? ' · llm' : ''}
                  </td>
                  <td className="py-3 pr-4 font-mono text-[var(--ink-subtle)]">{j.enrichment_state}</td>
                  <td className="py-3 pr-4 font-mono text-[var(--ink-muted)]">{j.status}</td>
                  <td className="py-3 text-right whitespace-nowrap space-x-2.5">
                    <button
                      type="button"
                      onClick={() => void openInspector(j.job_id)}
                      className="text-xs text-[var(--ink)] underline underline-offset-2 cursor-pointer"
                    >
                      Inspect
                    </button>
                    <button
                      type="button"
                      disabled={busyKey === `job:${j.job_id}`}
                      onClick={() => onRequeueJob(j.job_id)}
                      className="text-xs text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-2 cursor-pointer disabled:opacity-50"
                    >
                      Re-queue
                    </button>
                    <button
                      type="button"
                      disabled={busyKey === `job:${j.job_id}`}
                      onClick={() => onSetJobStatus(j.job_id, j.status === 'active' ? 'closed' : 'active')}
                      className="text-xs text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-2 cursor-pointer disabled:opacity-50"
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

      {/* Edge-attached Job Inspector Drawer */}
      {(inspectDetail || inspectLoading) && (
        <div
          className="fixed inset-0 z-50 flex justify-end bg-black/40"
          onClick={() => setInspectDetail(null)}
          role="dialog"
          aria-modal="true"
          aria-label="Job JSON inspector"
        >
          <div
            className="w-full max-w-[540px] h-full bg-[var(--surface)] border-l border-[var(--border)] p-6 overflow-y-auto flex flex-col gap-5"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-4 pb-4 border-b border-[var(--border)]">
              <div className="min-w-0">
                <h2 className="text-base font-semibold text-[var(--ink)]">
                  {inspectLoading ? 'Loading listing...' : inspectDetail?.title}
                </h2>
                {inspectDetail && (
                  <p className="text-xs text-[var(--ink-muted)] font-mono mt-1 break-all">
                    {inspectDetail.company} · {inspectDetail.job_id}
                  </p>
                )}
              </div>
              <button
                type="button"
                onClick={() => setInspectDetail(null)}
                aria-label="Close inspector"
                className="p-1.5 text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer"
              >
                <X className="size-4" />
              </button>
            </div>

            {inspectDetail && (
              <>
                <div className="grid grid-cols-2 gap-3 text-xs border-b border-[var(--border)] pb-4">
                  <div>
                    <div className="text-[var(--ink-subtle)]">Provider</div>
                    <div className="font-mono text-[var(--ink)] mt-0.5">{inspectDetail.provider}</div>
                  </div>
                  <div>
                    <div className="text-[var(--ink-subtle)]">Status</div>
                    <div className="font-mono text-[var(--ink)] mt-0.5">{inspectDetail.status}</div>
                  </div>
                  <div>
                    <div className="text-[var(--ink-subtle)]">Work model</div>
                    <div className="font-mono text-[var(--ink)] mt-0.5">{inspectDetail.work_model || 'unstated'}</div>
                  </div>
                  <div>
                    <div className="text-[var(--ink-subtle)]">Salary</div>
                    <div className="font-mono text-[var(--ink)] mt-0.5">{inspectDetail.salary || 'blank'}</div>
                  </div>
                </div>

                {inspectDetail.source_url && (
                  <a
                    href={inspectDetail.source_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-xs font-medium text-[var(--neon-text)] underline underline-offset-4 break-all"
                  >
                    {inspectDetail.source_url}
                  </a>
                )}

                <div className="flex flex-col gap-1.5">
                  <h3 className="text-xs font-semibold text-[var(--ink)]">Description preview</h3>
                  <p className="text-xs text-[var(--ink-muted)] leading-relaxed whitespace-pre-wrap">
                    {inspectDetail.description_preview || 'No description stored.'}
                  </p>
                </div>

                <div className="flex flex-col gap-1.5">
                  <h3 className="text-xs font-semibold text-[var(--ink)]">Canonical JSON</h3>
                  <pre className="p-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] text-[11px] font-mono text-[var(--ink-muted)] overflow-x-auto leading-relaxed">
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
