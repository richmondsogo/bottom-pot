import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import { apiUrl } from '../lib/apiBase';
import { matchesTokenQuery } from '../lib/filter';
import { LogoSymbol } from './BottomPotLogo';
import { AdminBoardsSection, AdminJobsSection } from './admin/AdminBoardsAndJobs';
import { AdminAuditSection, AdminControlsSection } from './admin/AdminControlsAndAudit';
import { Button } from './ui/button';
import { Input } from './ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from './ui/select';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from './ui/table';
import { Tabs, TabsList, TabsTrigger } from './ui/tabs';
import {
  formatRelativeTs,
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

const COMPANY_SORT_LABELS: Record<'jobs' | 'name' | 'remote' | 'blocked', string> = {
  jobs: 'Sort: Most jobs',
  name: 'Sort: Name A–Z',
  remote: 'Sort: Highest remote',
  blocked: 'Sort: Blocked first',
};

const MANUAL_TRIGGERS: Array<[string, string]> = [
  ['Poll due boards (5)', '/api/admin/actions/monitor?max_boards=5'],
  ['Run eligibility enricher', '/api/admin/actions/enrich'],
  ['Sync global & RSS feeds', '/api/admin/actions/sync-feeds'],
  ['Sync companies from jobs', '/api/admin/actions/sync-companies'],
  ['Sync daily FX rates', '/api/admin/actions/sync-fx'],
  ['Reap batches & prune', '/api/admin/actions/reap-prune'],
  ['Flush search cache', '/api/admin/actions/clear-cache'],
  ['Send health digest', '/api/admin/actions/send-digest'],
];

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
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [lastOutput, setLastOutput] = useState<string | null>(null);

  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const boardReqSeqRef = useRef(0);
  const jobReqSeqRef = useRef(0);
  const mountedRef = useRef(false);

  const fetchCore = useCallback(async () => {
    const [hRes, cRes, rRes, cfgRes, bRes, jRes, fxRes, audRes] = await Promise.all([
      fetch(apiUrl('/api/admin/health-summary'), { credentials: 'include' }),
      fetch(apiUrl('/api/admin/companies?include_blocked=true'), { credentials: 'include' }),
      fetch(apiUrl('/api/admin/reports'), { credentials: 'include' }),
      fetch(apiUrl('/api/admin/config'), { credentials: 'include' }),
      fetch(apiUrl('/api/admin/boards?limit=100&offset=0'), { credentials: 'include' }),
      fetch(apiUrl('/api/admin/jobs?limit=100&offset=0'), { credentials: 'include' }),
      fetch(apiUrl('/api/admin/fx-rates'), { credentials: 'include' }),
      fetch(apiUrl('/api/admin/audit-log?limit=100'), { credentials: 'include' }),
    ]);

    const bJson = bRes.ok ? await bRes.json() : null;
    const jJson = jRes.ok ? await jRes.json() : null;

    return {
      summary: hRes.ok ? ((await hRes.json()) as HealthSummary) : null,
      companies: cRes.ok ? (((await cRes.json()).companies ?? []) as CompanyRow[]) : null,
      reports: rRes.ok ? (((await rRes.json()).reports ?? []) as ReportRow[]) : null,
      config: cfgRes.ok ? ((await cfgRes.json()) as RuntimeConfig) : null,
      boards: bJson ? ((bJson.boards ?? []) as BoardRow[]) : null,
      boardsTotal: bJson ? Number(bJson.total_count ?? bJson.count ?? 0) : null,
      boardCounts: bJson?.counts as BoardTabCounts | undefined,
      jobs: jJson ? ((jJson.jobs ?? []) as AdminJobRow[]) : null,
      jobsTotal: jJson ? Number(jJson.total_count ?? jJson.count ?? 0) : null,
      fxRates: fxRes.ok ? (((await fxRes.json()).rates ?? []) as FxRateRow[]) : null,
      audit: audRes.ok ? (((await audRes.json()).entries ?? []) as AuditEntry[]) : null,
    };
  }, []);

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
      if (res.ok && seq === boardReqSeqRef.current) {
        const data = await res.json();
        setBoards(Array.isArray(data.boards) ? data.boards : []);
        setBoardsTotal(Number(data.total_count ?? data.count ?? 0));
        if (data.counts) setBoardCounts(data.counts as BoardTabCounts);
      }
    },
    [boardQuery, boardFilter, boardProvider, boardSort, boardOffset, boardLimit]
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
      if (res.ok && seq === jobReqSeqRef.current) {
        const data = await res.json();
        setJobs(Array.isArray(data.jobs) ? data.jobs : []);
        setJobsTotal(Number(data.total_count ?? data.count ?? 0));
      }
    },
    [jobQuery, jobCompany, jobStatus, jobProvider, jobWorkModel, jobEnrichment, jobSort, jobOffset, jobLimit]
  );

  const refreshAll = useCallback(async () => {
    setLoading(true);
    try {
      const data = await fetchCore();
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
        if (data.boardsTotal !== null) setBoardsTotal(data.boardsTotal);
        if (data.boardCounts) setBoardCounts(data.boardCounts);
        if (data.jobs) setJobs(data.jobs);
        if (data.jobsTotal !== null) setJobsTotal(data.jobsTotal);
        if (data.fxRates) setFxRates(data.fxRates);
        if (data.audit) setAuditEntries(data.audit);
      })
      .catch(() => {
        if (active) toast.error('Unable to load admin operations data.');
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
  }, [fetchCore]);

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
    return Object.entries(summary.jobs_by_source)
      .sort((a, b) => b[1] - a[1])
      .map(([name, count]) => {
        const boardCount = boardsMap[name];
        const isAlarm = summary.zero_job_alarms.includes(name);
        return {
          name,
          count,
          boardCount,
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
          {section === 'overview' && (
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

              {/* Open Typographic KPI Strip */}
              <section
                aria-label="Pipeline metrics"
                className="grid grid-cols-2 lg:grid-cols-4 gap-x-10 gap-y-8"
              >
                <button
                  type="button"
                  onClick={() => openJobsFor({ status: 'active' })}
                  className="group text-left flex flex-col gap-1 cursor-pointer focus-visible:outline-none"
                >
                  <span className="text-[13px] font-medium text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors">
                    Active jobs
                  </span>
                  <span className="text-[32px] sm:text-[38px] font-semibold tracking-[-0.036em] leading-[1.04] tabular-nums text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                    {summary ? summary.total_active_jobs.toLocaleString() : '—'}
                  </span>
                  <span className="text-[13px] text-[var(--ink-muted)] tabular-nums">
                    {summary ? `${summary.hydration_pct}% hydrated` : '—'}
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => openBoardsFor({ status: 'all' })}
                  className="group text-left flex flex-col gap-1 cursor-pointer focus-visible:outline-none"
                >
                  <span className="text-[13px] font-medium text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors">
                    Tracked boards
                  </span>
                  <span className="text-[32px] sm:text-[38px] font-semibold tracking-[-0.036em] leading-[1.04] tabular-nums text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                    {summary ? summary.total_boards.toLocaleString() : '—'}
                  </span>
                  <span className="text-[13px] text-[var(--ink-muted)] tabular-nums">
                    {summary ? `${summary.due_boards} due` : '—'}
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => setSection('controls')}
                  className="group text-left flex flex-col gap-1 cursor-pointer focus-visible:outline-none"
                >
                  <span className="text-[13px] font-medium text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors">
                    Gemini spend
                  </span>
                  <span className="text-[32px] sm:text-[38px] font-semibold tracking-[-0.036em] leading-[1.04] tabular-nums text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                    {summary ? `$${summary.mtd_gemini_spend_usd.toFixed(2)}` : '—'}
                  </span>
                  <span className="text-[13px] text-[var(--ink-muted)] tabular-nums">
                    {summary ? `$${summary.month_cap_usd.toFixed(2)} cap` : '—'}
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => setSection('companies')}
                  className="group text-left flex flex-col gap-1 cursor-pointer focus-visible:outline-none"
                >
                  <span className="text-[13px] font-medium text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors">
                    Employers
                  </span>
                  <span className="text-[32px] sm:text-[38px] font-semibold tracking-[-0.036em] leading-[1.04] tabular-nums text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                    {companies.length.toLocaleString()}
                  </span>
                  <span className="text-[13px] text-[var(--ink-muted)] tabular-nums">
                    {summary ? `${summary.open_reports_count} open reports` : '—'}
                  </span>
                </button>
              </section>

              {summary && summary.zero_job_alarms.length > 0 && (
                <div
                  role="alert"
                  className="px-4 py-3 rounded-xl bg-[var(--surface-subtle)] flex flex-wrap items-center justify-between gap-4 text-[14px]"
                >
                  <span className="text-[var(--ink)]">
                    Zero active listings on{' '}
                    <strong className="font-medium text-destructive">
                      {summary.zero_job_alarms.join(', ')}
                    </strong>
                    .
                  </span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() =>
                      openBoardsFor({ status: 'failing', provider: summary.zero_job_alarms[0] })
                    }
                    className="cursor-pointer"
                  >
                    Inspect failing boards
                  </Button>
                </div>
              )}

              {/* Compact Manual Triggers */}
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
                      onClick={() => void runAction(label, path)}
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

              {/* Source Distribution Table */}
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
                    {sortedSources.map((src) => (
                      <TableRow
                        key={src.name}
                        onClick={() => openJobsFor({ provider: src.name, status: 'active' })}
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
                            <span className="text-[13px] tabular-nums text-[var(--ink-muted)]">
                              {src.share}%
                            </span>
                          </div>
                        </TableCell>
                        <TableCell
                          className={`text-right text-[13.5px] font-medium ${
                            src.isAlarm
                              ? 'text-destructive'
                              : src.count === 0
                                ? 'text-[var(--ink-subtle)]'
                                : 'text-[var(--neon-text)]'
                          }`}
                        >
                          {src.isAlarm
                            ? '0-job alarm'
                            : src.count === 0
                              ? 'No boards'
                              : 'Healthy'}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </section>

              {/* Recent Activity */}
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
                      onClick={() => setSection('audit')}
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
                          <span className="font-medium text-[var(--ink)] shrink-0">
                            {entry.action}
                          </span>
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
            <div className="flex flex-col gap-10">
              <header className="flex flex-wrap items-center justify-between gap-4">
                <div className="flex items-baseline gap-3">
                  <h1 className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)]">
                    Employer directory
                  </h1>
                  <span className="text-[14px] tabular-nums text-[var(--ink-muted)]">
                    {companies.length.toLocaleString()}
                  </span>
                </div>
                <Button
                  type="button"
                  size="lg"
                  disabled={busyKey !== null}
                  onClick={() =>
                    void runAction('Sync companies from jobs', '/api/admin/actions/sync-companies')
                  }
                  className="rounded-full px-5 bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] font-semibold cursor-pointer"
                >
                  {busyKey === '/api/admin/actions/sync-companies' ? 'Syncing…' : 'Sync from jobs'}
                </Button>
              </header>

              <div className="flex flex-col gap-5">
                <div className="flex flex-wrap items-center justify-between gap-4">
                  <Tabs
                    value={companyFilter}
                    onValueChange={(val) => {
                      setCompanyFilter(val as 'all' | 'active' | 'blocked');
                      setCompanyPage(0);
                    }}
                  >
                    <TabsList variant="line" aria-label="Filter companies" className="gap-5 p-0">
                      {(['all', 'active', 'blocked'] as const).map((tab) => (
                        <TabsTrigger key={tab} value={tab} className="px-0.5 capitalize cursor-pointer">
                          {tab}
                        </TabsTrigger>
                      ))}
                    </TabsList>
                  </Tabs>

                  <div className="flex flex-wrap items-center gap-2.5">
                    <Input
                      ref={searchInputRef}
                      type="search"
                      value={companyQuery}
                      onChange={(e) => {
                        setCompanyQuery(e.target.value);
                        setCompanyPage(0);
                      }}
                      placeholder="Search company, domain, -exclude"
                      aria-label="Filter companies"
                      className="h-9 max-md:h-11 w-60"
                    />
                    <Select
                      value={companyProvider || 'all'}
                      onValueChange={(val) => {
                        setCompanyProvider(val === 'all' || !val ? '' : val);
                        setCompanyPage(0);
                      }}
                    >
                      <SelectTrigger aria-label="Filter companies by source" className="h-9 max-md:h-11">
                        <SelectValue>{companyProvider || 'All sources'}</SelectValue>
                      </SelectTrigger>
                      <SelectContent align="start">
                        <SelectItem value="all">All sources</SelectItem>
                        {companyProviders.map((prov) => (
                          <SelectItem key={prov} value={prov}>
                            {prov}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    <Select
                      value={companySort}
                      onValueChange={(val) => {
                        if (val) {
                          setCompanySort(val as 'jobs' | 'name' | 'remote' | 'blocked');
                          setCompanyPage(0);
                        }
                      }}
                    >
                      <SelectTrigger aria-label="Sort companies" className="h-9 max-md:h-11">
                        <SelectValue>{COMPANY_SORT_LABELS[companySort]}</SelectValue>
                      </SelectTrigger>
                      <SelectContent align="start">
                        <SelectItem value="jobs">Sort: Most jobs</SelectItem>
                        <SelectItem value="name">Sort: Name A–Z</SelectItem>
                        <SelectItem value="remote">Sort: Highest remote</SelectItem>
                        <SelectItem value="blocked">Sort: Blocked first</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                </div>

                <Table>
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead>Company</TableHead>
                      <TableHead>Source</TableHead>
                      <TableHead>Jobs</TableHead>
                      <TableHead>Remote</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead className="text-right">Action</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {pagedCompanies.length === 0 ? (
                      <TableRow className="hover:bg-transparent">
                        <TableCell colSpan={6} className="py-12 text-[14.5px] text-[var(--ink-muted)]">
                          No employers match this filter.
                        </TableCell>
                      </TableRow>
                    ) : (
                      pagedCompanies.map((c) => (
                        <TableRow
                          key={c.slug}
                          onClick={() => openJobsFor({ company: c.canonical_name, status: 'all' })}
                          className="group cursor-pointer"
                        >
                          <TableCell>
                            <div className="text-[14.5px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                              {c.canonical_name}
                            </div>
                            <div className="text-[12.5px] text-[var(--ink-subtle)] mt-0.5">
                              {c.domain || c.slug}
                            </div>
                          </TableCell>
                          <TableCell className="text-[13.5px] text-[var(--ink-muted)]">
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
                          </TableCell>
                          <TableCell className="text-[14px] tabular-nums text-[var(--ink)]">
                            {c.active_job_count.toLocaleString()}
                          </TableCell>
                          <TableCell className="text-[14px] tabular-nums text-[var(--ink-muted)]">
                            {Math.round((c.remote_rate || 0) * 100)}%
                          </TableCell>
                          <TableCell
                            className={`text-[13.5px] font-medium ${
                              c.is_blocked ? 'text-destructive' : 'text-[var(--neon-text)]'
                            }`}
                          >
                            {c.is_blocked ? 'Blocked (410)' : 'Active'}
                          </TableCell>
                          <TableCell
                            className="text-right space-x-1"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <Button
                              type="button"
                              variant="ghost"
                              size="xs"
                              onClick={() => openJobsFor({ company: c.canonical_name, status: 'all' })}
                              className="text-[var(--ink)] hover:text-[var(--neon-text)] cursor-pointer"
                            >
                              View jobs
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="xs"
                              disabled={busyKey === `co:${c.slug}`}
                              onClick={() => void handleToggleCompanyBlock(c.slug, !c.is_blocked)}
                              className="text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer"
                            >
                              {c.is_blocked ? 'Restore' : 'Block (410)'}
                            </Button>
                          </TableCell>
                        </TableRow>
                      ))
                    )}
                  </TableBody>
                </Table>

                {visibleCompanies.length > COMPANY_PAGE_SIZE && (
                  <div className="pt-4 flex items-center justify-between text-[13.5px] text-[var(--ink-muted)]">
                    <span className="tabular-nums">
                      {safeCompanyPage * COMPANY_PAGE_SIZE + 1}–
                      {Math.min(visibleCompanies.length, (safeCompanyPage + 1) * COMPANY_PAGE_SIZE)}{' '}
                      of {visibleCompanies.length.toLocaleString()}
                    </span>
                    <div className="flex items-center gap-2.5">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={safeCompanyPage <= 0}
                        onClick={() => setCompanyPage(Math.max(0, safeCompanyPage - 1))}
                        className="cursor-pointer"
                      >
                        Previous
                      </Button>
                      <span className="text-[13px] tabular-nums text-[var(--ink-subtle)] px-1">
                        {safeCompanyPage + 1} / {companyTotalPages}
                      </span>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={safeCompanyPage + 1 >= companyTotalPages}
                        onClick={() => setCompanyPage(safeCompanyPage + 1)}
                        className="cursor-pointer"
                      >
                        Next
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            </div>
          )}

          {section === 'reports' && (
            <div className="flex flex-col gap-10">
              <header className="flex flex-wrap items-center justify-between gap-4">
                <h1 className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)]">
                  User QA reports
                </h1>
                <Button
                  type="button"
                  variant="outline"
                  size="lg"
                  onClick={() => void handleExportEval()}
                  className="rounded-full px-5 cursor-pointer"
                >
                  Export golden eval JSON
                </Button>
              </header>

              <div className="flex flex-col gap-5">
                <Tabs
                  value={reportFilter}
                  onValueChange={(val) =>
                    setReportFilter(val as 'all' | 'open' | 'confirmed' | 'dismissed')
                  }
                >
                  <TabsList variant="line" aria-label="Filter QA reports" className="gap-5 p-0">
                    {(['all', 'open', 'confirmed', 'dismissed'] as const).map((tab) => (
                      <TabsTrigger key={tab} value={tab} className="px-0.5 capitalize cursor-pointer">
                        {tab}
                      </TabsTrigger>
                    ))}
                  </TabsList>
                </Tabs>

                <Table>
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead>Listing</TableHead>
                      <TableHead>Reports</TableHead>
                      <TableHead>Reason</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead className="text-right">Decision</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {visibleReports.length === 0 ? (
                      <TableRow className="hover:bg-transparent">
                        <TableCell colSpan={5} className="py-12 text-[14.5px] text-[var(--ink-muted)]">
                          No user reports in queue.
                        </TableCell>
                      </TableRow>
                    ) : (
                      visibleReports.map((r) => (
                        <TableRow
                          key={r.job_id}
                          onClick={() => openJobsFor({ q: r.job_id, status: 'all' })}
                          className="group cursor-pointer"
                        >
                          <TableCell>
                            <div className="text-[14.5px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                              {r.title || r.job_id}
                            </div>
                            <div className="text-[13px] text-[var(--ink-muted)] mt-0.5">
                              {r.company}
                            </div>
                          </TableCell>
                          <TableCell className="text-[14px] tabular-nums text-[var(--ink)]">
                            {r.report_count}
                          </TableCell>
                          <TableCell className="text-[13.5px] text-[var(--ink-muted)]">
                            <span className="font-medium text-[var(--ink)]">{r.latest_reason}</span>
                            {r.latest_details ? ` · ${r.latest_details}` : ''}
                          </TableCell>
                          <TableCell className="text-[13.5px] capitalize text-[var(--ink-muted)]">
                            {r.status}
                          </TableCell>
                          <TableCell
                            className="text-right space-x-1"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <Button
                              type="button"
                              variant="ghost"
                              size="xs"
                              disabled={busyKey === `rep:${r.job_id}`}
                              onClick={() => void handleResolveReport(r.job_id, 'confirm')}
                              className="text-[var(--ink)] hover:text-[var(--neon-text)] cursor-pointer"
                            >
                              Confirm &amp; hide
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="xs"
                              disabled={busyKey === `rep:${r.job_id}`}
                              onClick={() => void handleResolveReport(r.job_id, 'dismiss')}
                              className="text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer"
                            >
                              Dismiss
                            </Button>
                          </TableCell>
                        </TableRow>
                      ))
                    )}
                  </TableBody>
                </Table>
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

          {section === 'audit' && (
            <AdminAuditSection entries={auditEntries} searchInputRef={searchInputRef} />
          )}
        </div>
      </main>
    </div>
  );
};
