import React, { useState } from 'react';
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
    description: 'Only serve verified, published listings with full descriptions and real employer names in public search.',
  },
  {
    key: 'gemini_free_tier_mode',
    title: 'Gemini Free Tier mode',
    description: 'Space requests at ~8.5 RPM with automatic 3.5 to 3.1 Flash-Lite fallback instead of enforcing the paid $8/mo ledger lock.',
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
    description: 'Disallow GPTBot and CCBot in robots.txt while keeping AI search bots (OAI-SearchBot, PerplexityBot, Claude) allowed.',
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
  const [fallbackInput, setFallbackInput] = useState(config?.gemini_fallback_models ?? 'gemini-3.1-flash-lite');
  const [serperMode, setSerperMode] = useState<'fallback' | 'live' | 'cache_only'>(config?.serper_mode ?? 'fallback');
  const [relevanceMode, setRelevanceMode] = useState<'filter' | 'off'>(config?.relevance_mode ?? 'filter');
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
    <div className="flex flex-col gap-12">
      <div>
        <h1 className="text-[22px] font-semibold tracking-[-0.025em] text-[var(--ink)]">
          Runtime Controls
        </h1>
        <p className="text-sm text-[var(--ink-muted)] mt-1">
          Live feature toggles, model routing, search indexing pings, and exchange rates.
        </p>
      </div>

      {/* Feature Flags Hairline List */}
      <section className="flex flex-col gap-3">
        <h2 className="text-sm font-semibold text-[var(--ink)]">Feature flags</h2>
        <div className="border-t border-[var(--border)] divide-y divide-[var(--border)]">
          {TOGGLE_CONTROLS.map((ctrl) => {
            const checked = Boolean(config?.[ctrl.key]);
            return (
              <div
                key={ctrl.key}
                className="py-4 flex items-center justify-between gap-6"
              >
                <div className="flex flex-col gap-0.5">
                  <span className="text-sm font-medium text-[var(--ink)]">{ctrl.title}</span>
                  <span className="text-xs text-[var(--ink-muted)] leading-relaxed max-w-[60ch]">
                    {ctrl.description}
                  </span>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={checked}
                  disabled={!config || busyKey === `cfg:${ctrl.key}`}
                  onClick={() => void onPatchConfig({ [ctrl.key]: !checked } as Partial<RuntimeConfig>)}
                  className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors duration-140 cursor-pointer disabled:opacity-50 ${
                    checked ? 'bg-[var(--ink)]' : 'bg-[var(--border-strong)]'
                  }`}
                >
                  <span
                    className={`inline-block size-4 rounded-full bg-[var(--bg)] transition-transform duration-140 ${
                      checked ? 'translate-x-6' : 'translate-x-1'
                    }`}
                  />
                </button>
              </div>
            );
          })}
        </div>
      </section>

      {/* Model & Discovery Routing */}
      <section className="flex flex-col gap-4">
        <h2 className="text-sm font-semibold text-[var(--ink)]">Model &amp; search routing</h2>
        <form
          onSubmit={(e) => void handleSaveModels(e)}
          className="grid grid-cols-1 sm:grid-cols-2 gap-4 pt-2 border-t border-[var(--border)]"
        >
          <label className="flex flex-col gap-1.5 text-xs text-[var(--ink-muted)]">
            <span>Primary Gemini model</span>
            <input
              type="text"
              value={modelInput}
              onChange={(e) => setModelInput(e.target.value)}
              className="h-9 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] font-mono text-xs text-[var(--ink)]"
            />
          </label>
          <label className="flex flex-col gap-1.5 text-xs text-[var(--ink-muted)]">
            <span>Fallback models (comma-separated)</span>
            <input
              type="text"
              value={fallbackInput}
              onChange={(e) => setFallbackInput(e.target.value)}
              className="h-9 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] font-mono text-xs text-[var(--ink)]"
            />
          </label>
          <label className="flex flex-col gap-1.5 text-xs text-[var(--ink-muted)]">
            <span>Serper discovery mode</span>
            <select
              value={serperMode}
              onChange={(e) => setSerperMode(e.target.value as 'fallback' | 'live' | 'cache_only')}
              className="h-9 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] text-xs text-[var(--ink)]"
            >
              <option value="fallback">fallback (monitored store first)</option>
              <option value="live">live (always query Serper)</option>
              <option value="cache_only">cache_only ($0 Serper)</option>
            </select>
          </label>
          <label className="flex flex-col gap-1.5 text-xs text-[var(--ink-muted)]">
            <span>Title relevance filter</span>
            <select
              value={relevanceMode}
              onChange={(e) => setRelevanceMode(e.target.value as 'filter' | 'off')}
              className="h-9 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] text-xs text-[var(--ink)]"
            >
              <option value="filter">filter (strict relevance)</option>
              <option value="off">off (unfiltered)</option>
            </select>
          </label>
          <div className="sm:col-span-2 pt-1">
            <button
              type="submit"
              disabled={busyKey === 'cfg:save'}
              className="h-9 px-4 rounded-[var(--radius-md)] bg-[var(--ink)] text-[var(--bg)] text-xs font-medium hover:opacity-90 active:scale-[0.98] cursor-pointer disabled:opacity-50"
            >
              {busyKey === 'cfg:save' ? 'Saving...' : 'Save routing changes'}
            </button>
          </div>
        </form>
      </section>

      {/* Push Indexing Ping Tool */}
      <section className="flex flex-col gap-3">
        <h2 className="text-sm font-semibold text-[var(--ink)]">Push indexing ping</h2>
        <form
          onSubmit={(e) => void handleSubmitIndex(e)}
          className="pt-3 border-t border-[var(--border)] flex flex-wrap items-center gap-2.5"
        >
          <input
            type="url"
            required
            placeholder="https://bottom-pot-puce.vercel.app/jobs/..."
            value={indexUrl}
            onChange={(e) => setIndexUrl(e.target.value)}
            className="h-9 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] text-xs text-[var(--ink)] flex-1 min-w-[240px]"
          />
          <select
            value={indexAction}
            onChange={(e) => setIndexAction(e.target.value as 'URL_UPDATED' | 'URL_DELETED')}
            className="h-9 px-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] font-mono text-xs text-[var(--ink)]"
          >
            <option value="URL_UPDATED">URL_UPDATED</option>
            <option value="URL_DELETED">URL_DELETED</option>
          </select>
          <button
            type="submit"
            disabled={busyKey === 'push-index'}
            className="h-9 px-4 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-xs font-medium text-[var(--ink)] cursor-pointer disabled:opacity-50"
          >
            {busyKey === 'push-index' ? 'Sending...' : 'Notify Google & IndexNow'}
          </button>
        </form>
      </section>

      {/* Integration Readiness Matrix */}
      <section className="flex flex-col gap-3">
        <h2 className="text-sm font-semibold text-[var(--ink)]">Connected credentials</h2>
        <div className="border-t border-[var(--border)] divide-y divide-[var(--border)] text-xs">
          {[
            ['Gemini API Key', config?.gemini_configured],
            ['Google Indexing API', config?.google_indexing_configured],
            ['IndexNow Key', config?.indexnow_configured],
            ['Discord Health Webhook', config?.discord_configured],
            ['Telegram Health Bot', config?.telegram_configured],
          ].map(([label, ok]) => (
            <div key={String(label)} className="py-3 flex items-center justify-between">
              <span className="text-[var(--ink)]">{label}</span>
              <span className={`font-mono ${ok ? 'text-[var(--neon-text)]' : 'text-[var(--ink-subtle)]'}`}>
                {ok ? 'Configured' : 'Not configured'}
              </span>
            </div>
          ))}
        </div>
      </section>

      {/* FX Rates Table */}
      <section className="flex flex-col gap-3">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-[var(--ink)]">Exchange rates ({fxRates.length})</h2>
          <button
            type="button"
            disabled={busyKey === '/api/admin/actions/sync-fx'}
            onClick={() => void onSyncFx()}
            className="text-xs text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer"
          >
            Sync FX now
          </button>
        </div>
        <div className="border-t border-[var(--border)] overflow-x-auto">
          <table className="w-full text-left border-collapse text-xs">
            <thead>
              <tr className="border-b border-[var(--border)] text-[var(--ink-subtle)]">
                <th className="py-2 pr-4 font-medium">Currency</th>
                <th className="py-2 pr-4 font-medium">USD per 1 unit</th>
                <th className="py-2 pr-4 font-medium">Source</th>
                <th className="py-2 text-right font-medium">Updated</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border)]">
              {fxRates.length === 0 ? (
                <tr>
                  <td colSpan={4} className="py-5 text-[var(--ink-muted)]">
                    No FX rates synced yet. Click &ldquo;Sync FX now&rdquo; to load free daily rates.
                  </td>
                </tr>
              ) : (
                fxRates.slice(0, 24).map((fx) => (
                  <tr key={fx.currency}>
                    <td className="py-2 pr-4 font-mono font-medium text-[var(--ink)]">{fx.currency}</td>
                    <td className="py-2 pr-4 font-mono tabular-nums text-[var(--ink-muted)]">
                      {fx.usd_per_unit.toFixed(6)}
                    </td>
                    <td className="py-2 pr-4 font-mono text-[var(--ink-subtle)]">{fx.source}</td>
                    <td className="py-2 text-right font-mono text-[var(--ink-subtle)]">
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
}

export const AdminAuditSection: React.FC<AdminAuditSectionProps> = ({ entries }) => (
  <div className="flex flex-col gap-6">
    <div>
      <h1 className="text-[22px] font-semibold tracking-[-0.025em] text-[var(--ink)]">Audit Log</h1>
      <p className="text-sm text-[var(--ink-muted)] mt-1">
        Chronological record of admin actions, company blocks, config changes, and pipeline runs.
      </p>
    </div>

    <div className="border-t border-[var(--border)] overflow-x-auto">
      <table className="w-full text-left border-collapse text-xs">
        <thead>
          <tr className="border-b border-[var(--border)] text-[var(--ink-subtle)]">
            <th className="py-2.5 pr-4 font-medium">When</th>
            <th className="py-2.5 pr-4 font-medium">Action</th>
            <th className="py-2.5 pr-4 font-medium">Target</th>
            <th className="py-2.5 font-medium">Details</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[var(--border)]">
          {entries.length === 0 ? (
            <tr>
              <td colSpan={4} className="py-8 text-[var(--ink-muted)]">
                No admin actions recorded yet.
              </td>
            </tr>
          ) : (
            entries.map((entry) => (
              <tr key={entry.id}>
                <td className="py-3 pr-4 font-mono text-[var(--ink-subtle)] whitespace-nowrap">
                  {formatRelativeTs(entry.created_at)}
                </td>
                <td className="py-3 pr-4 font-mono text-[var(--ink)] whitespace-nowrap">{entry.action}</td>
                <td className="py-3 pr-4 font-mono text-[var(--ink-muted)] max-w-[200px] truncate">
                  {entry.target}
                </td>
                <td className="py-3 text-[var(--ink-muted)]">{entry.summary}</td>
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  </div>
);
