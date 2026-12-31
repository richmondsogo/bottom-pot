import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  XAxis,
  YAxis,
} from 'recharts';
import { apiUrl } from '../../lib/apiBase';
import { Button } from '../ui/button';
import {
  ChartContainer,
  ChartTooltip,
  ChartTooltipContent,
  type ChartConfig,
} from '../ui/chart';
import { fetchAdminGrowthData } from './adminApi';
import {
  type GrowthBreakdownRow,
  type GrowthDashboardData,
  type GrowthKpiValue,
  type GrowthWindowDays,
} from './adminTypes';

type MetricKey =
  | 'page_views'
  | 'searches'
  | 'job_opens'
  | 'apply_clicks'
  | 'new_jobs'
  | 'new_subscribers';

type TrafficBreakdownTab = 'routes' | 'referrers' | 'visitor_countries';
type DemandBreakdownTab = 'applicant_countries' | 'categories' | 'providers';

const WINDOW_OPTIONS: GrowthWindowDays[] = [7, 30, 90];

const CATEGORY_LABELS: Record<string, string> = {
  engineering: 'Engineering',
  data_ai: 'Data & AI',
  design: 'Design',
  product: 'Product',
  operations: 'Operations',
  marketing_sales: 'Marketing & Sales',
  finance: 'Finance',
  other: 'Other',
};

const CATEGORY_SHORT_LABELS: Record<string, string> = {
  engineering: 'Eng',
  data_ai: 'Data',
  design: 'Des',
  product: 'Prod',
  operations: 'Ops',
  marketing_sales: 'Mktg',
  finance: 'Fin',
  other: 'Other',
};

const SHORT_TO_FULL_CATEGORY: Record<string, string> = Object.fromEntries(
  Object.entries(CATEGORY_SHORT_LABELS).map(([key, short]) => [short, CATEGORY_LABELS[key] ?? key])
);

const METRIC_META: Record<MetricKey, { label: string; kpiKey: keyof GrowthDashboardData['kpis'] }> = {
  page_views: { label: 'Page views', kpiKey: 'page_views' },
  searches: { label: 'Searches', kpiKey: 'searches' },
  job_opens: { label: 'Job opens', kpiKey: 'job_opens' },
  apply_clicks: { label: 'Apply clicks', kpiKey: 'apply_clicks' },
  new_jobs: { label: 'New jobs indexed', kpiKey: 'new_jobs_indexed' },
  new_subscribers: { label: 'Subscribers', kpiKey: 'new_subscribers' },
};

const AREA_CHART_CONFIG: ChartConfig = {
  page_views: { label: 'Page views', color: 'var(--chart-1)' },
  searches: { label: 'Searches', color: 'var(--chart-1)' },
  job_opens: { label: 'Job opens', color: 'var(--chart-1)' },
  apply_clicks: { label: 'Apply clicks', color: 'var(--chart-1)' },
  new_jobs: { label: 'New jobs indexed', color: 'var(--chart-1)' },
  new_subscribers: { label: 'New subscribers', color: 'var(--chart-1)' },
};

const CATEGORY_CHART_CONFIG: ChartConfig = {
  active_jobs: { label: 'Active roles', color: 'var(--chart-3)' },
  apply_clicks: { label: 'Apply clicks', color: 'var(--chart-1)' },
};

