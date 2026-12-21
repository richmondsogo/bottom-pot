import React from 'react';
import { routeToPath, type AppRoute } from '../lib/router';

export interface ChangelogPageProps {
  onNavigate?: (route: AppRoute) => void;
  onStartNewSearch?: () => void;
}

interface ChangelogEntry {
  date: string;
  isoDate: string;
  title: string;
  items: string[];
}

const LAST_UPDATED = 'December 21, 2026';

const CHANGELOG_ENTRIES: ChangelogEntry[] = [
  {
    date: 'Dec 21, 2026',
    isoDate: '2026-12-21',
    title: 'Direct role and company pages, faster search, and stronger privacy',
    items: [
      'Launched public pages for individual roles, company directories, and role hubs with clear eligibility and pay summaries up front.',
      'Switched search loading to lightweight job cards first, fetching full descriptions on demand so large searches open faster.',
      'Tightened employer listing removal so blocked companies disappear across every search view and return a permanent removed status.',
      'Added stronger alert consent checks, one-click unsubscribe, and instant alert deletion across supported regions.',
    ],
  },
  {
    date: 'Dec 15, 2026',
    isoDate: '2026-12-15',
    title: 'Smarter search, repost checks, and cleaner pages',
    items: [
      'Search now handles minor typos and accented letters, so searches work smoothly across English, French, German, and other languages.',
      'Added tracking for reposted and long-running openings so you can spot roles that have been sitting open for months.',
      'Added daily exchange-rate conversion behind the scenes so salary sorting compares offers fairly across currencies while still showing the employer\u2019s original pay.',
      'Connected listing problem reports directly to a review queue so broken links and inaccurate postings get flagged and hidden faster.',
      'Added a dedicated listing removal page for employers, along with one-click alert unsubscribe and instant deletion.',
      'Tightened mobile footer spacing and made the green background dots clearer on dark surfaces.',
    ],
  },
  {
    date: 'Dec 4, 2026',
    isoDate: '2026-12-04',
    title: 'Split-pane desktop view and clearer work setup labels',
    items: [
      'Single-city listings with no remote mention are now clearly marked as on-site instead of left ambiguous.',
      'Launched a full-width desktop split-pane workspace so you can browse results on the left and read full job details on the right without losing your place.',
      'Redesigned the search panel with clearer filters, real company and source marks, and a smoother mobile detail drawer.',
    ],
  },
  {
    date: 'Dec 2, 2026',
    isoDate: '2026-12-02',
    title: 'Faster search streaming and fresher company boards',
    items: [
      'Search results now stream in immediately from tracked company career pages instead of waiting on slower live lookups.',
      'Improved how city and country names in your search query are separated from the job title, cutting down off-topic matches.',
      'Upgraded background board refreshes so large employers stay up to date more reliably throughout the day.',
    ],
  },
  {
    date: 'Nov 27, 2026',
    isoDate: '2026-11-27',
    title: 'Plain-English site pages and direct contact',
    items: [
      'Rewrote copy across the homepage, How it works, Sources, and About pages to be clear and direct for job seekers.',
      'Published plain-English Privacy Policy, Terms of Service, and direct Contact pages with no account walls or tracking forms.',
    ],
  },
  {
    date: 'Nov 2026',
    isoDate: '2026-11-15',
    title: 'Freshness ranking, country checks, and browser shortlists',
    items: [
      'Added freshness ordering and visible posting dates so newer roles appear ahead of months-old evergreen postings.',
      'Expanded country eligibility checks so applicants anywhere in the world can see whether a listing accepts their country before clicking through.',
      'Added saved shortlists with application stages (Saved, Applied, Interviewing, Offer) and spreadsheet export right in your browser, with no sign-up required.',
    ],
  },
  {
    date: 'Oct 2026',
    isoDate: '2026-10-22',
    title: 'Deeper Nigerian job board support and clean job previews',
    items: [
      'Improved support for Jobberman, MyJobMag, and HotNigerianJobs, splitting bundled multi-job roundups into individual roles.',
      'Formatted job descriptions into clean, readable previews with direct employer apply links and keyboard navigation.',
    ],
  },
  {
    date: 'Sep 2026',
    isoDate: '2026-09-01',
    title: 'First release of Bottom Pot',
    items: [
      'Launched Bottom Pot to search company hiring pages and selected Nigerian job boards from one place.',
    ],
  },
];

export const ChangelogPage: React.FC<ChangelogPageProps> = ({
  onNavigate,
  onStartNewSearch,
}) => {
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
          <p className="text-sm text-[var(--ink-subtle)] mt-4">Last updated: {LAST_UPDATED}</p>
          <p className="text-lead mt-5 max-w-[54ch]">
            New features, search improvements, and fixes shipped to Bottom Pot.
          </p>
        </div>
      </section>

      <section className="pb-28 sm:pb-36">
        <div className="page-shell max-w-[780px] flex flex-col gap-14 sm:gap-16">
          {CHANGELOG_ENTRIES.map((entry) => (
            <article
              key={entry.isoDate}
              className="grid grid-cols-1 sm:grid-cols-[132px_1fr] gap-2 sm:gap-8 items-baseline"
            >
              <time
                dateTime={entry.isoDate}
                className="text-sm text-[var(--ink-subtle)] tabular-nums sm:sticky sm:top-24"
              >
                {entry.date}
              </time>

              <div className="flex flex-col gap-3">
                <h2 className="text-[20px] sm:text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)] leading-snug">
                  {entry.title}
                </h2>
                <ul className="list-disc pl-5 space-y-2.5 text-[16px] text-[var(--ink-muted)] leading-relaxed">
                  {entry.items.map((item, idx) => (
                    <li key={idx}>{item}</li>
                  ))}
                </ul>
              </div>
            </article>
          ))}

          <div className="grid grid-cols-1 sm:grid-cols-[132px_1fr] gap-2 sm:gap-8 pt-6">
            <div className="hidden sm:block" aria-hidden="true" />
            <div className="flex flex-col gap-3">
              <h2 className="text-[20px] sm:text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
                Ready to search?
              </h2>
              <p className="text-[16px] text-[var(--ink-muted)] leading-relaxed">
                Try the latest search and country eligibility updates across company career pages
                and local job boards.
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
        </div>
      </section>
    </div>
  );
};
