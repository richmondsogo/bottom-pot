import React, { useMemo, useState } from 'react';
import { matchesTokenQuery } from '../../lib/filter';
import { formatRelativeTs, type AuditEntry, type FxRateRow, type RuntimeConfig } from './adminTypes';
import { Button } from '../ui/button';
import { Input } from '../ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '../ui/select';
import { Switch } from '../ui/switch';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '../ui/table';
import { Tabs, TabsList, TabsTrigger } from '../ui/tabs';

interface AdminControlsSectionProps {
  config: RuntimeConfig | null;
  fxRates: FxRateRow[];
  busyKey: string | null;
  onPatchConfig: (patch: Partial<RuntimeConfig>) => Promise<void>;
  onPushIndex: (url: string, action: 'URL_UPDATED' | 'URL_DELETED') => Promise<void>;
  onSyncFx: () => Promise<void>;
}

const TOGGLE_CONTROLS: Array<{
  key: keyof RuntimeConfig;
  title: string;
  hint: string;
}> = [
  {
    key: 'enforce_hard_publish_gate',
    title: 'Hard publish gate',
    hint: 'Serve verified published jobs only',
  },
  {
    key: 'gemini_free_tier_mode',
    title: 'Gemini Free Tier mode',
    hint: '8.5 RPM pacing with 3.5 to 3.1 fallback',
  },
  {
    key: 'simplify_jobs_enabled',
    title: 'SimplifyJobs feed',
    hint: 'Fast Lane internships and new grad roles',
  },
  {
    key: 'stapply_parquet_enabled',
    title: 'Stapply parquet cohort',
    hint: 'Bulk Lane international roles',
  },
  {
    key: 'universal_feeds_enabled',
    title: 'Universal RSS & Sitemap feeds',
    hint: 'Config-driven regional feeds',
  },
  {
    key: 'block_ai_training_crawlers',
    title: 'Block AI training crawlers',
    hint: 'Disallow GPTBot and CCBot in robots.txt',
  },
];

const SERPER_LABELS: Record<'fallback' | 'live' | 'cache_only', string> = {
  fallback: 'Fallback (monitored index first)',
  live: 'Live (always query Serper)',
  cache_only: 'Cache only ($0 Serper)',
};

const RELEVANCE_LABELS: Record<'filter' | 'off', string> = {
  filter: 'Filter (strict relevance)',
  off: 'Off (unfiltered)',
};

