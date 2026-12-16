import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { RefreshCw } from 'lucide-react';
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

const PRIMARY_NAV_ITEMS: Array<{ id: AdminSectionId; label: string; keyHint: string }> = [
  { id: 'overview', label: 'Overview', keyHint: '1' },
  { id: 'boards', label: 'Boards', keyHint: '2' },
  { id: 'jobs', label: 'Jobs', keyHint: '3' },
  { id: 'companies', label: 'Companies', keyHint: '4' },
  { id: 'reports', label: 'QA Reports', keyHint: '5' },
];

const SYSTEM_NAV_ITEMS: Array<{ id: AdminSectionId; label: string; keyHint: string }> = [
  { id: 'controls', label: 'Controls', keyHint: '6' },
  { id: 'audit', label: 'Audit Log', keyHint: '7' },
];

const NAV_ITEMS = [...PRIMARY_NAV_ITEMS, ...SYSTEM_NAV_ITEMS];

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
  const [jobProvider, setJobProvider] = useState('');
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

  const loadJobs = async (q = jobQuery, st = jobStatus, prov = jobProvider) => {
    const params = new URLSearchParams({ limit: '80', status: st });
    if (q.trim()) params.set('q', q.trim());
    if (prov.trim()) params.set('provider', prov.trim());
    const res = await fetch(apiUrl(`/api/admin/jobs?${params.toString()}`), {
      credentials: 'include',
    });
    if (res.ok) {
      const data = await res.json();
      setJobs(Array.isArray(data.jobs) ? data.jobs : []);
    }
  };

  const openJobsFor = (opts: {
    q?: string;
    provider?: string;
    status?: 'all' | 'active' | 'flagged_review' | 'closed';
  }) => {
    const nextQ = opts.q ?? '';
    const nextProv = opts.provider ?? '';
    const nextStatus = opts.status ?? 'all';
    setJobQuery(nextQ);
    setJobProvider(nextProv);
    setJobStatus(nextStatus);
    setSection('jobs');
    void loadJobs(nextQ, nextStatus, nextProv);
    if (typeof window !== 'undefined') window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const openBoardsFor = (opts: { q?: string; status?: 'all' | 'due' | 'failing' | 'paused' }) => {
    const nextQ = opts.q ?? '';
    const nextStatus = opts.status ?? 'all';
    setBoardQuery(nextQ);
    setBoardFilter(nextStatus);
    setSection('boards');
    void loadBoards(nextQ, nextStatus);
    if (typeof window !== 'undefined') window.scrollTo({ top: 0, behavior: 'smooth' });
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
    boards: summary?.total_boards ?? (boards.length > 0 ? boards.length : undefined),
    companies: companies.length > 0 ? companies.length : undefined,
    reports: summary && summary.open_reports_count > 0 ? summary.open_reports_count : undefined,
  };

  const renderNavButton = (item: { id: AdminSectionId; label: string; keyHint: string }) => {
    const active = section === item.id;
    const badgeCount = navCounts[item.id];
    return (
      <button
        key={item.id}
        type="button"
        onClick={() => setSection(item.id)}
        aria-current={active ? 'page' : undefined}
        title={`${item.label} (${item.keyHint})`}
        className={`h-9 max-md:h-11 px-3 rounded-lg text-[14px] flex items-center justify-between gap-4 whitespace-nowrap transition-colors duration-140 cursor-pointer ${
          active
            ? 'bg-[var(--surface-hover)] text-[var(--ink)] font-medium'
            : 'text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]/60 font-normal'
        }`}
      >
        <span>{item.label}</span>
        {badgeCount !== undefined && (
          <span className="font-mono text-[12px] tabular-nums text-[var(--ink-subtle)]">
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
      {/* Left Navigation Rail (Desktop) / Spacious Top Nav (Mobile) */}
      <aside className="w-full md:w-[248px] shrink-0 border-b md:border-b-0 md:border-r border-[var(--border)] bg-[var(--bg)] flex flex-col justify-between md:sticky md:top-0 md:h-screen">
        <div className="flex flex-col">
          {/* Brand bar aligned to site header rhythm (72px desktop) */}
          <div className="h-[64px] md:h-[72px] px-5 md:px-6 md:border-b border-[var(--border)] flex items-center justify-between gap-3">
            <div className="flex items-center gap-2.5 select-none">
              <LogoSymbol
                className="h-5 w-auto text-[var(--logo-symbol)] shrink-0"
                aria-hidden="true"
              />
              <span className="text-[15.5px] font-semibold tracking-[-0.024em] text-[var(--ink)] whitespace-nowrap">
                Bottom Pot
              </span>
            </div>
            <button
              type="button"
              onClick={() => void refreshAll()}
              disabled={loading}
              aria-label="Refresh data"
              title="Refresh data (r)"
              className="size-8 rounded-lg inline-flex items-center justify-center text-[var(--ink-subtle)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-colors cursor-pointer disabled:opacity-40 shrink-0"
            >
              <RefreshCw className={`size-3.5 ${loading ? 'animate-spin' : ''}`} aria-hidden="true" />
            </button>
          </div>

          <nav
            aria-label="Admin sections"
            className="px-4 pb-3 md:px-4 md:py-5 flex md:flex-col gap-1 overflow-x-auto"
          >
            <div className="flex md:flex-col gap-0.5">
              {PRIMARY_NAV_ITEMS.map(renderNavButton)}
            </div>
            <div className="flex md:flex-col gap-0.5 md:mt-4 md:pt-4 md:border-t md:border-[var(--border)]">
              {SYSTEM_NAV_ITEMS.map(renderNavButton)}
            </div>
          </nav>
        </div>

        {/* Bottom Rail Utilities */}
        <div className="hidden md:flex flex-col gap-0.5 px-4 py-4 border-t border-[var(--border)]">
          <button
            type="button"
            onClick={onOpenSearchWorkspace}
            className="h-9 px-3 rounded-lg text-left text-[13.5px] text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]/60 transition-colors cursor-pointer"
          >
            Search &amp; telemetry
          </button>
          <button
            type="button"
            onClick={toggleTheme}
            className="h-9 px-3 rounded-lg text-left text-[13.5px] text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]/60 transition-colors cursor-pointer"
          >
            Toggle theme
          </button>
          <button
            type="button"
            onClick={onLogout}
            className="h-9 px-3 rounded-lg text-left text-[13.5px] text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]/60 transition-colors cursor-pointer"
          >
            Sign out
          </button>
        </div>
      </aside>

      {/* Main Content Canvas */}
      <main className="flex-1 min-w-0 px-6 sm:px-10 lg:px-14 pt-10 sm:pt-12 lg:pt-14 pb-20">
        <div className="max-w-[1020px] mx-auto flex flex-col gap-14 sm:gap-16">
          {section === 'overview' && (
            <>
              <header className="flex flex-wrap items-end justify-between gap-6">
                <div className="flex flex-col gap-2.5">
                  <h1 className="text-[28px] sm:text-[34px] font-semibold tracking-[-0.032em] leading-[1.08] text-[var(--ink)] [text-wrap:balance]">
                    Operations Control Center
                  </h1>
                  <p className="text-[15.5px] text-[var(--ink-muted)] leading-relaxed max-w-[58ch] [text-wrap:pretty]">
                    {summary
                      ? `${summary.healthy ? 'Pipeline healthy' : 'Attention required'} · ${
                          config?.gemini_free_tier_mode
                            ? 'Gemini Free Tier mode ($0)'
                            : summary.gemini_configured
                              ? 'Gemini paid budget lock active'
                              : 'Gemini API key not configured'
                        }`
                      : 'Loading live pipeline telemetry…'}
                  </p>
                </div>

                <div className="flex md:hidden items-center gap-5 text-[14px] font-medium">
                  <button
                    type="button"
                    onClick={onOpenSearchWorkspace}
                    className="text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer"
                  >
                    Search workspace
                  </button>
                  <button
                    type="button"
                    onClick={onLogout}
                    className="text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer"
                  >
                    Sign out
                  </button>
                </div>
              </header>

              {/* Borderless Hairline KPI Strip (Clickable drill-downs + symmetric divider geometry) */}
              <section
                aria-label="Pipeline metrics"
                className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-x-8 lg:gap-x-0 gap-y-8 py-8 sm:py-9 border-y border-[var(--border)] lg:divide-x lg:divide-[var(--border)]"
              >
                <button
                  type="button"
                  onClick={() => openJobsFor({ status: 'active' })}
                  className="group text-left lg:pr-8 flex flex-col gap-2 cursor-pointer focus-visible:outline-none"
                >
                  <span className="text-[13.5px] font-medium text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors">
                    Active jobs
                  </span>
                  <span className="text-[32px] sm:text-[36px] font-semibold tracking-[-0.036em] leading-[1.05] tabular-nums text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                    {summary ? summary.total_active_jobs.toLocaleString() : '—'}
                  </span>
                  <span className="text-[13.5px] text-[var(--ink-muted)] tabular-nums">
                    {summary ? `${summary.hydration_pct}% full descriptions` : '—'}
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => openBoardsFor({ status: 'all' })}
                  className="group text-left lg:px-8 flex flex-col gap-2 cursor-pointer focus-visible:outline-none"
                >
                  <span className="text-[13.5px] font-medium text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors">
                    Tracked boards
                  </span>
                  <span className="text-[32px] sm:text-[36px] font-semibold tracking-[-0.036em] leading-[1.05] tabular-nums text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                    {summary ? summary.total_boards.toLocaleString() : '—'}
                  </span>
                  <span className="text-[13.5px] text-[var(--ink-muted)] tabular-nums">
                    {summary
                      ? `${summary.due_boards} due · ${summary.zero_job_alarms.length} alarms`
                      : '—'}
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => setSection('controls')}
                  className="group text-left lg:px-8 flex flex-col gap-2 cursor-pointer focus-visible:outline-none"
                >
                  <span className="text-[13.5px] font-medium text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors">
                    Gemini spend
                  </span>
                  <span className="text-[32px] sm:text-[36px] font-semibold tracking-[-0.036em] leading-[1.05] tabular-nums text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                    {summary ? `$${summary.mtd_gemini_spend_usd.toFixed(2)}` : '—'}
                  </span>
                  <span className="text-[13.5px] text-[var(--ink-muted)] tabular-nums">
                    {summary
                      ? `$${summary.month_cap_usd.toFixed(2)} monthly cap · ${summary.thoughts_token_count} thinking`
                      : '—'}
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => setSection('companies')}
                  className="group text-left lg:pl-8 flex flex-col gap-2 cursor-pointer focus-visible:outline-none"
                >
                  <span className="text-[13.5px] font-medium text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors">
                    Employers &amp; QA
                  </span>
                  <span className="text-[32px] sm:text-[36px] font-semibold tracking-[-0.036em] leading-[1.05] tabular-nums text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                    {companies.length.toLocaleString()}
                  </span>
                  <span className="text-[13.5px] text-[var(--ink-muted)] tabular-nums">
                    {summary
                      ? `${summary.open_reports_count} open reports · ${summary.blocked_companies_count} blocked`
                      : '—'}
                  </span>
                </button>
              </section>

              {/* Manual Operations: Open 2-Column Hairline Directory (Matches SourcesPage craft) */}
              <section className="flex flex-col gap-5">
                <div className="flex flex-col gap-1.5">
                  <h2 className="text-[20px] sm:text-[22px] font-semibold tracking-[-0.022em] text-[var(--ink)]">
                    Manual triggers
                  </h2>
                  <p className="text-[15px] text-[var(--ink-muted)] leading-relaxed max-w-[58ch]">
                    Run background jobs on demand without waiting for the next scheduled cycle.
                  </p>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 md:gap-x-12 border-t border-[var(--border)]">
                  {[
                    [
                      'Poll due boards (5)',
                      'Fetch fresh openings from the next five scheduled company boards.',
                      '/api/admin/actions/monitor?max_boards=5',
                    ],
                    [
                      'Run eligibility enricher',
                      'Verify country rules and work models on queued listings via Gemini.',
                      '/api/admin/actions/enrich',
                    ],
                    [
                      'Sync global & RSS feeds',
                      'Pull SimplifyJobs, Stapply cohorts, and regional RSS boards.',
                      '/api/admin/actions/sync-feeds',
                    ],
                    [
                      'Sync companies from jobs',
                      'Backfill the employer directory and remote rates from active listings.',
                      '/api/admin/actions/sync-companies',
                    ],
                    [
                      'Sync daily FX rates',
                      'Refresh free ECB and Open ER exchange rates for salary sorting.',
                      '/api/admin/actions/sync-fx',
                    ],
                    [
                      'Reap batches & prune',
                      'Reset stale 48-hour Gemini batches and clear expired postings.',
                      '/api/admin/actions/reap-prune',
                    ],
                    [
                      'Flush search cache',
                      'Clear the in-memory query cache so fresh updates appear immediately.',
                      '/api/admin/actions/clear-cache',
                    ],
                    [
                      'Send health digest',
                      'Dispatch a pipeline summary now to connected Discord or Telegram hooks.',
                      '/api/admin/actions/send-digest',
                    ],
                  ].map(([label, desc, path]) => (
                    <div
                      key={path}
                      className="py-5 border-b border-[var(--border)] flex items-center justify-between gap-5"
                    >
                      <div className="min-w-0 flex flex-col gap-1">
                        <span className="text-[15px] font-medium tracking-[-0.012em] text-[var(--ink)]">
                          {label}
                        </span>
                        <span className="text-[13.5px] text-[var(--ink-muted)] leading-snug">
                          {desc}
                        </span>
                      </div>
                      <button
                        type="button"
                        disabled={busyKey !== null}
                        onClick={() => void runAction(label, path)}
                        className="h-9 max-md:h-11 px-4 rounded-lg border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--border-strong)] hover:bg-[var(--surface-hover)] hover:text-[var(--neon-text)] text-[13.5px] font-medium text-[var(--ink)] transition-[color,background-color,border-color,transform] duration-140 active:scale-[0.97] cursor-pointer disabled:opacity-50 shrink-0"
                      >
                        {busyKey === path ? 'Running…' : 'Run'}
                      </button>
                    </div>
                  ))}
                </div>

                {lastOutput && (
                  <p
                    role="status"
                    className="pt-2 text-[13.5px] font-mono text-[var(--ink-muted)] break-all leading-relaxed"
                  >
                    {lastOutput}
                  </p>
                )}
              </section>

              {/* Source Distribution Hairline Table */}
              <section className="flex flex-col gap-5">
                <div className="flex flex-col gap-1.5">
                  <h2 className="text-[20px] sm:text-[22px] font-semibold tracking-[-0.022em] text-[var(--ink)]">
                    Inventory by source
                  </h2>
                  <p className="text-[15px] text-[var(--ink-muted)] leading-relaxed max-w-[58ch]">
                    Live active job counts and share across each hiring platform and board.
                  </p>
                </div>

                <div className="border-t border-[var(--border)] overflow-x-auto">
                  <table className="w-full text-left border-collapse">
                    <thead>
                      <tr className="border-b border-[var(--border)] text-[13px] text-[var(--ink-subtle)]">
                        <th className="py-3.5 pr-6 font-medium">Source</th>
                        <th className="py-3.5 pr-6 font-medium">Active jobs</th>
                        <th className="py-3.5 pr-6 font-medium">Share</th>
                        <th className="py-3.5 text-right font-medium">Health</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border)]">
                      {sortedSources.map((src) => (
                        <tr
                          key={src.name}
                          onClick={() => openJobsFor({ provider: src.name, status: 'active' })}
                          className="group cursor-pointer hover:bg-[var(--surface-hover)]/55 transition-colors"
                        >
                          <td className="py-4 pr-6 text-[15px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                            {src.name}
                          </td>
                          <td className="py-4 pr-6 font-mono text-[14px] tabular-nums text-[var(--ink)]">
                            {src.count.toLocaleString()}
                          </td>
                          <td className="py-4 pr-6 font-mono text-[14px] tabular-nums text-[var(--ink-muted)]">
                            {src.share}%
                          </td>
                          <td
                            className={`py-4 text-right text-[14px] font-medium ${
                              src.count === 0 ? 'text-destructive' : 'text-[var(--neon-text)]'
                            }`}
                          >
                            {src.count === 0 ? '0-job alarm' : 'Healthy'}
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
              onViewBoardJobs={(board) =>
                openJobsFor({
                  q: board.company_name || board.board_token,
                  provider: board.ats_provider,
                  status: 'all',
                })
              }
            />
          )}

          {section === 'jobs' && (
            <AdminJobsSection
              jobs={jobs}
              jobQuery={jobQuery}
              jobProvider={jobProvider}
              jobStatus={jobStatus}
              busyKey={busyKey}
              onChangeQuery={setJobQuery}
              onChangeStatus={(st) => {
                setJobStatus(st);
                void loadJobs(jobQuery, st, jobProvider);
              }}
              onSearch={() => void loadJobs()}
              onFilterCompany={(company) => openJobsFor({ q: company, provider: '', status: 'all' })}
              onFilterProvider={(provider) =>
                openJobsFor({ q: jobQuery, provider, status: jobStatus })
              }
              onClearFilters={() => openJobsFor({ q: '', provider: '', status: 'all' })}
              onSetJobStatus={(id, st) => void handleSetJobStatus(id, st)}
              onRequeueJob={(id) => void handleRequeueJob(id)}
            />
          )}

          {section === 'companies' && (
            <div className="flex flex-col gap-10">
              <header className="flex flex-wrap items-end justify-between gap-6">
                <div className="flex flex-col gap-3">
                  <h1 className="text-[28px] sm:text-[36px] font-semibold tracking-[-0.032em] leading-[1.08] text-[var(--ink)] [text-wrap:balance]">
                    Employer directory
                  </h1>
                  <p className="text-[15.5px] sm:text-[16.5px] text-[var(--ink-muted)] leading-relaxed max-w-[58ch] [text-wrap:pretty]">
                    {companies.length.toLocaleString()} employers indexed. Blocking an employer hides all roles immediately and returns HTTP 410 Gone.
                  </p>
                </div>
                <button
                  type="button"
                  disabled={busyKey !== null}
                  onClick={() => void runAction('Sync companies from jobs', '/api/admin/actions/sync-companies')}
                  className="h-10 sm:h-11 px-5 rounded-full bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] text-[14px] font-semibold transition-[background-color,transform] duration-140 active:scale-[0.97] cursor-pointer disabled:opacity-50 shrink-0"
                >
                  {busyKey === '/api/admin/actions/sync-companies' ? 'Syncing…' : 'Sync from jobs'}
                </button>
              </header>

              <div className="flex flex-col gap-6">
                <div className="flex flex-wrap items-center justify-between gap-4 border-b border-[var(--border)]">
                  <div className="flex items-center gap-7" role="tablist" aria-label="Filter companies">
                    {(['all', 'active', 'blocked'] as const).map((tab) => (
                      <button
                        key={tab}
                        type="button"
                        role="tab"
                        aria-selected={companyFilter === tab}
                        onClick={() => setCompanyFilter(tab)}
                        className={`pb-3.5 text-[14px] font-medium capitalize border-b-2 -mb-px transition-colors cursor-pointer ${
                          companyFilter === tab
                            ? 'border-[var(--ink)] text-[var(--ink)]'
                            : 'border-transparent text-[var(--ink-subtle)] hover:text-[var(--ink)]'
                        }`}
                      >
                        {tab}
                      </button>
                    ))}
                  </div>
                  <div className="pb-3">
                    <input
                      type="search"
                      value={companyQuery}
                      onChange={(e) => setCompanyQuery(e.target.value)}
                      placeholder="Filter company or domain…"
                      aria-label="Filter companies"
                      className="h-10 px-3.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[14px] text-[var(--ink)] w-64 focus:outline-none focus:border-[var(--border-strong)]"
                    />
                  </div>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse">
                    <thead>
                      <tr className="border-b border-[var(--border)] text-[13px] text-[var(--ink-subtle)]">
                        <th className="py-3.5 pr-6 font-medium">Company</th>
                        <th className="py-3.5 pr-6 font-medium">Source</th>
                        <th className="py-3.5 pr-6 font-medium">Jobs</th>
                        <th className="py-3.5 pr-6 font-medium">Remote</th>
                        <th className="py-3.5 pr-6 font-medium">Status</th>
                        <th className="py-3.5 text-right font-medium">Action</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border)]">
                      {visibleCompanies.length === 0 ? (
                        <tr>
                          <td colSpan={6} className="py-10 text-[15px] text-[var(--ink-muted)]">
                            No employers match this filter.
                          </td>
                        </tr>
                      ) : (
                        visibleCompanies.map((c) => (
                          <tr
                            key={c.slug}
                            onClick={() => openJobsFor({ q: c.canonical_name, provider: '', status: 'all' })}
                            className="group cursor-pointer hover:bg-[var(--surface-hover)]/55 transition-colors"
                          >
                            <td className="py-4 pr-6">
                              <div className="text-[15px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                                {c.canonical_name}
                              </div>
                              <div className="text-[13px] font-mono text-[var(--ink-subtle)] mt-0.5">
                                {c.domain || c.slug}
                              </div>
                            </td>
                            <td className="py-4 pr-6 text-[14px] text-[var(--ink-muted)]">
                              {c.ats_provider ? (
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    openJobsFor({ provider: c.ats_provider ?? '', status: 'active' });
                                  }}
                                  className="hover:text-[var(--ink)] hover:underline underline-offset-4 cursor-pointer"
                                >
                                  {c.ats_provider}
                                </button>
                              ) : (
                                '—'
                              )}
                            </td>
                            <td className="py-4 pr-6 font-mono text-[14px] tabular-nums text-[var(--ink)]">
                              {c.active_job_count.toLocaleString()}
                            </td>
                            <td className="py-4 pr-6 font-mono text-[14px] tabular-nums text-[var(--ink-muted)]">
                              {Math.round((c.remote_rate || 0) * 100)}%
                            </td>
                            <td
                              className={`py-4 pr-6 text-[14px] font-medium ${
                                c.is_blocked ? 'text-destructive' : 'text-[var(--neon-text)]'
                              }`}
                            >
                              {c.is_blocked ? 'Blocked (410)' : 'Active'}
                            </td>
                            <td
                              className="py-4 text-right whitespace-nowrap space-x-4"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <button
                                type="button"
                                onClick={() =>
                                  openJobsFor({ q: c.canonical_name, provider: '', status: 'all' })
                                }
                                className="text-[13.5px] font-medium text-[var(--ink)] hover:text-[var(--neon-text)] underline underline-offset-4 cursor-pointer"
                              >
                                View jobs
                              </button>
                              <button
                                type="button"
                                disabled={busyKey === `co:${c.slug}`}
                                onClick={() => void handleToggleCompanyBlock(c.slug, !c.is_blocked)}
                                className="text-[13.5px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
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
            </div>
          )}

          {section === 'reports' && (
            <div className="flex flex-col gap-10">
              <header className="flex flex-wrap items-end justify-between gap-6">
                <div className="flex flex-col gap-3">
                  <h1 className="text-[28px] sm:text-[36px] font-semibold tracking-[-0.032em] leading-[1.08] text-[var(--ink)] [text-wrap:balance]">
                    User QA reports
                  </h1>
                  <p className="text-[15.5px] sm:text-[16.5px] text-[var(--ink-muted)] leading-relaxed max-w-[58ch] [text-wrap:pretty]">
                    Listings auto-hide after two independent reports. Confirmed issues export straight to your golden eval set.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => void handleExportEval()}
                  className="h-10 sm:h-11 px-5 rounded-full border border-[var(--border-strong)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-[14px] font-medium text-[var(--ink)] transition-[background-color,transform] duration-140 active:scale-[0.97] cursor-pointer shrink-0"
                >
                  Export golden eval JSON
                </button>
              </header>

              <div className="flex flex-col gap-6">
                <div className="flex items-center gap-7 border-b border-[var(--border)]" role="tablist">
                  {(['all', 'open', 'confirmed', 'dismissed'] as const).map((tab) => (
                    <button
                      key={tab}
                      type="button"
                      role="tab"
                      aria-selected={reportFilter === tab}
                      onClick={() => setReportFilter(tab)}
                      className={`pb-3.5 text-[14px] font-medium capitalize border-b-2 -mb-px transition-colors cursor-pointer ${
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
                  <table className="w-full text-left border-collapse">
                    <thead>
                      <tr className="border-b border-[var(--border)] text-[13px] text-[var(--ink-subtle)]">
                        <th className="py-3.5 pr-6 font-medium">Listing</th>
                        <th className="py-3.5 pr-6 font-medium">Reports</th>
                        <th className="py-3.5 pr-6 font-medium">Reason</th>
                        <th className="py-3.5 pr-6 font-medium">Status</th>
                        <th className="py-3.5 text-right font-medium">Decision</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border)]">
                      {visibleReports.length === 0 ? (
                        <tr>
                          <td colSpan={5} className="py-10 text-[15px] text-[var(--ink-muted)]">
                            No user reports in queue.
                          </td>
                        </tr>
                      ) : (
                        visibleReports.map((r) => (
                          <tr
                            key={r.job_id}
                            onClick={() => openJobsFor({ q: r.job_id, status: 'all' })}
                            className="group cursor-pointer hover:bg-[var(--surface-hover)]/55 transition-colors"
                          >
                            <td className="py-4 pr-6">
                              <div className="text-[15px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                                {r.title || r.job_id}
                              </div>
                              <div className="text-[13.5px] text-[var(--ink-muted)] mt-0.5">
                                {r.company}
                              </div>
                            </td>
                            <td className="py-4 pr-6 font-mono text-[14px] tabular-nums text-[var(--ink)]">
                              {r.report_count}
                            </td>
                            <td className="py-4 pr-6 text-[14px] text-[var(--ink-muted)]">
                              <span className="font-medium text-[var(--ink)]">{r.latest_reason}</span>
                              {r.latest_details ? ` · ${r.latest_details}` : ''}
                            </td>
                            <td className="py-4 pr-6 text-[14px] capitalize text-[var(--ink-muted)]">
                              {r.status}
                            </td>
                            <td
                              className="py-4 text-right whitespace-nowrap space-x-5"
                              onClick={(e) => e.stopPropagation()}
                            >
                              <button
                                type="button"
                                disabled={busyKey === `rep:${r.job_id}`}
                                onClick={() => void handleResolveReport(r.job_id, 'confirm')}
                                className="text-[13.5px] font-medium text-[var(--ink)] hover:text-[var(--neon-text)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
                              >
                                Confirm &amp; hide
                              </button>
                              <button
                                type="button"
                                disabled={busyKey === `rep:${r.job_id}`}
                                onClick={() => void handleResolveReport(r.job_id, 'dismiss')}
                                className="text-[13.5px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer disabled:opacity-50"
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
