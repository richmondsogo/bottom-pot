import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import { apiUrl } from '../lib/apiBase';
import { matchesTokenQuery } from '../lib/filter';
import { LogoSymbol } from './BottomPotLogo';
import { AdminBoardsSection } from './admin/AdminBoardsSection';
import { AdminCompaniesSection } from './admin/AdminCompaniesSection';
import { AdminAuditSection, AdminControlsSection } from './admin/AdminControlsAndAudit';
import { extractAdminErrorMessage, fetchAdminCoreData } from './admin/adminApi';
import { AdminJobsSection } from './admin/AdminJobsSection';
import { AdminOverviewSection } from './admin/AdminOverviewSection';
import { AdminReportsSection } from './admin/AdminReportsSection';
import { Button } from './ui/button';
import {
  type AdminJobRow,
  type AdminSectionId,
  type AuditEntry,
  type BoardRow,
  type BoardSortKey,
  type BoardStatusTab,
  type BoardTabCounts,
  type CompanyRow,
  type FxRateRow,
  type HealthSummary,
  type JobEnrichmentFilter,
  type JobSortKey,
  type JobStatusTab,
  type JobWorkModelFilter,
  type ReportRow,
  type RuntimeConfig,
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

const COMPANY_PAGE_SIZE = 50;

export const AdminDashboard: React.FC<AdminDashboardProps> = ({
  onOpenSearchWorkspace,
  onLogout,
}) => {
  const [section, setSection] = useState<AdminSectionId>('overview');
  const [summary, setSummary] = useState<HealthSummary | null>(null);
  const [boards, setBoards] = useState<BoardRow[]>([]);
  const [boardsTotal, setBoardsTotal] = useState<number>(0);
  const [boardCounts, setBoardCounts] = useState<BoardTabCounts | undefined>(undefined);
  const [jobs, setJobs] = useState<AdminJobRow[]>([]);
  const [jobsTotal, setJobsTotal] = useState<number>(0);
  const [companies, setCompanies] = useState<CompanyRow[]>([]);
  const [reports, setReports] = useState<ReportRow[]>([]);
  const [config, setConfig] = useState<RuntimeConfig | null>(null);
  const [fxRates, setFxRates] = useState<FxRateRow[]>([]);
  const [auditEntries, setAuditEntries] = useState<AuditEntry[]>([]);

  const [boardQuery, setBoardQuery] = useState('');
  const [boardFilter, setBoardFilter] = useState<BoardStatusTab>('all');
  const [boardProvider, setBoardProvider] = useState('');
  const [boardSort, setBoardSort] = useState<BoardSortKey>('failures');
  const [boardOffset, setBoardOffset] = useState(0);
  const [boardLimit, setBoardLimit] = useState(100);

  const [jobQuery, setJobQuery] = useState('');
  const [jobCompany, setJobCompany] = useState('');
  const [jobProvider, setJobProvider] = useState('');
  const [jobWorkModel, setJobWorkModel] = useState<JobWorkModelFilter>('');
  const [jobEnrichment, setJobEnrichment] = useState<JobEnrichmentFilter>('');
  const [jobSort, setJobSort] = useState<JobSortKey>('checked');
  const [jobStatus, setJobStatus] = useState<JobStatusTab>('all');
  const [jobOffset, setJobOffset] = useState(0);
  const [jobLimit, setJobLimit] = useState(100);

  const [companyQuery, setCompanyQuery] = useState('');
  const [companyFilter, setCompanyFilter] = useState<'all' | 'active' | 'blocked'>('all');
  const [companyProvider, setCompanyProvider] = useState('');
  const [companySort, setCompanySort] = useState<'jobs' | 'name' | 'remote' | 'blocked'>('jobs');
  const [companyPage, setCompanyPage] = useState(0);

  const [reportFilter, setReportFilter] = useState<'all' | 'open' | 'confirmed' | 'dismissed'>('all');

  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [lastOutput, setLastOutput] = useState<string | null>(null);

  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const boardReqSeqRef = useRef(0);
  const jobReqSeqRef = useRef(0);
  const mountedRef = useRef(false);

  const fetchCore = useCallback(() => fetchAdminCoreData(), []);

  const loadBoards = useCallback(
    async (opts?: {
      q?: string;
      status?: BoardStatusTab;
      provider?: string;
      sort?: BoardSortKey;
      offset?: number;
      limit?: number;
    }) => {
      const seq = ++boardReqSeqRef.current;
      const q = opts?.q ?? boardQuery;
      const status = opts?.status ?? boardFilter;
      const provider = opts?.provider ?? boardProvider;
      const sort = opts?.sort ?? boardSort;
      const offset = opts?.offset ?? boardOffset;
      const limit = opts?.limit ?? boardLimit;

      const params = new URLSearchParams({
        limit: String(limit),
        offset: String(offset),
        sort,
      });
      if (q.trim()) params.set('q', q.trim());
      if (status !== 'all') params.set('status', status);
      if (provider.trim()) params.set('provider', provider.trim());

      const res = await fetch(apiUrl(`/api/admin/boards?${params.toString()}`), {
        credentials: 'include',
      });
      if (res.status === 401) {
        onLogout();
        return;
      }
      if (!res.ok) {
        const msg = await extractAdminErrorMessage(res, `Unable to load boards (HTTP ${res.status}).`);
        setLoadError(msg);
        toast.error(msg);
        return;
      }
      if (seq === boardReqSeqRef.current) {
        const data = await res.json();
        setBoards(Array.isArray(data.boards) ? data.boards : []);
        setBoardsTotal(Number(data.total_count ?? data.count ?? 0));
        if (data.counts) setBoardCounts(data.counts as BoardTabCounts);
      }
    },
    [boardQuery, boardFilter, boardProvider, boardSort, boardOffset, boardLimit, onLogout]
  );

  const loadJobs = useCallback(
    async (opts?: {
      q?: string;
      company?: string;
      status?: JobStatusTab;
      provider?: string;
      workModel?: JobWorkModelFilter;
      enrichment?: JobEnrichmentFilter;
      sort?: JobSortKey;
      offset?: number;
      limit?: number;
    }) => {
      const seq = ++jobReqSeqRef.current;
      const q = opts?.q ?? jobQuery;
      const company = opts?.company ?? jobCompany;
      const status = opts?.status ?? jobStatus;
      const provider = opts?.provider ?? jobProvider;
      const workModel = opts?.workModel ?? jobWorkModel;
      const enrichment = opts?.enrichment ?? jobEnrichment;
      const sort = opts?.sort ?? jobSort;
      const offset = opts?.offset ?? jobOffset;
      const limit = opts?.limit ?? jobLimit;

      const params = new URLSearchParams({
        limit: String(limit),
        offset: String(offset),
        status,
        sort,
      });
      if (q.trim()) params.set('q', q.trim());
      if (company.trim()) params.set('company', company.trim());
      if (provider.trim()) params.set('provider', provider.trim());
      if (workModel) params.set('work_model', workModel);
      if (enrichment) params.set('enrichment_state', enrichment);

      const res = await fetch(apiUrl(`/api/admin/jobs?${params.toString()}`), {
        credentials: 'include',
      });
      if (res.status === 401) {
        onLogout();
        return;
      }
      if (!res.ok) {
        const msg = await extractAdminErrorMessage(res, `Unable to load jobs (HTTP ${res.status}).`);
        setLoadError(msg);
        toast.error(msg);
        return;
      }
      if (seq === jobReqSeqRef.current) {
        const data = await res.json();
        setJobs(Array.isArray(data.jobs) ? data.jobs : []);
        setJobsTotal(Number(data.total_count ?? data.count ?? 0));
      }
    },
    [jobQuery, jobCompany, jobStatus, jobProvider, jobWorkModel, jobEnrichment, jobSort, jobOffset, jobLimit, onLogout]
  );

  const refreshAll = useCallback(async () => {
    setLoading(true);
    try {
      const data = await fetchCore();
      if (data.unauthorized) {
        onLogout();
        return;
      }
      if (data.summary) setSummary(data.summary);
      if (data.companies) setCompanies(data.companies);
      if (data.reports) setReports(data.reports);
      if (data.config) setConfig(data.config);
      if (data.boards) setBoards(data.boards);
      if (data.boardsTotal !== null) setBoardsTotal(data.boardsTotal);
      if (data.boardCounts) setBoardCounts(data.boardCounts);
      if (data.jobs) setJobs(data.jobs);
      if (data.jobsTotal !== null) setJobsTotal(data.jobsTotal);
      if (data.fxRates) setFxRates(data.fxRates);
      if (data.audit) setAuditEntries(data.audit);
      setLoadError(data.errorMessage);
      if (data.errorMessage) {
        toast.error(data.errorMessage);
      }
    } catch {
      const msg = 'Unable to reach admin API. Check your connection and server status.';
      setLoadError(msg);
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  }, [fetchCore, onLogout]);

  useEffect(() => {
    let active = true;
    fetchCore()
      .then((data) => {
        if (!active) return;
        if (data.unauthorized) {
          onLogout();
          return;
        }
        if (data.summary) setSummary(data.summary);
        if (data.companies) setCompanies(data.companies);
        if (data.reports) setReports(data.reports);
        if (data.config) setConfig(data.config);
        if (data.boards) setBoards(data.boards);
        if (data.boardsTotal !== null) setBoardsTotal(data.boardsTotal);
        if (data.boardCounts) setBoardCounts(data.boardCounts);
        if (data.jobs) setJobs(data.jobs);
        if (data.jobsTotal !== null) setJobsTotal(data.jobsTotal);
        if (data.fxRates) setFxRates(data.fxRates);
        if (data.audit) setAuditEntries(data.audit);
        setLoadError(data.errorMessage);
        if (data.errorMessage) {
          toast.error(data.errorMessage);
        }
      })
      .catch(() => {
        if (!active) return;
        const msg = 'Unable to load admin operations data. Check database connectivity and try again.';
        setLoadError(msg);
        toast.error(msg);
      })
      .finally(() => {
        if (active) {
          mountedRef.current = true;
          setLoading(false);
        }
      });
    return () => {
      active = false;
    };
  }, [fetchCore, onLogout]);

  useEffect(() => {
    if (!mountedRef.current || section !== 'boards') return;
    const handle = window.setTimeout(() => {
      void loadBoards({ offset: 0 });
    }, 220);
    return () => window.clearTimeout(handle);
  }, [boardQuery, section, loadBoards]);

  useEffect(() => {
    if (!mountedRef.current || section !== 'jobs') return;
    const handle = window.setTimeout(() => {
      void loadJobs({ offset: 0 });
    }, 220);
    return () => window.clearTimeout(handle);
  }, [jobQuery, section, loadJobs]);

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
      if (e.key === '/') {
        if (searchInputRef.current) {
          e.preventDefault();
          searchInputRef.current.focus();
        }
        return;
      }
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

  const openJobsFor = (opts: {
    q?: string;
    company?: string;
    provider?: string;
    workModel?: JobWorkModelFilter;
    enrichment?: JobEnrichmentFilter;
    status?: JobStatusTab;
  }) => {
    const nextQ = opts.q ?? '';
    const nextCompany = opts.company ?? '';
    const nextProv = opts.provider ?? '';
    const nextWm = opts.workModel ?? '';
    const nextEnrich = opts.enrichment ?? '';
    const nextStatus = opts.status ?? 'all';
    setJobQuery(nextQ);
    setJobCompany(nextCompany);
    setJobProvider(nextProv);
    setJobWorkModel(nextWm);
    setJobEnrichment(nextEnrich);
    setJobStatus(nextStatus);
    setJobOffset(0);
    setSection('jobs');
    void loadJobs({
      q: nextQ,
      company: nextCompany,
      provider: nextProv,
      workModel: nextWm,
      enrichment: nextEnrich,
      status: nextStatus,
      offset: 0,
    });
    if (typeof window !== 'undefined') window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const openBoardsFor = (opts: { q?: string; status?: BoardStatusTab; provider?: string }) => {
    const nextQ = opts.q ?? '';
    const nextStatus = opts.status ?? 'all';
    const nextProv = opts.provider ?? '';
    setBoardQuery(nextQ);
    setBoardFilter(nextStatus);
    setBoardProvider(nextProv);
    setBoardOffset(0);
    setSection('boards');
    void loadBoards({ q: nextQ, status: nextStatus, provider: nextProv, offset: 0 });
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
      } else {
        toast.error('Failed to update job status');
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
      } else {
        toast.error('Failed to re-queue job');
      }
    } finally {
      setBusyKey(null);
    }
  };

  const handleBatchJobs = async (jobIds: string[], action: 'hide' | 'restore' | 'requeue') => {
    setBusyKey('jobs:batch');
    try {
      const res = await fetch(apiUrl('/api/admin/jobs/batch'), {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ job_ids: jobIds, action }),
      });
      if (res.ok) {
        const data = await res.json();
        toast.success(`Applied ${action} to ${data.updated ?? jobIds.length} listings`);
        await loadJobs();
      } else {
        toast.error('Batch action failed');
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

  const handleExportEval = async () => {
    const res = await fetch(apiUrl('/api/admin/reports/export-eval'), { credentials: 'include' });
    if (!res.ok) {
      toast.error('Failed to export eval cases');
      return;
    }
    const payload = await res.json();
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `bottom-pot-golden-eval-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(url);
    toast.success(`Exported ${payload.count ?? 0} eval cases`);
  };

  const handlePatchConfig = async (patch: Partial<RuntimeConfig>) => {
    const keys = Object.keys(patch);
    setBusyKey(keys.length === 1 ? `cfg:${keys[0]}` : 'cfg:save');
    try {
      const res = await fetch(apiUrl('/api/admin/config'), {
        method: 'PATCH',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      });
      if (res.ok) {
        const updated = (await res.json()) as RuntimeConfig;
        setConfig(updated);
        toast.success('Runtime configuration updated');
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

  const companyProviders = useMemo(() => {
    const set = new Set<string>();
    for (const c of companies) {
      if (c.ats_provider) set.add(c.ats_provider.toLowerCase());
    }
    return Array.from(set).sort();
  }, [companies]);

  const visibleCompanies = useMemo(() => {
    const filtered = companies.filter((c) => {
      if (companyFilter === 'active' && c.is_blocked) return false;
      if (companyFilter === 'blocked' && !c.is_blocked) return false;
      if (companyProvider && (c.ats_provider || '').toLowerCase() !== companyProvider) return false;
      return matchesTokenQuery([c.canonical_name, c.slug, c.domain, c.ats_provider], companyQuery);
    });
    return [...filtered].sort((a, b) => {
      if (companySort === 'name') return a.canonical_name.localeCompare(b.canonical_name);
      if (companySort === 'remote') return (b.remote_rate || 0) - (a.remote_rate || 0);
      if (companySort === 'blocked') {
        if (a.is_blocked !== b.is_blocked) return a.is_blocked ? -1 : 1;
        return b.active_job_count - a.active_job_count;
      }
      return b.active_job_count - a.active_job_count;
    });
  }, [companies, companyQuery, companyFilter, companyProvider, companySort]);

  const companyTotalPages = Math.max(1, Math.ceil(visibleCompanies.length / COMPANY_PAGE_SIZE));
  const safeCompanyPage = Math.min(companyPage, companyTotalPages - 1);
  const pagedCompanies = useMemo(
    () =>
      visibleCompanies.slice(
        safeCompanyPage * COMPANY_PAGE_SIZE,
        (safeCompanyPage + 1) * COMPANY_PAGE_SIZE
      ),
    [visibleCompanies, safeCompanyPage]
  );

  const visibleReports = useMemo(() => {
    if (reportFilter === 'all') return reports;
    return reports.filter((r) => r.status === reportFilter);
  }, [reports, reportFilter]);

  const sortedSources = useMemo(() => {
    if (!summary) return [];
    const total = Math.max(1, summary.total_active_jobs);
    const boardsMap = summary.boards_by_source ?? {};
    const polledMap = summary.polled_boards_by_source ?? {};
    return Object.entries(summary.jobs_by_source)
      .sort((a, b) => b[1] - a[1])
      .map(([name, count]) => {
        const trackedBoards = boardsMap[name] ?? 0;
        const polledBoards = polledMap[name] ?? 0;
        const isAlarm = summary.zero_job_alarms.includes(name);
        return {
          name,
          count,
          trackedBoards,
          polledBoards,
          isAlarm,
          share: Number(((count / total) * 100).toFixed(1)),
        };
      });
  }, [summary]);

  const navCounts: Partial<Record<AdminSectionId, number>> = {
    boards: summary?.total_boards ?? (boardsTotal > 0 ? boardsTotal : undefined),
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
              onClick={() => void refreshAll()}
              disabled={loading}
              aria-label="Refresh data"
              title="Refresh data (r)"
              className="text-[var(--ink-subtle)] hover:text-[var(--ink)] cursor-pointer shrink-0"
            >
              <RefreshCw className={`size-3.5 ${loading ? 'animate-spin' : ''}`} aria-hidden="true" />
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
      <main className="flex-1 min-w-0 px-6 sm:px-10 lg:px-14 pt-10 sm:pt-12 lg:pt-14 pb-24">
        <div className="max-w-[1040px] mx-auto flex flex-col gap-14">
          {loadError && (
            <div
              role="alert"
              data-testid="admin-error-banner"
              className="rounded-[var(--radius-lg)] border border-[var(--destructive)]/40 bg-[var(--surface-subtle)] px-5 py-4 flex flex-wrap items-center justify-between gap-4"
            >
              <div className="flex flex-col gap-1 min-w-0">
                <p className="text-[14px] font-medium text-[var(--destructive)]">
                  Admin data could not be loaded
                </p>
                <p className="text-[13.5px] text-[var(--ink-muted)] break-words">
                  {loadError}
                </p>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={loading}
                onClick={() => void refreshAll()}
                className="shrink-0 cursor-pointer"
              >
                Retry
              </Button>
            </div>
          )}

          {section === 'overview' && (
            <AdminOverviewSection
              summary={summary}
              config={config}
              companiesCount={companies.length}
              sortedSources={sortedSources}
              auditEntries={auditEntries}
              busyKey={busyKey}
              lastOutput={lastOutput}
              onRunAction={runAction}
              onSelectSection={setSection}
              onOpenBoardsFor={openBoardsFor}
              onOpenJobsFor={openJobsFor}
              onOpenSearchWorkspace={onOpenSearchWorkspace}
              onLogout={onLogout}
            />
          )}

          {section === 'boards' && (
            <AdminBoardsSection
              boards={boards}
              totalCount={boardsTotal}
              counts={boardCounts}
              boardQuery={boardQuery}
              boardFilter={boardFilter}
              boardProvider={boardProvider}
              boardSort={boardSort}
              boardOffset={boardOffset}
              boardLimit={boardLimit}
              busyKey={busyKey}
              searchInputRef={searchInputRef}
              onChangeQuery={(q) => {
                setBoardQuery(q);
                setBoardOffset(0);
              }}
              onChangeFilter={(f) => {
                setBoardFilter(f);
                setBoardOffset(0);
                void loadBoards({ status: f, offset: 0 });
              }}
              onChangeProvider={(p) => {
                setBoardProvider(p);
                setBoardOffset(0);
                void loadBoards({ provider: p, offset: 0 });
              }}
              onChangeSort={(s) => {
                setBoardSort(s);
                setBoardOffset(0);
                void loadBoards({ sort: s, offset: 0 });
              }}
              onChangeOffset={(off) => {
                setBoardOffset(off);
                void loadBoards({ offset: off });
              }}
              onChangeLimit={(lim) => {
                setBoardLimit(lim);
                setBoardOffset(0);
                void loadBoards({ limit: lim, offset: 0 });
              }}
              onSearch={() => void loadBoards({ offset: 0 })}
              onBoardAction={(id, action) => void handleBoardAction(id, action)}
              onAddBoard={handleAddBoard}
              onViewBoardJobs={(board) =>
                openJobsFor({
                  company: board.company_name || board.board_token,
                  provider: board.ats_provider,
                  status: 'all',
                })
              }
            />
          )}

          {section === 'jobs' && (
            <AdminJobsSection
              jobs={jobs}
              totalCount={jobsTotal}
              jobQuery={jobQuery}
              jobCompany={jobCompany}
              jobProvider={jobProvider}
              jobWorkModel={jobWorkModel}
              jobEnrichment={jobEnrichment}
              jobSort={jobSort}
              jobStatus={jobStatus}
              jobOffset={jobOffset}
              jobLimit={jobLimit}
              busyKey={busyKey}
              searchInputRef={searchInputRef}
              onChangeQuery={(q) => {
                setJobQuery(q);
                setJobOffset(0);
              }}
              onChangeStatus={(st) => {
                setJobStatus(st);
                setJobOffset(0);
                void loadJobs({ status: st, offset: 0 });
              }}
              onChangeCompany={(co) => {
                setJobCompany(co);
                setJobOffset(0);
                void loadJobs({ company: co, offset: 0 });
              }}
              onChangeProvider={(prov) => {
                setJobProvider(prov);
                setJobOffset(0);
                void loadJobs({ provider: prov, offset: 0 });
              }}
              onChangeWorkModel={(wm) => {
                setJobWorkModel(wm);
                setJobOffset(0);
                void loadJobs({ workModel: wm, offset: 0 });
              }}
              onChangeEnrichment={(enr) => {
                setJobEnrichment(enr);
                setJobOffset(0);
                void loadJobs({ enrichment: enr, offset: 0 });
              }}
              onChangeSort={(s) => {
                setJobSort(s);
                setJobOffset(0);
                void loadJobs({ sort: s, offset: 0 });
              }}
              onChangeOffset={(off) => {
                setJobOffset(off);
                void loadJobs({ offset: off });
              }}
              onChangeLimit={(lim) => {
                setJobLimit(lim);
                setJobOffset(0);
                void loadJobs({ limit: lim, offset: 0 });
              }}
              onSearch={() => void loadJobs({ offset: 0 })}
              onFilterCompany={(company) => openJobsFor({ company, status: 'all' })}
              onFilterProvider={(provider) =>
                openJobsFor({
                  q: jobQuery,
                  company: jobCompany,
                  provider,
                  workModel: jobWorkModel,
                  enrichment: jobEnrichment,
                  status: jobStatus,
                })
              }
              onClearFilters={() => openJobsFor({})}
              onSetJobStatus={(id, st) => void handleSetJobStatus(id, st)}
              onRequeueJob={(id) => void handleRequeueJob(id)}
              onBatchAction={handleBatchJobs}
            />
          )}

          {section === 'companies' && (
            <AdminCompaniesSection
              companiesCount={companies.length}
              visibleCompanies={visibleCompanies}
              pagedCompanies={pagedCompanies}
              companyFilter={companyFilter}
              setCompanyFilter={setCompanyFilter}
              companyQuery={companyQuery}
              setCompanyQuery={setCompanyQuery}
              companyProvider={companyProvider}
              setCompanyProvider={setCompanyProvider}
              companyProviders={companyProviders}
              companySort={companySort}
              setCompanySort={setCompanySort}
              safeCompanyPage={safeCompanyPage}
              companyTotalPages={companyTotalPages}
              companyPageSize={COMPANY_PAGE_SIZE}
              setCompanyPage={setCompanyPage}
              busyKey={busyKey}
              searchInputRef={searchInputRef}
              onRunAction={runAction}
              onToggleCompanyBlock={handleToggleCompanyBlock}
              onOpenJobsFor={openJobsFor}
            />
          )}

          {section === 'reports' && (
            <AdminReportsSection
              visibleReports={visibleReports}
              reportFilter={reportFilter}
              setReportFilter={setReportFilter}
              busyKey={busyKey}
              onExportEval={handleExportEval}
              onResolveReport={handleResolveReport}
              onOpenJobsFor={openJobsFor}
            />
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

          {section === 'audit' && (
            <AdminAuditSection entries={auditEntries} searchInputRef={searchInputRef} />
          )}
        </div>
      </main>
    </div>
  );
};
