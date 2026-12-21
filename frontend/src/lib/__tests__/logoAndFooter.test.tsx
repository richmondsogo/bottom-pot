import { describe, it, expect, vi } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { LogoLockup, LogoSymbol } from '../../components/BottomPotLogo';
import { Footer } from '../../components/Footer';
import { Header } from '../../components/Header';
import { AdminLogin } from '../../components/AdminLogin';

describe('Brandmarks, Multi-Page Header, and Editorial 3-Column Footer', () => {
  it('renders LogoLockup and LogoSymbol with both light and dark (.dark) optical cuts and respects aria-hidden vs role="img"', () => {
    const standaloneLockup = renderToStaticMarkup(
      <LogoLockup className="h-[18px] sm:h-7 w-auto" />
    );
    expect(standaloneLockup).toContain('role="img"');
    expect(standaloneLockup).toContain('aria-label="Bottom Pot"');
    expect(standaloneLockup).not.toContain('aria-hidden="true"');
    expect(standaloneLockup).toContain('dark:hidden');
    expect(standaloneLockup).toContain('fill="var(--logo-symbol, #1A382B)"');
    expect(standaloneLockup).toContain('M171.05 116H236V140H171.05');
    expect(standaloneLockup).toContain('hidden dark:block');
    expect(standaloneLockup).toContain('M171.2 117H236V139H171.2');

    const hiddenLockup = renderToStaticMarkup(
      <LogoLockup className="h-[18px] sm:h-7 w-auto" aria-hidden="true" />
    );
    expect(hiddenLockup).toContain('aria-hidden="true"');
    expect(hiddenLockup).not.toContain('role="img"');
    expect(hiddenLockup).not.toContain('aria-label=');

    const standaloneSymbol = renderToStaticMarkup(
      <LogoSymbol className="h-4 w-auto" title="Bottom Pot symbol" />
    );
    expect(standaloneSymbol).toContain('role="img"');
    expect(standaloneSymbol).toContain('aria-label="Bottom Pot symbol"');

    const hiddenSymbol = renderToStaticMarkup(
      <LogoSymbol className="h-4 w-auto" aria-hidden="true" />
    );
    expect(hiddenSymbol).toContain('aria-hidden="true"');
    expect(hiddenSymbol).not.toContain('role="img"');
  });

  it('renders unified Header navigation and AdminLogin LogoSymbol without BP monogram tile', () => {
    const headerHtml = renderToStaticMarkup(
      <Header
        activeRoute="home"
        onNavigate={() => {}}
        onOpenShortcuts={() => {}}
        onOpenCommand={() => {}}
        theme="light"
        onToggleTheme={() => {}}
        mode="user"
      />
    );
    expect(headerHtml).toContain('aria-label="Bottom Pot home"');
    expect(headerHtml).toContain('href="/"');
    expect(headerHtml).toContain('href="/app"');
    expect(headerHtml).toContain('href="/product"');
    expect(headerHtml).toContain('href="/sources"');
    expect(headerHtml).toContain('href="/about"');
    expect(headerHtml).not.toContain('href="#');
    expect(headerHtml).toContain('viewBox="20 52 216 152"');
    expect(headerHtml).not.toContain('>BP<');
    expect(headerHtml).toContain('Search jobs');
    expect(headerHtml).toContain('bp-burger-line');

    const loginHtml = renderToStaticMarkup(<AdminLogin onLoginSuccess={() => {}} />);
    expect(loginHtml).toContain('viewBox="20 52 216 152"');
    expect(loginHtml).toContain('role="img"');
    expect(loginHtml).toContain('Admin sign in');
    expect(loginHtml).toContain('Sign in');
    expect(loginHtml).not.toContain('>ADMIN<');
    expect(loginHtml).not.toContain('>BP<');
  });

  it('renders Footer with real multi-page links, zero dead or # links, and compliant button spacing', () => {
    const onNavigate = vi.fn();
    const onNewSearch = vi.fn();
    const onOpenShortcuts = vi.fn();

    const footerHtml = renderToStaticMarkup(
      <Footer
        activeRoute="search"
        onNavigate={onNavigate}
        onNewSearch={onNewSearch}
        onOpenShortcuts={onOpenShortcuts}
        contactEmailOverride={null}
      />
    );

    expect(footerHtml).toContain('viewBox="20 52 216 152"');
    expect(footerHtml).toContain(
      'We pull live roles from company hiring pages and local job boards, with country checks before you click.'
    );
    expect(footerHtml).toContain('© 2026 Bottom Pot');
    expect(footerHtml).toContain('href="https://logo.dev"');
    expect(footerHtml).toContain('Logos provided by Logo.dev');
    expect(footerHtml).toContain('Scraped from the bottom of the pot.');
    expect(footerHtml).toContain('data-testid="footer-flickering-grid"');
    expect(footerHtml).toContain('aria-hidden="true"');

    expect(footerHtml).toContain('>Product<');
    expect(footerHtml).toContain('href="/app"');
    expect(footerHtml).toContain('>Search<');
    expect(footerHtml).toContain('href="/product"');
    expect(footerHtml).toContain('>How it works<');
    expect(footerHtml).toContain('href="/sources"');
    expect(footerHtml).toContain('>Sources<');

    expect(footerHtml).toContain('>Company<');
    expect(footerHtml).toContain('href="/about"');
    expect(footerHtml).toContain('>About<');
    expect(footerHtml).toContain('href="/contact"');
    expect(footerHtml).toContain('>Contact<');
    expect(footerHtml).toContain('href="/privacy"');
    expect(footerHtml).toContain('>Privacy<');
    expect(footerHtml).toContain('href="/terms"');
    expect(footerHtml).toContain('>Terms<');
    expect(footerHtml).toContain('Shortcuts (?)');

    expect(footerHtml).not.toContain('Popular regions');
    expect(footerHtml).not.toContain('>Project<');
    expect(footerHtml).not.toMatch(/github\.com/i);
    expect(footerHtml).not.toContain('>GitHub<');
    expect(footerHtml).not.toContain('mailto:');

    const footerWithDefaultEmailHtml = renderToStaticMarkup(
      <Footer
        activeRoute="home"
        onNavigate={onNavigate}
      />
    );
    expect(footerWithDefaultEmailHtml).toContain('href="mailto:richmondsogo@gmail.com"');
    expect(footerWithDefaultEmailHtml).toContain('richmondsogo@gmail.com');

    // Zero # anchors and zero dead placeholder links
    expect(footerHtml).not.toContain('href="#');
    for (const deadLink of ['Project', 'GitHub', 'Careers', 'Blog', 'Status']) {
      expect(footerHtml).not.toContain(`>${deadLink}<`);
    }

    // Compact 2-column layout for footer link groups (Product & Company)
    expect(footerHtml).toContain('grid-cols-2');

    // All footer buttons include h-8 px-3 and mobile >=44px tap targets
    const buttonMatches = footerHtml.match(/<button[^>]*>/g) || [];
    expect(buttonMatches.length).toBe(1);
    for (const btnTag of buttonMatches) {
      expect(btnTag).toContain('h-8');
      expect(btnTag).toContain('px-3');
      expect(btnTag).toContain('max-md:h-11');
      expect(btnTag).toContain('max-md:min-w-11');
    }

    // All footer anchor links include mobile >=44px tap targets (including /changelog)
    const linkMatches = footerHtml.match(/<a[^>]*>/g) || [];
    expect(linkMatches.length).toBe(9);
    for (const linkTag of linkMatches) {
      expect(linkTag).toContain('max-md:min-h-11');
      expect(linkTag).toContain('max-md:min-w-11');
    }
  });
});
