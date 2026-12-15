import React, { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Ban,
  CheckCircle2,
  Coins,
  Database,
  Download,
  Flag,
  LogOut,
  Play,
  RefreshCw,
  Search,
  ShieldCheck,
} from 'lucide-react';
import { apiUrl } from '../lib/apiBase';
import { LogoSymbol } from './BottomPotLogo';

interface HealthSummary {
  healthy: boolean;
  total_active_jobs: number;
  hydrated_jobs: number;
  hydration_pct: number;
  total_boards: number;
  due_boards: number;
  jobs_by_source: Record<string, number>;
  zero_job_alarms: string[];
  mtd_gemini_spend_usd: number;
  month_cap_usd: number;
  day_gemini_spend_usd: number;
  day_cap_usd: number;
  thoughts_token_count: number;
  publish_gate_rejections: number;
  ghost_risk_count: number;
  open_reports_count: number;
  blocked_companies_count: number;
  fx_currencies_count: number;
  fx_last_synced_at: number;
  gemini_configured: boolean;
}

interface CompanyRow {
  slug: string;
  canonical_name: string;
  domain: string | null;
  ats_provider: string | null;
  sponsor_rate: number;
  remote_rate: number;
  active_job_count: number;
  is_blocked: boolean;
}

interface ReportRow {
  job_id: string;
  status: string;
  report_count: number;
  latest_reason: string;
  latest_details: string;
  last_reported_at: number;
  title: string;
  company: string;
  job_status: string;
}

export interface AdminDashboardProps {
  onOpenSearchWorkspace: () => void;
  onLogout: () => void;
}

