import React from 'react';
import { MinusIcon, PlusIcon } from 'lucide-react';
import {
  Accordion,
  AccordionContent,
  AccordionItem,
  AccordionTrigger,
} from '../components/ui/accordion';
import { DEFAULT_CONTACT_EMAIL, getConfiguredContactEmail } from '../lib/contactConfig';
import { routeToPath, type AppRoute } from '../lib/router';

interface AboutPageProps {
  onNavigate: (route: AppRoute) => void;
  onStartNewSearch?: () => void;
}

const FAQ_ITEMS: Array<{
  value: string;
  question: string;
  answer: string;
}> = [
  {
    value: 'remote-anywhere',
    question: 'Does remote mean I can work from anywhere?',
    answer:
      'Not always. Plenty of remote roles only hire in a single country or timezone band, so check the eligibility label and confirm the final requirements with the employer.',
  },
  {
    value: 'eligibility-labels',
    question: 'What do Eligible, Restricted and Unverified mean?',
    answer:
      'Eligible means the available listing information indicates your selected country may be accepted. Restricted means the listing indicates that country is excluded. Unverified means there is not enough reliable information to tell. These labels are guidance, not an employer decision.',
  },
  {
    value: 'salary-details',
    question: 'Why do some roles leave pay blank?',
    answer:
      'We only show salary details when the employer publishes them. If a listing does not include pay information, we leave it blank instead of guessing.',
  },
  {
    value: 'account-needed',
    question: 'Do I need an account?',
    answer:
      'No. You can search, bookmark roles, track application stages, and export your shortlist without signing up.',
  },
  {
    value: 'saved-jobs-sync',
    question: 'Are my saved jobs synced across devices?',
    answer:
      'No. Your shortlist and application stages stay locally in the browser you saved them in.',
  },
  {
    value: 'where-listings-come-from',
    question: 'Where do the job listings come from?',
    answer:
      'Bottom Pot searches 10 hiring platforms and 3 selected job boards. The hiring platforms host career pages for individual employers; they are not 10 individual employers.',
  },
  {
    value: 'broken-listing',
    question: 'What should I do if a listing looks wrong or the link is broken?',
    answer:
      'Email us with the job title, company, and listing link so we can investigate and fix it.',
  },
];

export const AboutPage: React.FC<AboutPageProps> = ({ onNavigate, onStartNewSearch }) => {
  const contactEmail = getConfiguredContactEmail() ?? DEFAULT_CONTACT_EMAIL;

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
      <section className="pt-20 pb-10 sm:pt-32 sm:pb-14">
        <div className="page-shell max-w-[780px] bp-fade-up">
          <h1 className="text-display">Why I built Bottom Pot</h1>
        </div>
      </section>

      <section className="pb-24 sm:pb-36">
        <div className="page-shell max-w-[780px] flex flex-col gap-20">
          {/* Open editorial founder prose (zero gray card wrapper) */}
          <div className="flex flex-col gap-6 text-[18px] sm:text-[20px] leading-[1.66] tracking-[-0.01em] text-[var(--ink-muted)]">
            <p>
              Job hunting from Nigeria gets exhausting in a very specific way. You spot a
              &ldquo;Remote&rdquo; role that fits your background, spend twenty minutes adjusting
              your CV, and only find out halfway through the form that the company only hires in the
              US or EU.
            </p>
            <p>
              Then you&apos;re back to juggling tabs: company career pages on Greenhouse and Ashby
              in one window, Jobberman and MyJobMag in another, and half a dozen sites asking you to
              create an account just to save a link for later.
            </p>
            <p>
              I built Bottom Pot for myself first so I could search company hiring pages and local
              boards in one box, check what a listing actually says about my country before
              clicking, and keep a shortlist in my browser without signing up for anything.
            </p>
            <p>
              It won&apos;t fabricate salary numbers or guarantee you an interview, because no
              search tool can. It just cuts out the dead ends so you spend your energy on roles
              worth opening.
            </p>

            <div className="mt-4 pt-7 border-t border-[var(--border)] flex flex-wrap items-center justify-between gap-4">
              <strong className="text-[18px] font-semibold text-[var(--ink)]">Richmond</strong>
              <a
                href={`mailto:${contactEmail}`}
                className="text-[15px] font-medium text-[var(--neon-text)] hover:underline underline-offset-4"
              >
                {contactEmail}
              </a>
            </div>
          </div>

          {/* Open hairline FAQ accordion */}
          <div className="flex flex-col gap-6">
            <h2 className="text-title text-[28px] sm:text-[36px] tracking-[-0.03em]">
              Common questions
            </h2>
            <Accordion multiple className="border-t border-[var(--border)]">
              {FAQ_ITEMS.map((item) => (
                <AccordionItem
                  key={item.value}
                  value={item.value}
                  className="border-b border-[var(--border)]"
                >
                  <AccordionTrigger className="py-5 max-md:min-h-12 hover:no-underline transition-colors cursor-pointer *:data-[slot=accordion-trigger-icon]:hidden items-center gap-4 text-[var(--ink)]">
                    <span className="text-[16.5px] font-medium tracking-[-0.012em] text-[var(--ink)] pr-2 text-left">
                      {item.question}
                    </span>
                    <PlusIcon
                      className="text-[var(--ink-muted)] ml-auto size-4 shrink-0 group-aria-expanded/accordion-trigger:hidden"
                      aria-hidden="true"
                    />
                    <MinusIcon
                      className="text-[var(--ink)] ml-auto hidden size-4 shrink-0 group-aria-expanded/accordion-trigger:inline"
                      aria-hidden="true"
                    />
                  </AccordionTrigger>
                  <AccordionContent
                    keepMounted
                    className="pb-6 pt-0 text-[15.5px] text-[var(--ink-muted)] leading-relaxed max-w-[62ch]"
                  >
                    <p>{item.answer}</p>
                  </AccordionContent>
                </AccordionItem>
              ))}
            </Accordion>

            <div className="flex flex-wrap items-center gap-3 pt-6">
              <a
                href={routeToPath('search')}
                onClick={handleStartClick}
                className="h-11 px-6 rounded-full inline-flex items-center text-sm font-semibold bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] transition-[background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer"
              >
                Start searching
              </a>
              <a
                href={routeToPath('product')}
                onClick={handleLinkClick('product')}
                className="h-11 px-5 rounded-full inline-flex items-center text-sm font-medium border border-[var(--border-strong)] bg-[var(--surface)] text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-[background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer"
              >
                How it works
              </a>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
};