function formatShortDate(iso: string | number | undefined): string {
  const s = String(iso ?? '');
  if (!/^\d{4}-\d{2}-\d{2}/.test(s)) return s;
  const dt = new Date(`${s.slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(dt.getTime())) return s;
  return dt.toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' });
}

function formatDelta(val: number | null | undefined): { text: string; tone: string } {
  if (val === null || val === undefined) {
    return { text: 'No baseline', tone: 'text-[var(--ink-subtle)]' };
  }
  if (val > 0) {
    return { text: `+${val.toFixed(1)}%`, tone: 'text-[var(--elig-eligible-text)]' };
  }
  if (val < 0) {
    return { text: `${val.toFixed(1)}%`, tone: 'text-[var(--elig-likely-restricted-text)]' };
  }
  return { text: '0.0%', tone: 'text-[var(--ink-subtle)]' };
}

function formatBreakdownLabel(raw: string, mapCategories = false): string {
  if (mapCategories && CATEGORY_LABELS[raw]) return CATEGORY_LABELS[raw];
  return raw;
}

const BreakdownList: React.FC<{
  rows: GrowthBreakdownRow[];
  emptyText: string;
  mapCategories?: boolean;
}> = ({ rows, emptyText, mapCategories = false }) => {
  if (!rows || rows.length === 0) {
    return (
      <p className="py-6 text-[13.5px] text-[var(--ink-subtle)]">
        {emptyText}
      </p>
    );
  }
  const maxCount = Math.max(1, ...rows.map((r) => r.count));
  return (
    <div className="flex flex-col gap-1.5 pt-2">
      {rows.map((row) => {
        const pctWidth = Math.max(4, Math.round((row.count / maxCount) * 100));
        return (
          <div
            key={row.label}
            className="relative flex items-center justify-between gap-4 px-2.5 py-1.5 rounded-sm overflow-hidden"
          >
            <div
              className="absolute inset-y-0 left-0 bg-[var(--accent-tint)] pointer-events-none"
              style={{ width: `${pctWidth}%` }}
              aria-hidden="true"
            />
            <span className="relative text-[13.5px] text-[var(--ink)] truncate">
              {formatBreakdownLabel(row.label, mapCategories)}
            </span>
            <div className="relative flex items-center gap-3 shrink-0 tabular-nums text-[13px]">
              <span className="text-[var(--ink-subtle)]">{row.share_pct.toFixed(1)}%</span>
              <span className="font-medium text-[var(--ink)] min-w-[3ch] text-right">
                {row.count.toLocaleString()}
              </span>
            </div>
          </div>
        );
      })}
    </div>
  );
};

interface AdminGrowthSectionProps {
  onUnauthorized: () => void;
}

export const AdminGrowthSection: React.FC<AdminGrowthSectionProps> = ({ onUnauthorized }) => {
  const [days, setDays] = useState<GrowthWindowDays>(30);
  const [data, setData] = useState<GrowthDashboardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [activeMetric, setActiveMetric] = useState<MetricKey>('page_views');
  const [trafficTab, setTrafficTab] = useState<TrafficBreakdownTab>('routes');
  const [demandTab, setDemandTab] = useState<DemandBreakdownTab>('applicant_countries');

  const load = useCallback(
    async (windowDays: GrowthWindowDays) => {
      setLoading(true);
      setError(null);
      try {
        const res = await fetchAdminGrowthData(windowDays);
        if (res.unauthorized) {
          onUnauthorized();
          return;
        }
        if (res.errorMessage) {
          setError(res.errorMessage);
          return;
        }
        setData(res.data);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Unable to reach growth analytics API.');
      } finally {
        setLoading(false);
      }
    },
    [onUnauthorized]
  );

  useEffect(() => {
    void load(days);
  }, [days, load]);

  const activeTrafficRows = useMemo(() => {
    if (!data) return [];
    if (trafficTab === 'referrers') return data.breakdowns.top_referrers;
    if (trafficTab === 'visitor_countries') return data.breakdowns.top_visitor_countries;
    return data.breakdowns.top_routes;
  }, [data, trafficTab]);

  const activeDemandRows = useMemo(() => {
    if (!data) return [];
    if (demandTab === 'categories') return data.breakdowns.top_apply_categories;
    if (demandTab === 'providers') return data.breakdowns.top_apply_providers;
    return data.breakdowns.top_applicant_countries;
  }, [data, demandTab]);

  const categoryChartData = useMemo(() => {
    if (!data) return [];
    return data.growth_tools.supply_by_category.map((item) => ({
      shortName: CATEGORY_SHORT_LABELS[item.category] ?? item.category,
      name: CATEGORY_LABELS[item.category] ?? item.category,
      active_jobs: item.active_jobs,
      apply_clicks: item.apply_clicks,
    }));
  }, [data]);

  const metricKeys: MetricKey[] = [
    'page_views',
    'searches',
    'job_opens',
    'apply_clicks',
    'new_jobs',
    'new_subscribers',
  ];

  const getKpi = (key: MetricKey): GrowthKpiValue | null => {
    if (!data) return null;
    const raw = data.kpis[METRIC_META[key].kpiKey];
    if (typeof raw === 'object' && raw !== null) return raw as GrowthKpiValue;
    return null;
  };

  return (
    <div className="flex flex-col gap-12" data-testid="admin-growth-section">
      {/* Header */}
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-col gap-1.5">
          <h1 className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)]">
            Growth &amp; Analytics
          </h1>
          <p className="text-[14.5px] text-[var(--ink-muted)] tabular-nums">
            {data
              ? `${formatShortDate(data.start_date)} – ${formatShortDate(data.end_date)} · Apply CTR ${data.kpis.apply_ctr_pct.toFixed(1)}% · Zero-result rate ${data.kpis.zero_result_rate_pct.toFixed(1)}%`
              : 'Loading first-party daily rollups and index growth…'}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div
            role="radiogroup"
            aria-label="Analytics timeframe"
            className="inline-flex items-center p-0.5 rounded-md border border-[var(--border)] bg-[var(--surface-subtle)]"
          >
            {WINDOW_OPTIONS.map((opt) => {
              const selected = days === opt;
              return (
                <button
                  key={opt}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  onClick={() => setDays(opt)}
                  className={`h-7 px-3 rounded-[4px] text-[12.5px] font-medium tabular-nums transition-colors cursor-pointer ${
                    selected
                      ? 'bg-[var(--surface)] text-[var(--ink)] shadow-[var(--shadow-sm)]'
                      : 'text-[var(--ink-muted)] hover:text-[var(--ink)]'
                  }`}
                >
                  {opt}d
                </button>
              );
            })}
          </div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={loading}
            onClick={() => void load(days)}
            className="h-8 text-[13px] cursor-pointer"
          >
            Refresh
          </Button>
          <a
            href={apiUrl('/api/admin/growth/subscribers.csv')}
            className="h-8 px-3 rounded-md inline-flex items-center text-[13px] font-medium border border-[var(--border)] bg-[var(--surface)] text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-colors whitespace-nowrap"
          >
            Export subscribers CSV
          </a>
        </div>
      </header>

      {error && (
        <div
          role="alert"
          className="rounded-lg border border-[var(--destructive)]/40 bg-[var(--surface-subtle)] px-5 py-4 text-[13.5px] text-[var(--destructive)]"
        >
          {error}
        </div>
      )}

      {/* Interactive Vercel-style KPI strip + AreaChart */}
      <section aria-label="Traffic and growth metrics" className="flex flex-col gap-6">
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 border-b border-[var(--border)]">
          {metricKeys.map((key) => {
            const selected = activeMetric === key;
            const kpi = getKpi(key);
            const delta = formatDelta(kpi?.delta_pct);
            return (
              <button
                key={key}
                type="button"
                onClick={() => setActiveMetric(key)}
                aria-pressed={selected}
                className={`text-left px-3 py-4 border-b-2 transition-colors cursor-pointer flex flex-col gap-1 ${
                  selected
                    ? 'border-[var(--accent)] bg-[var(--surface-subtle)]/50'
                    : 'border-transparent hover:bg-[var(--surface-hover)]/40'
                }`}
              >
                <span className="text-[12.5px] font-medium text-[var(--ink-subtle)]">
                  {METRIC_META[key].label}
                </span>
                <span className="text-[24px] font-semibold tracking-[-0.03em] leading-[1.1] tabular-nums text-[var(--ink)]">
                  {kpi ? kpi.current.toLocaleString() : '—'}
                </span>
                <span className={`text-[12px] tabular-nums ${delta.tone}`}>
                  {kpi ? `${delta.text} vs prev` : '—'}
                </span>
              </button>
            );
          })}
        </div>

        <ChartContainer config={AREA_CHART_CONFIG} className="h-[260px]">
          <AreaChart
            data={data?.timeseries ?? []}
            margin={{ top: 10, right: 12, left: 0, bottom: 0 }}
          >
            <defs>
              <linearGradient id="bpGrowthFill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="5%" stopColor="var(--chart-1)" stopOpacity={0.22} />
                <stop offset="95%" stopColor="var(--chart-1)" stopOpacity={0.01} />
              </linearGradient>
            </defs>
            <CartesianGrid vertical={false} strokeDasharray="3 3" />
            <XAxis
              dataKey="date"
              tickLine={false}
              axisLine={false}
              tickMargin={8}
              minTickGap={24}
              tickFormatter={formatShortDate}
            />
            <YAxis
              tickLine={false}
              axisLine={false}
              width={40}
              allowDecimals={false}
            />
            <ChartTooltip
              content={
                <ChartTooltipContent labelFormatter={formatShortDate} />
              }
            />
            <Area
              type="monotone"
              dataKey={activeMetric}
              stroke="var(--chart-1)"
              strokeWidth={2}
              fill="url(#bpGrowthFill)"
              isAnimationActive={false}
            />
          </AreaChart>
        </ChartContainer>
      </section>

      {/* Conversion Funnel + Category Supply vs. Clicks */}
      <section className="grid grid-cols-1 lg:grid-cols-2 gap-12 pt-4 border-t border-[var(--border)]">
        <div className="flex flex-col gap-4">
          <div className="flex items-baseline justify-between gap-2">
            <h2 className="text-[18px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              Conversion funnel
            </h2>
            <span className="text-[12.5px] text-[var(--ink-subtle)] tabular-nums">
              {days}-day window
            </span>
          </div>
          <div className="flex flex-col gap-3">
            {(data?.funnel ?? []).map((step, idx) => {
              const maxVal = Math.max(1, ...(data?.funnel ?? []).map((f) => f.count));
              const widthPct = step.count > 0 ? Math.max(3, Math.round((step.count / maxVal) * 100)) : 0;
              return (
                <div key={step.id} className="flex flex-col gap-1.5">
                  <div className="flex items-baseline justify-between gap-4 text-[13.5px]">
                    <span className="text-[var(--ink)] font-medium">{step.label}</span>
                    <div className="flex items-center gap-3 tabular-nums">
                      {idx > 0 && (
                        <span className="text-[12px] text-[var(--ink-subtle)]">
                          {step.conversion_pct.toFixed(1)}% step
                        </span>
                      )}
                      <span className="font-semibold text-[var(--ink)] min-w-[4ch] text-right">
                        {step.count.toLocaleString()}
                      </span>
                    </div>
                  </div>
                  <div className="h-1.5 w-full rounded-sm bg-[var(--surface-subtle)] overflow-hidden">
                    <div
                      className="h-full bg-[var(--chart-1)] transition-[width] duration-200 ease-out"
                      style={{ width: `${widthPct}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        <div className="flex flex-col gap-4">
          <div className="flex items-baseline justify-between gap-2">
            <h2 className="text-[18px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              Supply vs. apply clicks
            </h2>
            <span className="text-[12.5px] text-[var(--ink-subtle)]">By category</span>
          </div>
          <ChartContainer config={CATEGORY_CHART_CONFIG} className="h-[220px]">
            <BarChart data={categoryChartData} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
              <CartesianGrid vertical={false} strokeDasharray="3 3" />
              <XAxis
                dataKey="shortName"
                tickLine={false}
                axisLine={false}
                tickMargin={8}
                interval={0}
                tick={{ fontSize: 11 }}
              />
              <YAxis tickLine={false} axisLine={false} width={40} allowDecimals={false} />
              <ChartTooltip
                content={
                  <ChartTooltipContent
                    labelFormatter={(v) => SHORT_TO_FULL_CATEGORY[String(v ?? '')] ?? v}
                  />
                }
              />
              <Bar dataKey="active_jobs" fill="var(--chart-3)" radius={[3, 3, 0, 0]} isAnimationActive={false} />
              <Bar dataKey="apply_clicks" fill="var(--chart-1)" radius={[3, 3, 0, 0]} isAnimationActive={false} />
            </BarChart>
          </ChartContainer>
        </div>
      </section>

      {/* Dual Vercel-style Breakdown BarLists */}
      <section className="grid grid-cols-1 lg:grid-cols-2 gap-12 pt-4 border-t border-[var(--border)]">
        <div className="flex flex-col gap-3">
          <div className="flex items-center gap-5 border-b border-[var(--border)]">
            {(
              [
                ['routes', 'Pages'],
                ['referrers', 'Referrers'],
                ['visitor_countries', 'Visitor countries'],
              ] as Array<[TrafficBreakdownTab, string]>
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                onClick={() => setTrafficTab(id)}
                className={`pb-2.5 text-[13.5px] border-b-2 -mb-px transition-colors cursor-pointer ${
                  trafficTab === id
                    ? 'border-[var(--ink)] text-[var(--ink)] font-medium'
                    : 'border-transparent text-[var(--ink-subtle)] hover:text-[var(--ink)]'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          <BreakdownList
            rows={activeTrafficRows}
            emptyText="No public traffic recorded for this window yet. Events stream automatically in production."
          />
        </div>

        <div className="flex flex-col gap-3">
          <div className="flex items-center gap-5 border-b border-[var(--border)]">
            {(
              [
                ['applicant_countries', 'Applicant countries'],
                ['categories', 'Top categories'],
                ['providers', 'Top sources'],
              ] as Array<[DemandBreakdownTab, string]>
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                onClick={() => setDemandTab(id)}
                className={`pb-2.5 text-[13.5px] border-b-2 -mb-px transition-colors cursor-pointer ${
                  demandTab === id
                    ? 'border-[var(--ink)] text-[var(--ink)] font-medium'
                    : 'border-transparent text-[var(--ink-subtle)] hover:text-[var(--ink)]'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          <BreakdownList
            rows={activeDemandRows}
            mapCategories={demandTab === 'categories'}
            emptyText="No candidate interaction breakdown recorded for this window yet."
          />
        </div>
      </section>

      {/* Growth Tools: SEO Footprint + Alert Demand + Telemetry Status */}
      <section className="flex flex-col gap-8 pt-4 border-t border-[var(--border)]">
        <div className="flex flex-col gap-4">
          <h2 className="text-[18px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
            SEO indexable footprint
          </h2>
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-6">
            <div>
              <div className="text-[12.5px] text-[var(--ink-subtle)]">Leaf job pages</div>
              <div className="text-[24px] font-semibold tracking-[-0.03em] tabular-nums text-[var(--ink)] mt-1">
                {data ? data.growth_tools.seo_footprint.active_leaf_jobs.toLocaleString() : '—'}
              </div>
            </div>
            <div>
              <div className="text-[12.5px] text-[var(--ink-subtle)]">Company hubs</div>
              <div className="text-[24px] font-semibold tracking-[-0.03em] tabular-nums text-[var(--ink)] mt-1">
                {data ? data.growth_tools.seo_footprint.indexable_companies.toLocaleString() : '—'}
              </div>
            </div>
            <div>
              <div className="text-[12.5px] text-[var(--ink-subtle)]">Tracked boards</div>
              <div className="text-[24px] font-semibold tracking-[-0.03em] tabular-nums text-[var(--ink)] mt-1">
                {data ? data.growth_tools.seo_footprint.active_boards.toLocaleString() : '—'}
              </div>
            </div>
            <div>
              <div className="text-[12.5px] text-[var(--ink-subtle)]">Salary disclosed</div>
              <div className="text-[24px] font-semibold tracking-[-0.03em] tabular-nums text-[var(--ink)] mt-1">
                {data ? `${data.growth_tools.seo_footprint.salary_disclosed_pct.toFixed(1)}%` : '—'}
              </div>
            </div>
            <div>
              <div className="text-[12.5px] text-[var(--ink-subtle)]">Eligibility verified</div>
              <div className="text-[24px] font-semibold tracking-[-0.03em] tabular-nums text-[var(--ink)] mt-1">
                {data
                  ? `${data.growth_tools.seo_footprint.eligibility_verified_pct.toFixed(1)}%`
                  : '—'}
              </div>
            </div>
          </div>
        </div>

        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-[18px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              Top alert topics
            </h2>
            <span className="text-[13px] text-[var(--ink-muted)] tabular-nums">
              {data ? `${data.kpis.total_subscribers.toLocaleString()} total subscribers` : '—'}
            </span>
          </div>
          {data && data.growth_tools.top_alert_topics.length > 0 ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-10 gap-y-2">
              {data.growth_tools.top_alert_topics.map((item) => (
                <div
                  key={item.topic}
                  className="flex items-center justify-between gap-4 py-1.5 border-b border-[var(--border-subtle)] text-[13.5px]"
                >
                  <span className="text-[var(--ink)] truncate">{item.topic}</span>
                  <span className="tabular-nums text-[var(--ink-muted)] shrink-0">
                    {item.count.toLocaleString()}
                  </span>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-[13.5px] text-[var(--ink-subtle)]">
              No topic-specific alert subscriptions yet. Use Export subscribers CSV above to download all opted-in records.
            </p>
          )}
        </div>

        <p className="text-[12.5px] text-[var(--ink-subtle)] tabular-nums">
          First-party rollups active (zero cookies, no stored IPs, no raw search text) · Vercel Web Analytics enabled on public routes ·{' '}
          {data
            ? `${data.growth_tools.telemetry_status.rollup_rows.toLocaleString()} rollup rows · ${data.growth_tools.telemetry_status.retention_days}d retention`
            : '365d retention'}
        </p>
      </section>
    </div>
  );
};
