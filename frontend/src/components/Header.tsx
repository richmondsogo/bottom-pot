import React, { useEffect, useState } from 'react';
import { isMockModeActive, getMockModeType } from '../lib/mock';
import { HelpCircle, Sun, Moon, Command as CommandIcon } from 'lucide-react';
import { Button } from './ui/button';
import { Kbd } from './ui/kbd';
import { LogoSymbol } from './BottomPotLogo';
import { routeToPath, type AppRoute } from '../lib/router';

export interface HeaderProps {
  activeRoute: AppRoute;
  onNavigate: (route: AppRoute) => void;
  onStartNewSearch?: () => void;
  onOpenShortcuts: () => void;
  onOpenCommand: () => void;
  theme: 'light' | 'dark';
  onToggleTheme: () => void;
  mode?: 'user' | 'admin';
  onLogout?: () => void;
  savedCount?: number;
  onOpenSavedShortlist?: () => void;
  fullWidth?: boolean;
}

const PRIMARY_NAV_ITEMS: Array<{ route: AppRoute; label: string }> = [
  { route: 'product', label: 'How it works' },
  { route: 'sources', label: 'Sources' },
  { route: 'about', label: 'About' },
];

export const Header: React.FC<HeaderProps> = ({
  activeRoute,
  onNavigate,
  onStartNewSearch,
  onOpenShortcuts,
  onOpenCommand,
  theme,
  onToggleTheme,
  mode = 'user',
  onLogout,
  savedCount = 0,
  onOpenSavedShortlist,
  fullWidth = false,
}) => {
  const [mobileMenuRoute, setMobileMenuRoute] = useState<AppRoute | null>(null);
  const mobileMenuOpen = mobileMenuRoute === activeRoute;
  const setMobileMenuOpen = (open: boolean | ((prev: boolean) => boolean)) => {
    setMobileMenuRoute((prev) => {
      const wasOpen = prev === activeRoute;
      const nextOpen = typeof open === 'function' ? open(wasOpen) : open;
      return nextOpen ? activeRoute : null;
    });
  };
  const isMock = isMockModeActive();
  const mockType = getMockModeType();
  const isMac =
    typeof navigator !== 'undefined' && /Mac|iPod|iPhone|iPad/.test(navigator.platform);
  const isWorkspaceRoute = activeRoute === 'search' || activeRoute === 'admin';

  useEffect(() => {
    if (!mobileMenuOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMobileMenuRoute(null);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [mobileMenuOpen]);

  const handleLinkClick = (route: AppRoute) => (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    setMobileMenuOpen(false);
    onNavigate(route);
  };

  const handleOpenSearchClick = (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    setMobileMenuOpen(false);
    if (onStartNewSearch) {
      onStartNewSearch();
    } else {
      onNavigate('search');
    }
  };

  return (
    <>
      <header
        className={`sticky top-0 z-40 w-full ${
          fullWidth ? '' : 'border-b border-[var(--border-subtle)]'
        } bg-[var(--bg)]/85 backdrop-blur-xl transition-colors duration-150`}
        style={{ height: 'var(--header-height)' }}
      >
        <div
          className={
            fullWidth
              ? 'w-full h-full px-4 sm:px-6 flex items-center justify-between gap-4'
              : 'page-shell h-full grid grid-cols-[1fr_auto] md:grid-cols-[1fr_auto_1fr] items-center gap-4'
          }
        >
          {/* Left: Brand mark (+ inline nav in fullWidth workspace mode) */}
          <div className="flex items-center gap-5 min-w-0 justify-self-start">
            <a
              href="/"
              onClick={handleLinkClick('home')}
              className="h-9 max-md:h-11 px-2 -ml-2 rounded-lg inline-flex items-center gap-2.5 select-none cursor-pointer group text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-[color,background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none shrink-0"
              aria-label="Bottom Pot home"
            >
              <LogoSymbol
                className="h-5 w-auto shrink-0 text-[var(--logo-symbol)]"
                aria-hidden="true"
              />
              <span className="font-semibold text-[15.5px] tracking-[-0.024em] text-[var(--ink)]">
                Bottom Pot
              </span>
            </a>

            {fullWidth && (
              <nav
                aria-label="Primary navigation"
                className="hidden md:flex items-center gap-1"
              >
                {PRIMARY_NAV_ITEMS.map(({ route, label }) => {
                  const isActive = activeRoute === route;
                  return (
                    <a
                      key={route}
                      href={routeToPath(route)}
                      onClick={handleLinkClick(route)}
                      aria-current={isActive ? 'page' : undefined}
                      className={`h-8 px-3 rounded-lg inline-flex items-center text-sm border transition-[color,background-color,border-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none select-none cursor-pointer whitespace-nowrap ${
                        isActive
                          ? 'bg-[var(--surface-subtle)] border-[var(--border-strong)] text-[var(--ink)] font-medium'
                          : 'border-transparent text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]'
                      }`}
                    >
                      <span>{label}</span>
                    </a>
                  );
                })}
              </nav>
            )}

            {mode === 'admin' && (
              <span
                className="text-[11px] font-mono font-semibold px-2 py-0.5 rounded-sm border border-[var(--border-strong)] bg-[var(--surface-subtle)] text-[var(--ink)] select-none shrink-0"
                title="Administrator Workspace"
              >
                ADMIN
              </span>
            )}
          </div>

          {/* Center: Clean primary nav (standard non-fullWidth pages) */}
          {!fullWidth && (
            <nav
              aria-label="Primary navigation"
              className="hidden md:flex items-center gap-1 justify-self-center"
            >
              {PRIMARY_NAV_ITEMS.map(({ route, label }) => {
                const isActive = activeRoute === route;
                return (
                  <a
                    key={route}
                    href={routeToPath(route)}
                    onClick={handleLinkClick(route)}
                    aria-current={isActive ? 'page' : undefined}
                    className={`h-9 px-3.5 rounded-lg inline-flex items-center gap-2 text-sm border transition-[color,background-color,border-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none select-none cursor-pointer whitespace-nowrap ${
                      isActive
                        ? 'bg-[var(--surface-subtle)] border-[var(--border-strong)] text-[var(--ink)] font-medium'
                        : 'border-transparent text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]'
                    }`}
                  >
                    <span>{label}</span>
                  </a>
                );
              })}

              {savedCount > 0 && onOpenSavedShortlist && !isWorkspaceRoute && (
                <button
                  type="button"
                  onClick={onOpenSavedShortlist}
                  className="h-9 px-3.5 rounded-lg inline-flex items-center gap-2 text-sm border border-transparent text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-[color,background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none select-none cursor-pointer whitespace-nowrap"
                >
                  <span>Saved</span>
                  <span className="px-1.5 py-0.5 rounded-full text-[11px] font-semibold tabular-nums bg-[var(--accent-tint)] text-[var(--neon-text)]">
                    {savedCount}
                  </span>
                </button>
              )}
            </nav>
          )}

          {/* Right: Search CTA + Theme + Shortcuts + Morphing Mobile Menu */}
          <div className="flex items-center gap-1.5 justify-self-end shrink-0">
            {mode === 'admin' && onLogout && (
              <Button
                variant="ghost"
                size="sm"
                onClick={onLogout}
                className="text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)] h-9 px-3 border border-transparent hover:border-[var(--border)] select-none cursor-pointer"
                title="Log out of admin session"
                aria-label="Log out of admin session"
              >
                Log out
              </Button>
            )}

            {isMock && (
              <span
                className="text-data text-[11px] px-2 py-0.5 rounded-sm border max-md:hidden"
                style={{
                  backgroundColor: 'var(--surface-subtle)',
                  color: 'var(--ink-muted)',
                  borderColor: 'var(--border)',
                }}
                title={
                  mode === 'admin'
                    ? 'Running against offline fixtures (0 Serper calls)'
                    : 'Running against offline fixtures'
                }
              >
                MOCK ({mockType.toUpperCase()})
              </span>
            )}

            {mode === 'admin' && (
              <Button
                variant="ghost"
                size="sm"
                onClick={onOpenCommand}
                className="hidden sm:inline-flex items-center gap-1.5 text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)] h-9 px-3 border border-transparent hover:border-[var(--border)]"
                title={
                  isMac
                    ? 'Commands (⌘K): Open command palette'
                    : 'Commands (Ctrl+K): Open command palette'
                }
                aria-label={
                  isMac
                    ? 'Commands (⌘K): Open command palette'
                    : 'Commands (Ctrl+K): Open command palette'
                }
              >
                <CommandIcon className="size-3.5" aria-hidden="true" />
                <span className="text-small text-[12.5px]">Commands</span>
                <Kbd className="text-[10px] ml-1 px-1 py-0">{isMac ? '⌘K' : 'Ctrl+K'}</Kbd>
              </Button>
            )}

            <Button
              variant="ghost"
              size="icon-sm"
              onClick={onToggleTheme}
              className="max-md:size-11 text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)] border border-transparent hover:border-[var(--border)]"
              title={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
              aria-label="Toggle theme"
            >
              {theme === 'dark' ? (
                <Sun className="size-4" aria-hidden="true" />
              ) : (
                <Moon className="size-4" aria-hidden="true" />
              )}
            </Button>

            {isWorkspaceRoute && (
              <Button
                variant="ghost"
                size="icon-sm"
                onClick={onOpenShortcuts}
                className="max-md:size-11 text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)] border border-transparent hover:border-[var(--border)]"
                title="Keyboard shortcuts & help (?)"
                aria-label="Keyboard shortcuts and help"
              >
                <HelpCircle className="size-4" aria-hidden="true" />
              </Button>
            )}

            {!isWorkspaceRoute && (
              <a
                href="/app"
                onClick={handleOpenSearchClick}
                className="inline-flex items-center justify-center h-9 max-md:h-10 px-4.5 rounded-full bg-[var(--ink)] text-[var(--bg)] text-[13.5px] font-medium tracking-[-0.01em] hover:opacity-90 transition-[opacity,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer select-none whitespace-nowrap"
              >
                Search jobs
              </a>
            )}

            {/* Mobile morphing hamburger -> X button */}
            <button
              type="button"
              onClick={() => setMobileMenuOpen((prev) => !prev)}
              aria-label={mobileMenuOpen ? 'Close navigation menu' : 'Open navigation menu'}
              aria-expanded={mobileMenuOpen}
              aria-controls="bp-mobile-menu"
              className={`md:hidden size-10 rounded-lg inline-flex items-center justify-center border transition-[color,background-color,border-color,transform] duration-140 ease-out active:scale-[0.95] motion-reduce:transform-none cursor-pointer select-none ${
                mobileMenuOpen
                  ? 'bp-burger-open bg-[var(--surface-subtle)] border-[var(--border-strong)] text-[var(--ink)]'
                  : 'border-[var(--border)] bg-[var(--surface)] text-[var(--ink)] hover:bg-[var(--surface-hover)]'
              }`}
            >
              <svg
                width="18"
                height="18"
                viewBox="0 0 18 18"
                fill="none"
                aria-hidden="true"
                className="overflow-visible"
              >
                <line className="bp-burger-line bp-burger-top" x1="2.5" y1="5" x2="15.5" y2="5" />
                <line className="bp-burger-line bp-burger-mid" x1="2.5" y1="9" x2="15.5" y2="9" />
                <line className="bp-burger-line bp-burger-bot" x1="2.5" y1="13" x2="15.5" y2="13" />
              </svg>
            </button>
          </div>
        </div>
      </header>

      {/* Mobile slide-down menu */}
      <div
        id="bp-mobile-menu"
        aria-hidden={!mobileMenuOpen}
        className={`md:hidden fixed left-0 right-0 z-40 border-b border-[var(--border-strong)] bg-[var(--bg)]/96 backdrop-blur-xl px-5 py-4 flex flex-col gap-1 transition-[opacity,transform,visibility] duration-200 ease-[cubic-bezier(0.23,1,0.32,1)] ${
          mobileMenuOpen
            ? 'opacity-100 translate-y-0 visible pointer-events-auto shadow-[var(--shadow-elevated)]'
            : 'opacity-0 -translate-y-2 invisible pointer-events-none'
        }`}
        style={{ top: 'var(--header-height)' }}
      >
        <a
          href="/"
          onClick={handleLinkClick('home')}
          className="h-11 px-3 rounded-lg flex items-center text-[15.5px] font-medium text-[var(--ink)] hover:bg-[var(--surface-hover)]"
        >
          Home
        </a>
        {PRIMARY_NAV_ITEMS.map(({ route, label }) => (
          <a
            key={route}
            href={routeToPath(route)}
            onClick={handleLinkClick(route)}
            className="h-11 px-3 rounded-lg flex items-center text-[15.5px] font-medium text-[var(--ink)] hover:bg-[var(--surface-hover)]"
          >
            {label}
          </a>
        ))}
        {savedCount > 0 && onOpenSavedShortlist && (
          <button
            type="button"
            onClick={() => {
              setMobileMenuOpen(false);
              onOpenSavedShortlist();
            }}
            className="h-11 px-3 rounded-lg flex items-center justify-between text-[15.5px] font-medium text-[var(--ink)] hover:bg-[var(--surface-hover)] text-left"
          >
            <span>Saved shortlist</span>
            <span className="px-2 py-0.5 rounded-full text-xs font-semibold tabular-nums bg-[var(--accent-tint)] text-[var(--neon-text)]">
              {savedCount}
            </span>
          </button>
        )}
        <a
          href={routeToPath('contact')}
          onClick={handleLinkClick('contact')}
          className="h-11 px-3 rounded-lg flex items-center text-[15.5px] font-medium text-[var(--ink)] hover:bg-[var(--surface-hover)]"
        >
          Contact
        </a>
      </div>
    </>
  );
};
