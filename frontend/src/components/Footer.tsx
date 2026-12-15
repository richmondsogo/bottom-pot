import React, { useRef } from 'react';
import { LogoSymbol } from './BottomPotLogo';
import { FooterFlickeringGrid } from './FooterFlickeringGrid';
import { getConfiguredContactEmail } from '../lib/contactConfig';
import { routeToPath, type AppRoute } from '../lib/router';

export interface FooterProps {
  activeRoute?: AppRoute;
  onNavigate?: (route: AppRoute) => void;
  onNewSearch?: () => void;
  onOpenShortcuts?: () => void;
  onOpenSavedShortlist?: () => void;
  onLogoEasterEgg?: () => void;
  contactEmailOverride?: string | null;
}

export const Footer: React.FC<FooterProps> = ({
  onNavigate,
  onNewSearch,
  onOpenShortcuts,
  onOpenSavedShortlist,
  onLogoEasterEgg,
  contactEmailOverride,
}) => {
  const logoClicksRef = useRef<number[]>([]);
  const contactEmail = getConfiguredContactEmail(contactEmailOverride);

  const handleLogoTap = () => {
    if (!onLogoEasterEgg) return;
    const now = Date.now();
    const recent = logoClicksRef.current.filter((t) => now - t < 2500);
    recent.push(now);
    logoClicksRef.current = recent;
    if (recent.length >= 5) {
      logoClicksRef.current = [];
      onLogoEasterEgg();
    }
  };

  const handleLinkClick = (route: AppRoute) => (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (!onNavigate) return;
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    onNavigate(route);
  };

  const handleSearchLinkClick = (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    if (onNewSearch) {
      e.preventDefault();
      onNewSearch();
    } else if (onNavigate) {
      e.preventDefault();
      onNavigate('search');
    }
  };

  return (
    <footer className="relative overflow-hidden w-full border-t border-[var(--obsidian-border)] bg-[var(--obsidian-bg)] text-[var(--obsidian-muted)] font-sans">
      <FooterFlickeringGrid colorOverride="#22E568" />

      <div className="page-shell relative z-10 py-6 md:py-24 flex flex-col gap-4 md:gap-16">
        <div className="grid grid-cols-1 md:grid-cols-12 gap-4 md:gap-12 items-start">
          {/* Left: Brand summary + contact email */}
          <div className="md:col-span-6 flex flex-col gap-1.5 md:gap-4 items-start">
            <div
              className="flex items-center gap-2.5 text-white w-fit select-none cursor-pointer"
              onClick={handleLogoTap}
            >
              <LogoSymbol
                className="h-5 w-auto shrink-0 text-[var(--neon)] select-none"
                aria-hidden="true"
              />
              <span className="font-semibold text-base tracking-[-0.022em] text-white">
                Bottom Pot
              </span>
            </div>
            <p className="text-[14px] md:text-[15px] text-[var(--obsidian-muted)] leading-snug md:leading-relaxed max-w-[38ch]">
              We pull live roles from company hiring pages and local job boards, with country
              checks before you click.
            </p>
            {contactEmail && (
              <a
                href={`mailto:${contactEmail}`}
                className="py-1 max-md:py-0 max-md:-my-1.5 max-md:min-h-11 max-md:min-w-11 max-md:inline-flex max-md:items-center text-sm font-medium text-[var(--obsidian-ink)] hover:text-[var(--neon)] underline underline-offset-4 decoration-[var(--obsidian-border-strong)] transition-colors duration-140 ease-out"
              >
                {contactEmail}
              </a>
            )}
          </div>

          {/* Right: Clean 2-column Product & Company link map */}
          <div className="md:col-span-6 grid grid-cols-2 gap-4 sm:gap-12 items-start md:justify-self-end md:w-full md:max-w-[360px]">
            <nav
              aria-label="Product pages"
              className="flex flex-col gap-0 md:gap-2.5 items-start min-w-0"
            >
              <span className="text-[12.5px] md:text-[13px] font-medium text-[var(--obsidian-subtle)] mb-0 md:mb-1">
                Product
              </span>
              <a
                href={routeToPath('search')}
                onClick={handleSearchLinkClick}
                className="py-1 max-md:py-0 max-md:-my-1.5 max-md:min-h-11 max-md:min-w-11 max-md:inline-flex max-md:items-center text-[14.5px] text-[var(--obsidian-muted)] hover:text-white transition-colors duration-140 ease-out whitespace-nowrap"
              >
                Search
              </a>
              <a
                href={routeToPath('product')}
                onClick={handleLinkClick('product')}
                className="py-1 max-md:py-0 max-md:-my-1.5 max-md:min-h-11 max-md:min-w-11 max-md:inline-flex max-md:items-center text-[14.5px] text-[var(--obsidian-muted)] hover:text-white transition-colors duration-140 ease-out whitespace-nowrap"
              >
                How it works
              </a>
              <a
                href={routeToPath('sources')}
                onClick={handleLinkClick('sources')}
                className="py-1 max-md:py-0 max-md:-my-1.5 max-md:min-h-11 max-md:min-w-11 max-md:inline-flex max-md:items-center text-[14.5px] text-[var(--obsidian-muted)] hover:text-white transition-colors duration-140 ease-out whitespace-nowrap"
              >
                Sources
              </a>
              <a
                href={routeToPath('changelog')}
                onClick={handleLinkClick('changelog')}
                className="py-1 max-md:py-0 max-md:-my-1.5 max-md:min-h-11 max-md:min-w-11 max-md:inline-flex max-md:items-center text-[14.5px] text-[var(--obsidian-muted)] hover:text-white transition-colors duration-140 ease-out whitespace-nowrap"
              >
                Changelog
              </a>
              {onOpenSavedShortlist && (
                <button
                  type="button"
                  onClick={onOpenSavedShortlist}
                  className="h-8 max-md:h-11 max-md:-my-1.5 max-md:min-w-11 px-3 -ml-3 rounded-md inline-flex items-center text-[14.5px] text-[var(--obsidian-muted)] hover:text-white hover:bg-white/5 transition-[color,background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer select-none whitespace-nowrap"
                >
                  Saved shortlist
                </button>
              )}
            </nav>

            <nav
              aria-label="Company pages"
              className="flex flex-col gap-0 md:gap-2.5 items-start min-w-0"
            >
              <span className="text-[12.5px] md:text-[13px] font-medium text-[var(--obsidian-subtle)] mb-0 md:mb-1">
                Company
              </span>
              <a
                href={routeToPath('about')}
                onClick={handleLinkClick('about')}
                className="py-1 max-md:py-0 max-md:-my-1.5 max-md:min-h-11 max-md:min-w-11 max-md:inline-flex max-md:items-center text-[14.5px] text-[var(--obsidian-muted)] hover:text-white transition-colors duration-140 ease-out whitespace-nowrap"
              >
                About
              </a>
              <a
                href={routeToPath('contact')}
                onClick={handleLinkClick('contact')}
                className="py-1 max-md:py-0 max-md:-my-1.5 max-md:min-h-11 max-md:min-w-11 max-md:inline-flex max-md:items-center text-[14.5px] text-[var(--obsidian-muted)] hover:text-white transition-colors duration-140 ease-out whitespace-nowrap"
              >
                Contact
              </a>
              <a
                href={routeToPath('privacy')}
                onClick={handleLinkClick('privacy')}
                className="py-1 max-md:py-0 max-md:-my-1.5 max-md:min-h-11 max-md:min-w-11 max-md:inline-flex max-md:items-center text-[14.5px] text-[var(--obsidian-muted)] hover:text-white transition-colors duration-140 ease-out whitespace-nowrap"
              >
                Privacy
              </a>
              <a
                href={routeToPath('terms')}
                onClick={handleLinkClick('terms')}
                className="py-1 max-md:py-0 max-md:-my-1.5 max-md:min-h-11 max-md:min-w-11 max-md:inline-flex max-md:items-center text-[14.5px] text-[var(--obsidian-muted)] hover:text-white transition-colors duration-140 ease-out whitespace-nowrap"
              >
                Terms
              </a>
              {onOpenShortcuts && (
                <button
                  type="button"
                  onClick={onOpenShortcuts}
                  className="h-8 max-md:h-11 max-md:-my-1.5 max-md:min-w-11 px-3 -ml-3 rounded-md inline-flex items-center text-[13.5px] text-[var(--obsidian-subtle)] hover:text-white hover:bg-white/5 transition-[color,background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer select-none whitespace-nowrap"
                >
                  Shortcuts (?)
                </button>
              )}
            </nav>
          </div>
        </div>

        <div className="pt-3 md:pt-6 border-t border-[var(--obsidian-border)] flex flex-col sm:flex-row items-start sm:items-center justify-between gap-0.5 md:gap-2 text-[12.5px] md:text-[13px] text-[var(--obsidian-subtle)]">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0">
            <span className="select-none">© 2026 Bottom Pot</span>
            <span aria-hidden="true">·</span>
            <a
              href="https://logo.dev"
              target="_blank"
              rel="noopener noreferrer"
              className="py-1 max-md:py-0 max-md:-my-2 max-md:min-h-11 max-md:min-w-11 max-md:inline-flex max-md:items-center text-[var(--obsidian-subtle)] hover:text-white underline underline-offset-2 transition-colors duration-140 ease-out"
            >
              Logos provided by Logo.dev
            </a>
          </div>
          <span className="select-none">Scraped from the bottom of the pot.</span>
        </div>
      </div>
    </footer>
  );
};
