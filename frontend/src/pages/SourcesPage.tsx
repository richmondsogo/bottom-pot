import React from 'react';
import { ALL_PLATFORMS, type PlatformCategory } from '../lib/constants';
import { routeToPath, type AppRoute } from '../lib/router';
import { SourceLogoMark } from '../components/SourceLogoMark';

interface SourcesPageProps {
  onNavigate: (route: AppRoute) => void;
  onSearchPlatforms: (platformIds: string[]) => void;
  onStartNewSearch?: () => void;
}

const GROUPS: Array<{
  category: PlatformCategory;
  heading: string;
  subtitle: string;
  modeTag: string;
}> = [
  {
    category: 'monitored_ats',
    heading: 'Company hiring platforms',
    subtitle:
      'These platforms power career pages used by employers. Supported employer boards are checked regularly, with coverage changing as boards are discovered and verified.',
    modeTag: 'Updated regularly',
  },
  {
    category: 'enterprise_ats',
    heading: 'Enterprise hiring portal',
    subtitle: 'Workday-hosted listings are searched separately when broader coverage helps.',
    modeTag: 'Checked live',
  },
  {
    category: 'nigerian_board',
    heading: 'Selected job boards',
    subtitle: 'Local boards searched alongside company career pages in the same workspace.',
    modeTag: 'Local board',
  },
];

export const SourcesPage: React.FC<SourcesPageProps> = ({
  onNavigate,
  onSearchPlatforms,
  onStartNewSearch,
}) => {
  const handleStartClick = (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    if (onStartNewSearch) {
      onStartNewSearch();
    } else {
      onNavigate('search');
    }
  };

  return (
    <div className="w-full">
      <section className="pt-20 pb-14 sm:pt-32 sm:pb-20">
        <div className="page-shell bp-fade-up">
          <h1 className="text-display max-w-[16ch]">Where Bottom Pot searches</h1>
          <p className="text-lead mt-6 max-w-[54ch]">
            Bottom Pot searches 10 hiring platforms and 3 selected job boards. Hiring platforms
            host career pages for individual employers, so one platform can connect to many
            different companies.
          </p>
        </div>
      </section>

      <section className="pt-6 pb-28 sm:pb-36">
        <div className="page-shell flex flex-col gap-20">
          {GROUPS.map((group) => {
            const items = ALL_PLATFORMS.filter((p) => p.category === group.category);
            return (
              <div key={group.category} className="flex flex-col gap-6">
                <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
                  <div>
                    <h2 className="text-[26px] sm:text-[32px] font-semibold tracking-[-0.03em] text-[var(--ink)]">
                      {group.heading} ({items.length})
                    </h2>
                    <p className="text-[15.5px] text-[var(--ink-muted)] mt-2 max-w-[60ch]">
                      {group.subtitle}
                    </p>
                  </div>
                  {items.length > 1 && (
                    <button
                      type="button"
                      onClick={() => onSearchPlatforms(items.map((p) => p.id))}
                      className="h-10 max-md:h-11 px-5 rounded-full inline-flex items-center text-sm font-medium border border-[var(--border-strong)] bg-[var(--surface)] text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-[background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer shrink-0 w-fit"
                    >
                      Search this group
                    </button>
                  )}
                </div>

                {/* Clean open 2-column hairline directory */}
                <div className="grid grid-cols-1 md:grid-cols-2 md:gap-x-12 border-t border-[var(--border)]">
                  {items.map((platform) => (
                    <div
                      key={platform.id}
                      className="flex items-center justify-between gap-4 py-5 border-b border-[var(--border)] group"
                    >
                      <div className="flex items-center gap-3.5 min-w-0">
                        <span className="size-10 rounded-lg bg-[var(--surface-subtle)] border border-[var(--border)] inline-flex items-center justify-center text-[var(--ink)] shrink-0">
                          <SourceLogoMark id={platform.id} name={platform.name} className="size-6" />
                        </span>
                        <div className="min-w-0">
                          <div className="text-[16px] font-semibold tracking-[-0.015em] text-[var(--ink)] truncate">
                            {platform.name}
                          </div>
                          <div className="text-xs text-[var(--ink-muted)] mt-0.5">
                            {group.modeTag}
                          </div>
                        </div>
                      </div>

                      <button
                        type="button"
                        onClick={() => onSearchPlatforms([platform.id])}
                        className="h-9 max-md:h-11 px-3.5 rounded-lg inline-flex items-center text-xs font-medium border border-[var(--border)] bg-[var(--surface)] text-[var(--ink)] hover:border-[var(--border-strong)] hover:bg-[var(--surface-hover)] hover:text-[var(--neon-text)] transition-[color,background-color,border-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer shrink-0 whitespace-nowrap"
                      >
                        Search {platform.name}
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            );
          })}

          <p className="text-[15px] text-[var(--ink-muted)] leading-relaxed max-w-[66ch]">
            The number of hiring platforms is not the same as the number of employer career boards.
            We add supported employer boards as they are discovered and verified. Coverage and
            source availability can change over time.
          </p>

          <div className="pt-8 border-t border-[var(--border)] flex flex-wrap items-center justify-between gap-4">
            <p className="text-[16px] text-[var(--ink-muted)]">
              Ready to search across these sources?
            </p>
            <a
              href={routeToPath('search')}
              onClick={handleStartClick}
              className="h-11 px-6 rounded-full inline-flex items-center text-sm font-semibold bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] transition-[background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer"
            >
              Search jobs
            </a>
          </div>
        </div>
      </section>
    </div>
  );
};
