import React, { useState } from 'react';
import {
  ArrowUpRight,
  Building2,
  Check,
  Clock,
  Copy,
  Globe2,
  Link2Off,
  Mail,
  PlusCircle,
  ShieldAlert,
  Sparkles,
} from 'lucide-react';
import { toast } from 'sonner';
import { FooterFlickeringGrid } from '../components/FooterFlickeringGrid';
import { DEFAULT_CONTACT_EMAIL, getConfiguredContactEmail } from '../lib/contactConfig';
import { routeToPath, type AppRoute } from '../lib/router';

export interface ContactPageProps {
  onNavigate?: (route: AppRoute) => void;
  contactEmailOverride?: string | null;
}

interface ContactTopic {
  id: string;
  label: string;
  shortDesc: string;
  subject: string;
  body: string;
  icon: 'broken' | 'country' | 'board' | 'removal';
}

const CONTACT_TOPICS: ContactTopic[] = [
  {
    id: 'broken',
    label: 'Report a broken link',
    shortDesc: 'Listing returns 404, expired early, or links to the wrong role.',
    subject: 'Broken listing report',
    body: 'Company:\nRole title:\nListing link:\nWhat happened:\n',
    icon: 'broken',
  },
  {
    id: 'country',
    label: 'Wrong country label',
    shortDesc: 'A role marked eligible, restricted, or unverified needs a closer look.',
    subject: 'Country eligibility correction',
    body: 'Company:\nRole title:\nListing link:\nCountry tested:\nExpected eligibility:\n',
    icon: 'country',
  },
  {
    id: 'board',
    label: 'Suggest a hiring board',
    shortDesc: 'Know a solid employer career page or regional board we should track?',
    subject: 'Board suggestion for Bottom Pot',
    body: 'Company or board name:\nCareers page URL:\nRegion / industry focus:\n',
    icon: 'board',
  },
  {
    id: 'removal',
    label: 'Employer listing removal',
    shortDesc: 'Request fast domain removal or correction for your organization.',
    subject: 'Employer listing removal request',
    body: 'Company name:\nCompany domain:\nListing URLs (or full domain removal):\n',
    icon: 'removal',
  },
];

function renderTopicIcon(kind: ContactTopic['icon']) {
  switch (kind) {
    case 'broken':
      return <Link2Off className="size-4" aria-hidden="true" />;
    case 'country':
      return <Globe2 className="size-4" aria-hidden="true" />;
    case 'board':
      return <PlusCircle className="size-4" aria-hidden="true" />;
    case 'removal':
      return <ShieldAlert className="size-4" aria-hidden="true" />;
  }
}

function buildMailtoHref(email: string, topic?: ContactTopic): string {
  if (!topic) return `mailto:${email}`;
  const params = new URLSearchParams({
    subject: topic.subject,
    body: topic.body,
  });
  return `mailto:${email}?${params.toString()}`;
}

