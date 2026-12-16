import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { toast } from 'sonner';
import { apiUrl } from '../lib/apiBase';
import { LogoSymbol } from './BottomPotLogo';
import { AdminBoardsSection, AdminJobsSection } from './admin/AdminBoardsAndJobs';
import { AdminAuditSection, AdminControlsSection } from './admin/AdminControlsAndAudit';
import type {
  AdminJobRow,
  AdminSectionId,
  AuditEntry,
  BoardRow,
  CompanyRow,
  FxRateRow,
  HealthSummary,
  ReportRow,
  RuntimeConfig,
} from './admin/adminTypes';

export interface AdminDashboardProps {
  onOpenSearchWorkspace: () => void;
  onLogout: () => void;
}

const NAV_ITEMS: Array<{ id: AdminSectionId; label: string; keyHint: string }> = [
  { id: 'overview', label: 'Overview', keyHint: '1' },
  { id: 'boards', label: 'Boards', keyHint: '2' },
  { id: 'jobs', label: 'Jobs', keyHint: '3' },
  { id: 'companies', label: 'Companies', keyHint: '4' },
  { id: 'reports', label: 'QA Reports', keyHint: '5' },
  { id: 'controls', label: 'Controls', keyHint: '6' },
  { id: 'audit', label: 'Audit Log', keyHint: '7' },
];

