import React from 'react';
import { Mail } from 'lucide-react';
import { DEFAULT_CONTACT_EMAIL, getConfiguredContactEmail } from '../lib/contactConfig';
import { routeToPath, type AppRoute } from '../lib/router';

export interface PrivacyPageProps {
  onNavigate?: (route: AppRoute) => void;
  contactEmailOverride?: string | null;
}

const LAST_UPDATED = 'December 31, 2026';

export const PrivacyPage: React.FC<PrivacyPageProps> = ({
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
          <h1 className="text-display">Privacy Policy</h1>
          <p className="text-sm text-[var(--ink-subtle)] mt-4">Last updated: {LAST_UPDATED}</p>
          <p className="text-lead mt-5 max-w-[54ch]">
            Bottom Pot is operated by Richmond Olorunsogo. This page explains in plain words what
            Bottom Pot receives when you search, what stays on your device, and which outside
            services help run the site.
          </p>
        </div>
      </section>

      <section className="pb-28 sm:pb-36">
        <div className="page-shell max-w-[780px] flex flex-col gap-12">
          <div data-testid="privacy-summary-box" className="flex flex-col gap-3">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              In plain words
            </h2>
            <ul className="list-disc pl-5 space-y-2 text-[16px] text-[var(--ink-muted)] leading-relaxed">
              <li>You do not need an account, password, or email to search or save jobs.</li>
              <li>We do not set visitor cookies when you browse or search.</li>
              <li>
                Your saved jobs, stages, filters, and recent searches stay on your device in your
                browser.
              </li>
              <li>You can email us anytime if you have a privacy question or want help.</li>
            </ul>
          </div>

          <div className="flex flex-col gap-3">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              What we collect when you use the site
            </h2>
            <ul className="list-disc pl-5 space-y-2.5 text-[16px] text-[var(--ink-muted)] leading-relaxed">
              <li>
                <strong className="font-semibold text-[var(--ink)]">Search details:</strong> When
                you search, our server receives the job title, location, work style, post age,
                selected job sources, and the country you chose.
              </li>
              <li>
                <strong className="font-semibold text-[var(--ink)]">Country checks:</strong> When
                you pick or change a country in results, our server checks the country code against
                the listed jobs and returns labels without saving that check.
              </li>
              <li>
                <strong className="font-semibold text-[var(--ink)]">
                  Internet address for rate limits:
                </strong>{' '}
                Our server reads your internet address in memory to block too many requests in a
                short time. We do not store raw internet addresses in our database tables.
              </li>
              <li>
                <strong className="font-semibold text-[var(--ink)]">
                  Server logs and caches:
                </strong>{' '}
                Our server writes search words, errors, and source timings to runtime logs. It also
                keeps temporary search and job-page caches to avoid hitting job sites too hard.
              </li>
              <li>
                <strong className="font-semibold text-[var(--ink)]">
                  Listing issue reports and email:
                </strong>{' '}
                No search page requires your email or name. Clicking &ldquo;Report a problem with
                this listing&rdquo; logs the reported listing ID and a one-way hashed network
                identifier in our review queue to prevent duplicate abuse and flag broken roles, and
                also opens your email app if you want to send extra context.
              </li>
              <li>
                <strong className="font-semibold text-[var(--ink)]">
                  Anonymous product metrics:
                </strong>{' '}
                In live production, we record daily total counts for public page views, searches,
                opened listings, and apply clicks using no cookies, no stored internet addresses,
                and no raw search text.
              </li>
              <li>
                <strong className="font-semibold text-[var(--ink)]">
                  Optional job alerts and your data rights (NDPA, GDPR, PIPEDA):
                </strong>{' '}
                If you explicitly opt in to optional job alerts via our alert endpoint, we store
                only your email address and alert preferences to deliver those alerts. You can
                unsubscribe with one click or delete your email record immediately anytime, or email
                us to request access or deletion.
              </li>
            </ul>
          </div>

          <div className="flex flex-col gap-3">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              What stays on your device and how to clear it
            </h2>
            <p className="text-[16px] text-[var(--ink-muted)] leading-relaxed">
              To keep your place without an account, Bottom Pot saves your theme choice, last search
              fields, selected sources, filters, sort order, up to 5 recent searches, your saved
              shortlist, and clicked job links in your browser. We do not set cookies for ordinary
              visitors. You can clear saved items in the workspace or delete site data anytime in
              your browser settings.
            </p>
          </div>

          <div className="flex flex-col gap-3">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              Services that help us run Bottom Pot
            </h2>
            <ul className="list-disc pl-5 space-y-2.5 text-[16px] text-[var(--ink-muted)] leading-relaxed">
              <li>
                <strong className="font-semibold text-[var(--ink)]">Vercel:</strong> Hosts our
                website and server functions, and runs public page analytics in live production.
              </li>
              <li>
                <strong className="font-semibold text-[var(--ink)]">Neon:</strong> Hosts the cloud
                database holding public company boards, public job listings, and temporary caches.
              </li>
              <li>
                <strong className="font-semibold text-[var(--ink)]">Serper:</strong> Used as search
                fallback when tracked company boards do not return enough matches. It does not
                receive your internet address or chosen applicant country.
              </li>
              <li>
                <strong className="font-semibold text-[var(--ink)]">Logo.dev:</strong> Provides
                company logo images when a listing does not supply one directly.
              </li>
              <li>
                <strong className="font-semibold text-[var(--ink)]">Google Gemini:</strong> Runs
                only in background jobs on public job posting text to verify work setup and country
                eligibility. It never receives visitor search queries, emails, or internet
                addresses.
              </li>
              <li>
                <strong className="font-semibold text-[var(--ink)]">
                  Job sites and employers:
                </strong>{' '}
                When you open an application link, you leave Bottom Pot and follow that company&apos;s
                own privacy policy.
              </li>
            </ul>
          </div>

          <div className="flex flex-col gap-3 pt-4 border-t border-[var(--border)]">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              Questions or changes
            </h2>
            <p className="text-[16px] text-[var(--ink-muted)] leading-relaxed">
              If we update this policy, we will change the &ldquo;Last updated&rdquo; date above.
              Email us directly anytime with privacy questions.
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
