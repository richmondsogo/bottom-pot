import { apiUrl } from '../../lib/apiBase';
import {
  type AdminJobRow,
  type AuditEntry,
  type BoardRow,
  type BoardTabCounts,
  type CompanyRow,
  type FxRateRow,
  type GrowthDashboardData,
  type GrowthWindowDays,
  type HealthSummary,
  type ReportRow,
  type RuntimeConfig,
} from './adminTypes';

export interface AdminCoreFetchResult {
  unauthorized: boolean;
  failedEndpoints: string[];
  errorMessage: string | null;
  summary: HealthSummary | null;
  companies: CompanyRow[] | null;
  reports: ReportRow[] | null;
  config: RuntimeConfig | null;
  boards: BoardRow[] | null;
  boardsTotal: number | null;
  boardCounts: BoardTabCounts | undefined;
  jobs: AdminJobRow[] | null;
  jobsTotal: number | null;
  fxRates: FxRateRow[] | null;
  audit: AuditEntry[] | null;
}

interface EndpointSpec {
  name: string;
  path: string;
}

const CORE_ENDPOINTS: readonly EndpointSpec[] = [
  { name: 'health-summary', path: '/api/admin/health-summary' },
  { name: 'companies', path: '/api/admin/companies?include_blocked=true' },
  { name: 'reports', path: '/api/admin/reports' },
  { name: 'config', path: '/api/admin/config' },
  { name: 'boards', path: '/api/admin/boards?limit=100&offset=0' },
  { name: 'jobs', path: '/api/admin/jobs?limit=100&offset=0' },
  { name: 'fx-rates', path: '/api/admin/fx-rates' },
  { name: 'audit-log', path: '/api/admin/audit-log?limit=100' },
] as const;

export type SourceHealthLabel = '0-job alarm' | 'Pending first poll' | 'No boards' | 'Healthy';

export function getSourceHealthLabel(opts: {
  count: number;
  isAlarm: boolean;
  trackedBoards: number;
  polledBoards: number;
}): SourceHealthLabel {
  if (opts.isAlarm) return '0-job alarm';
  if (opts.count > 0) return 'Healthy';
  if (opts.trackedBoards > 0 && opts.polledBoards === 0) return 'Pending first poll';
  return 'No boards';
}

export function getAutoDiscoveryNotice(
  summary: Pick<HealthSummary, 'auto_discovery_paused' | 'auto_discovery_pause_reason'> | null
): string | null {
  if (!summary?.auto_discovery_paused) return null;
  const reason = summary.auto_discovery_pause_reason?.trim();
  return reason
    ? `Search board auto-discovery is automatically paused (${reason}). Existing boards and search continue normally.`
    : 'Search board auto-discovery is automatically paused due to high load thresholds. Existing boards and search continue normally.';
}

export async function extractAdminErrorMessage(res: Response, fallback: string): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown; message?: unknown } | null;
    if (body && typeof body.detail === 'string' && body.detail.trim()) {
      return body.detail.trim();
    }
    if (body && typeof body.message === 'string' && body.message.trim()) {
      return body.message.trim();
    }
  } catch {
    // Non-JSON error body
  }
  return fallback;
}