export const AdminDashboard: React.FC<AdminDashboardProps> = ({
  onOpenSearchWorkspace,
  onLogout,
}) => {
  const [section, setSection] = useState<AdminSectionId>('overview');
  const [summary, setSummary] = useState<HealthSummary | null>(null);
  const [boards, setBoards] = useState<BoardRow[]>([]);
  const [jobs, setJobs] = useState<AdminJobRow[]>([]);
  const [companies, setCompanies] = useState<CompanyRow[]>([]);
  const [reports, setReports] = useState<ReportRow[]>([]);
  const [config, setConfig] = useState<RuntimeConfig | null>(null);
  const [fxRates, setFxRates] = useState<FxRateRow[]>([]);
  const [auditEntries, setAuditEntries] = useState<AuditEntry[]>([]);

  const [boardQuery, setBoardQuery] = useState('');
  const [boardFilter, setBoardFilter] = useState<'all' | 'due' | 'failing' | 'paused'>('all');
  const [jobQuery, setJobQuery] = useState('');
  const [jobStatus, setJobStatus] = useState<'all' | 'active' | 'flagged_review' | 'closed'>('all');
  const [companyQuery, setCompanyQuery] = useState('');
  const [companyFilter, setCompanyFilter] = useState<'all' | 'active' | 'blocked'>('all');
  const [reportFilter, setReportFilter] = useState<'all' | 'open' | 'confirmed' | 'dismissed'>('all');

  const [loading, setLoading] = useState(true);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [lastOutput, setLastOutput] = useState<string | null>(null);

  const fetchCore = useCallback(async () => {
    const [hRes, cRes, rRes, cfgRes, bRes, jRes, fxRes, audRes] = await Promise.all([
      fetch(apiUrl('/api/admin/health-summary'), { credentials: 'include' }),
      fetch(apiUrl('/api/admin/companies?include_blocked=true'), { credentials: 'include' }),
      fetch(apiUrl('/api/admin/reports'), { credentials: 'include' }),
      fetch(apiUrl('/api/admin/config'), { credentials: 'include' }),
      fetch(apiUrl('/api/admin/boards?limit=250'), { credentials: 'include' }),
      fetch(apiUrl('/api/admin/jobs?limit=60'), { credentials: 'include' }),
      fetch(apiUrl('/api/admin/fx-rates'), { credentials: 'include' }),
      fetch(apiUrl('/api/admin/audit-log?limit=80'), { credentials: 'include' }),
    ]);
    return {
      summary: hRes.ok ? ((await hRes.json()) as HealthSummary) : null,
      companies: cRes.ok ? (((await cRes.json()).companies ?? []) as CompanyRow[]) : null,
      reports: rRes.ok ? (((await rRes.json()).reports ?? []) as ReportRow[]) : null,
      config: cfgRes.ok ? ((await cfgRes.json()) as RuntimeConfig) : null,
      boards: bRes.ok ? (((await bRes.json()).boards ?? []) as BoardRow[]) : null,
      jobs: jRes.ok ? (((await jRes.json()).jobs ?? []) as AdminJobRow[]) : null,
      fxRates: fxRes.ok ? (((await fxRes.json()).rates ?? []) as FxRateRow[]) : null,
      audit: audRes.ok ? (((await audRes.json()).entries ?? []) as AuditEntry[]) : null,
    };
  }, []);

  const refreshAll = useCallback(async () => {
    setLoading(true);
    try {
      const data = await fetchCore();
      if (data.summary) setSummary(data.summary);
      if (data.companies) setCompanies(data.companies);
      if (data.reports) setReports(data.reports);
      if (data.config) setConfig(data.config);
      if (data.boards) setBoards(data.boards);
      if (data.jobs) setJobs(data.jobs);
      if (data.fxRates) setFxRates(data.fxRates);
      if (data.audit) setAuditEntries(data.audit);
    } catch {
      toast.error('Failed to refresh admin data.');
    } finally {
      setLoading(false);
    }
  }, [fetchCore]);

  useEffect(() => {
    let active = true;
    fetchCore()
      .then((data) => {
        if (!active) return;
        if (data.summary) setSummary(data.summary);
        if (data.companies) setCompanies(data.companies);
        if (data.reports) setReports(data.reports);
        if (data.config) setConfig(data.config);
        if (data.boards) setBoards(data.boards);
        if (data.jobs) setJobs(data.jobs);
        if (data.fxRates) setFxRates(data.fxRates);
        if (data.audit) setAuditEntries(data.audit);
      })
      .catch(() => {
        if (active) toast.error('Unable to load admin operations data.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [fetchCore]);

  // Keyboard shortcuts: 1-7 switch sections, R refreshes (ignored inside inputs)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const idx = Number(e.key) - 1;
      if (idx >= 0 && idx < NAV_ITEMS.length) {
        setSection(NAV_ITEMS[idx].id);
      } else if (e.key.toLowerCase() === 'r') {
        void refreshAll();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [refreshAll]);

  const loadBoards = async (q = boardQuery, st = boardFilter) => {
    const params = new URLSearchParams({ limit: '250' });
    if (q.trim()) params.set('q', q.trim());
    if (st !== 'all') params.set('status', st);
    const res = await fetch(apiUrl(`/api/admin/boards?${params.toString()}`), {
      credentials: 'include',
    });
    if (res.ok) {
      const data = await res.json();
      setBoards(Array.isArray(data.boards) ? data.boards : []);
    }
  };

  const loadJobs = async (q = jobQuery, st = jobStatus) => {
    const params = new URLSearchParams({ limit: '80', status: st });
    if (q.trim()) params.set('q', q.trim());
    const res = await fetch(apiUrl(`/api/admin/jobs?${params.toString()}`), {
      credentials: 'include',
    });
    if (res.ok) {
      const data = await res.json();
      setJobs(Array.isArray(data.jobs) ? data.jobs : []);
    }
  };

  const runAction = async (label: string, path: string) => {
    setBusyKey(path);
    try {
      const res = await fetch(apiUrl(path), { method: 'POST', credentials: 'include' });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        toast.error(`${label} failed (${res.status})`);
      } else {
        setLastOutput(`${label}: ${JSON.stringify(data)}`);
        toast.success(`${label} completed`);
        await refreshAll();
      }
    } catch {
      toast.error(`${label} request failed`);
    } finally {
      setBusyKey(null);
    }
  };

  const handleBoardAction = async (
    boardId: number,
    action: 'reset_failures' | 'force_due' | 'pause' | 'resume'
  ) => {
    setBusyKey(`board:${boardId}`);
    try {
      const res = await fetch(apiUrl(`/api/admin/boards/${boardId}/status`), {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action }),
      });
      if (res.ok) {
        toast.success(`Board updated (${action})`);
        await loadBoards();
      } else {
        toast.error('Failed to update board');
      }
    } finally {
      setBusyKey(null);
    }
  };

  const handleAddBoard = async (provider: string, token: string, companyName: string) => {
    setBusyKey('board:add');
    try {
      const res = await fetch(apiUrl('/api/admin/boards'), {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ats_provider: provider,
          board_token: token,
          company_name: companyName || token,
        }),
      });
      if (res.ok) {
        toast.success(`Registered ${provider}:${token}`);
        await refreshAll();
        return true;
      }
      toast.error('Unable to register board');
      return false;
    } finally {
      setBusyKey(null);
    }
  };

  const handleSetJobStatus = async (jobId: string, nextStatus: 'active' | 'closed' | 'flagged_review') => {
    setBusyKey(`job:${jobId}`);
    try {
      const res = await fetch(apiUrl(`/api/admin/jobs/${encodeURIComponent(jobId)}/status`), {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status: nextStatus }),
      });
      if (res.ok) {
        toast.success(`Job marked ${nextStatus}`);
        await loadJobs();
      }
    } finally {
      setBusyKey(null);
    }
  };

  const handleRequeueJob = async (jobId: string) => {
    setBusyKey(`job:${jobId}`);
    try {
      const res = await fetch(apiUrl(`/api/admin/jobs/${encodeURIComponent(jobId)}/requeue`), {
        method: 'POST',
        credentials: 'include',
      });
      if (res.ok) {
        toast.success('Re-queued for Gemini enrichment');
        await loadJobs();
      }
    } finally {
      setBusyKey(null);
    }
  };

  const handleToggleCompanyBlock = async (slug: string, blocked: boolean) => {
    setBusyKey(`co:${slug}`);
    try {
      const res = await fetch(apiUrl(`/api/admin/companies/${encodeURIComponent(slug)}/block`), {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ blocked }),
      });
      if (res.ok) {
        toast.success(blocked ? `Blocked ${slug} (410 Gone)` : `Restored ${slug}`);
        await refreshAll();
      }
    } finally {
      setBusyKey(null);
    }
  };

  const handleResolveReport = async (jobId: string, action: 'confirm' | 'dismiss') => {
    setBusyKey(`rep:${jobId}`);
    try {
      const res = await fetch(apiUrl(`/api/admin/reports/${encodeURIComponent(jobId)}/resolve`), {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action }),
      });
      if (res.ok) {
        toast.success(action === 'confirm' ? 'Confirmed & hidden' : 'Dismissed & restored');
        await refreshAll();
      }
    } finally {
      setBusyKey(null);
    }
  };

  const handleExportEval = async () => {
    const res = await fetch(apiUrl('/api/admin/reports/export-eval'), { credentials: 'include' });
    if (!res.ok) return;
    const data = await res.json();
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'bottom-pot-confirmed-eval-cases.json';
    a.click();
    URL.revokeObjectURL(url);
  };

  const handlePatchConfig = async (patch: Partial<RuntimeConfig>) => {
    const firstKey = Object.keys(patch)[0] || 'save';
    setBusyKey(`cfg:${firstKey}`);
    try {
      const res = await fetch(apiUrl('/api/admin/config'), {
        method: 'PATCH',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      });
      if (res.ok) {
        setConfig((await res.json()) as RuntimeConfig);
        toast.success('Runtime setting updated');
        await refreshAll();
      } else {
        toast.error('Failed to update setting');
      }
    } finally {
      setBusyKey(null);
    }
  };

  const handlePushIndex = async (url: string, action: 'URL_UPDATED' | 'URL_DELETED') => {
    setBusyKey('push-index');
    try {
      const res = await fetch(apiUrl('/api/admin/actions/push-index'), {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url, action }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        setLastOutput(`Push index (${action}): ${JSON.stringify(data.result)}`);
        toast.success(`Dispatched ${action}`);
      } else {
        toast.error('Push index request failed');
      }
    } finally {
      setBusyKey(null);
    }
  };

  const visibleCompanies = useMemo(() => {
    const needle = companyQuery.trim().toLowerCase();
    return companies.filter((c) => {
      if (companyFilter === 'active' && c.is_blocked) return false;
      if (companyFilter === 'blocked' && !c.is_blocked) return false;
      if (
        needle &&
        !c.canonical_name.toLowerCase().includes(needle) &&
        !c.slug.toLowerCase().includes(needle) &&
        !(c.domain || '').toLowerCase().includes(needle)
      ) {
        return false;
      }
      return true;
    });
  }, [companies, companyQuery, companyFilter]);

  const visibleReports = useMemo(() => {
    if (reportFilter === 'all') return reports;
    return reports.filter((r) => r.status === reportFilter);
  }, [reports, reportFilter]);

  const sortedSources = useMemo(() => {
    if (!summary) return [];
    const total = Math.max(1, summary.total_active_jobs);
    return Object.entries(summary.jobs_by_source)
      .sort((a, b) => b[1] - a[1])
      .map(([name, count]) => ({
        name,
        count,
        share: ((count / total) * 100).toFixed(1),
      }));
  }, [summary]);

  const navCounts: Partial<Record<AdminSectionId, number>> = {
    boards: summary?.total_boards ?? boards.length,
    companies: companies.length,
    reports: summary?.open_reports_count ?? 0,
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
      {/* Left Navigation Rail (Desktop) / Compact Top Nav (Mobile) */}
      <aside className="w-full md:w-[224px] shrink-0 border-b md:border-b-0 md:border-r border-[var(--border)] bg-[var(--bg)] flex flex-col justify-between md:sticky md:top-0 md:h-screen">
        <div className="p-4 md:p-5 flex flex-col gap-5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <LogoSymbol className="h-4 w-auto text-[var(--ink)]" aria-hidden="true" />
              <span className="font-semibold text-sm tracking-[-0.02em]">Bottom Pot</span>
              <span className="text-[11px] font-mono text-[var(--ink-subtle)]">/ admin</span>
            </div>
            <button
              type="button"
              onClick={() => void refreshAll()}
              disabled={loading}
              title="Refresh data (r)"
              className="text-xs font-mono text-[var(--ink-subtle)] hover:text-[var(--ink)] cursor-pointer disabled:opacity-40"
            >
              {loading ? '...' : 'sync'}
            </button>
          </div>

          <nav aria-label="Admin sections" className="flex md:flex-col gap-1 overflow-x-auto">
            {NAV_ITEMS.map((item) => {
              const active = section === item.id;
              const badgeCount = navCounts[item.id];
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setSection(item.id)}
                  aria-current={active ? 'page' : undefined}
                  className={`h-8 px-2.5 rounded-[var(--radius-md)] text-xs flex items-center justify-between gap-3 whitespace-nowrap cursor-pointer ${
                    active
                      ? 'bg-[var(--surface-hover)] text-[var(--ink)] font-medium'
                      : 'text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]/60'
                  }`}
                >
                  <span>{item.label}</span>
                  <span className="font-mono text-[11px] tabular-nums text-[var(--ink-subtle)]">
                    {badgeCount !== undefined ? badgeCount : item.keyHint}
                  </span>
                </button>
              );
            })}
          </nav>
        </div>

        {/* Bottom Rail Actions */}
        <div className="hidden md:flex flex-col gap-1 p-4 border-t border-[var(--border)] text-xs">
          <button
            type="button"
            onClick={onOpenSearchWorkspace}
            className="h-8 px-2.5 rounded-[var(--radius-md)] text-left text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]/60 cursor-pointer"
          >
            Search &amp; telemetry
          </button>
          <button
            type="button"
            onClick={toggleTheme}
            className="h-8 px-2.5 rounded-[var(--radius-md)] text-left text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]/60 cursor-pointer"
          >
            Toggle theme
          </button>
          <button
            type="button"
            onClick={onLogout}
            className="h-8 px-2.5 rounded-[var(--radius-md)] text-left text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]/60 cursor-pointer"
          >
            Sign out
          </button>
        </div>
      </aside>

      {/* Main Content Canvas */}
      <main className="flex-1 min-w-0 px-5 sm:px-8 md:px-12 py-8 md:py-10">
        <div className="max-w-[980px] flex flex-col gap-10">
          {section === 'overview' && (
            <>
              <div className="flex flex-wrap items-end justify-between gap-4">
                <div>
                  <h1 className="text-[22px] font-semibold tracking-[-0.025em] text-[var(--ink)]">
                    Operations Control Center
                  </h1>
                  <p className="text-sm text-[var(--ink-muted)] mt-1">
                    {summary
                      ? `${summary.healthy ? 'Pipeline healthy' : 'Attention required'} · ${
                          config?.gemini_free_tier_mode
                            ? 'Gemini Free Tier mode ($0)'
                            : summary.gemini_configured
                              ? 'Gemini paid budget lock active'
                              : 'Gemini key unset'
                        }`
                      : 'Loading live telemetry...'}
                  </p>
                </div>
                <div className="flex md:hidden items-center gap-3 text-xs">
                  <button
                    type="button"
                    onClick={onOpenSearchWorkspace}
                    className="text-[var(--ink-muted)] underline underline-offset-4 cursor-pointer"
                  >
                    Search workspace
                  </button>
                  <button
                    type="button"
                    onClick={onLogout}
                    className="text-[var(--ink-muted)] underline underline-offset-4 cursor-pointer"
                  >
                    Sign out
                  </button>
                </div>
              </div>

              {/* Borderless Hairline KPI Strip */}
              <section
                aria-label="Pipeline metrics"
                className="grid grid-cols-2 lg:grid-cols-4 gap-y-6 py-6 border-y border-[var(--border)] lg:divide-x lg:divide-[var(--border)]"
              >
                <div className="lg:pr-6 flex flex-col gap-1">
                  <span className="text-xs text-[var(--ink-subtle)]">Active jobs</span>
                  <span className="text-2xl font-semibold font-mono tabular-nums tracking-tight">
                    {summary ? summary.total_active_jobs.toLocaleString() : '—'}
                  </span>
                  <span className="text-xs font-mono text-[var(--ink-muted)]">
                    {summary ? `${summary.hydration_pct}% hydrated` : '—'}
                  </span>
                </div>

                <div className="lg:px-6 flex flex-col gap-1">
                  <span className="text-xs text-[var(--ink-subtle)]">Tracked boards</span>
                  <span className="text-2xl font-semibold font-mono tabular-nums tracking-tight">
                    {summary ? summary.total_boards.toLocaleString() : '—'}
                  </span>
                  <span className="text-xs font-mono text-[var(--ink-muted)]">
                    {summary ? `${summary.due_boards} due · ${summary.zero_job_alarms.length} alarms` : '—'}
                  </span>
                </div>

                <div className="lg:px-6 flex flex-col gap-1">
                  <span className="text-xs text-[var(--ink-subtle)]">Gemini spend</span>
                  <span className="text-2xl font-semibold font-mono tabular-nums tracking-tight">
                    {summary ? `$${summary.mtd_gemini_spend_usd.toFixed(2)}` : '—'}
                  </span>
                  <span className="text-xs font-mono text-[var(--ink-muted)]">
                    {summary
                      ? `cap $${summary.month_cap_usd.toFixed(2)} · thoughts=${summary.thoughts_token_count}`
                      : '—'}
                  </span>
                </div>

                <div className="lg:pl-6 flex flex-col gap-1">
                  <span className="text-xs text-[var(--ink-subtle)]">Directory &amp; QA</span>
                  <span className="text-2xl font-semibold font-mono tabular-nums tracking-tight">
                    {companies.length.toLocaleString()}
                  </span>
                  <span className="text-xs font-mono text-[var(--ink-muted)]">
                    {summary
                      ? `${summary.open_reports_count} open reports · ${summary.blocked_companies_count} blocked`
                      : '—'}
                  </span>
                </div>
              </section>

              {/* Manual Operations Bar */}
              <section className="flex flex-col gap-3">
                <h2 className="text-sm font-semibold text-[var(--ink)]">Manual triggers</h2>
                <div className="flex flex-wrap gap-2">
                  {[
                    ['Poll due boards (5)', '/api/admin/actions/monitor?max_boards=5'],
                    ['Run eligibility enricher', '/api/admin/actions/enrich'],
                    ['Sync global & RSS feeds', '/api/admin/actions/sync-feeds'],
                    ['Sync companies from jobs', '/api/admin/actions/sync-companies'],
                    ['Sync daily FX rates', '/api/admin/actions/sync-fx'],
                    ['Reap batches & prune', '/api/admin/actions/reap-prune'],
                    ['Flush search cache', '/api/admin/actions/clear-cache'],
                    ['Send health digest', '/api/admin/actions/send-digest'],
                  ].map(([label, path]) => (
                    <button
                      key={path}
                      type="button"
                      disabled={busyKey !== null}
                      onClick={() => void runAction(label, path)}
                      className="h-9 px-3.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--border-strong)] hover:bg-[var(--surface-hover)] text-xs font-medium text-[var(--ink)] active:scale-[0.98] transition-[background-color,border-color,transform] duration-140 cursor-pointer disabled:opacity-50"
                    >
                      {busyKey === path ? 'Running...' : label}
                    </button>
                  ))}
                </div>
                {lastOutput && (
                  <p
                    role="status"
                    className="pt-2 text-xs font-mono text-[var(--ink-muted)] break-all"
                  >
                    {lastOutput}
                  </p>
                )}
              </section>

              {/* Source Distribution Hairline Table */}
              <section className="flex flex-col gap-3">
                <h2 className="text-sm font-semibold text-[var(--ink)]">Inventory by source</h2>
                <div className="border-t border-[var(--border)] overflow-x-auto">
                  <table className="w-full text-left border-collapse text-xs">
                    <thead>
                      <tr className="border-b border-[var(--border)] text-[var(--ink-subtle)]">
                        <th className="py-2.5 pr-4 font-medium">Source</th>
                        <th className="py-2.5 pr-4 font-medium">Active jobs</th>
                        <th className="py-2.5 pr-4 font-medium">Share</th>
                        <th className="py-2.5 text-right font-medium">Health</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border)]">
                      {sortedSources.map((src) => (
                        <tr key={src.name}>
                          <td className="py-2.5 pr-4 font-mono text-[var(--ink)]">{src.name}</td>
                          <td className="py-2.5 pr-4 font-mono tabular-nums text-[var(--ink)]">
                            {src.count.toLocaleString()}
                          </td>
                          <td className="py-2.5 pr-4 font-mono tabular-nums text-[var(--ink-muted)]">
                            {src.share}%
                          </td>
                          <td
                            className={`py-2.5 text-right font-mono ${
                              src.count === 0 ? 'text-destructive font-semibold' : 'text-[var(--ink-subtle)]'
                            }`}
                          >
                            {src.count === 0 ? '0-job alarm' : 'OK'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </>
          )}

          {section === 'boards' && (
            <AdminBoardsSection
              boards={boards}
              boardQuery={boardQuery}
              boardFilter={boardFilter}
              busyKey={busyKey}
              onChangeQuery={setBoardQuery}
              onChangeFilter={(f) => {
                setBoardFilter(f);
                void loadBoards(boardQuery, f);
              }}
              onSearch={() => void loadBoards()}
              onBoardAction={(id, action) => void handleBoardAction(id, action)}
              onAddBoard={handleAddBoard}
            />
          )}

          {section === 'jobs' && (
            <AdminJobsSection
              jobs={jobs}
              jobQuery={jobQuery}
              jobStatus={jobStatus}
              busyKey={busyKey}
              onChangeQuery={setJobQuery}
              onChangeStatus={(st) => {
                setJobStatus(st);
                void loadJobs(jobQuery, st);
              }}
              onSearch={() => void loadJobs()}
              onSetJobStatus={(id, st) => void handleSetJobStatus(id, st)}
              onRequeueJob={(id) => void handleRequeueJob(id)}
            />
          )}

          {section === 'companies' && (
            <div className="flex flex-col gap-6">
              <div className="flex flex-wrap items-end justify-between gap-4">
                <div>
                  <h1 className="text-[22px] font-semibold tracking-[-0.025em] text-[var(--ink)]">
                    Employer directory &amp; takedown kill-switch
                  </h1>
                  <p className="text-sm text-[var(--ink-muted)] mt-1">
                    {companies.length} employers indexed. Blocking an employer hides all roles immediately and returns HTTP 410 Gone.
                  </p>
                </div>
                <button
                  type="button"
                  disabled={busyKey !== null}
                  onClick={() => void runAction('Sync companies from jobs', '/api/admin/actions/sync-companies')}
                  className="h-9 px-4 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-xs font-medium text-[var(--ink)] cursor-pointer disabled:opacity-50"
                >
                  {busyKey === '/api/admin/actions/sync-companies' ? 'Syncing...' : 'Sync from jobs'}
                </button>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border)]">
                <div className="flex items-center gap-5" role="tablist" aria-label="Filter companies">
                  {(['all', 'active', 'blocked'] as const).map((tab) => (
                    <button
                      key={tab}
                      type="button"
                      role="tab"
                      aria-selected={companyFilter === tab}
                      onClick={() => setCompanyFilter(tab)}
                      className={`pb-2.5 text-xs font-medium capitalize border-b-2 -mb-px cursor-pointer ${
                        companyFilter === tab
                          ? 'border-[var(--ink)] text-[var(--ink)]'
                          : 'border-transparent text-[var(--ink-subtle)] hover:text-[var(--ink)]'
                      }`}
                    >
                      {tab}
                    </button>
                  ))}
                </div>
                <div className="pb-2">
                  <input
                    type="search"
                    value={companyQuery}
                    onChange={(e) => setCompanyQuery(e.target.value)}
                    placeholder="Filter company or domain..."
                    aria-label="Filter companies"
                    className="h-8 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] text-xs text-[var(--ink)] w-56 focus:outline-none focus:border-[var(--border-strong)]"
                  />
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="border-b border-[var(--border)] text-[var(--ink-subtle)]">
                      <th className="py-2.5 pr-4 font-medium">Company</th>
                      <th className="py-2.5 pr-4 font-medium">Source</th>
                      <th className="py-2.5 pr-4 font-medium">Jobs</th>
                      <th className="py-2.5 pr-4 font-medium">Remote</th>
                      <th className="py-2.5 pr-4 font-medium">Status</th>
                      <th className="py-2.5 text-right font-medium">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border)]">
                    {visibleCompanies.length === 0 ? (
                      <tr>
                        <td colSpan={6} className="py-8 text-[var(--ink-muted)]">
                          No employers match this filter.
                        </td>
                      </tr>
                    ) : (
                      visibleCompanies.map((c) => (
                        <tr key={c.slug} className="hover:bg-[var(--surface-hover)]/50">
                          <td className="py-3 pr-4">
                            <div className="font-medium text-[var(--ink)]">{c.canonical_name}</div>
                            <div className="font-mono text-[11px] text-[var(--ink-subtle)]">
                              {c.domain || c.slug}
                            </div>
                          </td>
                          <td className="py-3 pr-4 font-mono text-[var(--ink-muted)]">
                            {c.ats_provider || '—'}
                          </td>
                          <td className="py-3 pr-4 font-mono tabular-nums text-[var(--ink)]">
                            {c.active_job_count.toLocaleString()}
                          </td>
                          <td className="py-3 pr-4 font-mono tabular-nums text-[var(--ink-muted)]">
                            {Math.round((c.remote_rate || 0) * 100)}%
                          </td>
                          <td
                            className={`py-3 pr-4 font-mono ${
                              c.is_blocked ? 'text-destructive font-semibold' : 'text-[var(--ink-muted)]'
                            }`}
                          >
                            {c.is_blocked ? 'Blocked (410)' : 'Active'}
                          </td>
                          <td className="py-3 text-right">
                            <button
                              type="button"
                              disabled={busyKey === `co:${c.slug}`}
                              onClick={() => void handleToggleCompanyBlock(c.slug, !c.is_blocked)}
                              className="text-xs text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-2 cursor-pointer disabled:opacity-50"
                            >
                              {c.is_blocked ? 'Restore' : 'Block (410)'}
                            </button>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {section === 'reports' && (
            <div className="flex flex-col gap-6">
              <div className="flex flex-wrap items-end justify-between gap-4">
                <div>
                  <h1 className="text-[22px] font-semibold tracking-[-0.025em] text-[var(--ink)]">
                    User QA reports queue
                  </h1>
                  <p className="text-sm text-[var(--ink-muted)] mt-1">
                    Listings auto-hide after 2 independent reports. Confirmed issues export directly to your golden eval set.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => void handleExportEval()}
                  className="h-9 px-4 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-xs font-medium text-[var(--ink)] cursor-pointer"
                >
                  Export golden eval JSON
                </button>
              </div>

              <div className="flex items-center gap-5 border-b border-[var(--border)]" role="tablist">
                {(['all', 'open', 'confirmed', 'dismissed'] as const).map((tab) => (
                  <button
                    key={tab}
                    type="button"
                    role="tab"
                    aria-selected={reportFilter === tab}
                    onClick={() => setReportFilter(tab)}
                    className={`pb-2.5 text-xs font-medium capitalize border-b-2 -mb-px cursor-pointer ${
                      reportFilter === tab
                        ? 'border-[var(--ink)] text-[var(--ink)]'
                        : 'border-transparent text-[var(--ink-subtle)] hover:text-[var(--ink)]'
                    }`}
                  >
                    {tab}
                  </button>
                ))}
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="border-b border-[var(--border)] text-[var(--ink-subtle)]">
                      <th className="py-2.5 pr-4 font-medium">Listing</th>
                      <th className="py-2.5 pr-4 font-medium">Reports</th>
                      <th className="py-2.5 pr-4 font-medium">Reason</th>
                      <th className="py-2.5 pr-4 font-medium">Status</th>
                      <th className="py-2.5 text-right font-medium">Decision</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border)]">
                    {visibleReports.length === 0 ? (
                      <tr>
                        <td colSpan={5} className="py-8 text-[var(--ink-muted)]">
                          No user reports in queue.
                        </td>
                      </tr>
                    ) : (
                      visibleReports.map((r) => (
                        <tr key={r.job_id} className="hover:bg-[var(--surface-hover)]/50">
                          <td className="py-3 pr-4">
                            <div className="font-medium text-[var(--ink)]">{r.title || r.job_id}</div>
                            <div className="text-[11px] text-[var(--ink-muted)]">{r.company}</div>
                          </td>
                          <td className="py-3 pr-4 font-mono tabular-nums text-[var(--ink)]">
                            {r.report_count}
                          </td>
                          <td className="py-3 pr-4 text-[var(--ink-muted)]">
                            <span className="font-mono">{r.latest_reason}</span>
                            {r.latest_details ? ` · ${r.latest_details}` : ''}
                          </td>
                          <td className="py-3 pr-4 font-mono text-[var(--ink-muted)]">{r.status}</td>
                          <td className="py-3 text-right whitespace-nowrap space-x-3">
                            <button
                              type="button"
                              disabled={busyKey === `rep:${r.job_id}`}
                              onClick={() => void handleResolveReport(r.job_id, 'confirm')}
                              className="text-xs text-[var(--ink)] underline underline-offset-2 cursor-pointer"
                            >
                              Confirm &amp; hide
                            </button>
                            <button
                              type="button"
                              disabled={busyKey === `rep:${r.job_id}`}
                              onClick={() => void handleResolveReport(r.job_id, 'dismiss')}
                              className="text-xs text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-2 cursor-pointer"
                            >
                              Dismiss
                            </button>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {section === 'controls' && (
            <AdminControlsSection
              key={
                config
                  ? `${config.gemini_model}|${config.gemini_fallback_models}|${config.serper_mode}|${config.relevance_mode}`
                  : 'loading'
              }
              config={config}
              fxRates={fxRates}
              busyKey={busyKey}
              onPatchConfig={handlePatchConfig}
              onPushIndex={handlePushIndex}
              onSyncFx={() => runAction('Sync daily FX rates', '/api/admin/actions/sync-fx')}
            />
          )}

          {section === 'audit' && <AdminAuditSection entries={auditEntries} />}
        </div>
      </main>
    </div>
  );
};
