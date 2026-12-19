import React from 'react';
import { Mail } from 'lucide-react';
import { DEFAULT_CONTACT_EMAIL, getConfiguredContactEmail } from '../lib/contactConfig';
import { routeToPath, type AppRoute } from '../lib/router';

export interface TermsPageProps {
  onNavigate?: (route: AppRoute) => void;
  contactEmailOverride?: string | null;
}

const LAST_UPDATED = 'December 19, 2026';

export const TermsPage: React.FC<TermsPageProps> = ({
  onNavigate,
  contactEmailOverride,
}) => {
  const contactEmail = getConfiguredContactEmail(contactEmailOverride) ?? DEFAULT_CONTACT_EMAIL;

  const handleLinkClick = (route: AppRoute) => (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (!onNavigate) return;
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    onNavigate(route);
  };

  return (
    <div className="w-full">
      <section className="pt-20 pb-12 sm:pt-32 sm:pb-16">
        <div className="page-shell max-w-[780px] bp-fade-up">
          <h1 className="text-display">Terms of Service</h1>
          <p className="text-sm text-[var(--ink-subtle)] mt-4">Last updated: {LAST_UPDATED}</p>
          <p className="text-lead mt-5 max-w-[54ch]">
            These terms explain what Bottom Pot does, what we do not promise, and how we ask you to
            use the site.
          </p>
        </div>
      </section>

      <section className="pb-28 sm:pb-36">
        <div className="page-shell max-w-[780px] flex flex-col gap-12">
          <div data-testid="terms-summary-box" className="flex flex-col gap-3">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              In plain words
            </h2>
            <ul className="list-disc pl-5 space-y-2 text-[16px] text-[var(--ink-muted)] leading-relaxed">
              <li>Bottom Pot gathers public job listings, but we are not an employer or recruiter.</li>
              <li>Job details can be wrong or closed, so always verify details with the employer.</li>
              <li>Country and work labels are a guide, not a hiring or legal guarantee.</li>
              <li>Use the site for your own job search and follow our request limits.</li>
            </ul>
          </div>

          <div className="flex flex-col gap-3">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              What Bottom Pot is
            </h2>
            <p className="text-[16px] text-[var(--ink-muted)] leading-relaxed">
              Bottom Pot is operated by Richmond Olorunsogo. It collects public job listings from
              hiring platforms, Nigerian job boards, and company career pages so you can search
              them in one place. We are a search tool only. We are not an employer, staffing firm,
              or recruiter, and we do not endorse or guarantee any job, company, or employer.
            </p>
          </div>

          <div className="flex flex-col gap-3">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              Listings can be out of date or wrong
            </h2>
            <p className="text-[16px] text-[var(--ink-muted)] leading-relaxed">
              Jobs close fast, and outside pages change without warning. Pay, job title, work setup,
              and deadlines shown here may be incomplete, delayed, or inaccurate. Always check the
              official employer posting before applying or making any career decision.
            </p>
          </div>

          <div className="flex flex-col gap-3">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              Eligibility labels are a guide, not a guarantee
            </h2>
            <p className="text-[16px] text-[var(--ink-muted)] leading-relaxed">
              Country labels, work tags, and source quotes are best-effort hints built from job
              text. Only the hiring company can confirm whether your country, visa, or work setup
              qualifies for a role.
            </p>
          </div>

          <div className="flex flex-col gap-3">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              Fair use and limits
            </h2>
            <p className="text-[16px] text-[var(--ink-muted)] leading-relaxed">
              Please use Bottom Pot for personal job hunting. The site has rate limits on searches
              and eligibility checks so everyone gets fair access. Do not run bots, scrape our
              search endpoints, or send automated traffic. All rights in the Bottom Pot software,
              interface, and site code are reserved by Richmond Olorunsogo. Job descriptions,
              trademarks, logos, and external links belong to their respective owners.
            </p>
          </div>

          <div className="flex flex-col gap-3">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              Employer takedowns and optional alerts
            </h2>
            <p className="text-[16px] text-[var(--ink-muted)] leading-relaxed">
              Employers who want their public listings removed or blocked from future indexing can
              request removal anytime on our{' '}
              <a
                href={routeToPath('takedown')}
                onClick={handleLinkClick('takedown')}
                className="underline underline-offset-4 text-[var(--ink)] hover:text-[var(--accent)] inline-flex items-center max-md:min-h-11 max-md:min-w-11"
              >
                Employer takedown page
              </a>
              . If you opt in to optional job alerts, you may unsubscribe or delete your email
              record anytime.
            </p>
          </div>

          <div className="flex flex-col gap-3 pt-4 border-t border-[var(--border)]">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              Contact
            </h2>
            <p className="text-[16px] text-[var(--ink-muted)] leading-relaxed">
              Questions or feedback about these terms are welcome by email.
            </p>
            <div className="flex flex-wrap items-center gap-3 pt-2">
              <a
                href={`mailto:${contactEmail}`}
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
