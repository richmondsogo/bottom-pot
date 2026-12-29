import React, { useState, useEffect } from 'react';
import { AlertTriangle, AlertCircle, RefreshCw, Calendar, Edit2 } from 'lucide-react';
import { getSafeErrorDescription } from '../lib/errorMessage';
import { Button } from './ui/button';
import { EyeTracker } from './EyeTracker';
import {
  Empty,
  EmptyHeader,
  EmptyTitle,
  EmptyDescription,
  EmptyContent,
  EmptyMedia,
} from './ui/empty';

interface LoadingStateProps {
  onCancel: () => void;
  statusMessage?: string;
  mode?: 'user' | 'admin';
}

export const LoadingState: React.FC<LoadingStateProps> = ({
  onCancel,
  statusMessage,
  mode = 'user',
}) => {
  const [seconds, setSeconds] = useState(0);

  useEffect(() => {
    const timer = setInterval(() => {
      setSeconds((prev) => prev + 1);
    }, 1000);
    return () => clearInterval(timer);
  }, []);

  return (
    <div className="w-full pb-16">
      {/* Quiet Status Line with Tabular Timer */}
      <div
        role="status"
        aria-live="polite"
        className="flex items-center justify-between py-3 border-b border-[var(--border)] mb-4"
      >
        <div className="flex flex-col gap-0.5">
          <div className="text-sm font-medium text-[var(--ink)]">
            {mode === 'admin' ? 'Searching ATS platforms' : 'Searching for matching jobs'}
          </div>
          <div className="text-xs text-[var(--ink-muted)]">
            {mode === 'admin'
              ? (statusMessage || 'Querying Google indexes for public ATS company boards.')
              : 'Checking available sources for opportunities that match your search.'}
          </div>
        </div>

        <div className="flex items-center gap-3">
          <span className="text-xs tabular-nums text-[var(--ink-muted)]">
            {seconds}s elapsed
          </span>
          <Button
            variant="ghost"
            size="sm"
            onClick={onCancel}
            className="h-8 max-md:h-11 px-3 text-xs border border-[var(--border)] hover:bg-[var(--surface-hover)] text-[var(--ink)] cursor-pointer"
          >
            Cancel
          </Button>
        </div>
      </div>

      {/* Desktop table skeleton matching ResultsTable columns and padding */}
      <div className="hidden md:block w-full overflow-x-auto">
        <table
          className="results-table w-full border-collapse"
          style={{ tableLayout: 'fixed' }}
          aria-label="Loading job listings"
        >
          <colgroup>
            <col style={{ width: 'auto', minWidth: '220px' }} />
            <col style={{ width: '195px' }} />
            <col style={{ width: '165px' }} />
            <col style={{ width: '195px' }} />
            <col style={{ width: '90px' }} />
          </colgroup>

          <thead>
            <tr className="border-b border-[var(--border)] text-left text-xs font-medium text-[var(--ink-muted)]">
              <th scope="col" className="py-3.5 px-3.5 font-medium select-none">Role</th>
              <th scope="col" className="py-3.5 px-3.5 font-medium select-none">Company</th>
              <th scope="col" className="py-3.5 px-3.5 font-medium select-none">Location</th>
              <th scope="col" className="py-3.5 px-3.5 font-medium select-none">Work arrangement &amp; eligibility</th>
              <th scope="col" className="py-3.5 px-3.5 font-medium select-none">Posted</th>
            </tr>
          </thead>

          <tbody>
            {[...Array(6)].map((_, i) => (
              <tr
                key={i}
                className="border-b border-[var(--border-subtle)] animate-pulse motion-reduce:animate-none"
              >
                {/* Role skeleton */}
                <td className="py-3.5 px-3.5 align-middle">
                  <div
                    className="h-4 rounded-sm bg-[var(--surface-subtle)] border border-[var(--border-subtle)]"
                    style={{ width: `${55 + (i % 3) * 15}%` }}
                  />
                </td>

                {/* Company skeleton: Monogram tile + company name */}
                <td className="py-3.5 px-3.5 align-middle">
                  <div className="flex items-center gap-2.5">
                    <div className="size-7 rounded-sm bg-[var(--surface-subtle)] border border-[var(--border-subtle)] shrink-0" />
                    <div className="flex flex-col gap-1.5 flex-1 min-w-0">
                      <div
                        className="h-3.5 rounded-sm bg-[var(--surface-subtle)] border border-[var(--border-subtle)]"
                        style={{ width: `${90 + (i % 2) * 35}px` }}
                      />
                      <div className="h-2.5 w-12 rounded-sm bg-[var(--surface-subtle)] border border-[var(--border-subtle)]" />
                    </div>
                  </div>
                </td>

                {/* Location skeleton */}
                <td className="py-3.5 px-3.5 align-middle">
                  <div
                    className="h-3.5 rounded-sm bg-[var(--surface-subtle)] border border-[var(--border-subtle)]"
                    style={{ width: '110px' }}
                  />
                </td>

                {/* Work model skeleton */}
                <td className="py-3.5 px-3.5 align-middle">
                  <div className="h-5 w-16 rounded-sm bg-[var(--surface-subtle)] border border-[var(--border-subtle)]" />
                </td>

                {/* Posted date skeleton */}
                <td className="py-3.5 px-3.5 align-middle">
                  <div className="h-3.5 w-12 rounded-sm bg-[var(--surface-subtle)] border border-[var(--border-subtle)]" />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* Mobile card skeleton */}
      <div className="block md:hidden flex flex-col divide-y divide-[var(--border-subtle)]">
        {[...Array(5)].map((_, i) => (
          <div key={i} className="py-3 px-1 flex flex-col gap-2 animate-pulse motion-reduce:animate-none">
            <div
              className="h-4 rounded-sm bg-[var(--surface-subtle)] border border-[var(--border-subtle)]"
              style={{ width: `${65 + (i % 3) * 12}%` }}
            />
            <div className="flex items-center gap-2">
              <div className="size-6 rounded-sm bg-[var(--surface-subtle)] border border-[var(--border-subtle)] shrink-0" />
              <div className="h-3.5 w-24 rounded-sm bg-[var(--surface-subtle)] border border-[var(--border-subtle)]" />
              <span className="text-[var(--border-strong)]">·</span>
              <div className="h-3.5 w-16 rounded-sm bg-[var(--surface-subtle)] border border-[var(--border-subtle)]" />
            </div>
            <div className="flex items-center justify-between pt-1">
              <div className="h-4 w-14 rounded-sm bg-[var(--surface-subtle)] border border-[var(--border-subtle)]" />
              <div className="h-3.5 w-12 rounded-sm bg-[var(--surface-subtle)] border border-[var(--border-subtle)]" />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};

interface LowResultsNoteProps {
  hasNarrowingCriteria: boolean;
  onBrowseAll: () => void;
  variant?: 'desktop' | 'mobile';
}

export const LowResultsNote: React.FC<LowResultsNoteProps> = ({
  hasNarrowingCriteria,
  onBrowseAll,
  variant = 'desktop',
}) => (
  <div
    data-testid={variant === 'mobile' ? 'low-results-note-mobile' : 'low-results-note'}
    className={
      variant === 'mobile'
        ? 'mx-1 mt-2 pt-4 pb-12 border-t border-[var(--border-subtle)] text-center'
        : 'mx-4 mt-2 pt-4 pb-8 border-t border-[var(--border-subtle)] text-center shrink-0'
    }
  >
    <p className="max-w-[300px] mx-auto text-[12.5px] leading-relaxed text-[var(--ink-muted)]">
      {hasNarrowingCriteria ? (
        <>
          New roles are added daily. Want to see more?{' '}
          <button
            type="button"
            onClick={onBrowseAll}
            className="font-medium text-[var(--ink)] underline underline-offset-2 decoration-[var(--border-strong)] hover:decoration-[var(--ink)] transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-[var(--accent)] focus-visible:outline-offset-2 rounded-xs"
          >
            Browse all open roles
          </button>
          .
        </>
      ) : (
        'New roles are added daily as more boards sync.'
      )}
    </p>
  </div>
);

interface NoResultsStateProps {
  onWidenDateRange: () => void;
  onClearFilters: () => void;
  onNewSearch: () => void;
  onBrowseAll?: () => void;
  mode?: 'user' | 'admin';
  incomplete?: boolean;
}

export const NoResultsState: React.FC<NoResultsStateProps> = ({
  onWidenDateRange,
  onClearFilters,
  onNewSearch,
  onBrowseAll,
  mode = 'user',
  incomplete = false,
}) => {
  const showDiamondEasterEgg = mode === 'user' && !incomplete;
  let eyebrow: string | null = 'No jobs matched this search';
  let title = 'Keep digging bro.';
  let description =
    'New roles are added daily. Try a related job title, widen the date range, or browse all open roles.';

  if (mode === 'admin') {
    eyebrow = null;
    title = 'No job postings matched your criteria';
    description =
      'We searched target ATS platforms but found no open positions matching your keyword and filters.';
  } else if (incomplete) {
    eyebrow = null;
    title = "We couldn't complete this search.";
    description = 'Some sources did not respond. Try again in a moment, or adjust your search.';
  }

  return (
    <div className="w-full py-16 flex items-center justify-center">
      <Empty
        data-testid="no-results-state"
        className="max-w-md p-8 border border-[var(--border)] bg-[var(--surface)]"
      >
        {showDiamondEasterEgg ? (
          <div className="mb-2 flex justify-center">
            <img
              src="/easter/diamondmeme.jpg"
              alt="Keep digging, you might be one search away"
              className="w-full max-w-[260px] rounded-xl border border-[var(--border)] object-cover shadow-xs"
              loading="lazy"
            />
          </div>
        ) : mode === 'admin' ? (
          <EmptyMedia variant="icon" className="bg-[var(--surface-subtle)] text-[var(--ink-muted)]">
            <AlertCircle className="size-5" />
          </EmptyMedia>
        ) : (
          <div className="mb-1 flex justify-center">
            <EyeTracker />
          </div>
        )}
        <EmptyHeader>
          {eyebrow && (
            <p className="text-xs font-medium text-[var(--ink-muted)]">
              {eyebrow}
            </p>
          )}
          <EmptyTitle className="text-title text-[var(--ink)]">
            {title}
          </EmptyTitle>
          <EmptyDescription className="text-small text-[var(--ink-muted)]">
            {description}
          </EmptyDescription>
        </EmptyHeader>
        <EmptyContent className="flex flex-row flex-wrap items-center justify-center gap-2 pt-2">
          <Button
            variant="outline"
            size="sm"
            onClick={onWidenDateRange}
            className="max-md:h-11 text-small border-[var(--border-strong)] hover:bg-[var(--surface-hover)]"
          >
            <Calendar className="size-3.5 mr-1 text-[var(--ink-muted)]" />
            <span>Widen date range</span>
          </Button>

          {mode === 'user' && onBrowseAll ? (
            <Button
              variant="outline"
              size="sm"
              onClick={onBrowseAll}
              className="max-md:h-11 text-small border-[var(--border-strong)] hover:bg-[var(--surface-hover)]"
            >
              <span>Browse all open roles</span>
            </Button>
          ) : (
            <Button
              variant="outline"
              size="sm"
              onClick={onClearFilters}
              className="max-md:h-11 text-small border-[var(--border-strong)] hover:bg-[var(--surface-hover)]"
            >
              <span>Clear filters</span>
            </Button>
          )}

          <Button
            variant="outline"
            size="sm"
            onClick={onNewSearch}
            className="max-md:h-11 text-small border-[var(--border-strong)] hover:bg-[var(--surface-hover)]"
          >
            <span>New search</span>
          </Button>
        </EmptyContent>
      </Empty>
    </div>
  );
};

interface ErrorStateProps {
  message?: string;
  isRateLimited?: boolean;
  mode?: 'user' | 'admin';
  onRetry: () => void;
  onEditSearch?: () => void;
  onNewSearch?: () => void;
}

export const ErrorState: React.FC<ErrorStateProps> = ({
  message,
  isRateLimited,
  mode = 'user',
  onRetry,
  onEditSearch,
  onNewSearch,
}) => {
  const description = getSafeErrorDescription(message, isRateLimited, mode);

  return (
    <div role="alert" className="w-full py-16 flex items-center justify-center">
      <Empty className="max-w-md p-8 border border-[var(--border)] bg-[var(--surface)]">
        <EmptyMedia variant="icon" className="bg-[var(--surface-subtle)] text-[var(--destructive)]">
          <AlertTriangle className="size-5" />
        </EmptyMedia>
        <EmptyHeader>
          <EmptyTitle className="text-title text-[var(--ink)]">
            {isRateLimited ? 'Search limit reached for now.' : "We couldn't load your results."}
          </EmptyTitle>
          <EmptyDescription className="text-small text-[var(--ink-muted)]">
            {description}
          </EmptyDescription>
        </EmptyHeader>
        <EmptyContent className="flex flex-row flex-wrap items-center justify-center gap-2 pt-2">
          <Button
            variant="outline"
            size="sm"
            onClick={onRetry}
            className="max-md:h-11 text-small border-[var(--border-strong)] hover:bg-[var(--surface-hover)]"
          >
            <RefreshCw className="size-3.5 mr-1" />
            <span>Try again</span>
          </Button>

          {onEditSearch && (
            <Button
              variant="outline"
              size="sm"
              onClick={onEditSearch}
              className="max-md:h-11 text-small border-[var(--border-strong)] hover:bg-[var(--surface-hover)]"
            >
              <Edit2 className="size-3.5 mr-1" />
              <span>Edit search</span>
            </Button>
          )}

          {onNewSearch && (
            <Button
              variant="outline"
              size="sm"
              onClick={onNewSearch}
              className="max-md:h-11 text-small border-[var(--border-strong)] hover:bg-[var(--surface-hover)]"
            >
              <span>New search</span>
            </Button>
          )}
        </EmptyContent>
      </Empty>
    </div>
  );
};
