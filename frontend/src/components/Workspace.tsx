import React, { Suspense, lazy } from 'react';
import type {
  JobListing,
  NormalizedJob,
  DoneMetrics,
  SearchParams,
  SortField,
  EligibilityFilterMode,
  FeedCategoryId,
  FeedFacets,
} from '../types';
import { FEED_CATEGORIES } from '../lib/constants';
import { isJobSaved, getJobStage, type SavedJobEntry, type ApplicationStage } from '../lib/savedJobs';
import type { RecentSearchPreset } from '../lib/urlState';
import type { AppRoute } from '../lib/router';
import { Header } from './Header';
import { Footer } from './Footer';
import { SearchForm } from './SearchForm';
import { LoadingState, ErrorState, NoResultsState, LowResultsNote } from './States';
import { hasNarrowingSearchCriteria, shouldShowLowResultsNote } from '../lib/resultsNote';
import { formatPaginationStatus } from '../lib/roleCounts';
import { trackProductEvent } from '../lib/analytics';
import { CompactSearchBar } from './CompactSearchBar';
import { Toolbar } from './Toolbar';
import { ResultsTable } from './ResultsTable';
import { ResultsCards } from './ResultsCards';
import { ScrollButton } from './prompt-kit/scroll-button';
import { Toaster } from './ui/sonner';
import { EyeTracker } from './EyeTracker';

const DetailSheet = lazy(() => import('./DetailSheet').then((m) => ({ default: m.DetailSheet })));
const ShortcutsModal = lazy(() => import('./ShortcutsModal').then((m) => ({ default: m.ShortcutsModal })));
const CommandPalette = lazy(() => import('./CommandPalette').then((m) => ({ default: m.CommandPalette })));
const TelemetryDeck = lazy(() => import('./TelemetryDeck').then((m) => ({ default: m.TelemetryDeck })));

interface WorkspaceStatusBannersProps {
  budgetExhausted?: boolean;
}

export const WorkspaceStatusBanners: React.FC<WorkspaceStatusBannersProps> = ({
  budgetExhausted = false,
}) => (
  <>
    {budgetExhausted && (
      <div
        role="status"
        data-testid="budget-exhausted-notice"
        className="mb-3 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-subtle)] px-3.5 py-2.5 text-small text-[var(--ink)] flex flex-wrap items-center justify-between gap-2"
      >
        <span>
          Live search is temporarily unavailable. You&apos;re seeing results from tracked employer
          boards.
        </span>
        <span className="font-mono text-xs text-[var(--ink-muted)] shrink-0">
          TRACKED SOURCES ONLY
        </span>
      </div>
    )}
  </>
);

export interface WorkspaceSearchProps {
  searchParams: SearchParams;
  setSearchParams: React.Dispatch<React.SetStateAction<SearchParams>>;
  handleSubmit: (e: React.FormEvent) => void;
  handleCancelSearch: () => void;
  handleEditSearch: () => void;
  handleNewSearch: () => void;
  handleBrowseAllJobs?: () => void;
  executeSearch: (customParams?: SearchParams) => Promise<void>;
  selectedPlatforms: string[];
  setSelectedPlatforms: React.Dispatch<React.SetStateAction<string[]>>;
  applicantCountry: string;
  setApplicantCountry: (code: string) => void;
  recentSearches: RecentSearchPreset[];
  handleSelectRecentSearch: (query: RecentSearchPreset) => void;
  handleClearRecentSearches: () => void;
  savedCount: number;
  handleOpenSavedShortlist: () => void;
  handleWidenDateRange: () => void;
  loadingMessage: string;
  errorMessage: string;
  isRateLimited: boolean;
}

export interface WorkspaceFilterProps {
  tableSearch: string;
  setTableSearch: (val: string) => void;
  providerFilter: string;
  setProviderFilter: (val: string) => void;
  remoteFilter: string;
  setRemoteFilter: (val: string) => void;
  employmentFilter: string;
  setEmploymentFilter: (val: string) => void;
  eligibilityFilter: EligibilityFilterMode;
  setEligibilityFilter: (val: EligibilityFilterMode) => void;
  onlySalaryListed: boolean;
  setOnlySalaryListed: (val: boolean) => void;
  onlySavedJobs: boolean;
  setOnlySavedJobs: (val: boolean) => void;
  availableProviders: string[];
  availableEmploymentTypes: string[];
  handleClearFilters: () => void;
  searchInputRef: React.RefObject<HTMLInputElement | null>;
  feedCategory?: FeedCategoryId;
  onSelectCategory?: (category: FeedCategoryId) => void;
  feedFacets?: FeedFacets | null;
  isFeedMode?: boolean;
}

