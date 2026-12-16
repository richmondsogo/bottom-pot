import React, { useMemo, useState } from 'react';
import { matchesTokenQuery } from '../../lib/filter';
import { formatRelativeTs, type AuditEntry, type FxRateRow, type RuntimeConfig } from './adminTypes';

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
  description: string;
}> = [
  {
    key: 'enforce_hard_publish_gate',
    title: 'Hard publish gate',
    description:
      'Only serve verified, published listings with full descriptions and real employer names in public search.',
  },
  {
    key: 'gemini_free_tier_mode',
    title: 'Gemini Free Tier mode',
    description:
      'Space requests at ~8.5 RPM with automatic 3.5 to 3.1 Flash-Lite fallback instead of enforcing the paid $8/mo budget lock.',
  },
  {
    key: 'jobberman_enabled',
    title: 'Jobberman scraper',
    description: 'Include Jobberman listings during Nigerian job board discovery.',
  },
  {
    key: 'simplify_jobs_enabled',
    title: 'SimplifyJobs feed',
    description: 'Ingest active internships and new-grad roles from SimplifyJobs into the Fast Lane.',
  },
  {
    key: 'stapply_parquet_enabled',
    title: 'Stapply parquet cohort',
    description: 'Filter fresh international cohorts from Stapply into deduplicated Bulk Lane batches.',
  },
  {
    key: 'universal_feeds_enabled',
    title: 'Universal RSS and Sitemap feeds',
    description: 'Run config-driven regional RSS and Sitemap JSON-LD connectors during scheduled syncs.',
  },
  {
    key: 'block_ai_training_crawlers',
    title: 'Block AI training crawlers',
    description:
      'Disallow GPTBot and CCBot in robots.txt while keeping AI search bots (OAI-SearchBot, PerplexityBot, Claude) allowed.',
  },
];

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
  const [indexUrl, setIndexUrl] = useState('');
  const [indexAction, setIndexAction] = useState<'URL_UPDATED' | 'URL_DELETED'>('URL_UPDATED');

  const handleSaveModels = async (e: React.FormEvent) => {
    e.preventDefault();
    await onPatchConfig({
      gemini_model: modelInput.trim(),
      gemini_fallback_models: fallbackInput.trim(),
      serper_mode: serperMode,
      relevance_mode: relevanceMode,
    });
  };

  const handleSubmitIndex = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!indexUrl.trim()) return;
    await onPushIndex(indexUrl.trim(), indexAction);
    setIndexUrl('');
  };

  return (
    <div className="flex flex-col gap-16">
      <header className="flex flex-col gap-2.5">
        <h1 className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)] [text-wrap:balance]">
          Runtime Controls
        </h1>
        <p className="text-[15.5px] text-[var(--ink-muted)] leading-[1.6] max-w-[60ch] [text-wrap:pretty]">
          Live feature toggles, model routing, search indexing pings, connected credentials, and exchange rates.
        </p>
      </header>

      {/* Open Feature Flags (Zero divider cage) */}
      <section className="flex flex-col gap-5">
        <h2 className="text-[18px] sm:text-[20px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
          Feature flags
        </h2>
        <div className="flex flex-col gap-1">
          {TOGGLE_CONTROLS.map((ctrl) => {
            const checked = Boolean(config?.[ctrl.key]);
            return (
              <div
                key={ctrl.key}
                className="-mx-3 px-3 py-3.5 rounded-lg hover:bg-[var(--surface-hover)]/55 transition-colors flex items-center justify-between gap-8"
              >
                <div className="flex flex-col gap-1">
                  <span className="text-[15px] font-medium tracking-[-0.012em] text-[var(--ink)]">
                    {ctrl.title}
                  </span>
                  <span className="text-[13.5px] text-[var(--ink-muted)] leading-relaxed max-w-[62ch]">
                    {ctrl.description}
                  </span>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={checked}
                  disabled={!config || busyKey === `cfg:${ctrl.key}`}
                  onClick={() =>
                    void onPatchConfig({ [ctrl.key]: !checked } as Partial<RuntimeConfig>)
                  }
                  className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors duration-140 cursor-pointer disabled:opacity-50 ${
                    checked ? 'bg-[var(--neon)]' : 'bg-[var(--border-strong)]'
                  }`}
                >
                  <span
                    className={`inline-block size-4 rounded-full transition-transform duration-140 ${
                      checked
                        ? 'translate-x-6 bg-[var(--neon-ink)]'
                        : 'translate-x-1 bg-[var(--bg)]'
                    }`}
                  />
                </button>
              </div>
            );
          })}
        </div>
      </section>

      {/* Model & Discovery Routing */}
      <section className="flex flex-col gap-5">
        <h2 className="text-[18px] sm:text-[20px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
          Model &amp; search routing
        </h2>
        <form
          onSubmit={(e) => void handleSaveModels(e)}
          className="grid grid-cols-1 sm:grid-cols-2 gap-6"
        >
          <label className="flex flex-col gap-2 text-[13.5px] text-[var(--ink-muted)]">
            <span className="font-medium text-[var(--ink)]">Primary Gemini model</span>
            <input
              type="text"
              value={modelInput}
              onChange={(e) => setModelInput(e.target.value)}
              className="h-10 px-3.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] font-mono text-[13.5px] text-[var(--ink)] focus:outline-none focus:border-[var(--border-strong)]"
            />
          </label>
          <label className="flex flex-col gap-2 text-[13.5px] text-[var(--ink-muted)]">
            <span className="font-medium text-[var(--ink)]">Fallback models (comma-separated)</span>
            <input
              type="text"
              value={fallbackInput}
              onChange={(e) => setFallbackInput(e.target.value)}
              className="h-10 px-3.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] font-mono text-[13.5px] text-[var(--ink)] focus:outline-none focus:border-[var(--border-strong)]"
            />
          </label>
          <label className="flex flex-col gap-2 text-[13.5px] text-[var(--ink-muted)]">
            <span className="font-medium text-[var(--ink)]">Serper discovery mode</span>
            <select
              value={serperMode}
              onChange={(e) => setSerperMode(e.target.value as 'fallback' | 'live' | 'cache_only')}
              className="h-10 px-3.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)] focus:outline-none focus:border-[var(--border-strong)]"
            >
              <option value="fallback">Fallback (monitored index first)</option>
              <option value="live">Live (always query Serper)</option>
              <option value="cache_only">Cache only ($0 Serper)</option>
            </select>
          </label>
          <label className="flex flex-col gap-2 text-[13.5px] text-[var(--ink-muted)]">
            <span className="font-medium text-[var(--ink)]">Title relevance filter</span>
            <select
              value={relevanceMode}
              onChange={(e) => setRelevanceMode(e.target.value as 'filter' | 'off')}
              className="h-10 px-3.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)] focus:outline-none focus:border-[var(--border-strong)]"
            >
              <option value="filter">Filter (strict relevance)</option>
              <option value="off">Off (unfiltered)</option>
            </select>
          </label>
          <div className="sm:col-span-2 pt-1">
            <button
              type="submit"
              disabled={busyKey === 'cfg:save'}
              className="h-10 px-5 rounded-full bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] text-[13.5px] font-semibold transition-[background-color,transform] duration-140 active:scale-[0.97] cursor-pointer disabled:opacity-50"
            >
              {busyKey === 'cfg:save' ? 'Saving…' : 'Save routing changes'}
            </button>
          </div>
        </form>
      </section>

      {/* Push Indexing Ping Tool */}
      <section className="flex flex-col gap-4">
        <div className="flex flex-col gap-1">
          <h2 className="text-[18px] sm:text-[20px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
            Push indexing ping
          </h2>
          <p className="text-[14.5px] text-[var(--ink-muted)] leading-relaxed max-w-[58ch]">
            Notify Google Indexing API and IndexNow immediately when a canonical job page changes.
          </p>
        </div>
        <form onSubmit={(e) => void handleSubmitIndex(e)} className="flex flex-wrap items-center gap-3">
          <input
            type="url"
            required
            placeholder="https://bottom-pot-puce.vercel.app/jobs/…"
            value={indexUrl}
            onChange={(e) => setIndexUrl(e.target.value)}
            className="h-10 px-3.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)] flex-1 min-w-[260px] focus:outline-none focus:border-[var(--border-strong)]"
          />
          <select
            value={indexAction}
            onChange={(e) => setIndexAction(e.target.value as 'URL_UPDATED' | 'URL_DELETED')}
            className="h-10 px-3.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] font-mono text-[13px] text-[var(--ink)]"
          >
            <option value="URL_UPDATED">URL_UPDATED</option>
            <option value="URL_DELETED">URL_DELETED</option>
          </select>
          <button
            type="submit"
            disabled={busyKey === 'push-index'}
            className="h-10 px-5 rounded-full border border-[var(--border-strong)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-[13.5px] font-medium text-[var(--ink)] transition-[background-color,transform] duration-140 active:scale-[0.97] cursor-pointer disabled:opacity-50"
          >
            {busyKey === 'push-index' ? 'Sending…' : 'Notify Google & IndexNow'}
          </button>
        </form>
      </section>

      {/* Open Integration Readiness Matrix */}
      <section className="flex flex-col gap-4">
        <h2 className="text-[18px] sm:text-[20px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
          Connected credentials
        </h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-12 gap-y-2">
          {[
            ['Gemini API Key', config?.gemini_configured],
            ['Google Indexing API', config?.google_indexing_configured],
            ['IndexNow Key', config?.indexnow_configured],
            ['Discord Health Webhook', config?.discord_configured],
            ['Telegram Health Bot', config?.telegram_configured],
          ].map(([label, ok]) => (
            <div key={String(label)} className="py-2.5 flex items-center justify-between gap-4">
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

      {/* FX Rates Table (Single header rule, zero body lines) */}
      <section className="flex flex-col gap-4">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <h2 className="text-[18px] sm:text-[20px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
            Exchange rates ({fxRates.length})
          </h2>
          <button
            type="button"
            disabled={busyKey === '/api/admin/actions/sync-fx'}
            onClick={() => void onSyncFx()}
            className="text-[13.5px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer"
          >
            Sync FX now
          </button>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-[var(--border)] text-[12.5px] text-[var(--ink-subtle)]">
                <th className="py-3 pr-6 font-medium">Currency</th>
                <th className="py-3 pr-6 font-medium">USD per 1 unit</th>
                <th className="py-3 pr-6 font-medium">Source</th>
                <th className="py-3 text-right font-medium">Updated</th>
              </tr>
            </thead>
            <tbody>
              {fxRates.length === 0 ? (
                <tr>
                  <td colSpan={4} className="py-8 text-[14.5px] text-[var(--ink-muted)]">
                    No exchange rates synced yet. Click &ldquo;Sync FX now&rdquo; to load free daily rates.
                  </td>
                </tr>
              ) : (
                fxRates.slice(0, 24).map((fx) => (
                  <tr key={fx.currency} className="hover:bg-[var(--surface-hover)]/60 transition-colors">
                    <td className="py-3 pr-6 font-mono text-[13.5px] font-medium text-[var(--ink)]">
                      {fx.currency}
                    </td>
                    <td className="py-3 pr-6 font-mono text-[13.5px] tabular-nums text-[var(--ink-muted)]">
                      {fx.usd_per_unit.toFixed(6)}
                    </td>
                    <td className="py-3 pr-6 text-[13.5px] text-[var(--ink-subtle)]">{fx.source}</td>
                    <td className="py-3 text-right font-mono text-[13px] text-[var(--ink-subtle)]">
                      {formatRelativeTs(fx.updated_at)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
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
      <header className="flex flex-col gap-2.5">
        <h1 className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)] [text-wrap:balance]">
          Audit Log
        </h1>
        <p className="text-[15.5px] text-[var(--ink-muted)] leading-[1.6] max-w-[60ch] [text-wrap:pretty]">
          Chronological record of admin actions, employer takedowns, configuration updates, and pipeline runs.
        </p>
      </header>

      <div className="flex flex-col gap-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-6 overflow-x-auto" role="tablist" aria-label="Filter audit log">
            {(['all', 'boards', 'jobs', 'companies', 'controls', 'pipeline'] as const).map((tab) => (
              <button
                key={tab}
                type="button"
                role="tab"
                aria-selected={category === tab}
                onClick={() => setCategory(tab)}
                className={`pb-2 text-[14px] capitalize border-b-2 transition-colors cursor-pointer whitespace-nowrap ${
                  category === tab
                    ? 'border-[var(--ink)] text-[var(--ink)] font-semibold'
                    : 'border-transparent text-[var(--ink-subtle)] hover:text-[var(--ink)] font-normal'
                }`}
              >
                {tab}
              </button>
            ))}
          </div>

          <input
            ref={searchInputRef}
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter actions or targets…"
            aria-label="Filter audit log"
            className="h-9 max-md:h-11 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)] w-60 focus:outline-none focus:border-[var(--border-strong)]"
          />
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-[var(--border)] text-[12.5px] text-[var(--ink-subtle)]">
                <th className="py-3 pr-6 font-medium">When</th>
                <th className="py-3 pr-6 font-medium">Action</th>
                <th className="py-3 pr-6 font-medium">Target</th>
                <th className="py-3 font-medium">Details</th>
              </tr>
            </thead>
            <tbody>
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan={4} className="py-12 text-[14.5px] text-[var(--ink-muted)]">
                    No matching audit entries.
                  </td>
                </tr>
              ) : (
                filtered.map((entry) => (
                  <tr key={entry.id} className="hover:bg-[var(--surface-hover)]/60 transition-colors">
                    <td className="py-3.5 pr-6 font-mono text-[13px] text-[var(--ink-subtle)] whitespace-nowrap">
                      {formatRelativeTs(entry.created_at)}
                    </td>
                    <td className="py-3.5 pr-6 font-mono text-[13.5px] text-[var(--ink)] whitespace-nowrap">
                      {entry.action}
                    </td>
                    <td className="py-3.5 pr-6 font-mono text-[13px] text-[var(--ink-muted)] max-w-[220px] truncate">
                      {entry.target}
                    </td>
                    <td className="py-3.5 text-[14px] text-[var(--ink-muted)] leading-relaxed">
                      {entry.summary}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
