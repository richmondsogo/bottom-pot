import React, { useMemo, useState } from 'react';
import changelogRaw from '../../../CHANGELOG.md?raw';
import { parseChangelog } from '../lib/changelogParser';
import { routeToPath, type AppRoute } from '../lib/router';

export interface ChangelogPageProps {
  onNavigate?: (route: AppRoute) => void;
  onStartNewSearch?: () => void;
}

const PRODUCT_CATEGORIES = new Set(['Features', 'Performance', 'Fixes']);

export const ChangelogPage: React.FC<ChangelogPageProps> = ({
  onNavigate,
  onStartNewSearch,
}) => {
  const [view, setView] = useState<'product' | 'all'>('product');
  const [showAllDays, setShowAllDays] = useState(false);

  const releases = useMemo(() => parseChangelog(changelogRaw), []);

  const filteredReleases = useMemo(() => {
    if (view === 'all') return releases;
    return releases
      .map((rel) => ({
        ...rel,
        sections: rel.sections.filter((s) => PRODUCT_CATEGORIES.has(s.category)),
      }))
      .filter((rel) => rel.sections.length > 0);
  }, [releases, view]);

  const visibleReleases = showAllDays ? filteredReleases : filteredReleases.slice(0, 12);
  const latestDate = releases[0]?.dateLabel ?? 'December 15, 2026';

  const handleStartClick = (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    if (onStartNewSearch) {
      onStartNewSearch();
    } else if (onNavigate) {
      onNavigate('search');
    }
  };

  return (
    <div className="w-full" data-testid="changelog-page">
      <section className="pt-20 pb-12 sm:pt-32 sm:pb-16">
        <div className="page-shell max-w-[780px] bp-fade-up">
          <h1 className="text-display">Changelog</h1>
          <p className="text-sm text-[var(--ink-subtle)] mt-4">Last updated: {latestDate}</p>
          <p className="text-lead mt-5 max-w-[54ch]">
            Product improvements, search speed upgrades, and fixes shipped to Bottom Pot.
          </p>

          <div
            className="mt-7 flex items-center gap-5 border-b border-[var(--border)]"
            role="tablist"
            aria-label="Changelog scope"
          >
            <button
              type="button"
              role="tab"
              aria-selected={view === 'product'}
              onClick={() => setView('product')}
              className={`pb-3 text-sm font-medium border-b-2 -mb-px transition-colors cursor-pointer ${
                view === 'product'
                  ? 'border-[var(--ink)] text-[var(--ink)]'
                  : 'border-transparent text-[var(--ink-subtle)] hover:text-[var(--ink)]'
              }`}
            >
              Product updates
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === 'all'}
              onClick={() => setView('all')}
              className={`pb-3 text-sm font-medium border-b-2 -mb-px transition-colors cursor-pointer ${
                view === 'all'
                  ? 'border-[var(--ink)] text-[var(--ink)]'
                  : 'border-transparent text-[var(--ink-subtle)] hover:text-[var(--ink)]'
              }`}
            >
              Full history
            </button>
          </div>
        </div>
      </section>

      <section className="pb-28 sm:pb-36">
        <div className="page-shell max-w-[780px] flex flex-col gap-12">
          {visibleReleases.map((rel, idx) => (
            <article
              key={`${rel.isoDate}-${idx}`}
              className="flex flex-col gap-5 pb-12 border-b border-[var(--border)] last:border-b-0 last:pb-0"
            >
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
                  <time dateTime={rel.isoDate}>{rel.dateLabel}</time>
                </h2>
                {rel.commitNote && (
                  <span className="text-sm text-[var(--ink-subtle)]">{rel.commitNote}</span>
                )}
              </div>

              <div className="flex flex-col gap-5">
                {rel.sections.map((sec) => (
                  <div key={`${rel.isoDate}-${sec.category}`} className="flex flex-col gap-2">
                    <h3 className="text-sm font-semibold text-[var(--ink)]">{sec.category}</h3>
                    <ul className="list-disc pl-5 space-y-2 text-[16px] text-[var(--ink-muted)] leading-relaxed">
                      {sec.items.map((item, itemIdx) => (
                        <li key={itemIdx}>{item}</li>
                      ))}
                    </ul>
                  </div>
                ))}
              </div>
            </article>
          ))}

          {filteredReleases.length > 12 && (
            <div className="pt-2">
              <button
                type="button"
                onClick={() => setShowAllDays((prev) => !prev)}
                className="h-10 max-md:h-11 px-5 rounded-full text-sm font-medium border border-[var(--border-strong)] bg-[var(--surface)] text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-[background-color,transform] duration-140 ease-out active:scale-[0.97] cursor-pointer"
              >
                {showAllDays
                  ? 'Show recent updates'
                  : `Show all ${filteredReleases.length} release days`}
              </button>
            </div>
          )}

          <div className="flex flex-col gap-3 pt-6 border-t border-[var(--border)]">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              Ready to search?
            </h2>
            <p className="text-[16px] text-[var(--ink-muted)] leading-relaxed">
              Try the latest search and eligibility updates across company hiring pages and local
              boards.
            </p>
            <div className="flex flex-wrap items-center gap-3 pt-2">
              <a
                href={routeToPath('search')}
                onClick={handleStartClick}
                className="h-10 max-md:h-11 px-5 rounded-full inline-flex items-center text-sm font-semibold bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] transition-[background-color,transform] duration-140 ease-out active:scale-[0.97]"
              >
                Start searching
              </a>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
};
