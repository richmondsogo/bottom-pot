import React, { useMemo, useState } from 'react';
import type { DoneMetrics, JobListing } from '../types';
import { cn } from '../lib/utils';

export interface TelemetryDeckProps {
  metrics: DoneMetrics | null;
  totalResults: number;
  jobs?: JobListing[];
  activeProvider?: string;
  onSelectProvider?: (provider: string) => void;
  isStreaming?: boolean;
  streamingMessage?: string | null;
  savedTimestamp?: number | null;
  isOpen?: boolean;
  onToggleOpen?: () => void;
  showSummaryStrip?: boolean;
  onCancelStream?: () => void;
  onRunAgain?: () => void;
  onClearSaved?: () => void;
  className?: string;
}

interface SourceStatRow {
  provider: string;
  returned: number;
  sharePct: number;
  status: 'Active' | 'Cached' | 'Partial' | 'Skipped' | '0 matches';
  outcomeNote: string;
}

function formatSavedAgo(savedTimestamp: number | null | undefined): string {
  if (!savedTimestamp) return '';
  const elapsedMinutes = Math.floor((Date.now() - savedTimestamp) / (1000 * 60));
  if (elapsedMinutes < 60) return `Saved ${Math.max(1, elapsedMinutes)}m ago`;
  const elapsedHours = Math.floor(elapsedMinutes / 60);
  if (elapsedHours < 24) return `Saved ${elapsedHours}h ago`;
  return `Saved ${Math.floor(elapsedHours / 24)}d ago`;
}

function formatDropReason(key: string): string {
  return key.replace(/_/g, ' ');
}