async function parseJsonSafe<T>(res: Response): Promise<T | null> {
  try {
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

export async function fetchAdminCoreData(
  fetchImpl: typeof fetch = fetch
): Promise<AdminCoreFetchResult> {
  const responses = await Promise.all(
    CORE_ENDPOINTS.map((ep) => fetchImpl(apiUrl(ep.path), { credentials: 'include' }))
  );

  const unauthorized = responses.some((res) => res.status === 401);
  if (unauthorized) {
    return {
      unauthorized: true,
      failedEndpoints: [],
      errorMessage: null,
      summary: null,
      companies: null,
      reports: null,
      config: null,
      boards: null,
      boardsTotal: null,
      boardCounts: undefined,
      jobs: null,
      jobsTotal: null,
      fxRates: null,
      audit: null,
    };
  }

  const failedEndpoints: string[] = [];
  const failedStatuses = new Set<number>();
  let firstDetail: string | null = null;

  for (let i = 0; i < responses.length; i += 1) {
    const res = responses[i];
    if (!res.ok) {
      failedEndpoints.push(CORE_ENDPOINTS[i].name);
      failedStatuses.add(res.status);
      if (!firstDetail) {
        const detail = await extractAdminErrorMessage(res, '');
        if (detail) firstDetail = detail;
      }
    }
  }

  const [hRes, cRes, rRes, cfgRes, bRes, jRes, fxRes, audRes] = responses;
  const [summary, cJson, rJson, config, bJson, jJson, fxJson, audJson] = await Promise.all([
    hRes.ok ? parseJsonSafe<HealthSummary>(hRes) : Promise.resolve(null),
    cRes.ok ? parseJsonSafe<{ companies?: CompanyRow[] }>(cRes) : Promise.resolve(null),
    rRes.ok ? parseJsonSafe<{ reports?: ReportRow[] }>(rRes) : Promise.resolve(null),
    cfgRes.ok ? parseJsonSafe<RuntimeConfig>(cfgRes) : Promise.resolve(null),
    bRes.ok
      ? parseJsonSafe<{
          boards?: BoardRow[];
          total_count?: number;
          count?: number;
          counts?: BoardTabCounts;
        }>(bRes)
      : Promise.resolve(null),
    jRes.ok
      ? parseJsonSafe<{ jobs?: AdminJobRow[]; total_count?: number; count?: number }>(jRes)
      : Promise.resolve(null),
    fxRes.ok ? parseJsonSafe<{ rates?: FxRateRow[] }>(fxRes) : Promise.resolve(null),
    audRes.ok ? parseJsonSafe<{ entries?: AuditEntry[] }>(audRes) : Promise.resolve(null),
  ]);

  let errorMessage: string | null = null;
  if (failedEndpoints.length > 0) {
    const statusList = Array.from(failedStatuses)
      .sort((a, b) => a - b)
      .join('/');
    if (failedEndpoints.length === CORE_ENDPOINTS.length) {
      errorMessage = `Admin API unavailable (HTTP ${statusList}). ${
        firstDetail || 'Check database connectivity and server logs.'
      }`;
    } else {
      errorMessage = `Unable to load ${failedEndpoints.join(', ')} (HTTP ${statusList}). ${
        firstDetail || 'Try refreshing in a moment.'
      }`;
    }
  }

  return {
    unauthorized: false,
    failedEndpoints,
    errorMessage,
    summary,
    companies: cJson ? (cJson.companies ?? []) : null,
    reports: rJson ? (rJson.reports ?? []) : null,
    config,
    boards: bJson ? (bJson.boards ?? []) : null,
    boardsTotal: bJson ? Number(bJson.total_count ?? bJson.count ?? 0) : null,
    boardCounts: bJson?.counts,
    jobs: jJson ? (jJson.jobs ?? []) : null,
    jobsTotal: jJson ? Number(jJson.total_count ?? jJson.count ?? 0) : null,
    fxRates: fxJson ? (fxJson.rates ?? []) : null,
    audit: audJson ? (audJson.entries ?? []) : null,
  };
}

export interface AdminGrowthFetchResult {
  unauthorized: boolean;
  data: GrowthDashboardData | null;
  errorMessage: string | null;
}

export async function fetchAdminGrowthData(
  days: GrowthWindowDays = 30,
  fetchImpl: typeof fetch = fetch
): Promise<AdminGrowthFetchResult> {
  const res = await fetchImpl(apiUrl(`/api/admin/growth?days=${days}`), {
    credentials: 'include',
  });
  if (res.status === 401) {
    return { unauthorized: true, data: null, errorMessage: null };
  }
  if (!res.ok) {
    const detail = await extractAdminErrorMessage(res, '');
    return {
      unauthorized: false,
      data: null,
      errorMessage: `Unable to load growth analytics (HTTP ${res.status}). ${
        detail || 'Try refreshing in a moment.'
      }`,
    };
  }
  const data = await parseJsonSafe<GrowthDashboardData>(res);
  if (!data) {
    return {
      unauthorized: false,
      data: null,
      errorMessage: 'Growth analytics returned an empty response.',
    };
  }
  return { unauthorized: false, data, errorMessage: null };
}