export const ContactPage: React.FC<ContactPageProps> = ({ onNavigate, contactEmailOverride }) => {
  const contactEmail = getConfiguredContactEmail(contactEmailOverride) ?? DEFAULT_CONTACT_EMAIL;
  const [copied, setCopied] = useState(false);
  const [selectedTopicId, setSelectedTopicId] = useState<string>('broken');

  const activeTopic =
    CONTACT_TOPICS.find((t) => t.id === selectedTopicId) ?? CONTACT_TOPICS[0];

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
      {/* Asymmetric Editorial Hero */}
      <section className="pt-20 pb-10 sm:pt-28 sm:pb-14">
        <div className="page-shell max-w-[920px] bp-fade-up">
          <div className="grid grid-cols-1 md:grid-cols-12 gap-6 items-end">
            <div className="md:col-span-8">
              <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full border border-[var(--border)] bg-[var(--surface)] text-xs font-mono text-[var(--ink-muted)] mb-5">
                <span
                  className="size-2 rounded-full bg-[var(--neon)] inline-block"
                  aria-hidden="true"
                />
                <span>Direct inbox · Read by a human</span>
              </div>
              <h1 className="text-display">Get in touch.</h1>
              <p className="text-lead mt-5 max-w-[52ch]">
                Found a broken link, wrong country label, or a board worth adding? Send a message.
                Useful reports help us make Bottom Pot better.
              </p>
            </div>

            <div className="md:col-span-4 md:justify-self-end">
              <div className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] p-4 flex flex-col gap-1.5 text-xs text-[var(--ink-muted)]">
                <div className="inline-flex items-center gap-1.5 font-medium text-[var(--ink)]">
                  <Clock className="size-3.5 text-[var(--ink-subtle)]" aria-hidden="true" />
                  <span>Typical reply window</span>
                </div>
                <p className="leading-relaxed">
                  Usually within 24 to 48 hours. Broken link and employer removal requests are
                  prioritized first.
                </p>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Primary Obsidian Direct-Email Spotlight Card */}
      <section className="pb-10 sm:pb-12">
        <div className="page-shell max-w-[920px]">
          <div
            data-testid="contact-direct-email"
            className="relative overflow-hidden rounded-2xl bg-[var(--obsidian-bg)] text-[var(--obsidian-ink)] border border-[var(--obsidian-border)] p-7 sm:p-11 flex flex-col gap-7"
          >
            <FooterFlickeringGrid colorOverride="#22E568" />

            <div className="relative z-10 flex flex-col gap-3">
              <span className="text-xs font-mono uppercase tracking-wider text-[var(--obsidian-subtle)]">
                Direct email
              </span>
              <h2 className="text-[22px] sm:text-[34px] font-semibold tracking-[-0.028em] text-white break-words">
                {contactEmail}
              </h2>
              <p className="text-[15.5px] text-[var(--obsidian-muted)] max-w-[52ch]">
                Include the company, role title, or listing link if you are reporting a broken
                posting.
              </p>
            </div>

            <div className="relative z-10 flex flex-wrap items-center gap-3">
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

            {/* Interactive Draft Starter Bar inside the Obsidian Card */}
            <div className="relative z-10 pt-5 border-t border-[var(--obsidian-border)] flex flex-col gap-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--obsidian-subtle)]">
                  <Sparkles className="size-3.5 text-[var(--neon)]" aria-hidden="true" />
                  <span>Quick pre-filled subject starter</span>
                </span>
                <a
                  href={buildMailtoHref(contactEmail, activeTopic)}
                  className="inline-flex items-center gap-1 text-xs font-semibold text-[var(--neon)] hover:underline underline-offset-4"
                >
                  <span>Open draft: {activeTopic.subject}</span>
                  <ArrowUpRight className="size-3.5" aria-hidden="true" />
                </a>
              </div>
              <div className="flex flex-wrap gap-2" role="group" aria-label="Choose email topic">
                {CONTACT_TOPICS.map((topic) => {
                  const selected = topic.id === activeTopic.id;
                  return (
                    <button
                      key={topic.id}
                      type="button"
                      onClick={() => setSelectedTopicId(topic.id)}
                      aria-pressed={selected}
                      className={`h-9 px-3.5 rounded-[var(--radius-md)] text-xs font-medium inline-flex items-center gap-1.5 transition-colors cursor-pointer ${
                        selected
                          ? 'bg-white text-[#111211]'
                          : 'border border-[var(--obsidian-border-strong)] bg-white/5 text-[var(--obsidian-muted)] hover:text-white hover:bg-white/10'
                      }`}
                    >
                      {renderTopicIcon(topic.icon)}
                      <span>{topic.label}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* 2x2 Bento Quick-Action Cards */}
      <section className="pb-12 sm:pb-16">
        <div className="page-shell max-w-[920px]">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {CONTACT_TOPICS.map((topic) => (
              <a
                key={topic.id}
                href={buildMailtoHref(contactEmail, topic)}
                className="group rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] hover:border-[var(--border-strong)] hover:bg-[var(--surface-hover)] p-5 sm:p-6 flex flex-col justify-between gap-4 transition-[border-color,background-color,transform] duration-140 ease-out active:scale-[0.99]"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="size-9 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] text-[var(--ink)] inline-flex items-center justify-center shrink-0">
                    {renderTopicIcon(topic.icon)}
                  </div>
                  <ArrowUpRight
                    className="size-4 text-[var(--ink-subtle)] group-hover:text-[var(--ink)] transition-colors shrink-0"
                    aria-hidden="true"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <h3 className="text-base font-semibold text-[var(--ink)] tracking-[-0.015em]">
                    {topic.label}
                  </h3>
                  <p className="text-sm text-[var(--ink-muted)] leading-relaxed">
                    {topic.shortDesc}
                  </p>
                </div>
              </a>
            ))}
          </div>
        </div>
      </section>

      {/* Employer Takedown & Quick Reference Strip */}
      <section className="pb-24 sm:pb-32">
        <div className="page-shell max-w-[920px]">
          <div className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--surface)] p-6 sm:p-7 flex flex-col sm:flex-row sm:items-center justify-between gap-5">
            <div className="flex items-start gap-3.5">
              <div className="size-9 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg)] text-[var(--ink)] inline-flex items-center justify-center shrink-0 mt-0.5">
                <Building2 className="size-4" aria-hidden="true" />
              </div>
              <div>
                <h2 className="text-sm font-semibold text-[var(--ink)]">
                  Representing an employer?
                </h2>
                <p className="text-sm text-[var(--ink-muted)] mt-1 max-w-[52ch]">
                  Need your company listings removed or corrected? View our removal process or
                  email us directly and we will take care of it promptly.
                </p>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-3 shrink-0">
              <a
                href="/takedown"
                className="h-10 px-4 rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--bg)] hover:bg-[var(--surface-hover)] text-xs font-semibold text-[var(--ink)] inline-flex items-center gap-1.5 transition-colors"
              >
                <span>Removal process</span>
                <ArrowUpRight className="size-3.5" aria-hidden="true" />
              </a>
              <a
                href={routeToPath('changelog')}
                onClick={handleRouteClick('changelog')}
                className="h-10 px-4 rounded-[var(--radius-md)] border border-[var(--border)] bg-transparent hover:bg-[var(--surface-hover)] text-xs font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] inline-flex items-center gap-1.5 transition-colors"
              >
                <span>See recent updates</span>
              </a>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
};