export const TelemetryDeck: React.FC<TelemetryDeckProps> = ({
  metrics,
  totalResults,
  jobs = [],
  activeProvider = '',
  onSelectProvider,
  isStreaming = false,
  streamingMessage,
  savedTimestamp,
  isOpen,
  onToggleOpen,
  showSummaryStrip = true,
  onCancelStream,
  onRunAgain,
  onClearSaved,
  className = '',
}) => {
  const [internalOpen, setInternalOpen] = useState(false);
  const [showRawJson, setShowRawJson] = useState(false);
  const detailsOpen = isOpen !== undefined ? isOpen : internalOpen;
  const toggleDetails = onToggleOpen || (() => setInternalOpen((prev) => !prev));

  const durationSec =
    metrics?.search_time_ms != null ? `${(metrics.search_time_ms / 1000).toFixed(2)}s` : null;
  const savedAgo = formatSavedAgo(savedTimestamp);

  const droppedEntries = useMemo(() => {
    const raw = metrics?.dropped_count;
    if (!raw) return [];
    return Object.entries(raw)
      .filter(([, count]) => typeof count === 'number' && count > 0)
      .sort((a, b) => b[1] - a[1]);
  }, [metrics?.dropped_count]);

  const totalDropped = useMemo(
    () => droppedEntries.reduce((sum, [, count]) => sum + count, 0),
    [droppedEntries]
  );

  // Build real per-source telemetry from actual returned jobs + backend provider_outcomes
  const sourceRows: SourceStatRow[] = useMemo(() => {
    const countsByProvider = new Map<string, number>();
    for (const job of jobs) {
      const key = (job.provider || job.ats_source || 'unknown').trim().toLowerCase();
      countsByProvider.set(key, (countsByProvider.get(key) ?? 0) + 1);
    }

    const searched = (metrics?.providers_searched ?? []).map((p) => p.trim().toLowerCase());
    const skippedSet = new Set((metrics?.providers_skipped ?? []).map((p) => p.trim().toLowerCase()));
    const outcomes = metrics?.provider_outcomes ?? {};

    const allKeys = new Set<string>([
      ...searched,
      ...skippedSet,
      ...Object.keys(outcomes).map((k) => k.trim().toLowerCase()),
      ...countsByProvider.keys(),
    ]);

    const denom = Math.max(1, jobs.length || totalResults);
    const rows: SourceStatRow[] = [];

    for (const provider of allKeys) {
      if (!provider) continue;
      const returned = countsByProvider.get(provider) ?? 0;
      const outcome =
        outcomes[provider] ??
        Object.entries(outcomes).find(([k]) => k.toLowerCase() === provider)?.[1];

      let status: SourceStatRow['status'];
      if (skippedSet.has(provider) && returned === 0) {
        status = 'Skipped';
      } else if (outcome?.partial) {
        status = 'Partial';
      } else if (returned === 0) {
        status = '0 matches';
      } else if (metrics?.cached) {
        status = 'Cached';
      } else {
        status = 'Active';
      }

      const outcomeNote = outcome?.counts
        ? Object.entries(outcome.counts)
            .filter(([, n]) => n > 0)
            .map(([k, n]) => `${formatDropReason(k)}: ${n}`)
            .join(' · ')
        : '';

      rows.push({
        provider,
        returned,
        sharePct: jobs.length > 0 ? Math.round((returned / denom) * 1000) / 10 : 0,
        status,
        outcomeNote,
      });
    }

    return rows.sort((a, b) => {
      if (b.returned !== a.returned) return b.returned - a.returned;
      if (a.status === 'Skipped' && b.status !== 'Skipped') return 1;
      if (b.status === 'Skipped' && a.status !== 'Skipped') return -1;
      return a.provider.localeCompare(b.provider);
    });
  }, [jobs, metrics, totalResults]);

  const searchedCount = metrics?.providers_searched?.length ?? sourceRows.length;
  const skippedCount = metrics?.providers_skipped?.length ?? 0;
  const serperQueries = metrics?.serper_queries_used ?? metrics?.serper_calls ?? 0;
  const cacheHits = metrics?.serper_cache_hits ?? 0;

  return (
    <div data-testid="telemetry-deck" className={cn('w-full', className)}>
      {/* 1. Quiet Hairline Live Stream Bar */}
      {isStreaming && (
        <div
          role="status"
          className="py-3.5 border-b border-[var(--border)] flex flex-wrap items-center justify-between gap-4 text-[14px]"
        >
          <div className="flex items-center gap-3 min-w-0">
            <span className="size-2 rounded-full bg-[var(--neon)] bp-live-dot shrink-0" aria-hidden="true" />
            <span className="text-[var(--ink)] truncate">
              {streamingMessage || 'Searching tracked boards and live sources…'}
            </span>
          </div>
          {onCancelStream && (
            <button
              type="button"
              onClick={onCancelStream}
              className="text-[13.5px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer shrink-0"
            >
              Cancel stream
            </button>
          )}
        </div>
      )}

      {/* 2. Calm Hairline Budget Notice */}
      {metrics?.budget_exhausted && (
        <div
          role="status"
          className="py-3.5 border-b border-[var(--border)] text-[14px] text-[var(--danger-text)]"
        >
          Daily Serper discovery budget reached. Serving indexed employer boards and cached results.
        </div>
      )}

      {/* 3. Optional Standalone Summary Strip */}
      {showSummaryStrip && (
        <div className="py-3.5 border-b border-[var(--border)] flex flex-wrap items-center justify-between gap-4 text-[14px]">
          <div className="flex items-center gap-3 flex-wrap">
            <span className="font-medium text-[var(--ink)] tabular-nums">
              {totalResults.toLocaleString()} {totalResults === 1 ? 'listing' : 'listings'} across{' '}
              {searchedCount} {searchedCount === 1 ? 'source' : 'sources'}
            </span>
            {durationSec && <span className="font-mono text-[13px] text-[var(--ink-muted)]">· {durationSec}</span>}
            {savedAgo && <span className="text-[13px] text-[var(--ink-subtle)]">· {savedAgo}</span>}
          </div>

          <div className="flex items-center gap-4">
            {metrics && (
              <button
                type="button"
                onClick={toggleDetails}
                aria-expanded={detailsOpen}
                className="text-[13.5px] font-medium text-[var(--ink)] hover:text-[var(--neon-text)] underline underline-offset-4 cursor-pointer"
              >
                {detailsOpen ? 'Hide telemetry' : 'Show telemetry'}
              </button>
            )}
            {onRunAgain && (
              <button
                type="button"
                onClick={onRunAgain}
                className="text-[13.5px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer"
              >
                Run again
              </button>
            )}
            {savedTimestamp && onClearSaved && (
              <button
                type="button"
                onClick={onClearSaved}
                className="text-[13.5px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer"
              >
                Clear saved
              </button>
            )}
          </div>
        </div>
      )}

      {/* 4. Zero-Noise Open Hairline Telemetry Panel */}
      {detailsOpen && metrics && (
        <section
          aria-label="Search telemetry"
          className="py-7 border-b border-[var(--border)] flex flex-col gap-8"
        >
          {/* Symmetric 4-Column Hairline KPI Strip */}
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-x-8 lg:gap-x-0 gap-y-6 lg:divide-x lg:divide-[var(--border)]">
            <div className="lg:pr-7 flex flex-col gap-1">
              <span className="text-[13px] font-medium text-[var(--ink-subtle)]">Latency</span>
              <span className="text-[24px] sm:text-[28px] font-semibold tracking-[-0.03em] leading-[1.1] tabular-nums text-[var(--ink)]">
                {durationSec ?? '—'}
              </span>
              <span className="text-[13px] text-[var(--ink-muted)]">
                {metrics.cached ? 'Cached response' : 'Live execution'}
              </span>
            </div>

            <div className="lg:px-7 flex flex-col gap-1">
              <span className="text-[13px] font-medium text-[var(--ink-subtle)]">Returned</span>
              <span className="text-[24px] sm:text-[28px] font-semibold tracking-[-0.03em] leading-[1.1] tabular-nums text-[var(--ink)]">
                {totalResults.toLocaleString()}
              </span>
              <span className="text-[13px] text-[var(--ink-muted)] tabular-nums">
                {searchedCount} searched{skippedCount > 0 ? ` · ${skippedCount} skipped` : ''}
              </span>
            </div>

            <div className="lg:px-7 flex flex-col gap-1">
              <span className="text-[13px] font-medium text-[var(--ink-subtle)]">Discovery &amp; pages</span>
              <span className="text-[24px] sm:text-[28px] font-semibold tracking-[-0.03em] leading-[1.1] tabular-nums text-[var(--ink)]">
                {(metrics.pages_fetched ?? 0).toLocaleString()}
              </span>
              <span className="text-[13px] text-[var(--ink-muted)] tabular-nums">
                {serperQueries} Serper · {cacheHits} cache hits
              </span>
            </div>

            <div className="lg:pl-7 flex flex-col gap-1">
              <span className="text-[13px] font-medium text-[var(--ink-subtle)]">Filtered out</span>
              <span className="text-[24px] sm:text-[28px] font-semibold tracking-[-0.03em] leading-[1.1] tabular-nums text-[var(--ink)]">
                {totalDropped.toLocaleString()}
              </span>
              <span className="text-[13px] text-[var(--ink-muted)] truncate">
                {droppedEntries.length > 0
                  ? `Top: ${formatDropReason(droppedEntries[0][0])} (${droppedEntries[0][1]})`
                  : 'No dropped listings'}
              </span>
            </div>
          </div>

          {/* Interactive Real Source Breakdown Table */}
          {sourceRows.length > 0 && (
            <div className="flex flex-col gap-3">
              <div className="flex flex-wrap items-baseline justify-between gap-3">
                <h3 className="text-[15px] font-semibold text-[var(--ink)]">
                  Sources ({sourceRows.length})
                </h3>
                <div className="flex items-center gap-4 text-[13px] text-[var(--ink-muted)]">
                  {activeProvider ? (
                    <>
                      <span>
                        Filtering results by{' '}
                        <strong className="font-medium text-[var(--ink)]">{activeProvider}</strong>
                      </span>
                      {onSelectProvider && (
                        <button
                          type="button"
                          onClick={() => onSelectProvider(activeProvider)}
                          className="font-medium text-[var(--ink)] hover:text-[var(--neon-text)] underline underline-offset-4 cursor-pointer"
                        >
                          Clear source filter
                        </button>
                      )}
                    </>
                  ) : (
                    onSelectProvider && <span>Click a source to filter the results below</span>
                  )}
                </div>
              </div>

              <div className="border-t border-[var(--border)] overflow-x-auto">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="border-b border-[var(--border)] text-[12.5px] text-[var(--ink-subtle)]">
                      <th className="py-2.5 pr-5 font-medium">Source</th>
                      <th className="py-2.5 pr-5 font-medium">Returned</th>
                      <th className="py-2.5 pr-5 font-medium">Share</th>
                      <th className="py-2.5 text-right font-medium">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border)]">
                    {sourceRows.map((row) => {
                      const isSelected =
                        activeProvider.trim().toLowerCase() === row.provider.toLowerCase();
                      const clickable = Boolean(onSelectProvider && row.returned > 0);
                      return (
                        <tr
                          key={row.provider}
                          onClick={clickable ? () => onSelectProvider?.(row.provider) : undefined}
                          className={cn(
                            'transition-colors',
                            clickable && 'cursor-pointer hover:bg-[var(--surface-hover)]/55',
                            isSelected && 'bg-[var(--surface-selected)]'
                          )}
                        >
                          <td className="py-3 pr-5">
                            <span
                              className={cn(
                                'text-[14px] font-medium',
                                isSelected ? 'text-[var(--neon-text)]' : 'text-[var(--ink)]'
                              )}
                            >
                              {row.provider}
                            </span>
                            {row.outcomeNote && (
                              <span className="ml-2 text-[12.5px] text-[var(--ink-subtle)]">
                                · {row.outcomeNote}
                              </span>
                            )}
                          </td>
                          <td className="py-3 pr-5 font-mono text-[13.5px] tabular-nums text-[var(--ink)]">
                            {row.returned.toLocaleString()}
                          </td>
                          <td className="py-3 pr-5">
                            <div className="flex items-center gap-3 min-w-[110px]">
                              <div className="h-1 w-16 rounded-full bg-[var(--border)] overflow-hidden shrink-0">
                                <div
                                  className="h-full rounded-full bg-[var(--neon)]"
                                  style={{ width: `${Math.min(100, row.sharePct)}%` }}
                                />
                              </div>
                              <span className="font-mono text-[13px] tabular-nums text-[var(--ink-muted)]">
                                {row.sharePct}%
                              </span>
                            </div>
                          </td>
                          <td
                            className={cn(
                              'py-3 text-right text-[13.5px] font-medium',
                              row.status === 'Active' || row.status === 'Cached'
                                ? 'text-[var(--neon-text)]'
                                : row.status === 'Partial'
                                  ? 'text-[var(--danger-text)]'
                                  : 'text-[var(--ink-subtle)]'
                            )}
                          >
                            {row.status}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* Dropped Reasons Hairline Strip (only when drops exist) */}
          {droppedEntries.length > 0 && (
            <div className="flex flex-wrap items-baseline gap-x-6 gap-y-2 text-[13.5px] text-[var(--ink-muted)]">
              <span className="font-medium text-[var(--ink)]">Filter drops</span>
              {droppedEntries.map(([reason, count]) => (
                <span key={reason} className="tabular-nums">
                  {formatDropReason(reason)}:{' '}
                  <strong className="font-mono font-medium text-[var(--ink)]">{count}</strong>
                </span>
              ))}
            </div>
          )}

          {/* Quiet Footer Disclosure for Raw Wire Payload */}
          <div className="flex flex-col gap-3">
            <div className="flex items-center justify-between gap-4">
              <button
                type="button"
                onClick={() => setShowRawJson((v) => !v)}
                className="text-[13px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer"
              >
                {showRawJson ? 'Hide raw payload' : 'View raw payload'}
              </button>
              {onToggleOpen && (
                <button
                  type="button"
                  onClick={onToggleOpen}
                  className="text-[13px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 cursor-pointer"
                >
                  Collapse telemetry
                </button>
              )}
            </div>

            {showRawJson && (
              <pre className="p-4 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[12.5px] font-mono text-[var(--ink-muted)] overflow-x-auto leading-relaxed">
                {JSON.stringify(metrics, null, 2)}
              </pre>
            )}
          </div>
        </section>
      )}
    </div>
  );
};