export interface WorkspaceResultProps {
  rawResults: JobListing[];
  normalizedList: NormalizedJob[];
  sortedResults: NormalizedJob[];
  totalAvailable?: number | null;
  hasMore?: boolean;
  isLoadingMore?: boolean;
  handleLoadMore?: () => void;
  metrics: DoneMetrics | null;
  savedTimestamp: number | null;
  savedJobsMap: Record<string, SavedJobEntry>;
  sortField: SortField;
  sortAsc: boolean;
  handleSort: (field: SortField) => void;
  selectedJob: NormalizedJob | null;
  setSelectedJob: (job: NormalizedJob | null) => void;
  activeRowIndex: number;
  handleMarkVisited: (urlOrId: string) => void;
  handleToggleSave: (job: NormalizedJob) => void;
  handleChangeStage: (job: NormalizedJob, stage: ApplicationStage) => void;
  handleClearSavedResults: () => void;
  handleDownloadCsv: () => void;
  handleDownloadJson: () => void;
  handleCopyShareLink: () => void;
  resultsContainerRef: React.RefObject<HTMLDivElement | null>;
}

export interface WorkspaceShellProps {
  activeRoute: AppRoute;
  onNavigate: (route: AppRoute) => void;
  isStreaming: boolean;
  screen: 'form' | 'loading' | 'delivery' | 'error';
  switchScreen: (newScreen: 'form' | 'loading' | 'delivery' | 'error') => void;
  theme: 'light' | 'dark';
  handleToggleTheme: () => void;
  telemetryOpen: boolean;
  setTelemetryOpen: React.Dispatch<React.SetStateAction<boolean>>;
  commandOpen: boolean;
  setCommandOpen: React.Dispatch<React.SetStateAction<boolean>>;
  shortcutsOpen: boolean;
  setShortcutsOpen: React.Dispatch<React.SetStateAction<boolean>>;
  onLogoEasterEgg?: () => void;
}

export interface WorkspaceProps {
  mode?: 'user' | 'admin';
  onLogout?: () => void;
  search: WorkspaceSearchProps;
  filters: WorkspaceFilterProps;
  results: WorkspaceResultProps;
  shell: WorkspaceShellProps;
}

