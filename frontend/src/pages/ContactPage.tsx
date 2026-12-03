import React, { useState } from 'react';
import { Check, Copy, Mail } from 'lucide-react';
import { toast } from 'sonner';
import { DEFAULT_CONTACT_EMAIL, getConfiguredContactEmail } from '../lib/contactConfig';
import type { AppRoute } from '../lib/router';

export interface ContactPageProps {
  onNavigate?: (route: AppRoute) => void;
  contactEmailOverride?: string | null;
}

export const ContactPage: React.FC<ContactPageProps> = ({ contactEmailOverride }) => {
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

  return (
    <div className="w-full">
      <section className="pt-20 pb-12 sm:pt-32 sm:pb-16">
        <div className="page-shell max-w-[780px] bp-fade-up">
          <h1 className="text-display">Get in touch.</h1>
          <p className="text-lead mt-6 max-w-[52ch]">
            Found a broken link, wrong country label, or a board worth adding? Send a message.
            Useful reports help us make Bottom Pot better.
          </p>
        </div>
      </section>

      <section className="pb-28 sm:pb-36">
        <div className="page-shell max-w-[780px]">
          <div
            data-testid="contact-direct-email"
            className="rounded-2xl bg-[var(--obsidian-bg)] text-[var(--obsidian-ink)] border border-[var(--obsidian-border)] p-8 sm:p-12 flex flex-col gap-7"
          >
            <div className="flex flex-col gap-2.5">
              <h2 className="text-[22px] sm:text-[32px] font-semibold tracking-[-0.028em] text-white break-words">
                {contactEmail}
              </h2>
              <p className="text-[15.5px] text-[var(--obsidian-muted)] max-w-[48ch]">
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
        </div>
      </section>
    </div>
  );
};
