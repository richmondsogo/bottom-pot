import React, { useMemo, useState } from 'react';
import type { DoneMetrics, JobListing } from '../types';
import { cn } from '../lib/utils';
import { Button } from './ui/button';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from './ui/table';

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
    <div data-testid="telemetry-deck" className={cn('w-full font-sans', className)}>
      {isStreaming && (
        <div
          role="status"
          className="py-3.5 border-b border-[var(--border)] flex flex-wrap items-center justify-between gap-4 text-[14px]"
        >
          <div className="flex items-center gap-3 min-w-0">
            <span className="size-2 rounded-full bg-[var(--neon)] bp-live-dot shrink-0" aria-hidden="true" />
            <span className="text-[var(--ink)] truncate">
              {streamingMessage || 'Searching tracked boards…'}
            </span>
          </div>
          {onCancelStream && (
            <Button type="button" variant="ghost" size="sm" onClick={onCancelStream}>
              Cancel
            </Button>
          )}
        </div>
      )}

      {metrics?.budget_exhausted && (
        <div
          role="status"
          className="py-3.5 border-b border-[var(--border)] text-[14px] text-[var(--danger-text)]"
        >
          Daily Serper budget reached. Serving indexed boards and cache.
        </div>
      )}

      {showSummaryStrip && (
        <div className="py-3.5 border-b border-[var(--border)] flex flex-wrap items-center justify-between gap-4 text-[14px]">
          <div className="flex items-center gap-2.5 flex-wrap tabular-nums">
            <span className="font-medium text-[var(--ink)]">
              {totalResults.toLocaleString()} {totalResults === 1 ? 'listing' : 'listings'}
            </span>
            <span className="text-[var(--ink-muted)]">· {searchedCount} sources</span>
            {durationSec && <span className="text-[var(--ink-muted)]">· {durationSec}</span>}
            {savedAgo && <span className="text-[var(--ink-subtle)]">· {savedAgo}</span>}
          </div>

          <div className="flex items-center gap-2">
            {metrics && (
              <Button type="button" variant="ghost" size="sm" onClick={toggleDetails} aria-expanded={detailsOpen}>
                {detailsOpen ? 'Hide telemetry' : 'Show telemetry'}
              </Button>
            )}
            {onRunAgain && (
              <Button type="button" variant="ghost" size="sm" onClick={onRunAgain}>
                Run again
              </Button>
            )}
            {savedTimestamp && onClearSaved && (
              <Button type="button" variant="ghost" size="sm" onClick={onClearSaved}>
                Clear saved
              </Button>
            )}
          </div>
        </div>
      )}

      {detailsOpen && metrics && (
        <section aria-label="Search telemetry" className="py-2 flex flex-col gap-10">
          {/* Open 4-Column Typographic KPI Strip */}
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-x-10 gap-y-6">
            <div className="flex flex-col gap-1">
              <span className="text-[13px] font-medium text-[var(--ink-subtle)]">Latency</span>
              <span className="text-[28px] sm:text-[32px] font-semibold tracking-[-0.032em] leading-[1.06] tabular-nums text-[var(--ink)]">
                {durationSec ?? '—'}
              </span>
              <span className="text-[13px] text-[var(--ink-muted)]">
                {metrics.cached ? 'Cached' : 'Live'}
              </span>
            </div>

            <div className="flex flex-col gap-1">
              <span className="text-[13px] font-medium text-[var(--ink-subtle)]">Returned</span>
              <span className="text-[28px] sm:text-[32px] font-semibold tracking-[-0.032em] leading-[1.06] tabular-nums text-[var(--ink)]">
                {totalResults.toLocaleString()}
              </span>
              <span className="text-[13px] text-[var(--ink-muted)] tabular-nums">
                {searchedCount} sources{skippedCount > 0 ? ` · ${skippedCount} skipped` : ''}
              </span>
            </div>

            <div className="flex flex-col gap-1">
              <span className="text-[13px] font-medium text-[var(--ink-subtle)]">Pages fetched</span>
              <span className="text-[28px] sm:text-[32px] font-semibold tracking-[-0.032em] leading-[1.06] tabular-nums text-[var(--ink)]">
                {(metrics.pages_fetched ?? 0).toLocaleString()}
              </span>
              <span className="text-[13px] text-[var(--ink-muted)] tabular-nums">
                {serperQueries} Serper · {cacheHits} cached
              </span>
            </div>

            <div className="flex flex-col gap-1">
              <span className="text-[13px] font-medium text-[var(--ink-subtle)]">Filtered out</span>
              <span className="text-[28px] sm:text-[32px] font-semibold tracking-[-0.032em] leading-[1.06] tabular-nums text-[var(--ink)]">
                {totalDropped.toLocaleString()}
              </span>
              <span className="text-[13px] text-[var(--ink-muted)] tabular-nums truncate">
                {droppedEntries.length > 0
                  ? `${formatDropReason(droppedEntries[0][0])} (${droppedEntries[0][1]})`
                  : 'None'}
              </span>
            </div>
          </div>

          {sourceRows.length > 0 && (
            <div className="flex flex-col gap-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h3 className="text-[15px] font-semibold text-[var(--ink)] tabular-nums">
                  Sources ({sourceRows.length})
                </h3>
                {activeProvider && onSelectProvider && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => onSelectProvider(activeProvider)}
                  >
                    Clear source filter
                  </Button>
                )}
              </div>

              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead>Source</TableHead>
                    <TableHead>Returned</TableHead>
                    <TableHead>Share</TableHead>
                    <TableHead className="text-right">Status</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {sourceRows.map((row) => {
                    const isSelected =
                      activeProvider.trim().toLowerCase() === row.provider.toLowerCase();
                    const clickable = Boolean(onSelectProvider && row.returned > 0);
                    return (
                      <TableRow
                        key={row.provider}
                        data-state={isSelected ? 'selected' : undefined}
                        onClick={clickable ? () => onSelectProvider?.(row.provider) : undefined}
                        className={cn(clickable && 'cursor-pointer')}
                      >
                        <TableCell>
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
                        </TableCell>
                        <TableCell className="text-[14px] tabular-nums text-[var(--ink)]">
                          {row.returned.toLocaleString()}
                        </TableCell>
                        <TableCell>
                          <div className="flex items-center gap-3 min-w-[110px]">
                            <div className="h-1 w-16 rounded-full bg-[var(--border)] overflow-hidden shrink-0">
                              <div
                                className="h-full rounded-full bg-[var(--neon)]"
                                style={{ width: `${Math.min(100, row.sharePct)}%` }}
                              />
                            </div>
                            <span className="text-[13px] tabular-nums text-[var(--ink-muted)]">
                              {row.sharePct}%
                            </span>
                          </div>
                        </TableCell>
                        <TableCell
                          className={cn(
                            'text-right text-[13.5px] font-medium',
                            row.status === 'Active' || row.status === 'Cached'
                              ? 'text-[var(--neon-text)]'
                              : row.status === 'Partial'
                                ? 'text-[var(--danger-text)]'
                                : 'text-[var(--ink-subtle)]'
                          )}
                        >
                          {row.status}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
          )}

          {droppedEntries.length > 0 && (
            <div className="flex flex-wrap items-baseline gap-x-6 gap-y-2 text-[13.5px] text-[var(--ink-muted)] tabular-nums">
              <span className="font-medium text-[var(--ink)]">Filter drops</span>
              {droppedEntries.map(([reason, count]) => (
                <span key={reason}>
                  {formatDropReason(reason)}:{' '}
                  <strong className="font-medium text-[var(--ink)]">{count}</strong>
                </span>
              ))}
            </div>
          )}

          <div className="flex flex-col gap-3">
            <div className="flex items-center justify-between gap-4">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="-ml-3 text-[var(--ink-muted)]"
                onClick={() => setShowRawJson((v) => !v)}
              >
                {showRawJson ? 'Hide raw payload' : 'View raw payload'}
              </Button>
              {onToggleOpen && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="text-[var(--ink-muted)]"
                  onClick={onToggleOpen}
                >
                  Collapse telemetry
                </Button>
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