export const AdminControlsSection: React.FC<AdminControlsSectionProps> = ({
  config,
  fxRates,
  busyKey,
  onPatchConfig,
  onPushIndex,
  onSyncFx,
}) => {
  const [modelInput, setModelInput] = useState(config?.gemini_model ?? 'gemini-3.5-flash-lite');
  const [fallbackInput, setFallbackInput] = useState(
    config?.gemini_fallback_models ?? 'gemini-3.1-flash-lite'
  );
  const [serperMode, setSerperMode] = useState<'fallback' | 'live' | 'cache_only'>(
    config?.serper_mode ?? 'fallback'
  );
  const [relevanceMode, setRelevanceMode] = useState<'filter' | 'off'>(
    config?.relevance_mode ?? 'filter'
  );
  const [maxBoardsInput, setMaxBoardsInput] = useState(
    String(config?.auto_discovery_max_boards ?? 1500)
  );
  const [maxDbPctInput, setMaxDbPctInput] = useState(
    String(config?.auto_discovery_max_db_usage_pct ?? 50)
  );
  const [perBoardCapInput, setPerBoardCapInput] = useState(
    String(config?.per_board_max_active_jobs ?? 350)
  );
  const [indexUrl, setIndexUrl] = useState('');
  const [indexAction, setIndexAction] = useState<'URL_UPDATED' | 'URL_DELETED'>('URL_UPDATED');

  const handleSaveModels = async (e: React.FormEvent) => {
    e.preventDefault();
    const parsedMaxBoards = Number(maxBoardsInput);
    const parsedMaxDbPct = Number(maxDbPctInput);
    const parsedPerBoard = Number(perBoardCapInput);
    await onPatchConfig({
      gemini_model: modelInput.trim(),
      gemini_fallback_models: fallbackInput.trim(),
      serper_mode: serperMode,
      relevance_mode: relevanceMode,
      ...(Number.isFinite(parsedMaxBoards) && parsedMaxBoards >= 10
        ? { auto_discovery_max_boards: Math.round(parsedMaxBoards) }
        : {}),
      ...(Number.isFinite(parsedMaxDbPct) && parsedMaxDbPct >= 10 && parsedMaxDbPct <= 90
        ? { auto_discovery_max_db_usage_pct: parsedMaxDbPct }
        : {}),
      ...(Number.isFinite(parsedPerBoard) && parsedPerBoard >= 10
        ? { per_board_max_active_jobs: Math.round(parsedPerBoard) }
        : {}),
    });
  };

  const handleSubmitIndex = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!indexUrl.trim()) return;
    await onPushIndex(indexUrl.trim(), indexAction);
    setIndexUrl('');
  };

  return (
    <div className="flex flex-col gap-14">
      <h1 className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)]">
        Runtime Controls
      </h1>

      {/* Feature Flags */}
      <section className="flex flex-col gap-4">
        <h2 className="text-[18px] sm:text-[20px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
          Feature flags
        </h2>
        <div className="flex flex-col gap-0.5">
          {TOGGLE_CONTROLS.map((ctrl) => {
            const checked = Boolean(config?.[ctrl.key]);
            return (
              <div
                key={ctrl.key}
                className="-mx-3 px-3 py-3 rounded-lg hover:bg-[var(--surface-hover)]/55 transition-colors flex items-center justify-between gap-8"
              >
                <div className="flex flex-col gap-0.5 min-w-0">
                  <span className="text-[14.5px] font-medium text-[var(--ink)]">{ctrl.title}</span>
                  <span className="text-[13px] text-[var(--ink-muted)]">{ctrl.hint}</span>
                </div>
                <Switch
                  aria-label={ctrl.title}
                  checked={checked}
                  disabled={!config || busyKey === `cfg:${ctrl.key}`}
                  onCheckedChange={(nextChecked) =>
                    void onPatchConfig({ [ctrl.key]: nextChecked } as Partial<RuntimeConfig>)
                  }
                  className="cursor-pointer"
                />
              </div>
            );
          })}
        </div>
      </section>

      {/* Model & Discovery Routing */}
      <section className="flex flex-col gap-4">
        <h2 className="text-[18px] sm:text-[20px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
          Model &amp; search routing
        </h2>
        <form
          onSubmit={(e) => void handleSaveModels(e)}
          className="grid grid-cols-1 sm:grid-cols-2 gap-5"
        >
          <label className="flex flex-col gap-1.5 text-[13.5px]">
            <span className="font-medium text-[var(--ink)]">Primary Gemini model</span>
            <Input
              type="text"
              value={modelInput}
              onChange={(e) => setModelInput(e.target.value)}
              className="h-10"
            />
          </label>
          <label className="flex flex-col gap-1.5 text-[13.5px]">
            <span className="font-medium text-[var(--ink)]">Fallback models</span>
            <Input
              type="text"
              value={fallbackInput}
              onChange={(e) => setFallbackInput(e.target.value)}
              className="h-10"
            />
          </label>
          <div className="flex flex-col gap-1.5 text-[13.5px]">
            <span className="font-medium text-[var(--ink)]">Serper discovery mode</span>
            <Select
              value={serperMode}
              onValueChange={(val) => {
                if (val) setSerperMode(val as 'fallback' | 'live' | 'cache_only');
              }}
            >
              <SelectTrigger aria-label="Serper discovery mode" className="h-10 w-full">
                <SelectValue>{SERPER_LABELS[serperMode]}</SelectValue>
              </SelectTrigger>
              <SelectContent align="start">
                <SelectItem value="fallback">Fallback (monitored index first)</SelectItem>
                <SelectItem value="live">Live (always query Serper)</SelectItem>
                <SelectItem value="cache_only">Cache only ($0 Serper)</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="flex flex-col gap-1.5 text-[13.5px]">
            <span className="font-medium text-[var(--ink)]">Title relevance filter</span>
            <Select
              value={relevanceMode}
              onValueChange={(val) => {
                if (val) setRelevanceMode(val as 'filter' | 'off');
              }}
            >
              <SelectTrigger aria-label="Title relevance filter" className="h-10 w-full">
                <SelectValue>{RELEVANCE_LABELS[relevanceMode]}</SelectValue>
              </SelectTrigger>
              <SelectContent align="start">
                <SelectItem value="filter">Filter (strict relevance)</SelectItem>
                <SelectItem value="off">Off (unfiltered)</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <label className="flex flex-col gap-1.5 text-[13.5px]">
            <span className="font-medium text-[var(--ink)]">Auto-discovery board cap</span>
            <Input
              type="number"
              min={10}
              max={5000}
              value={maxBoardsInput}
              onChange={(e) => setMaxBoardsInput(e.target.value)}
              className="h-10 tabular-nums"
            />
          </label>
          <label className="flex flex-col gap-1.5 text-[13.5px]">
            <span className="font-medium text-[var(--ink)]">Auto-discovery DB usage cap (%)</span>
            <Input
              type="number"
              min={10}
              max={90}
              step={1}
              value={maxDbPctInput}
              onChange={(e) => setMaxDbPctInput(e.target.value)}
              className="h-10 tabular-nums"
            />
          </label>
          <label className="flex flex-col gap-1.5 text-[13.5px]">
            <span className="font-medium text-[var(--ink)]">Max active jobs per board</span>
            <Input
              type="number"
              min={10}
              max={2000}
              value={perBoardCapInput}
              onChange={(e) => setPerBoardCapInput(e.target.value)}
              className="h-10 tabular-nums"
            />
          </label>
          <div className="sm:col-span-2 pt-1">
            <Button
              type="submit"
              size="lg"
              disabled={busyKey === 'cfg:save'}
              className="pressable rounded-md px-5 bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] font-semibold cursor-pointer"
            >
              {busyKey === 'cfg:save' ? 'Saving…' : 'Save routing changes'}
            </Button>
          </div>
        </form>
      </section>

      {/* Push Indexing Ping */}
      <section className="flex flex-col gap-4">
        <h2 className="text-[18px] sm:text-[20px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
          Push indexing ping
        </h2>
        <form onSubmit={(e) => void handleSubmitIndex(e)} className="flex flex-wrap items-center gap-2.5">
          <Input
            type="url"
            required
            placeholder="https://bottom-pot-puce.vercel.app/jobs/…"
            value={indexUrl}
            onChange={(e) => setIndexUrl(e.target.value)}
            className="h-10 flex-1 min-w-[260px]"
          />
          <Select
            value={indexAction}
            onValueChange={(val) => {
              if (val) setIndexAction(val as 'URL_UPDATED' | 'URL_DELETED');
            }}
          >
            <SelectTrigger aria-label="Indexing action" className="h-10 min-w-[150px]">
              <SelectValue>{indexAction}</SelectValue>
            </SelectTrigger>
            <SelectContent align="start">
              <SelectItem value="URL_UPDATED">URL_UPDATED</SelectItem>
              <SelectItem value="URL_DELETED">URL_DELETED</SelectItem>
            </SelectContent>
          </Select>
          <Button
            type="submit"
            variant="outline"
            size="lg"
            disabled={busyKey === 'push-index'}
            className="pressable rounded-md px-5 cursor-pointer"
          >
            {busyKey === 'push-index' ? 'Sending…' : 'Notify Google & IndexNow'}
          </Button>
        </form>
      </section>

      {/* Connected Credentials */}
      <section className="flex flex-col gap-4">
        <h2 className="text-[18px] sm:text-[20px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
          Connected credentials
        </h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-12 gap-y-1.5">
          {[
            ['Gemini API Key', config?.gemini_configured],
            ['Google Indexing API', config?.google_indexing_configured],
            ['IndexNow Key', config?.indexnow_configured],
            ['Discord Health Webhook', config?.discord_configured],
            ['Telegram Health Bot', config?.telegram_configured],
          ].map(([label, ok]) => (
            <div key={String(label)} className="py-2 flex items-center justify-between gap-4">
              <span className="text-[14.5px] text-[var(--ink)]">{label}</span>
              <span
                className={`text-[13.5px] font-medium ${
                  ok ? 'text-[var(--neon-text)]' : 'text-[var(--ink-subtle)]'
                }`}
              >
                {ok ? 'Configured' : 'Not configured'}
              </span>
            </div>
          ))}
        </div>
      </section>

      {/* FX Rates */}
      <section className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <h2 className="text-[18px] sm:text-[20px] font-semibold tracking-[-0.02em] text-[var(--ink)] tabular-nums">
            Exchange rates ({fxRates.length})
          </h2>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busyKey === '/api/admin/actions/sync-fx'}
            onClick={() => void onSyncFx()}
            className="cursor-pointer"
          >
            Sync FX now
          </Button>
        </div>

        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>Currency</TableHead>
              <TableHead>USD per 1 unit</TableHead>
              <TableHead>Source</TableHead>
              <TableHead className="text-right">Updated</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {fxRates.length === 0 ? (
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={4} className="py-8 text-[14.5px] text-[var(--ink-muted)]">
                  No exchange rates synced yet.
                </TableCell>
              </TableRow>
            ) : (
              fxRates.slice(0, 24).map((fx) => (
                <TableRow key={fx.currency}>
                  <TableCell className="text-[14px] font-medium text-[var(--ink)]">
                    {fx.currency}
                  </TableCell>
                  <TableCell className="text-[14px] tabular-nums text-[var(--ink-muted)]">
                    {fx.usd_per_unit.toFixed(6)}
                  </TableCell>
                  <TableCell className="text-[13.5px] text-[var(--ink-subtle)]">{fx.source}</TableCell>
                  <TableCell className="text-right text-[13.5px] tabular-nums text-[var(--ink-subtle)]">
                    {formatRelativeTs(fx.updated_at)}
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </section>
    </div>
  );
};

interface AdminAuditSectionProps {
  entries: AuditEntry[];
  searchInputRef?: React.RefObject<HTMLInputElement | null>;
}

type AuditCategory = 'all' | 'boards' | 'jobs' | 'companies' | 'controls' | 'pipeline';

function classifyAuditEntry(action: string): Exclude<AuditCategory, 'all'> {
  const a = action.toLowerCase();
  if (a.startsWith('board_')) return 'boards';
  if (a.startsWith('job_') || a.startsWith('report_')) return 'jobs';
  if (a.includes('compan')) return 'companies';
  if (a.includes('config') || a.includes('push_index') || a.includes('cache')) return 'controls';
  return 'pipeline';
}

export const AdminAuditSection: React.FC<AdminAuditSectionProps> = ({ entries, searchInputRef }) => {
  const [category, setCategory] = useState<AuditCategory>('all');
  const [query, setQuery] = useState('');

  const filtered = useMemo(() => {
    return entries.filter((entry) => {
      if (category !== 'all' && classifyAuditEntry(entry.action) !== category) return false;
      return matchesTokenQuery([entry.action, entry.target, entry.summary], query);
    });
  }, [entries, category, query]);

  return (
    <div className="flex flex-col gap-10">
      <h1 className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)]">
        Audit Log
      </h1>

      <div className="flex flex-col gap-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <Tabs value={category} onValueChange={(val) => setCategory(val as AuditCategory)}>
            <TabsList variant="line" aria-label="Filter audit log" className="gap-5 p-0">
              {(['all', 'boards', 'jobs', 'companies', 'controls', 'pipeline'] as const).map((tab) => (
                <TabsTrigger key={tab} value={tab} className="px-0.5 capitalize cursor-pointer">
                  {tab}
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>

          <Input
            ref={searchInputRef}
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter actions or targets"
            aria-label="Filter audit log"
            className="h-9 max-md:h-11 w-60"
          />
        </div>

        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>When</TableHead>
              <TableHead>Action</TableHead>
              <TableHead>Target</TableHead>
              <TableHead>Details</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {filtered.length === 0 ? (
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={4} className="py-12 text-[14.5px] text-[var(--ink-muted)]">
                  No matching audit entries.
                </TableCell>
              </TableRow>
            ) : (
              filtered.map((entry) => (
                <TableRow key={entry.id}>
                  <TableCell className="text-[13.5px] tabular-nums text-[var(--ink-subtle)]">
                    {formatRelativeTs(entry.created_at)}
                  </TableCell>
                  <TableCell className="text-[14px] font-medium text-[var(--ink)]">
                    {entry.action}
                  </TableCell>
                  <TableCell className="text-[13.5px] text-[var(--ink-muted)] max-w-[220px] truncate">
                    {entry.target}
                  </TableCell>
                  <TableCell className="text-[14px] text-[var(--ink-muted)] whitespace-normal">
                    {entry.summary}
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </div>
    </div>
  );
};
