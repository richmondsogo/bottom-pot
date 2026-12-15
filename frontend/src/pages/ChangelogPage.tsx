import React, { useMemo, useState } from 'react';
import { ArrowRight, Calendar, Sparkles, Wrench, Zap, Layers, Search } from 'lucide-react';
import changelogRaw from '../../../CHANGELOG.md?raw';
import { parseChangelog } from '../lib/changelogParser';
import type { AppRoute } from '../lib/router';

export interface ChangelogPageProps {
  onNavigate?: (route: AppRoute) => void;
  onStartNewSearch?: () => void;
}

const FILTER_CATEGORIES = ['All', 'Features', 'Performance', 'Fixes', 'Refactoring'] as const;
type FilterCategory = (typeof FILTER_CATEGORIES)[number];

function categoryIcon(category: string) {
  const low = category.toLowerCase();
  if (low.includes('feat')) return <Sparkles className="size-3.5" aria-hidden="true" />;
  if (low.includes('perf')) return <Zap className="size-3.5" aria-hidden="true" />;
  if (low.includes('fix')) return <Wrench className="size-3.5" aria-hidden="true" />;
  return <Layers className="size-3.5" aria-hidden="true" />;
}

export const ChangelogPage: React.FC<ChangelogPageProps> = ({ onNavigate, onStartNewSearch }) => {
  const [activeCategory, setActiveCategory] = useState<FilterCategory>('All');
  const [query, setQuery] = useState('');
  const [showAll, setShowAll] = useState(false);

  const releases = useMemo(() => parseChangelog(changelogRaw), []);

  const filteredReleases = useMemo(() => {
    const q = query.trim().toLowerCase();
    return releases
      .map((rel) => {
        const sections = rel.sections
          .filter((sec) => activeCategory === 'All' || sec.category === activeCategory)
          .map((sec) => ({
            ...sec,
            items: q ? sec.items.filter((it) => it.toLowerCase().includes(q)) : sec.items,
          }))
          .filter((sec) => sec.items.length > 0);
        return { ...rel, sections };
      })
      .filter((rel) => rel.sections.length > 0);
  }, [releases, activeCategory, query]);

  const visibleReleases = showAll ? filteredReleases : filteredReleases.slice(0, 10);
  const totalEntries = useMemo(
    () =>
      releases.reduce(
        (acc, r) => acc + r.sections.reduce((sAcc, s) => sAcc + s.items.length, 0),
        0
      ),
    [releases]
  );

  return (
    <div className="w-full" data-testid="changelog-page">
      {/* Editorial Hero */}
      <section className="pt-20 pb-10 sm:pt-28 sm:pb-14 border-b border-[var(--border)]">
        <div className="page-shell max-w-[920px] bp-fade-up">
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full border border-[var(--border)] bg-[var(--surface)] text-xs font-mono text-[var(--ink-muted)] mb-5">
            <Calendar className="size-3.5" aria-hidden="true" />
            <span>
              {releases.length} release days · {totalEntries} shipped updates
            </span>
          </div>
          <h1 className="text-display">Changelog.</h1>
          <p className="text-lead mt-5 max-w-[54ch]">
            Every product improvement, search speed upgrade, and reliability fix shipped to Bottom
            Pot, tracked chronologically.
          </p>

          {/* Filter pills + search */}
          <div className="mt-8 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Filter updates by category">
              {FILTER_CATEGORIES.map((cat) => {
                const active = activeCategory === cat;
                return (
                  <button
                    key={cat}
                    type="button"
                    onClick={() => setActiveCategory(cat)}
                    aria-pressed={active}
                    className={`h-9 px-3.5 rounded-[var(--radius-md)] text-xs font-medium transition-colors cursor-pointer ${
                      active
                        ? 'bg-[var(--ink)] text-[var(--bg)]'
                        : 'border border-[var(--border)] bg-[var(--surface)] text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]'
                    }`}
                  >
                    {cat}
                  </button>
                );
              })}
            </div>

            <div className="relative w-full sm:w-[240px]">
              <Search
                className="size-3.5 text-[var(--ink-subtle)] absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
                aria-hidden="true"
              />
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Filter updates..."
                aria-label="Filter changelog updates"
                className="w-full h-9 pl-8 pr-3 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--surface)] text-xs text-[var(--ink)] placeholder:text-[var(--ink-subtle)] focus:outline-none focus:border-[var(--border-strong)]"
              />
            </div>
          </div>
        </div>
      </section>

      {/* Chronological Timeline */}
      <section className="py-12 sm:py-16">
        <div className="page-shell max-w-[920px] flex flex-col gap-10">
          {visibleReleases.length === 0 ? (
            <div className="p-8 rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] text-sm text-[var(--ink-muted)]">
              No updates match that filter. Try clearing the search box or switching back to All.
            </div>
          ) : (
            visibleReleases.map((rel, idx) => (
              <article
                key={`${rel.isoDate}-${idx}`}
                className="grid grid-cols-1 md:grid-cols-[180px_1fr] gap-4 md:gap-8 pb-10 border-b border-[var(--border)] last:border-b-0"
              >
                <div className="md:sticky md:top-24 self-start flex flex-col gap-1">
                  <time
                    dateTime={rel.isoDate}
                    className="text-sm font-semibold font-mono tabular-nums text-[var(--ink)]"
                  >
                    {rel.dateLabel}
                  </time>
                  {rel.commitNote && (
                    <span className="text-xs text-[var(--ink-subtle)] leading-snug">
                      {rel.commitNote}
                    </span>
                  )}
                </div>

                <div className="flex flex-col gap-5">
                  {rel.sections.map((sec) => (
                    <div
                      key={`${rel.isoDate}-${sec.category}`}
                      className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] p-5 flex flex-col gap-3"
                    >
                      <div className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-[var(--ink-muted)]">
                        {categoryIcon(sec.category)}
                        <span>{sec.category}</span>
                        <span className="font-mono text-[11px] text-[var(--ink-subtle)]">
                          ({sec.items.length})
                        </span>
                      </div>
                      <ul className="flex flex-col gap-2 text-sm text-[var(--ink)] leading-relaxed list-disc pl-5 marker:text-[var(--ink-subtle)]">
                        {sec.items.map((item, itemIdx) => (
                          <li key={itemIdx}>{item}</li>
                        ))}
                      </ul>
                    </div>
                  ))}
                </div>
              </article>
            ))
          )}

          {filteredReleases.length > 10 && (
            <div className="flex justify-center pt-2">
              <button
                type="button"
                onClick={() => setShowAll((prev) => !prev)}
                className="h-10 px-5 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-sm font-medium text-[var(--ink)] cursor-pointer transition-colors"
              >
                {showAll
                  ? 'Show latest 10 release days'
                  : `Show full history (${filteredReleases.length} release days)`}
              </button>
            </div>
          )}

          {/* Bottom Search CTA */}
          <div className="mt-4 rounded-2xl bg-[var(--obsidian-bg)] text-[var(--obsidian-ink)] border border-[var(--obsidian-border)] p-7 sm:p-9 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-5">
            <div>
              <h2 className="text-lg sm:text-xl font-semibold text-white tracking-[-0.02em]">
                Ready to try the latest search improvements?
              </h2>
              <p className="text-sm text-[var(--obsidian-muted)] mt-1">
                Search open roles across company career pages and local job boards right now.
              </p>
            </div>
            <button
              type="button"
              onClick={() => {
                if (onStartNewSearch) onStartNewSearch();
                else if (onNavigate) onNavigate('search');
              }}
              className="h-11 px-5 rounded-full inline-flex items-center gap-2 text-sm font-semibold bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] transition-[background-color,transform] duration-140 ease-out active:scale-[0.97] cursor-pointer shrink-0"
            >
              <span>Start searching</span>
              <ArrowRight className="size-4" aria-hidden="true" />
            </button>
          </div>
        </div>
      </section>
    </div>
  );
};
