import React, { useState } from 'react';
import { ArrowUpRight, Check, Copy, Mail } from 'lucide-react';
import { toast } from 'sonner';
import { DEFAULT_CONTACT_EMAIL, getConfiguredContactEmail } from '../lib/contactConfig';
import { routeToPath, type AppRoute } from '../lib/router';

export interface ContactPageProps {
  onNavigate?: (route: AppRoute) => void;
  contactEmailOverride?: string | null;
}

interface ContactReason {
  id: string;
  title: string;
  description: string;
  subject: string;
  body: string;
}

const CONTACT_REASONS: ContactReason[] = [
  {
    id: 'broken',
    title: 'Report a broken link',
    description: 'Listing returns 404, closed early, or sends you to the wrong page.',
    subject: 'Broken listing report',
    body: 'Company:\nRole title:\nListing link:\nWhat happened:\n',
  },
  {
    id: 'country',
    title: 'Wrong country label',
    description: 'A role marked Eligible, Restricted, or Unverified does not match the posting.',
    subject: 'Country eligibility correction',
    body: 'Company:\nRole title:\nListing link:\nCountry tested:\nExpected label:\n',
  },
  {
    id: 'board',
    title: 'Suggest a hiring board',
    description: 'Share a company career page or local board worth adding to Bottom Pot.',
    subject: 'Board suggestion for Bottom Pot',
    body: 'Company or board name:\nCareers page URL:\nRegion:\n',
  },
  {
    id: 'removal',
    title: 'Employer listing removal',
    description: 'Request fast removal or correction for roles belonging to your company.',
    subject: 'Employer listing removal request',
    body: 'Company name:\nCompany domain:\nListing URLs (or full domain removal):\n',
  },
];

function buildMailtoHref(email: string, reason: ContactReason): string {
  const params = new URLSearchParams({
    subject: reason.subject,
    body: reason.body,
  });
  return `mailto:${email}?${params.toString()}`;
}

export const ContactPage: React.FC<ContactPageProps> = ({ onNavigate, contactEmailOverride }) => {
  const contactEmail = getConfiguredContactEmail(contactEmailOverride) ?? DEFAULT_CONTACT_EMAIL;
  const [copied, setCopied] = useState(false);

  const handleCopy = () => {
    if (navigator.clipboard) {
      navigator.clipboard.writeText(contactEmail).catch(() => {});
    }
    setCopied(true);
    toast.success(`Copied ${contactEmail}`);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleRouteClick = (route: AppRoute) => (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (!onNavigate) return;
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    onNavigate(route);
  };

  return (
    <div className="w-full" data-testid="contact-page">
      <section className="pt-20 pb-12 sm:pt-32 sm:pb-16">
        <div className="page-shell max-w-[780px] bp-fade-up">
          <h1 className="text-display">Get in touch.</h1>
          <p className="text-lead mt-5 max-w-[54ch]">
            Found a broken link, wrong country label, or a board worth adding? Send a message.
            Useful reports help us make Bottom Pot better.
          </p>
        </div>
      </section>

      <section className="pb-28 sm:pb-36">
        <div className="page-shell max-w-[780px] flex flex-col gap-16">
          {/* Calm single obsidian direct-email card */}
          <div
            data-testid="contact-direct-email"
            className="rounded-2xl bg-[var(--obsidian-bg)] text-[var(--obsidian-ink)] border border-[var(--obsidian-border)] p-8 sm:p-12 flex flex-col gap-7"
          >
            <div className="flex flex-col gap-2.5">
              <h2 className="text-[22px] sm:text-[32px] font-semibold tracking-[-0.028em] text-white break-words">
                {contactEmail}
              </h2>
              <p className="text-[15.5px] text-[var(--obsidian-muted)] max-w-[48ch] leading-relaxed">
                Include the company, role title, or listing link if you are reporting a broken
                posting.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-3">
              <a
                href={`mailto:${contactEmail}`}
                className="h-11 px-6 rounded-full inline-flex items-center gap-2 text-sm font-semibold bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] transition-[background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none"
              >
                <Mail className="size-4" aria-hidden="true" />
                <span>Send an email</span>
              </a>
              <button
                type="button"
                onClick={handleCopy}
                className="h-11 px-5 rounded-full inline-flex items-center gap-2 text-sm font-medium border border-[var(--obsidian-border-strong)] bg-[var(--obsidian-surface-2)] text-[var(--obsidian-ink)] hover:bg-white/10 transition-[background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer"
              >
                {copied ? (
                  <Check className="size-4 text-[var(--neon)]" aria-hidden="true" />
                ) : (
                  <Copy className="size-4" aria-hidden="true" />
                )}
                <span>{copied ? 'Copied' : 'Copy address'}</span>
              </button>
            </div>
          </div>

          {/* Open hairline list of pre-filled email shortcuts (matches About/Privacy/Terms restraint) */}
          <div className="flex flex-col gap-5">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              Common reasons to write
            </h2>
            <div className="border-t border-[var(--border)]">
              {CONTACT_REASONS.map((reason) => (
                <a
                  key={reason.id}
                  href={buildMailtoHref(contactEmail, reason)}
                  className="group py-5 border-b border-[var(--border)] flex items-start justify-between gap-6 transition-colors hover:text-[var(--ink)]"
                >
                  <div className="flex flex-col gap-1">
                    <span className="text-[16.5px] font-medium tracking-[-0.012em] text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                      {reason.title}
                    </span>
                    <span className="text-[15.5px] text-[var(--ink-muted)] leading-relaxed">
                      {reason.description}
                    </span>
                  </div>
                  <ArrowUpRight
                    className="size-4 mt-1 shrink-0 text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors"
                    aria-hidden="true"
                  />
                </a>
              ))}
            </div>
          </div>

          {/* Quiet employer removal & changelog note */}
          <div className="flex flex-col gap-3">
            <h2 className="text-[21px] font-semibold tracking-[-0.02em] text-[var(--ink)]">
              For employers
            </h2>
            <p className="text-[16px] text-[var(--ink-muted)] leading-relaxed">
              Every email goes straight to a real inbox and is usually answered within 24 to 48
              hours. If you represent an employer and want listings removed or updated, you can
              review our{' '}
              <a
                href={routeToPath('takedown')}
                onClick={handleRouteClick('takedown')}
                className="text-[var(--ink)] underline underline-offset-4 decoration-[var(--border-strong)] hover:text-[var(--neon-text)] transition-colors"
              >
                listing removal page
              </a>{' '}
              or see recent updates in the{' '}
              <a
                href={routeToPath('changelog')}
                onClick={handleRouteClick('changelog')}
                className="text-[var(--ink)] underline underline-offset-4 decoration-[var(--border-strong)] hover:text-[var(--neon-text)] transition-colors"
              >
                changelog
              </a>
              .
            </p>
          </div>
        </div>
      </section>
    </div>
  );
};