export function Workspace({ mode = 'user', onLogout, search, filters, results, shell }: WorkspaceProps) {
  const {
    searchParams,
    setSearchParams,
    handleSubmit,
    handleCancelSearch,
    handleEditSearch,
    handleNewSearch,
    handleBrowseAllJobs,
    executeSearch,
    selectedPlatforms,
    setSelectedPlatforms,
    applicantCountry,
    setApplicantCountry,
    recentSearches,
    handleSelectRecentSearch,
    handleClearRecentSearches,
    savedCount,
    handleOpenSavedShortlist,
    handleWidenDateRange,
    loadingMessage,
    errorMessage,
    isRateLimited,
  } = search;

  const {
    tableSearch,
    setTableSearch,
    providerFilter,
    setProviderFilter,
    remoteFilter,
    setRemoteFilter,
    employmentFilter,
    setEmploymentFilter,
    eligibilityFilter,
    setEligibilityFilter,
    onlySalaryListed,
    setOnlySalaryListed,
    onlySavedJobs,
    setOnlySavedJobs,
    availableProviders,
    availableEmploymentTypes,
    handleClearFilters,
    searchInputRef,
    feedCategory = 'all',
    onSelectCategory,
    feedFacets = null,
    isFeedMode = false,
  } = filters;

  const {
    rawResults,
    normalizedList,
    sortedResults,
    totalAvailable = null,
    hasMore = false,
    isLoadingMore = false,
    handleLoadMore,
    metrics,
    savedTimestamp,
    savedJobsMap,
    sortField,
    sortAsc,
    handleSort,
    selectedJob,
    setSelectedJob,
    activeRowIndex,
    handleMarkVisited,
    handleToggleSave,
    handleChangeStage,
    handleClearSavedResults,
    handleDownloadCsv,
    handleDownloadJson,
    handleCopyShareLink,
    resultsContainerRef,
  } = results;

  const {
    activeRoute,
    onNavigate,
    isStreaming,
    screen,
    theme,
    handleToggleTheme,
    telemetryOpen,
    setTelemetryOpen,
    commandOpen,
    setCommandOpen,
    shortcutsOpen,
    setShortcutsOpen,
    onLogoEasterEgg,
  } = shell;

  const isSplitPaneDelivery =
    screen === 'delivery' && (rawResults.length > 0 || onlySavedJobs) && sortedResults.length > 0;
  const activeDesktopJob = isSplitPaneDelivery ? selectedJob ?? sortedResults[0] ?? null : null;

  const hasActiveClientFilters = Boolean(
    tableSearch.trim() ||
      providerFilter ||
      remoteFilter ||
      employmentFilter ||
      onlySalaryListed ||
      (applicantCountry && eligibilityFilter)
  );

  const paginationStatusText = formatPaginationStatus({
    totalLoaded: rawResults.length,
    visibleCount: sortedResults.length,
    totalAvailable,
    hasActiveClientFilters,
  });

  const handleSelectJobWithTracking = (job: NormalizedJob) => {
    setSelectedJob(job);
    handleMarkVisited(job.apply_url || job.id);
    trackProductEvent('job_opened', {
      provider: job.provider || 'unknown',
      category: job.category || 'other',
      eligibility_status: job.displayEligibility?.status || 'unknown',
    });
  };

  const hasNarrowingCriteria = hasNarrowingSearchCriteria({
    keywords: searchParams.keywords,
    location: searchParams.location,
    workModel: searchParams.workModel,
    postAge: searchParams.postAge,
    selectedPlatformsCount: selectedPlatforms.length,
    feedCategory,
    tableSearch,
    providerFilter,
    remoteFilter,
    employmentFilter,
    applicantCountry,
    eligibilityFilter,
    onlySalaryListed,
  });

  const showLowResultsNote = shouldShowLowResultsNote({
    visibleCount: sortedResults.length,
    hasMore,
    isStreaming,
    onlySavedJobs,
    mode,
  });

  return (
    <div
      className={`app-container flex flex-col bg-[var(--bg)] text-[var(--ink)] ${
        isSplitPaneDelivery ? 'min-h-screen lg:h-[100dvh] lg:overflow-hidden' : 'min-h-screen'
      }`}
    >
      <Header
        activeRoute={activeRoute}
        onNavigate={onNavigate}
        onStartNewSearch={handleNewSearch}
        onOpenShortcuts={() => setShortcutsOpen(true)}
        onOpenCommand={() => setCommandOpen(true)}
        theme={theme}
        onToggleTheme={handleToggleTheme}
        mode={mode}
        onLogout={onLogout}
        savedCount={savedCount}
        onOpenSavedShortlist={handleOpenSavedShortlist}
        fullWidth={screen === 'delivery'}
      />

      {/* Main Content Area */}
      <main
        className={`flex-1 ${
          isSplitPaneDelivery ? 'flex flex-col min-h-0 pb-16 lg:pb-0' : 'pb-16'
        }`}
      >
        {screen === 'form' && (
          <div className="page-shell py-8 sm:py-12">
            <SearchForm
              searchParams={searchParams}
              setSearchParams={setSearchParams}
              onSubmit={handleSubmit}
              selectedPlatforms={selectedPlatforms}
              setSelectedPlatforms={setSelectedPlatforms}
              applicantCountry={applicantCountry}
              onChangeApplicantCountry={setApplicantCountry}
              recentSearches={recentSearches}
              onSelectRecentSearch={handleSelectRecentSearch}
              onClearRecentSearches={handleClearRecentSearches}
              savedCount={savedCount}
              onOpenSavedShortlist={handleOpenSavedShortlist}
              mode={mode}
            />
          </div>
        )}

        {screen === 'loading' && (
          <div className="page-shell py-8 sm:py-12 space-y-4">
            {mode === 'admin' ? (
              <>
                <Suspense fallback={null}>
                  <TelemetryDeck
                    metrics={metrics}
                    totalResults={rawResults.length}
                    isStreaming={true}
                    streamingMessage={loadingMessage}
                    onCancelStream={handleCancelSearch}
                    showSummaryStrip={false}
                  />
                </Suspense>
                <LoadingState onCancel={handleCancelSearch} statusMessage={loadingMessage} mode={mode} />
              </>
            ) : (
              <LoadingState onCancel={handleCancelSearch} statusMessage={loadingMessage} mode={mode} />
            )}
          </div>
        )}

        {screen === 'error' && (
          <div className="page-shell py-8 sm:py-12">
            <ErrorState
              message={errorMessage}
              isRateLimited={isRateLimited}
              mode={mode}
              onRetry={() => executeSearch()}
              onEditSearch={handleEditSearch}
            />
          </div>
        )}

        {screen === 'delivery' && (
          <div className={isSplitPaneDelivery ? 'flex-1 flex flex-col min-h-0' : ''}>
            {/* Compact Re-Query Bar + Quiet Summary Line */}
            <CompactSearchBar
              searchParams={searchParams}
              setSearchParams={setSearchParams}
              onSubmit={handleSubmit}
              selectedPlatforms={selectedPlatforms}
              setSelectedPlatforms={setSelectedPlatforms}
              isStreaming={isStreaming}
              onCancelSearch={handleCancelSearch}
              totalResults={onlySavedJobs ? normalizedList.length : rawResults.length}
              totalAvailable={onlySavedJobs ? null : totalAvailable}
              filteredCount={sortedResults.length}
              hasActiveClientFilters={hasActiveClientFilters}
              onlySavedJobs={onlySavedJobs}
              mode={mode}
              metrics={metrics}
              savedTimestamp={savedTimestamp}
              isTelemetryOpen={telemetryOpen}
              onToggleTelemetry={() => setTelemetryOpen((prev) => !prev)}
              onEditSearch={handleEditSearch}
              onNewSearch={handleNewSearch}
              onRunAgain={() => executeSearch()}
              onClearSaved={handleClearSavedResults}
              onDownloadCsv={handleDownloadCsv}
              onDownloadJson={handleDownloadJson}
              onCopyShareLink={handleCopyShareLink}
              fullWidth
            />

            {/* Quiet hairline underline category tabs (zero pill clutter) */}
            {onSelectCategory && (
              <nav
                aria-label="Job categories"
                className="w-full shrink-0 border-b border-[var(--border-subtle)] bg-[var(--bg)] px-4 sm:px-6 overflow-x-auto"
                style={{ scrollbarWidth: 'none' }}
              >
                <div className="flex items-center gap-6 min-w-max">
                  {FEED_CATEGORIES.map((cat) => {
                    const active = !onlySavedJobs && feedCategory === cat.id;
                    const showFacetCount = isFeedMode && feedFacets;
                    const count = showFacetCount
                      ? cat.id === 'all'
                        ? feedFacets.total_active_jobs
                        : feedFacets.categories?.[cat.id]
                      : undefined;
                    return (
                      <button
                        key={cat.id}
                        type="button"
                        onClick={() => onSelectCategory(cat.id)}
                        aria-current={active ? 'true' : undefined}
                        className={`hairline-tab pt-2.5 text-[13.5px] cursor-pointer inline-flex items-center gap-1.5 ${
                          active ? 'hairline-tab-active' : ''
                        }`}
                      >
                        <span>{cat.label}</span>
                        {typeof count === 'number' && count > 0 && (
                          <span className="text-[11.5px] tabular-nums text-[var(--ink-subtle)]">
                            {count.toLocaleString()}
                          </span>
                        )}
                      </button>
                    );
                  })}
                  <button
                    type="button"
                    onClick={() => onSelectCategory('saved')}
                    aria-current={onlySavedJobs ? 'true' : undefined}
                    className={`hairline-tab pt-2.5 text-[13.5px] cursor-pointer inline-flex items-center gap-1.5 ${
                      onlySavedJobs ? 'hairline-tab-active' : ''
                    }`}
                  >
                    <span>Saved</span>
                    {savedCount > 0 && (
                      <span className="text-[11.5px] tabular-nums text-[var(--ink-subtle)]">
                        {savedCount}
                      </span>
                    )}
                  </button>
                </div>
              </nav>
            )}

            {/* Filter Toolbar with Kbd hint, Selects, Toggles, and Count */}
            {(rawResults.length > 0 || onlySavedJobs) && (
              <Toolbar
                tableSearch={tableSearch}
                setTableSearch={setTableSearch}
                providerFilter={providerFilter}
                setProviderFilter={setProviderFilter}
                remoteFilter={remoteFilter}
                setRemoteFilter={setRemoteFilter}
                employmentFilter={employmentFilter}
                setEmploymentFilter={setEmploymentFilter}
                applicantCountry={applicantCountry}
                onChangeApplicantCountry={setApplicantCountry}
                eligibilityFilter={eligibilityFilter}
                setEligibilityFilter={setEligibilityFilter}
                onlySalaryListed={onlySalaryListed}
                setOnlySalaryListed={setOnlySalaryListed}
                onlySavedJobs={onlySavedJobs}
                setOnlySavedJobs={setOnlySavedJobs}
                savedCount={savedCount}
                availableProviders={availableProviders}
                availableEmploymentTypes={availableEmploymentTypes}
                totalResults={onlySavedJobs ? normalizedList.length : rawResults.length}
                filteredCount={sortedResults.length}
                onClearFilters={handleClearFilters}
                searchInputRef={searchInputRef}
                onDownloadCsv={handleDownloadCsv}
                onDownloadJson={handleDownloadJson}
                fullWidth
              />
            )}

            {rawResults.length === 0 && !onlySavedJobs ? (
              <div className="page-shell py-4" ref={resultsContainerRef}>
                {mode === 'admin' && (metrics || isStreaming) && (
                  <Suspense fallback={null}>
                    <TelemetryDeck
                      metrics={metrics}
                      totalResults={rawResults.length}
                      jobs={rawResults}
                      activeProvider={providerFilter}
                      onSelectProvider={(prov) =>
                        setProviderFilter(
                          providerFilter.toLowerCase() === prov.toLowerCase() ? '' : prov
                        )
                      }
                      isStreaming={isStreaming}
                      streamingMessage={isStreaming ? loadingMessage : undefined}
                      onCancelStream={isStreaming ? handleCancelSearch : undefined}
                      savedTimestamp={savedTimestamp}
                      isOpen={telemetryOpen}
                      onToggleOpen={() => setTelemetryOpen((prev) => !prev)}
                      showSummaryStrip={false}
                      onRunAgain={() => executeSearch()}
                      onClearSaved={handleClearSavedResults}
                    />
                  </Suspense>
                )}
                <WorkspaceStatusBanners
                  budgetExhausted={Boolean(metrics?.budget_exhausted || metrics?.incomplete)}
                />
                <NoResultsState
                  onWidenDateRange={handleWidenDateRange}
                  onClearFilters={handleClearFilters}
                  onNewSearch={handleNewSearch}
                  onBrowseAll={handleBrowseAllJobs}
                  mode={mode}
                  incomplete={metrics?.incomplete}
                />
              </div>
            ) : sortedResults.length === 0 ? (
              <div className="page-shell py-6" ref={resultsContainerRef}>
                <WorkspaceStatusBanners
                  budgetExhausted={Boolean(metrics?.budget_exhausted || metrics?.incomplete)}
                />
                <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-8 text-center text-[var(--ink-muted)]">
                  {mode !== 'admin' && (
                    <div className="flex justify-center mb-3">
                      <EyeTracker />
                    </div>
                  )}
                  <p className="font-semibold text-body text-[var(--ink)] mb-2">
                    No jobs match these filters.
                  </p>
                  <p className="text-small mb-4 text-[var(--ink-muted)]">
                    Remove a filter or broaden your search to see more opportunities.
                    {mode !== 'admin' && !onlySavedJobs ? ' New roles are added daily.' : ''}
                  </p>
                  <div className="flex flex-wrap items-center justify-center gap-3">
                    <button
                      type="button"
                      className="h-9 max-md:h-11 px-3.5 rounded-lg text-small font-medium border border-[var(--border-strong)] hover:bg-[var(--surface-hover)] text-[var(--ink)] cursor-pointer transition-[background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none"
                      onClick={handleClearFilters}
                    >
                      Clear filters
                    </button>
                    {mode !== 'admin' && !onlySavedJobs && handleBrowseAllJobs && (
                      <button
                        type="button"
                        onClick={handleBrowseAllJobs}
                        className="text-small font-medium text-[var(--ink)] underline underline-offset-2 decoration-[var(--border-strong)] hover:decoration-[var(--ink)] transition-colors cursor-pointer focus-visible:outline-2 focus-visible:outline-[var(--accent)] focus-visible:outline-offset-2 rounded-xs"
                      >
                        Browse all open roles
                      </button>
                    )}
                  </div>
                </div>
              </div>
            ) : (
              /* Full-Bleed Apple Master-Detail Workspace: Focused List Left + Editorial Reading Pane Right */
              <div
                ref={resultsContainerRef}
                data-testid="workspace-split-pane"
                className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-[400px_minmax(0,1fr)] xl:grid-cols-[448px_minmax(0,1fr)]"
              >
                {/* Left Pane: Results List */}
                <div className="flex flex-col min-h-0 min-w-0 bg-[var(--bg)] lg:bg-[var(--surface-subtle)]/65 lg:border-r lg:border-[var(--border-subtle)]">
                  {(mode === 'admin' && (metrics || isStreaming)) ||
                  metrics?.budget_exhausted ||
                  metrics?.incomplete ? (
                    <div className="px-4 sm:px-7 pt-3 shrink-0">
                      {mode === 'admin' && (metrics || isStreaming) && (
                        <Suspense fallback={null}>
                          <TelemetryDeck
                            metrics={metrics}
                            totalResults={rawResults.length}
                            jobs={rawResults}
                            activeProvider={providerFilter}
                            onSelectProvider={(prov) =>
                              setProviderFilter(
                                providerFilter.toLowerCase() === prov.toLowerCase() ? '' : prov
                              )
                            }
                            isStreaming={isStreaming}
                            streamingMessage={isStreaming ? loadingMessage : undefined}
                            onCancelStream={isStreaming ? handleCancelSearch : undefined}
                            savedTimestamp={savedTimestamp}
                            isOpen={telemetryOpen}
                            onToggleOpen={() => setTelemetryOpen((prev) => !prev)}
                            showSummaryStrip={false}
                            onRunAgain={() => executeSearch()}
                            onClearSaved={handleClearSavedResults}
                          />
                        </Suspense>
                      )}
                      <WorkspaceStatusBanners
                        budgetExhausted={Boolean(metrics?.budget_exhausted || metrics?.incomplete)}
                      />
                    </div>
                  ) : null}

                  {/* Desktop scrollable Master-Detail list */}
                  <div className="table-desktop-view hidden md:flex md:flex-col flex-1 min-h-0 overflow-y-auto">
                    <ResultsTable
                      jobs={sortedResults}
                      sortField={sortField}
                      sortAsc={sortAsc}
                      onSort={handleSort}
                      selectedJobId={activeDesktopJob?.id || selectedJob?.id || null}
                      onSelectJob={handleSelectJobWithTracking}
                      activeRowIndex={activeRowIndex}
                      savedJobsMap={savedJobsMap}
                      mode={mode}
                      splitPane
                    />
                    {hasMore && !onlySavedJobs && handleLoadMore && (
                      <div className="px-4 pt-1 pb-6 flex flex-col items-center gap-2 shrink-0">
                        {paginationStatusText && (
                          <span className="text-[12px] tabular-nums text-[var(--ink-subtle)]">
                            {paginationStatusText}
                          </span>
                        )}
                        <button
                          type="button"
                          data-testid="load-more-button"
                          disabled={isLoadingMore}
                          onClick={handleLoadMore}
                          className="h-9 px-5 rounded-full text-[13px] font-medium border border-[var(--border-strong)] bg-[var(--surface)] text-[var(--ink)] hover:bg-[var(--surface-hover)] disabled:opacity-60 cursor-pointer select-none transition-[background-color,opacity,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none"
                        >
                          {isLoadingMore ? 'Loading more roles…' : 'Load more roles'}
                        </button>
                      </div>
                    )}
                    {showLowResultsNote && handleBrowseAllJobs && (
                      <LowResultsNote
                        hasNarrowingCriteria={hasNarrowingCriteria}
                        onBrowseAll={handleBrowseAllJobs}
                        variant="desktop"
                      />
                    )}
                  </div>

                  {/* Mobile cards */}
                  <div className="block md:hidden px-3 py-2">
                    <ResultsCards
                      jobs={sortedResults}
                      sortField={sortField}
                      selectedJobId={selectedJob?.id || null}
                      onSelectJob={handleSelectJobWithTracking}
                      savedJobsMap={savedJobsMap}
                      onToggleSave={handleToggleSave}
                      mode={mode}
                    />
                    {hasMore && !onlySavedJobs && handleLoadMore && (
                      <div className="pt-2 pb-12 flex flex-col items-center gap-2">
                        {paginationStatusText && (
                          <span className="text-[12px] tabular-nums text-[var(--ink-subtle)]">
                            {paginationStatusText}
                          </span>
                        )}
                        <button
                          type="button"
                          data-testid="load-more-button-mobile"
                          disabled={isLoadingMore}
                          onClick={handleLoadMore}
                          className="h-11 px-6 rounded-full text-[13.5px] font-medium border border-[var(--border-strong)] bg-[var(--surface)] text-[var(--ink)] hover:bg-[var(--surface-hover)] disabled:opacity-60 cursor-pointer select-none transition-[background-color,opacity,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none"
                        >
                          {isLoadingMore ? 'Loading more roles…' : 'Load more roles'}
                        </button>
                      </div>
                    )}
                    {showLowResultsNote && handleBrowseAllJobs && (
                      <LowResultsNote
                        hasNarrowingCriteria={hasNarrowingCriteria}
                        onBrowseAll={handleBrowseAllJobs}
                        variant="mobile"
                      />
                    )}
                  </div>
                </div>

                {/* Right Pane (Desktop >= lg): Spacious Editorial Reading Pane */}
                {activeDesktopJob && (
                  <div className="hidden lg:flex flex-col min-h-0 bg-[var(--surface)] overflow-hidden">
                    <Suspense fallback={null}>
                      <DetailSheet
                        variant="pane"
                        job={activeDesktopJob}
                        onClose={() => setSelectedJob(null)}
                        onMarkVisited={handleMarkVisited}
                        isSaved={isJobSaved(activeDesktopJob, savedJobsMap)}
                        savedStage={getJobStage(activeDesktopJob, savedJobsMap)}
                        onToggleSave={handleToggleSave}
                        onChangeStage={handleChangeStage}
                        applicantCountry={applicantCountry}
                        mode={mode}
                      />
                    </Suspense>
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {/* Floating Scroll Button for non-split screens / mobile */}
        <div className={isSplitPaneDelivery ? 'lg:hidden' : ''}>
          <ScrollButton />
        </div>
      </main>

      <div className={isSplitPaneDelivery ? 'lg:hidden' : ''}>
        <Footer
          activeRoute={activeRoute}
          onNavigate={onNavigate}
          onNewSearch={handleNewSearch}
          onOpenShortcuts={() => setShortcutsOpen(true)}
          onLogoEasterEgg={onLogoEasterEgg}
        />
      </div>

      {/* Command Palette (Cmd+K / Ctrl+K) (Admin only) */}
      {mode === 'admin' && (
        <Suspense fallback={null}>
          <CommandPalette
            open={commandOpen}
            onOpenChange={setCommandOpen}
            onNewSearch={handleNewSearch}
            onEditSearch={handleEditSearch}
            onRunAgain={() => executeSearch()}
            onClearSaved={handleClearSavedResults}
            onDownloadCsv={handleDownloadCsv}
            onDownloadJson={handleDownloadJson}
            onFocusFilter={() => {
              if (screen === 'delivery') {
                searchInputRef.current?.focus();
              }
            }}
            onOpenShortcuts={() => setShortcutsOpen(true)}
            onSwitchToMarketing={() => onNavigate('home')}
            theme={theme}
            onToggleTheme={handleToggleTheme}
            hasResults={rawResults.length > 0}
            hasSavedResults={Boolean(savedTimestamp)}
          />
        </Suspense>
      )}

      {/* Mobile / Tablet (< lg) Detail Sheet Slide-Up Overlay */}
      {selectedJob && (
        <div className="lg:hidden">
          <Suspense fallback={null}>
            <DetailSheet
              variant="overlay"
              job={selectedJob}
              onClose={() => setSelectedJob(null)}
              onMarkVisited={handleMarkVisited}
              isSaved={Boolean(selectedJob && isJobSaved(selectedJob, savedJobsMap))}
              savedStage={selectedJob ? getJobStage(selectedJob, savedJobsMap) : null}
              onToggleSave={handleToggleSave}
              onChangeStage={handleChangeStage}
              applicantCountry={applicantCountry}
              mode={mode}
            />
          </Suspense>
        </div>
      )}

      {/* Keyboard Shortcuts Modal */}
      {shortcutsOpen && (
        <Suspense fallback={null}>
          <ShortcutsModal
            isOpen={shortcutsOpen}
            onClose={() => setShortcutsOpen(false)}
            mode={mode}
          />
        </Suspense>
      )}

      {/* Toast notifications (bottom-center so they never cover the right inspector CTA) */}
      <Toaster theme={theme} position="bottom-center" />
    </div>
  );
}
export default Workspace;
