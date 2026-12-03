import React from 'react';
import { routeToPath, type AppRoute } from '../lib/router';

interface ProductPageProps {
  onNavigate: (route: AppRoute) => void;
  onStartNewSearch?: () => void;
}

const WORKFLOW_COLUMNS = [
  {
    title: 'Search across direct sources',
    body: 'Enter a job title, company, or skill like "Backend" or "Finance" to pull matching roles from company career platforms and local boards at once.',
  },
  {
    title: 'Check your country label',
    body: 'Select where you live and we read the listing text to flag whether your country appears eligible, restricted, or unverified.',
  },
  {
    title: "Apply on the company's page",
    body: 'When a role looks right, open the original posting directly to confirm the details and submit your application there.',
  },
];

const ELIGIBILITY_LABELS = [
  {
    label: 'Eligible',
    color: '#54F08D',
    body: 'The available listing information indicates that applicants in your selected country may apply. Confirm the requirements with the employer.',
  },
  {
    label: 'Restricted',
    color: '#E2AA6B',
    body: 'The available listing information indicates that your selected country is excluded.',
  },
  {
    label: 'Unverified',
    color: '#F4F4EF',
    body: 'There is not enough reliable information in the listing to determine whether your country is accepted.',
  },
];

export const ProductPage: React.FC<ProductPageProps> = ({ onNavigate, onStartNewSearch }) => {
  const handleLinkClick = (route: AppRoute) => (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    onNavigate(route);
  };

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
      {/* Open Hero */}
      <section className="pt-20 pb-14 sm:pt-32 sm:pb-20">
        <div className="page-shell bp-fade-up">
          <h1 className="text-display max-w-[16ch]">How Bottom Pot works</h1>
          <p className="text-lead mt-6 max-w-[52ch]">
            No profile to build and no CV to upload. Search company hiring pages and local boards
            together, check the country label, and apply on the employer&apos;s own page.
          </p>
        </div>
      </section>

      {/* Open 3-column workflow (Zero 01/02/03 numbers, zero bento boxes) */}
      <section className="pt-8 pb-24 sm:pt-12 sm:pb-36">
        <div className="page-shell">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-12 lg:gap-16">
            {WORKFLOW_COLUMNS.map((item) => (
              <div key={item.title} className="flex flex-col gap-3.5">
                <h2 className="text-[22px] font-semibold tracking-[-0.022em] leading-snug text-[var(--ink)]">
                  {item.title}
                </h2>
                <p className="text-[16px] text-[var(--ink-muted)] leading-relaxed">{item.body}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Full-bleed dark eligibility band (Open columns, zero nested cards) */}
      <section className="bg-[var(--obsidian-bg)] text-[var(--obsidian-ink)] py-24 sm:py-36">
        <div className="page-shell flex flex-col gap-14">
          <h2 className="text-section text-white max-w-[18ch]">What the three labels mean</h2>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-12 lg:gap-16">
            {ELIGIBILITY_LABELS.map((item) => (
              <div key={item.label} className="flex flex-col gap-3.5">
                <h3
                  className="text-[24px] font-semibold tracking-[-0.024em]"
                  style={{ color: item.color }}
                >
                  {item.label}
                </h3>
                <p className="text-[16px] text-[var(--obsidian-muted)] leading-relaxed">
                  {item.body}
                </p>
              </div>
            ))}
          </div>

          <p className="pt-8 border-t border-[var(--obsidian-border)] text-sm text-[var(--obsidian-subtle)] max-w-[64ch]">
            These labels are guidance based on the listing text available to Bottom Pot. The
            employer always makes the final decision.
          </p>
        </div>
      </section>

      {/* Browser shortlist & closing actions */}
      <section className="py-24 sm:py-32">
        <div className="page-shell flex flex-col md:flex-row md:items-end justify-between gap-10">
          <div className="max-w-2xl">
            <h2 className="text-section">Keep promising roles in your browser.</h2>
            <p className="text-lead mt-5 max-w-[48ch]">
              Save jobs to a private shortlist, track whether you have applied, and export your
              matches as CSV or JSON without signing up for anything.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-3 shrink-0">
            <a
              href={routeToPath('search')}
              onClick={handleStartClick}
              className="h-12 px-7 rounded-full inline-flex items-center justify-center text-[15px] font-semibold bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] transition-[background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer select-none"
            >
              Search jobs
            </a>
            <a
              href={routeToPath('sources')}
              onClick={handleLinkClick('sources')}
              className="h-12 px-6 rounded-full inline-flex items-center justify-center text-[15px] font-medium border border-[var(--border-strong)] bg-[var(--surface)] text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-[background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer select-none"
            >
              Explore sources
            </a>
          </div>
        </div>
      </section>
    </div>
  );
};
