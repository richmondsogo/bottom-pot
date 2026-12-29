import React from 'react';
import { Button } from '../components/ui/button';
import { routeToPath, type AppRoute } from '../lib/router';

export interface NotFoundPageProps {
  onNavigate?: (route: AppRoute) => void;
  onStartNewSearch?: () => void;
}

export const NotFoundPage: React.FC<NotFoundPageProps> = ({
  onNavigate,
  onStartNewSearch,
}) => {
  const requestedPath = typeof window !== 'undefined' ? window.location.pathname : '';

  const handleLinkClick = (route: AppRoute) => (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (!onNavigate) return;
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    onNavigate(route);
  };

  const handleBrowseClick = (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    if (onStartNewSearch) {
      e.preventDefault();
      onStartNewSearch();
    } else if (onNavigate) {
      e.preventDefault();
      onNavigate('search');
    }
  };

  return (
    <div className="w-full" data-testid="not-found-page">
      <section className="pt-20 pb-28 sm:pt-32 sm:pb-36">
        <div className="page-shell max-w-[780px] bp-fade-up">
          <h1 className="text-display">Page not found</h1>
          <p className="text-lead mt-5 max-w-[54ch]">
            This link does not exist on Bottom Pot or may have moved. You can jump straight into
            live open roles or head back to the homepage.
          </p>
          {requestedPath && requestedPath !== '/' && requestedPath !== '/404' && (
            <p className="mt-4 text-sm font-mono text-[var(--ink-subtle)] break-all">
              {requestedPath}
            </p>
          )}
          <div className="mt-8 flex flex-wrap items-center gap-4">
            <Button
              render={<a href={routeToPath('search')} onClick={handleBrowseClick} />}
              className="pressable h-10 px-5 rounded-md bg-[var(--accent)] text-[#090d0a] hover:bg-[var(--accent-hover)] font-medium"
            >
              Browse open roles
            </Button>
            <a
              href={routeToPath('home')}
              onClick={handleLinkClick('home')}
              className="text-sm font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 transition-colors"
            >
              Back to home
            </a>
          </div>
        </div>
      </section>
    </div>
  );
};
