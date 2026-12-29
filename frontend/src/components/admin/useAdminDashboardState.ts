import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import { apiUrl } from '../../lib/apiBase';
import { matchesTokenQuery } from '../../lib/filter';
import { extractAdminErrorMessage, fetchAdminCoreData } from './adminApi';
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
  type JobCategoryFilter,
  type JobEnrichmentFilter,
  type JobHygieneFilter,
  type JobSortKey,
  type JobStatusTab,
  type JobWorkModelFilter,
  type ReportRow,
  type RuntimeConfig,
} from './adminTypes';

export const ADMIN_COMPANY_PAGE_SIZE = 50;

export function useAdminDashboardState(
  navItems: Array<{ id: AdminSectionId; label: string; keyHint: string }>,
  onLogout: () => void
) {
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
  const [jobCategory, setJobCategory] = useState<JobCategoryFilter>('');
  const [jobHygiene, setJobHygiene] = useState<JobHygieneFilter>('');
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
      const params = new URLSearchParams({
        limit: String(opts?.limit ?? boardLimit),
        offset: String(opts?.offset ?? boardOffset),
        sort: opts?.sort ?? boardSort,
      });
      const q = opts?.q ?? boardQuery;
      const status = opts?.status ?? boardFilter;
      const provider = opts?.provider ?? boardProvider;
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
      category?: JobCategoryFilter;
      eligibility?: JobHygieneFilter;
      sort?: JobSortKey;
      offset?: number;
      limit?: number;
    }) => {
      const seq = ++jobReqSeqRef.current;
      const params = new URLSearchParams({
        limit: String(opts?.limit ?? jobLimit),
        offset: String(opts?.offset ?? jobOffset),
        status: opts?.status ?? jobStatus,
        sort: opts?.sort ?? jobSort,
      });
      const q = opts?.q ?? jobQuery;
      const company = opts?.company ?? jobCompany;
      const provider = opts?.provider ?? jobProvider;
      const workModel = opts?.workModel ?? jobWorkModel;
      const enrichment = opts?.enrichment ?? jobEnrichment;
      const category = opts?.category ?? jobCategory;
      const eligibility = opts?.eligibility ?? jobHygiene;
      if (q.trim()) params.set('q', q.trim());
      if (company.trim()) params.set('company', company.trim());
      if (provider.trim()) params.set('provider', provider.trim());
      if (workModel) params.set('work_model', workModel);
      if (enrichment) params.set('enrichment_state', enrichment);
      if (category) params.set('category', category);
      if (eligibility) params.set('eligibility', eligibility);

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
    [
      jobQuery,
      jobCompany,
      jobStatus,
      jobProvider,
      jobWorkModel,
      jobEnrichment,
      jobCategory,
      jobHygiene,
      jobSort,
      jobOffset,
      jobLimit,
      onLogout,
    ]
  );

  const applyCoreData = useCallback((data: Awaited<ReturnType<typeof fetchAdminCoreData>>) => {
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
    if (data.errorMessage) toast.error(data.errorMessage);
  }, [onLogout]);

  const refreshAll = useCallback(async () => {
    setLoading(true);
    try {
      applyCoreData(await fetchCore());
    } catch {
      const msg = 'Unable to reach admin API. Check your connection and server status.';
      setLoadError(msg);
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  }, [fetchCore, applyCoreData]);

  useEffect(() => {
    let active = true;
    fetchCore()
      .then((data) => {
        if (active) applyCoreData(data);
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
  }, [fetchCore, applyCoreData]);

  useEffect(() => {
    if (!mountedRef.current || section !== 'boards') return;
    const handle = window.setTimeout(() => void loadBoards({ offset: 0 }), 220);
    return () => window.clearTimeout(handle);
  }, [boardQuery, section, loadBoards]);

  useEffect(() => {
    if (!mountedRef.current || section !== 'jobs') return;
    const handle = window.setTimeout(() => void loadJobs({ offset: 0 }), 220);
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
      if (idx >= 0 && idx < navItems.length) {
        setSection(navItems[idx].id);
      } else if (e.key.toLowerCase() === 'r') {
        void refreshAll();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [navItems, refreshAll]);

  const openJobsFor = (opts: {
    q?: string;
    company?: string;
    provider?: string;
    workModel?: JobWorkModelFilter;
    enrichment?: JobEnrichmentFilter;
    category?: JobCategoryFilter;
    eligibility?: JobHygieneFilter;
    status?: JobStatusTab;
  }) => {
    const nextQ = opts.q ?? '';
    const nextCompany = opts.company ?? '';
    const nextProv = opts.provider ?? '';
    const nextWm = opts.workModel ?? '';
    const nextEnrich = opts.enrichment ?? '';
    const nextCat = opts.category ?? '';
    const nextHyg = opts.eligibility ?? '';
    const nextStatus = opts.status ?? 'all';
    setJobQuery(nextQ);
    setJobCompany(nextCompany);
    setJobProvider(nextProv);
    setJobWorkModel(nextWm);
    setJobEnrichment(nextEnrich);
    setJobCategory(nextCat);
    setJobHygiene(nextHyg);
    setJobStatus(nextStatus);
    setJobOffset(0);
    setSection('jobs');
    void loadJobs({
      q: nextQ,
      company: nextCompany,
      provider: nextProv,
      workModel: nextWm,
      enrichment: nextEnrich,
      category: nextCat,
      eligibility: nextHyg,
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

  const companyTotalPages = Math.max(1, Math.ceil(visibleCompanies.length / ADMIN_COMPANY_PAGE_SIZE));
  const safeCompanyPage = Math.min(companyPage, companyTotalPages - 1);
  const pagedCompanies = useMemo(
    () =>
      visibleCompanies.slice(
        safeCompanyPage * ADMIN_COMPANY_PAGE_SIZE,
        (safeCompanyPage + 1) * ADMIN_COMPANY_PAGE_SIZE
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
      .map(([name, count]) => ({
        name,
        count,
        trackedBoards: boardsMap[name] ?? 0,
        polledBoards: polledMap[name] ?? 0,
        isAlarm: summary.zero_job_alarms.includes(name),
        share: Number(((count / total) * 100).toFixed(1)),
      }));
  }, [summary]);

  return {
    section, setSection,
    summary, boards, boardsTotal, boardCounts,
    jobs, jobsTotal, companies, reports, config, fxRates, auditEntries,
    boardQuery, setBoardQuery, boardFilter, setBoardFilter,
    boardProvider, setBoardProvider, boardSort, setBoardSort,
    boardOffset, setBoardOffset, boardLimit, setBoardLimit,
    jobQuery, setJobQuery, jobCompany, setJobCompany,
    jobProvider, setJobProvider, jobWorkModel, setJobWorkModel,
    jobEnrichment, setJobEnrichment, jobCategory, setJobCategory,
    jobHygiene, setJobHygiene, jobSort, setJobSort,
    jobStatus, setJobStatus, jobOffset, setJobOffset, jobLimit, setJobLimit,
    companyQuery, setCompanyQuery, companyFilter, setCompanyFilter,
    companyProvider, setCompanyProvider, companySort, setCompanySort,
    companyPage, setCompanyPage, reportFilter, setReportFilter,
    loading, loadError, busyKey, lastOutput, searchInputRef,
    loadBoards, loadJobs, refreshAll,
    openJobsFor, openBoardsFor, runAction,
    handleBoardAction, handleAddBoard, handleSetJobStatus,
    handleRequeueJob, handleBatchJobs, handleResolveReport,
    handleToggleCompanyBlock, handleExportEval, handlePatchConfig, handlePushIndex,
    companyProviders, visibleCompanies, companyTotalPages, safeCompanyPage,
    pagedCompanies, visibleReports, sortedSources,
  };
}
