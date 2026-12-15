import React from 'react';
import { Mail } from 'lucide-react';
import { DEFAULT_CONTACT_EMAIL, getConfiguredContactEmail } from '../lib/contactConfig';
import { routeToPath, type AppRoute } from '../lib/router';

export interface TakedownPageProps {
  onNavigate?: (route: AppRoute) => void;
  contactEmailOverride?: string | null;
}

const LAST_UPDATED = 'December 15, 2026';

export const TakedownPage: React.FC<TakedownPageProps> = ({
  onNavigate,
  contactEmailOverride,
}) => {
  const contactEmail = getConfiguredContactEmail(contactEmailOverride) ?? DEFAULT_CONTACT_EMAIL;

  const removalMailto = `mailto:${contactEmail}?${new URLSearchParams({
    subject: 'Employer listing removal request',
    body: 'Company name:\nCompany website domain:\nListing links (or full domain removal):\n',
  }).toString()}`;

  const handleLinkClick = (route: AppRoute) => (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (!onNavigate) return;
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    onNavigate(route);
  };

  return (
    <div className="w-full" data-testid="takedown-page">
      <section className="pt-20 pb-12 sm:pt-32 sm:pb-16">
        <div className="page-shell max-w-[780px] bp-fade-up">
          <h1 className="text-display">Listing removal</h1>
          <p className="text-sm text-[var(--ink-subtle)] mt-4">Last updated: {LAST_UPDATED}</p>
          <p className="text-lead mt-5 max-w-[54ch]">
            If you represent an employer and want a job posting corrected or removed from Bottom
            Pot, send us a short email and we will handle it promptly.
          </p>
        </div>
      </section>

      <section className="pb-28 sm:pb-36">
        <div className="page-shell max-w-[780px] flex flex-col gap-12">
          <div className="flex flex-col gap-3">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              In plain words
            </h2>
            <ul className="list-disc pl-5 space-y-2 text-[16px] text-[var(--ink-muted)] leading-relaxed">
              <li>Bottom Pot only indexes publicly posted job openings and links straight to the employer.</li>
              <li>Any employer can ask to remove a single role or exclude their entire company domain.</li>
              <li>Once confirmed, excluded companies are blocked immediately so future refreshes do not re-add them.</li>
              <li>No account or paperwork is required to make a removal request.</li>
            </ul>
          </div>

          <div className="flex flex-col gap-3">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              What to include in your email
            </h2>
            <ul className="list-disc pl-5 space-y-2.5 text-[16px] text-[var(--ink-muted)] leading-relaxed">
              <li>
                <strong className="font-semibold text-[var(--ink)]">Company name and domain:</strong>{' '}
                For example, your company name and official website domain.
              </li>
              <li>
                <strong className="font-semibold text-[var(--ink)]">Scope of removal:</strong> Let
                us know whether you want one specific listing removed or all current and future
                listings for your company excluded.
              </li>
              <li>
                <strong className="font-semibold text-[var(--ink)]">Listing link (optional):</strong>{' '}
                If you are reporting a single closed or outdated posting, include the link so we can
                find it right away.
              </li>
            </ul>
          </div>

          <div className="flex flex-col gap-3">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              What happens next
            </h2>
            <p className="text-[16px] text-[var(--ink-muted)] leading-relaxed">
              Removal requests are reviewed directly by a human and prioritized ahead of general
              inquiries. When a full-domain opt-out is applied, all existing listings for that
              company are hidden from search immediately and their pages return a permanent removed
              status so search engines drop them too.
            </p>
          </div>

          <div className="flex flex-col gap-3 pt-4 border-t border-[var(--border)]">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              Send a removal request
            </h2>
            <p className="text-[16px] text-[var(--ink-muted)] leading-relaxed">
              Write from a company email address when possible so we can verify and process your
              request faster.
            </p>
            <div className="flex flex-wrap items-center gap-3 pt-2">
              <a
                href={removalMailto}
                className="h-10 max-md:h-11 px-4 rounded-full inline-flex items-center gap-2 text-sm font-medium border border-[var(--border-strong)] bg-[var(--surface)] text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-[background-color,transform] duration-140 ease-out active:scale-[0.97]"
              >
                <Mail className="size-4 text-[var(--ink-muted)]" aria-hidden="true" />
                <span>{contactEmail}</span>
              </a>
              <a
                href={routeToPath('contact')}
                onClick={handleLinkClick('contact')}
                className="h-10 max-md:h-11 px-4 rounded-full inline-flex items-center text-sm font-medium border border-[var(--border)] bg-[var(--bg)] text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-[background-color,transform] duration-140 ease-out active:scale-[0.97]"
              >
                Contact page
              </a>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
};