export const AdminDashboard: React.FC<AdminDashboardProps> = ({
  onOpenSearchWorkspace,
  onLogout,
}) => {
  const [summary, setSummary] = useState<HealthSummary | null>(null);
  const [companies, setCompanies] = useState<CompanyRow[]>([]);
  const [companyQuery, setCompanyQuery] = useState('');
  const [reports, setReports] = useState<ReportRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [actionBanner, setActionBanner] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const fetchAllData = useCallback(async (searchFilter = '') => {
    const qParam = searchFilter.trim() ? `&q=${encodeURIComponent(searchFilter.trim())}` : '';
    const [hRes, cRes, rRes] = await Promise.all([
      fetch(apiUrl('/api/admin/health-summary'), { credentials: 'include' }),
      fetch(apiUrl(`/api/admin/companies?include_blocked=true${qParam}`), {
        credentials: 'include',
      }),
      fetch(apiUrl('/api/admin/reports'), { credentials: 'include' }),
    ]);
    const nextSummary = hRes.ok ? ((await hRes.json()) as HealthSummary) : null;
    const cData = cRes.ok ? await cRes.json() : null;
    const nextCompanies =
      cData && Array.isArray(cData.companies) ? (cData.companies as CompanyRow[]) : null;
    const rData = rRes.ok ? await rRes.json() : null;
    const nextReports =
      rData && Array.isArray(rData.reports) ? (rData.reports as ReportRow[]) : null;
    return { nextSummary, nextCompanies, nextReports };
  }, []);

  const loadAll = useCallback(
    async (searchFilter = '') => {
      setLoading(true);
      setErrorMsg(null);
      try {
        const { nextSummary, nextCompanies, nextReports } = await fetchAllData(searchFilter);
        if (nextSummary) setSummary(nextSummary);
        if (nextCompanies) setCompanies(nextCompanies);
        if (nextReports) setReports(nextReports);
      } catch {
        setErrorMsg('Unable to load admin operations data.');
      } finally {
        setLoading(false);
      }
    },
    [fetchAllData]
  );

  useEffect(() => {
    let active = true;
    fetchAllData('')
      .then(({ nextSummary, nextCompanies, nextReports }) => {
        if (!active) return;
        if (nextSummary) setSummary(nextSummary);
        if (nextCompanies) setCompanies(nextCompanies);
        if (nextReports) setReports(nextReports);
      })
      .catch(() => {
        if (active) setErrorMsg('Unable to load admin operations data.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [fetchAllData]);

  const runAction = async (label: string, path: string) => {
    setBusyAction(path);
    setActionBanner(null);
    try {
      const res = await fetch(apiUrl(path), { method: 'POST', credentials: 'include' });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setActionBanner(`${label} failed (${res.status}).`);
      } else {
        setActionBanner(`${label} completed: ${JSON.stringify(data)}`);
        await loadAll(companyQuery);
      }
    } catch {
      setActionBanner(`${label} request failed.`);
    } finally {
      setBusyAction(null);
    }
  };

  const handleToggleBlock = async (slug: string, nextBlocked: boolean) => {
    setBusyAction(`block:${slug}`);
    try {
      const res = await fetch(apiUrl(`/api/admin/companies/${encodeURIComponent(slug)}/block`), {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ blocked: nextBlocked }),
      });
      if (res.ok) {
        setActionBanner(
          nextBlocked
            ? `Blocked ${slug} (410 Gone active immediately).`
            : `Restored ${slug} listings.`
        );
        await loadAll(companyQuery);
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleResolveReport = async (jobId: string, action: 'confirm' | 'dismiss') => {
    setBusyAction(`rep:${jobId}`);
    try {
      const res = await fetch(
        apiUrl(`/api/admin/reports/${encodeURIComponent(jobId)}/resolve`),
        {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action }),
        }
      );
      if (res.ok) {
        setActionBanner(
          action === 'confirm'
            ? `Confirmed and hid ${jobId} (added to golden eval export).`
            : `Dismissed reports and restored ${jobId}.`
        );
        await loadAll(companyQuery);
      }
    } finally {
      setBusyAction(null);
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

  const monthPct = summary
    ? Math.min(100, Math.round((summary.mtd_gemini_spend_usd / Math.max(0.01, summary.month_cap_usd)) * 100))
    : 0;
  const dayPct = summary
    ? Math.min(100, Math.round((summary.day_gemini_spend_usd / Math.max(0.01, summary.day_cap_usd)) * 100))
    : 0;

  return (
    <div
      data-testid="admin-operations-dashboard"
      className="min-h-screen w-full bg-[var(--bg)] text-[var(--ink)] font-sans"
    >
      {/* Top Admin Command Bar */}
      <header className="border-b border-[var(--border)] bg-[var(--surface)] sticky top-0 z-20">
        <div className="page-shell py-3 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <LogoSymbol className="h-5 w-auto text-[var(--ink)]" aria-hidden="true" />
            <span className="font-semibold text-sm tracking-tight">Bottom Pot</span>
            <span className="text-[11px] font-mono font-semibold px-2 py-0.5 rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--surface-subtle)]">
              ADMIN
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={onOpenSearchWorkspace}
              className="h-9 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] hover:bg-[var(--surface-hover)] text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
            >
              <Search className="size-3.5" aria-hidden="true" />
              Search &amp; telemetry
            </button>
            <button
              type="button"
              onClick={() => void loadAll(companyQuery)}
              disabled={loading}
              className="h-9 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] hover:bg-[var(--surface-hover)] text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
            >
              <RefreshCw className={`size-3.5 ${loading ? 'animate-spin' : ''}`} aria-hidden="true" />
              Refresh
            </button>
            <button
              type="button"
              onClick={onLogout}
              className="h-9 px-3 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--surface-subtle)] hover:bg-[var(--surface-hover)] text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
            >
              <LogOut className="size-3.5" aria-hidden="true" />
              Sign out
            </button>
          </div>
        </div>
      </header>

      <main className="page-shell py-6 md:py-8 flex flex-col gap-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold tracking-[-0.02em]">Operations Control Center</h1>
            <p className="text-sm text-[var(--ink-muted)] mt-1">
              Live ingestion health, Gemini budget lock, employer kill-switch, and user QA loop.
            </p>
          </div>
          {summary && (
            <span className="inline-flex items-center gap-1.5 text-xs font-mono px-2.5 py-1 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--surface)]">
              {summary.healthy ? (
                <CheckCircle2 className="size-3.5 text-[var(--ink)]" aria-hidden="true" />
              ) : (
                <AlertTriangle className="size-3.5 text-[var(--ink)]" aria-hidden="true" />
              )}
              {summary.healthy ? 'Pipeline healthy' : 'Needs attention'} ·{' '}
              {summary.gemini_configured ? 'Gemini key active' : 'Gemini key unset ($0 mode)'}
            </span>
          )}
        </div>

        {errorMsg && (
          <div role="alert" className="p-3 rounded-[var(--radius-md)] border border-destructive/40 bg-destructive/10 text-xs font-mono">
            {errorMsg}
          </div>
        )}

        {actionBanner && (
          <div role="status" className="p-3 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--surface)] text-xs font-mono break-all">
            {actionBanner}
          </div>
        )}

        {/* KPI Cards */}
        <section className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4" aria-label="Pipeline metrics">
          <div className="p-4 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] flex flex-col gap-1.5">
            <div className="flex items-center justify-between text-xs text-[var(--ink-muted)]">
              <span>Active monitored jobs</span>
              <Database className="size-4" aria-hidden="true" />
            </div>
            <div className="text-2xl font-semibold font-mono tabular-nums">
              {summary ? summary.total_active_jobs.toLocaleString() : '—'}
            </div>
            <div className="text-xs text-[var(--ink-muted)] font-mono tabular-nums">
              Hydration: {summary ? `${summary.hydration_pct}%` : '—'} · Ghost risk:{' '}
              {summary ? summary.ghost_risk_count : '—'}
            </div>
          </div>

          <div className="p-4 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] flex flex-col gap-1.5">
            <div className="flex items-center justify-between text-xs text-[var(--ink-muted)]">
              <span>Monitored boards</span>
              <Activity className="size-4" aria-hidden="true" />
            </div>
            <div className="text-2xl font-semibold font-mono tabular-nums">
              {summary ? summary.total_boards.toLocaleString() : '—'}
            </div>
            <div className="text-xs text-[var(--ink-muted)] font-mono tabular-nums">
              Due: {summary ? summary.due_boards : '—'} · 0-job alarms:{' '}
              {summary ? summary.zero_job_alarms.length : '—'}
            </div>
          </div>

          <div className="p-4 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] flex flex-col gap-2">
            <div className="flex items-center justify-between text-xs text-[var(--ink-muted)]">
              <span>Gemini budget lock</span>
              <Coins className="size-4" aria-hidden="true" />
            </div>
            <div className="text-lg font-semibold font-mono tabular-nums">
              {summary
                ? `$${summary.mtd_gemini_spend_usd.toFixed(3)} / $${summary.month_cap_usd.toFixed(2)}`
                : '—'}
            </div>
            <div className="w-full h-1.5 rounded-[var(--radius-sm)] bg-[var(--surface-subtle)] overflow-hidden">
              <div className="h-full bg-[var(--ink)]" style={{ width: `${monthPct}%` }} />
            </div>
            <div className="text-[11px] text-[var(--ink-muted)] font-mono tabular-nums">
              Today: {summary ? `$${summary.day_gemini_spend_usd.toFixed(3)} / $${summary.day_cap_usd.toFixed(2)} (${dayPct}%)` : '—'} · thoughts=
              {summary ? summary.thoughts_token_count : 0}
            </div>
          </div>

          <div className="p-4 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] flex flex-col gap-1.5">
            <div className="flex items-center justify-between text-xs text-[var(--ink-muted)]">
              <span>QA &amp; governance</span>
              <ShieldCheck className="size-4" aria-hidden="true" />
            </div>
            <div className="text-2xl font-semibold font-mono tabular-nums">
              {summary ? summary.open_reports_count : '—'}{' '}
              <span className="text-xs font-normal text-[var(--ink-muted)]">open reports</span>
            </div>
            <div className="text-xs text-[var(--ink-muted)] font-mono tabular-nums">
              Blocked: {summary ? summary.blocked_companies_count : '—'} · FX currencies:{' '}
              {summary ? summary.fx_currencies_count : '—'}
            </div>
          </div>
        </section>

        {/* One-Click Operational Triggers */}
        <section className="p-4 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] flex flex-col gap-3">
          <h2 className="text-sm font-semibold">Manual triggers</h2>
          <div className="flex flex-wrap gap-2">
            {[
              ['Run board monitor (5 boards)', '/api/admin/actions/monitor?max_boards=5'],
              ['Run eligibility enricher', '/api/admin/actions/enrich'],
              ['Sync daily FX rates', '/api/admin/actions/sync-fx'],
              ['Reap 48h batches & prune Neon', '/api/admin/actions/reap-prune'],
            ].map(([label, path]) => (
              <button
                key={path}
                type="button"
                disabled={busyAction !== null}
                onClick={() => void runAction(label, path)}
                className="h-9 px-3.5 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--bg)] hover:bg-[var(--surface-hover)] text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
              >
                <Play className="size-3" aria-hidden="true" />
                {busyAction === path ? 'Running...' : label}
              </button>
            ))}
          </div>
        </section>

        {/* Per-Source Health */}
        {summary && (
          <section className="p-4 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] flex flex-col gap-3">
            <h2 className="text-sm font-semibold">Jobs by source</h2>
            <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 gap-2">
              {Object.entries(summary.jobs_by_source).map(([src, cnt]) => (
                <div
                  key={src}
                  className="px-3 py-2 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] flex items-center justify-between text-xs"
                >
                  <span className="font-medium truncate">{src}</span>
                  <span className="font-mono tabular-nums text-[var(--ink-muted)]">
                    {cnt}
                    {cnt === 0 ? ' !' : ''}
                  </span>
                </div>
              ))}
            </div>
          </section>
        )}

        {/* Employer Kill-Switch (companies table) */}
        <section className="p-4 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] flex flex-col gap-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold">Employer directory &amp; takedown kill-switch</h2>
              <p className="text-xs text-[var(--ink-muted)]">
                Blocking an employer sets companies.is_blocked and serves HTTP 410 Gone immediately.
              </p>
            </div>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void loadAll(companyQuery);
              }}
              className="flex items-center gap-2"
            >
              <input
                type="search"
                value={companyQuery}
                onChange={(e) => setCompanyQuery(e.target.value)}
                placeholder="Filter company or domain..."
                className="h-9 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] text-xs"
              />
              <button
                type="submit"
                className="h-9 px-3 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--bg)] text-xs font-medium cursor-pointer"
              >
                Filter
              </button>
            </form>
          </div>

          <div className="overflow-x-auto border-t border-[var(--border)]">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-[var(--border)] text-[var(--ink-muted)]">
                  <th className="py-2 pr-3 font-medium">Company</th>
                  <th className="py-2 pr-3 font-medium">Domain</th>
                  <th className="py-2 pr-3 font-medium">Jobs</th>
                  <th className="py-2 pr-3 font-medium">Remote</th>
                  <th className="py-2 pr-3 font-medium">Visa</th>
                  <th className="py-2 pr-3 font-medium">Status</th>
                  <th className="py-2 text-right font-medium">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {companies.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="py-4 text-[var(--ink-muted)]">
                      No employers normalized yet.
                    </td>
                  </tr>
                ) : (
                  companies.slice(0, 30).map((co) => (
                    <tr key={co.slug}>
                      <td className="py-2 pr-3 font-medium">{co.canonical_name}</td>
                      <td className="py-2 pr-3 font-mono text-[var(--ink-muted)]">
                        {co.domain || '—'}
                      </td>
                      <td className="py-2 pr-3 font-mono tabular-nums">{co.active_job_count}</td>
                      <td className="py-2 pr-3 font-mono tabular-nums">
                        {Math.round(co.remote_rate * 100)}%
                      </td>
                      <td className="py-2 pr-3 font-mono tabular-nums">
                        {Math.round(co.sponsor_rate * 100)}%
                      </td>
                      <td className="py-2 pr-3">
                        <span className="px-2 py-0.5 rounded-[var(--radius-sm)] border border-[var(--border)] font-mono">
                          {co.is_blocked ? 'Blocked (410)' : 'Active'}
                        </span>
                      </td>
                      <td className="py-2 text-right">
                        <button
                          type="button"
                          disabled={busyAction === `block:${co.slug}`}
                          onClick={() => void handleToggleBlock(co.slug, !co.is_blocked)}
                          className="h-7 px-2.5 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--bg)] hover:bg-[var(--surface-hover)] text-xs font-medium inline-flex items-center gap-1 cursor-pointer"
                        >
                          <Ban className="size-3" aria-hidden="true" />
                          {co.is_blocked ? 'Unblock' : 'Block'}
                        </button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>

        {/* User-Powered QA Reports Queue */}
        <section className="p-4 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] flex flex-col gap-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <Flag className="size-4 text-[var(--ink-muted)]" aria-hidden="true" />
              <div>
                <h2 className="text-sm font-semibold">User QA reports queue</h2>
                <p className="text-xs text-[var(--ink-muted)]">
                  Listings auto-hide after 2 independent user reports. Confirmed issues export to your golden eval set.
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => void handleExportEval()}
              className="h-8 px-3 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--bg)] hover:bg-[var(--surface-hover)] text-xs font-medium inline-flex items-center gap-1.5 cursor-pointer"
            >
              <Download className="size-3.5" aria-hidden="true" />
              Export golden eval JSON
            </button>
          </div>

          <div className="overflow-x-auto border-t border-[var(--border)]">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-[var(--border)] text-[var(--ink-muted)]">
                  <th className="py-2 pr-3 font-medium">Listing</th>
                  <th className="py-2 pr-3 font-medium">Reports</th>
                  <th className="py-2 pr-3 font-medium">Reason</th>
                  <th className="py-2 pr-3 font-medium">Status</th>
                  <th className="py-2 text-right font-medium">Decision</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-subtle)]">
                {reports.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-4 text-[var(--ink-muted)]">
                      No user reports in queue.
                    </td>
                  </tr>
                ) : (
                  reports.map((rep) => (
                    <tr key={rep.job_id}>
                      <td className="py-2 pr-3">
                        <div className="font-medium">{rep.title || rep.job_id}</div>
                        <div className="text-[var(--ink-muted)] font-mono">
                          {rep.company || rep.job_id}
                        </div>
                      </td>
                      <td className="py-2 pr-3 font-mono tabular-nums">{rep.report_count}</td>
                      <td className="py-2 pr-3">
                        <span className="font-mono">{rep.latest_reason}</span>
                        {rep.latest_details && (
                          <div className="text-[var(--ink-muted)] truncate max-w-[260px]">
                            {rep.latest_details}
                          </div>
                        )}
                      </td>
                      <td className="py-2 pr-3 font-mono">
                        {rep.status} / {rep.job_status}
                      </td>
                      <td className="py-2 text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            disabled={busyAction === `rep:${rep.job_id}`}
                            onClick={() => void handleResolveReport(rep.job_id, 'confirm')}
                            className="h-7 px-2.5 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--ink)] text-[var(--bg)] text-xs font-medium cursor-pointer"
                          >
                            Confirm &amp; hide
                          </button>
                          <button
                            type="button"
                            disabled={busyAction === `rep:${rep.job_id}`}
                            onClick={() => void handleResolveReport(rep.job_id, 'dismiss')}
                            className="h-7 px-2.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] text-xs font-medium cursor-pointer"
                          >
                            Dismiss
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      </main>
    </div>
  );
};
