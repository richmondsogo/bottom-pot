import React, { lazy, Suspense, useDeferredValue, useEffect, useMemo, useRef, useState } from 'react';
import { Analytics } from '@vercel/analytics/react';
import { toast } from 'sonner';
import type {
  EligibilityFilterMode,
  FeedCategoryId,
  JobListing,
  NormalizedJob,
  SearchParams,
  SortField,
} from './types';
import { Footer } from './components/Footer';
import { Header } from './components/Header';
import { Toaster } from './components/ui/sonner';
import { useAppRouting } from './hooks/useAppRouting';
import { useKeyboardNavigation } from './hooks/useKeyboardNavigation';
import { buildQuerySignature, useSearchSession } from './hooks/useSearchSession';
import {
  detectDeviceKind,
  extractReferrerHost,
  shouldEnableVercelAnalytics,
  trackProductEvent,
} from './lib/analytics';
import { ALL_PLATFORMS, DEFAULT_POST_AGE } from './lib/constants';
import { normalizeCountryCode } from './lib/countries';
import { downloadCsv, downloadJson } from './lib/export';
import { filterJobs } from './lib/filter';
import { matchesJobIdentity } from './lib/identity';
import { isMockModeActive } from './lib/mock';
import { applyNgToPlatforms } from './lib/nigerianPlatforms';
import { normalizeJob } from './lib/normalize';
import {
  getSavedJobsMap,
  isJobSaved,
  STAGE_LABELS,
  toggleSavedJob,
  updateSavedJobStage,
  type ApplicationStage,
  type SavedJobEntry,
} from './lib/savedJobs';
import { sortJobs } from './lib/sort';
import { readStorage, writeStorage } from './lib/storage';
import {
  buildShareableSearchUrl,
  clearRecentSearches,
  getRecentSearches,
  hasExplicitUrlQuery,
  readStateFromUrl,
  recordRecentSearch,
  resolveInitialSearchParams,
  syncStateToUrl,
  type RecentSearchPreset,
} from './lib/urlState';
import { runViewTransition } from './lib/viewTransition';
import { markVisited } from './lib/visited';
import { HomePage } from './pages/HomePage';

const ProductPage = lazy(() => import('./pages/ProductPage').then((m) => ({ default: m.ProductPage })));
const SourcesPage = lazy(() => import('./pages/SourcesPage').then((m) => ({ default: m.SourcesPage })));
const AboutPage = lazy(() => import('./pages/AboutPage').then((m) => ({ default: m.AboutPage })));
const ContactPage = lazy(() => import('./pages/ContactPage').then((m) => ({ default: m.ContactPage })));
const ChangelogPage = lazy(() => import('./pages/ChangelogPage').then((m) => ({ default: m.ChangelogPage })));
const TakedownPage = lazy(() => import('./pages/TakedownPage').then((m) => ({ default: m.TakedownPage })));
const PrivacyPage = lazy(() => import('./pages/PrivacyPage').then((m) => ({ default: m.PrivacyPage })));
const TermsPage = lazy(() => import('./pages/TermsPage').then((m) => ({ default: m.TermsPage })));
const NotFoundPage = lazy(() => import('./pages/NotFoundPage').then((m) => ({ default: m.NotFoundPage })));
const Workspace = lazy(() => import('./components/Workspace').then((m) => ({ default: m.Workspace })));
const AdminLogin = lazy(() => import('./components/AdminLogin').then((m) => ({ default: m.AdminLogin })));
const AdminDashboard = lazy(() => import('./components/AdminDashboard').then((m) => ({ default: m.AdminDashboard })));
const AdminSearchTelemetry = lazy(() =>
  import('./components/admin/AdminSearchTelemetry').then((m) => ({ default: m.AdminSearchTelemetry }))
);
const CommandPalette = lazy(() => import('./components/CommandPalette').then((m) => ({ default: m.CommandPalette })));
const ShortcutsModal = lazy(() => import('./components/ShortcutsModal').then((m) => ({ default: m.ShortcutsModal })));
const BottomPotEasterEgg = lazy(() =>
  import('./components/BottomPotEasterEgg').then((m) => ({ default: m.BottomPotEasterEgg }))
);

const PUBLIC_ROUTES = new Set([
  'home',
  'product',
  'sources',
  'about',
  'contact',
  'changelog',
  'takedown',
  'privacy',
  'terms',
  'not_found',
]);

function normalizeStoredPlatforms(stored: string[] | null): string[] {
  const validIds = new Set(ALL_PLATFORMS.map((p) => p.id));
  if (stored === null) return ALL_PLATFORMS.map((p) => p.id);
  if (stored.length === 0) return [];
  const filtered = stored.filter((id) => validIds.has(id));
  return filtered.length > 0 ? filtered : ALL_PLATFORMS.map((p) => p.id);
}

export function App() {
  const {
    route,
    setRoute,
    isWorkspaceRoute,
    isAdminRoute,
    adminAuth,
    setAdminAuth,
    adminView,
    setAdminView,
    autoSearchDecidedRef,
    urlChangeNonce,
    theme,
    handleToggleTheme,
    navigateTo,
    pushAppPath,
    handleLogout,
  } = useAppRouting();

  const [commandOpen, setCommandOpen] = useState(false);
  const [easterEggOpen, setEasterEggOpen] = useState(false);
  const [telemetryOpen, setTelemetryOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const initialUrlState = useMemo(() => readStateFromUrl(), []);
  const initialExplicitUrlQuery = hasExplicitUrlQuery(initialUrlState);

  const [searchParams, setSearchParams] = useState<SearchParams>(() => {
    const stored = readStorage<SearchParams>('bp.searchParams', {
      keywords: '',
      location: '',
      workModel: 'any',
      postAge: DEFAULT_POST_AGE,
    });
    return resolveInitialSearchParams(initialUrlState, stored);
  });

  const [feedCategory, setFeedCategory] = useState<FeedCategoryId>(() => {
    if (initialUrlState?.onlySavedJobs) return 'saved';
    return initialUrlState?.feedCategory ?? 'all';
  });

  const [selectedPlatforms, setSelectedPlatforms] = useState<string[]>(() => {
    const normalized = normalizeStoredPlatforms(readStorage<string[] | null>('bp.selectedPlatforms', null));
    writeStorage('bp.selectedPlatforms', normalized);
    return applyNgToPlatforms(normalized, initialUrlState?.ngParam ?? null);
  });

  const [applicantCountry, setApplicantCountryState] = useState<string>(() => {
    if (initialUrlState?.applicantCountry !== undefined) return initialUrlState.applicantCountry;
    return normalizeCountryCode(readStorage<string>('bp.applicantCountry', '')) || '';
  });

  const [tableSearch, setTableSearch] = useState(
    () =>
      initialUrlState?.tableSearch ??
      (initialExplicitUrlQuery ? '' : readStorage<string>('bp.filter.search', ''))
  );
  const [providerFilter, setProviderFilter] = useState(
    () =>
      initialUrlState?.providerFilter ??
      (initialExplicitUrlQuery ? '' : readStorage<string>('bp.filter.provider', ''))
  );
  const [remoteFilter, setRemoteFilter] = useState(
    () =>
      initialUrlState?.remoteFilter ??
      (initialExplicitUrlQuery ? '' : readStorage<string>('bp.filter.remote', ''))
  );
  const [employmentFilter, setEmploymentFilter] = useState(
    () =>
      initialUrlState?.employmentFilter ??
      (initialExplicitUrlQuery ? '' : readStorage<string>('bp.filter.employment', ''))
  );
  const [eligibilityFilter, setEligibilityFilter] = useState<EligibilityFilterMode>(
    () =>
      initialUrlState?.eligibilityFilter ??
      (initialExplicitUrlQuery ? '' : readStorage<EligibilityFilterMode>('bp.filter.eligibility', ''))
  );
  const [onlySalaryListed, setOnlySalaryListed] = useState(
    () =>
      initialUrlState?.onlySalaryListed ??
      (initialExplicitUrlQuery ? false : readStorage<boolean>('bp.filter.salaryOnly', false))
  );
  const [onlySavedJobs, setOnlySavedJobs] = useState<boolean>(
    () => initialUrlState?.onlySavedJobs ?? false
  );
  const [savedJobsMap, setSavedJobsMap] = useState<Record<string, SavedJobEntry>>(() => getSavedJobsMap());
  const [recentSearches, setRecentSearches] = useState<RecentSearchPreset[]>(() => getRecentSearches());
  const [sortField, setSortField] = useState<SortField>(() => readStorage<SortField>('bp.sort.field', null));
  const [sortAsc, setSortAsc] = useState<boolean>(() => readStorage<boolean>('bp.sort.asc', true));
  const [selectedJob, setSelectedJob] = useState<NormalizedJob | null>(null);
  const [activeRowIndex, setActiveRowIndex] = useState<number>(-1);
  const [, setVisitedVersion] = useState(0);

  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const resultsContainerRef = useRef<HTMLDivElement>(null);
  const savedScrollYRef = useRef<number>(0);

  const setApplicantCountry = (rawCode: string) => {
    const normalized = normalizeCountryCode(rawCode) || '';
    if (normalized && normalized !== applicantCountry) {
      trackProductEvent('country_selected', { country: normalized, surface: 'app' });
    }
    setApplicantCountryState(normalized);
    if (!normalized) setEligibilityFilter('');
  };

  const handleClearFilters = () => {
    setTableSearch('');
    setProviderFilter('');
    setRemoteFilter('');
    setEmploymentFilter('');
    setEligibilityFilter('');
    setOnlySalaryListed(false);
    setOnlySavedJobs(false);
  };

  const initialHasUrlSearch = Boolean(
    isWorkspaceRoute && initialExplicitUrlQuery && !initialUrlState?.onlySavedJobs
  );
  const initialUrlSignature = useMemo(
    () =>
      initialHasUrlSearch
        ? buildQuerySignature({
            keywords: initialUrlState?.searchParams?.keywords || '',
            location: initialUrlState?.searchParams?.location ?? searchParams.location,
            workModel: initialUrlState?.searchParams?.workModel ?? searchParams.workModel,
            postAge: initialUrlState?.searchParams?.postAge ?? searchParams.postAge,
            platforms: selectedPlatforms,
            applicantCountry,
            category: initialUrlState?.feedCategory ?? 'all',
          })
        : null,
    // eslint-disable-next-line react-hooks/exhaustive-deps
    []
  );

  const session = useSearchSession({
    isAdminRoute,
    applicantCountry,
    searchParams,
    selectedPlatforms,
    initialOnlySavedJobs: Boolean(initialUrlState?.onlySavedJobs),
    initialUrlSignature,
    initialHasUrlSearch,
    selectedJob,
    setSelectedJob,
    onResetFiltersForNewSearch: () => {
      handleClearFilters();
      setSortField(null);
      setActiveRowIndex(-1);
    },
    onRecordRecentSearch: (params) => setRecentSearches(recordRecentSearch(params)),
  });

  // Persist user preferences to localStorage
  useEffect(() => { writeStorage('bp.searchParams', searchParams); }, [searchParams]);
  useEffect(() => { writeStorage('bp.selectedPlatforms', selectedPlatforms); }, [selectedPlatforms]);
  useEffect(() => { writeStorage('bp.applicantCountry', applicantCountry); }, [applicantCountry]);
  useEffect(() => { writeStorage('bp.filter.search', tableSearch); }, [tableSearch]);
  useEffect(() => { writeStorage('bp.filter.provider', providerFilter); }, [providerFilter]);
  useEffect(() => { writeStorage('bp.filter.remote', remoteFilter); }, [remoteFilter]);
  useEffect(() => { writeStorage('bp.filter.employment', employmentFilter); }, [employmentFilter]);
  useEffect(() => { writeStorage('bp.filter.eligibility', eligibilityFilter); }, [eligibilityFilter]);
  useEffect(() => { writeStorage('bp.filter.salaryOnly', onlySalaryListed); }, [onlySalaryListed]);
  useEffect(() => { writeStorage('bp.sort.field', sortField); }, [sortField]);
  useEffect(() => { writeStorage('bp.sort.asc', sortAsc); }, [sortAsc]);

  // Sync active workspace filters to URL query parameters
  useEffect(() => {
    if (!isWorkspaceRoute || (isAdminRoute && adminAuth !== 'authenticated')) return;
    if (isAdminRoute && adminView !== 'workspace') return;
    syncStateToUrl(
      session.screen,
      {
        searchParams,
        selectedPlatforms,
        applicantCountry,
        eligibilityFilter,
        feedCategory,
        tableSearch,
        providerFilter,
        remoteFilter,
        employmentFilter,
        onlySalaryListed,
        onlySavedJobs,
      },
      isWorkspaceRoute
    );
  }, [
    isAdminRoute,
    adminAuth,
    adminView,
    session.screen,
    isWorkspaceRoute,
    searchParams,
    selectedPlatforms,
    applicantCountry,
    eligibilityFilter,
    feedCategory,
    tableSearch,
    providerFilter,
    remoteFilter,
    employmentFilter,
    onlySalaryListed,
    onlySavedJobs,
  ]);

  // Auto-run search or load instant live feed when opening /app (Bug #1 fix)
  useEffect(() => {
    if (!isWorkspaceRoute) return;
    if (autoSearchDecidedRef.current) return;
    if (isAdminRoute && adminAuth !== 'authenticated') return;
    autoSearchDecidedRef.current = true;
    if (isMockModeActive()) return;

    const urlKw = initialUrlState?.searchParams?.keywords?.trim() || '';
    if (urlKw) {
      const nextParams: SearchParams = {
        ...searchParams,
        ...(initialUrlState?.searchParams ?? {}),
      };
      if (
        !session.savedResultsData?.rawResults?.length ||
        session.savedResultsData.querySignature !== initialUrlSignature
      ) {
        void session.executeSearch(nextParams, selectedPlatforms, applicantCountry);
      }
      return;
    }

    if (initialUrlState?.onlySavedJobs) return;
    if (!session.savedResultsData?.rawResults?.length) {
      void session.loadFeed({
        category: feedCategory,
        applicantCountry,
        workModel: searchParams.workModel,
        location: searchParams.location,
        platforms: selectedPlatforms,
        postAge: searchParams.postAge,
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isWorkspaceRoute, isAdminRoute, adminAuth]);

  // Bug #9b fix: re-read URL params and re-run search/feed on browser Back / Forward
  const prevUrlNonceRef = useRef(urlChangeNonce);
  useEffect(() => {
    if (urlChangeNonce === prevUrlNonceRef.current) return;
    prevUrlNonceRef.current = urlChangeNonce;
    if (!isWorkspaceRoute || isMockModeActive()) return;
    const nextUrl = readStateFromUrl();
    const nextKw = nextUrl?.searchParams?.keywords?.trim() || '';
    const nextParams: SearchParams = {
      keywords: nextKw,
      location: nextUrl?.searchParams?.location ?? '',
      workModel: nextUrl?.searchParams?.workModel ?? 'any',
      postAge: nextUrl?.searchParams?.postAge ?? DEFAULT_POST_AGE,
    };
    const nextCountry =
      nextUrl?.applicantCountry !== undefined ? nextUrl.applicantCountry : applicantCountry;
    const nextCat: FeedCategoryId = nextUrl?.onlySavedJobs
      ? 'saved'
      : nextUrl?.feedCategory ?? 'all';
    setSearchParams(nextParams);
    if (nextUrl?.applicantCountry !== undefined) setApplicantCountryState(nextCountry);
    setFeedCategory(nextCat);
    setOnlySavedJobs(Boolean(nextUrl?.onlySavedJobs));
    setEligibilityFilter(nextUrl?.eligibilityFilter ?? '');
    setTableSearch(nextUrl?.tableSearch ?? '');
    setProviderFilter(nextUrl?.providerFilter ?? '');
    setRemoteFilter(nextUrl?.remoteFilter ?? '');
    setEmploymentFilter(nextUrl?.employmentFilter ?? '');
    setOnlySalaryListed(Boolean(nextUrl?.onlySalaryListed));
    if (nextUrl?.onlySavedJobs) return;
    if (nextKw) {
      void session.executeSearch(nextParams, selectedPlatforms, nextCountry);
    } else {
      void session.loadFeed({
        category: nextCat,
        applicantCountry: nextCountry,
        workModel: nextParams.workModel,
        location: nextParams.location,
        platforms: selectedPlatforms,
        postAge: nextParams.postAge,
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlChangeNonce, isWorkspaceRoute]);

  useEffect(() => {
    if (session.screen === 'delivery' && savedScrollYRef.current > 0) {
      requestAnimationFrame(() => {
        window.scrollTo({ top: savedScrollYRef.current, behavior: 'instant' as ScrollBehavior });
      });
    }
  }, [session.screen]);

  const savedCount = useMemo(() => Object.keys(savedJobsMap).length, [savedJobsMap]);

  const normalizedList = useMemo(() => {
    const nowMs = Date.now();
    if (!onlySavedJobs) {
      return session.rawResults.map((job) => normalizeJob(job, nowMs, applicantCountry));
    }
    const byId = new Map<string, JobListing>();
    for (const job of session.rawResults) {
      if (isJobSaved(job, savedJobsMap)) byId.set(job.id, job);
    }
    for (const entry of Object.values(savedJobsMap)) {
      const alreadyPresent = Array.from(byId.values()).some((ex) => matchesJobIdentity(ex, entry.job));
      if (!alreadyPresent) byId.set(entry.job.id, entry.job);
    }
    return Array.from(byId.values()).map((job) => normalizeJob(job, nowMs, applicantCountry));
  }, [session.rawResults, onlySavedJobs, savedJobsMap, applicantCountry]);

  useEffect(() => {
    setSelectedJob((prev) => {
      if (!prev) return prev;
      return normalizedList.find((item) => matchesJobIdentity(item, prev)) ?? normalizeJob(prev, Date.now(), applicantCountry);
    });
  }, [normalizedList, applicantCountry]);

  const availableProviders = useMemo(
    () => Array.from(new Set(normalizedList.map((job) => job.provider).filter(Boolean))).sort(),
    [normalizedList]
  );

  const availableEmploymentTypes = useMemo(
    () =>
      Array.from(
        new Set(
          normalizedList
            .map((job) => job.displayEmployment)
            .filter((val) => val && val !== '—' && val !== 'Unknown')
        )
      ).sort(),
    [normalizedList]
  );

  const deferredTableSearch = useDeferredValue(tableSearch);
  const filteredResults = useMemo(
    () =>
      filterJobs(normalizedList, {
        search: deferredTableSearch,
        provider: providerFilter,
        remote: remoteFilter,
        employment: employmentFilter,
        salaryOnly: onlySalaryListed,
        applicantCountry,
        eligibilityFilter,
      }),
    [
      normalizedList,
      deferredTableSearch,
      providerFilter,
      remoteFilter,
      employmentFilter,
      onlySalaryListed,
      applicantCountry,
      eligibilityFilter,
    ]
  );

  const sortedResults = useMemo(
    () => sortJobs(filteredResults, sortField, sortAsc),
    [filteredResults, sortField, sortAsc]
  );

  const handleToggleSave = (job: NormalizedJob) => {
    const res = toggleSavedJob(job);
    setSavedJobsMap(res.map);
    if (res.saved) {
      trackProductEvent('job_saved', {
        provider: job.provider || 'unknown',
        category: job.category || 'other',
      });
    }
    toast(res.saved ? 'Added to shortlist' : 'Removed from shortlist');
  };

  const handleChangeStage = (job: NormalizedJob, stage: ApplicationStage) => {
    setSavedJobsMap(updateSavedJobStage(job, stage));
    toast.success(`Application status updated: ${STAGE_LABELS[stage]}`);
  };

  useKeyboardNavigation({
    route,
    screen: session.screen,
    sortedResults,
    activeRowIndex,
    setActiveRowIndex,
    selectedJob,
    setSelectedJob,
    commandOpen,
    setCommandOpen,
    shortcutsOpen,
    setShortcutsOpen,
    setEasterEggOpen,
    searchInputRef,
    onToggleSave: handleToggleSave,
  });

  const mode: 'user' | 'admin' =
    isAdminRoute && adminAuth === 'authenticated' ? 'admin' : 'user';
  const analyticsEnabled = shouldEnableVercelAnalytics() && !isAdminRoute && mode !== 'admin';
  const lastTrackedPathRef = useRef<string | null>(null);

  useEffect(() => {
    if (!analyticsEnabled || typeof window === 'undefined') return;
    const currentPath = window.location.pathname || '/';
    if (lastTrackedPathRef.current === currentPath) return;
    lastTrackedPathRef.current = currentPath;
    trackProductEvent('page_view', {
      route: currentPath,
      referrer: extractReferrerHost(document.referrer, window.location.hostname),
      device: detectDeviceKind(),
    });
  }, [route, analyticsEnabled]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    session.executeSearch();
  };

  const handleSort = (field: SortField) => {
    if (sortField === field) {
      setSortAsc(!sortAsc);
    } else {
      setSortField(field);
      setSortAsc(true);
    }
  };

  const handleMarkVisited = (urlOrId: string) => {
    markVisited(urlOrId);
    setVisitedVersion((v) => v + 1);
  };

  const handleCopyShareLink = () => {
    const shareUrl = buildShareableSearchUrl(
      {
        searchParams,
        selectedPlatforms,
        applicantCountry,
        eligibilityFilter,
        feedCategory,
        tableSearch,
        providerFilter,
        remoteFilter,
        employmentFilter,
        onlySalaryListed,
        onlySavedJobs,
      },
      isAdminRoute ? '/app' : undefined
    );
    if (shareUrl && navigator.clipboard) {
      navigator.clipboard.writeText(shareUrl);
      toast.success('Search link copied');
    }
  };

  const handleAdminLogout = async () => {
    if (session.screen === 'loading') session.handleCancelSearch();
    await handleLogout();
  };

  const handleSelectRecentSearch = (preset: RecentSearchPreset) => {
    const updated: SearchParams = {
      ...searchParams,
      keywords: preset.keywords,
      location: preset.location,
      workModel: preset.workModel,
      postAge: preset.postAge,
    };
    setSearchParams(updated);
    session.executeSearch(updated);
  };

  const handleOpenSavedShortlist = () => {
    const savedEntries = Object.values(savedJobsMap);
    if (savedEntries.length === 0) return;
    if (session.rawResults.length === 0) {
      session.setRawResults(savedEntries.map((e) => e.job));
    }
    setOnlySavedJobs(true);
    if (route !== 'search' && route !== 'admin') {
      pushAppPath(false);
      setRoute('search');
    }
    session.switchScreen('delivery');
  };

  const handleSelectCategory = (cat: FeedCategoryId) => {
    setFeedCategory(cat);
    if (cat === 'saved') {
      setOnlySavedJobs(true);
      if (session.screen !== 'delivery') session.switchScreen('delivery');
      return;
    }
    setOnlySavedJobs(false);
    const nextParams = searchParams.keywords.trim()
      ? { ...searchParams, keywords: '' }
      : searchParams;
    if (searchParams.keywords.trim()) {
      setSearchParams(nextParams);
    }
    void session.loadFeed({
      category: cat,
      applicantCountry,
      workModel: nextParams.workModel,
      location: nextParams.location,
      platforms: selectedPlatforms,
      postAge: nextParams.postAge,
    });
  };

  const handleHeroSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    pushAppPath(false);
    setRoute('search');
    if (searchParams.keywords.trim()) {
      setFeedCategory('all');
      setOnlySavedJobs(false);
      void session.executeSearch(searchParams, selectedPlatforms, applicantCountry);
    } else {
      setFeedCategory('all');
      setOnlySavedJobs(false);
      void session.loadFeed({
        category: 'all',
        applicantCountry,
        workModel: searchParams.workModel,
        location: searchParams.location,
        platforms: selectedPlatforms,
        postAge: searchParams.postAge,
      });
    }
  };

  const handleWidenDateRange = () => {
    const updated = { ...searchParams, postAge: DEFAULT_POST_AGE };
    setSearchParams(updated);
    session.executeSearch(updated);
  };

  const handleDownloadCsv = () => {
    downloadCsv(sortedResults, searchParams.keywords, mode);
    toast.success('CSV export downloaded');
  };

  const handleDownloadJson = () => {
    downloadJson(sortedResults, searchParams.keywords, mode);
    toast.success('JSON export downloaded');
  };

  const handleEditSearch = () => {
    savedScrollYRef.current = window.scrollY;
    session.switchScreen('form');
  };

  const resetToFreshSearchForm = () => {
    session.abortActiveSearch();
    const allPlatformIds = ALL_PLATFORMS.map((p) => p.id);
    setSelectedPlatforms(allPlatformIds);
    writeStorage('bp.selectedPlatforms', allPlatformIds);
    setOnlySavedJobs(false);
    setFeedCategory('all');
    setSelectedJob(null);
    setSearchParams({ keywords: '', location: '', workModel: 'any', postAge: DEFAULT_POST_AGE });
  };

  const handleNewSearch = () => {
    resetToFreshSearchForm();
    session.switchScreen('form');
  };

  const handleBrowseAllJobs = () => {
    resetToFreshSearchForm();
    handleClearFilters();
    setSortField(null);
    setActiveRowIndex(-1);
    void session.loadFeed({
      category: 'all',
      applicantCountry,
      workModel: 'any',
      location: '',
      platforms: ALL_PLATFORMS.map((p) => p.id),
      postAge: DEFAULT_POST_AGE,
    });
    resultsContainerRef.current?.querySelector('.table-desktop-view')?.scrollTo({ top: 0 });
    window.scrollTo({ top: 0 });
  };

  const handleStartNewSearch = () => {
    resetToFreshSearchForm();
    runViewTransition(() => {
      setRoute('search');
      pushAppPath(true);
    });
    void session.loadFeed({
      category: 'all',
      applicantCountry,
      workModel: 'any',
      location: '',
      platforms: ALL_PLATFORMS.map((p) => p.id),
      postAge: DEFAULT_POST_AGE,
    });
  };

  const handleSearchPlatforms = (platformIds: string[]) => {
    setSelectedPlatforms(platformIds);
    writeStorage('bp.selectedPlatforms', platformIds);
    if (searchParams.keywords.trim()) {
      navigateTo('search');
      session.executeSearch(searchParams, platformIds);
      return;
    }
    setOnlySavedJobs(false);
    setSelectedJob(null);
    session.setScreen('form');
    navigateTo('search');
  };

  const handleQuickSearch = (keywords: string, countryCode?: string) => {
    const trimmed = keywords.trim();
    if (!trimmed) return;
    if (countryCode !== undefined) setApplicantCountry(countryCode);
    const nextParams: SearchParams = { ...searchParams, keywords: trimmed };
    setSearchParams(nextParams);
    pushAppPath(false);
    setRoute('search');
    session.executeSearch(nextParams, selectedPlatforms);
  };

  let pageContent: React.ReactNode;

  if (PUBLIC_ROUTES.has(route)) {
    pageContent = (
      <div className="app-container min-h-screen flex flex-col bg-[var(--bg)] text-[var(--ink)]">
        <Header
          activeRoute={route}
          onNavigate={navigateTo}
          onStartNewSearch={handleStartNewSearch}
          onOpenShortcuts={() => setShortcutsOpen(true)}
          onOpenCommand={() => setCommandOpen(true)}
          theme={theme}
          onToggleTheme={handleToggleTheme}
          mode={mode}
          savedCount={savedCount}
          onOpenSavedShortlist={handleOpenSavedShortlist}
        />

        <main className="flex-1">
          {route === 'home' && (
            <HomePage
              onNavigate={navigateTo}
              onStartNewSearch={handleStartNewSearch}
              searchParams={searchParams}
              setSearchParams={setSearchParams}
              onSearchSubmit={handleHeroSearchSubmit}
              selectedPlatforms={selectedPlatforms}
              setSelectedPlatforms={setSelectedPlatforms}
              applicantCountry={applicantCountry}
              onChangeApplicantCountry={setApplicantCountry}
              savedCount={savedCount}
              onOpenSavedShortlist={handleOpenSavedShortlist}
              onSearchPlatforms={handleSearchPlatforms}
              onQuickSearch={handleQuickSearch}
            />
          )}
          <Suspense fallback={null}>
            {route === 'product' && <ProductPage onNavigate={navigateTo} onStartNewSearch={handleStartNewSearch} />}
            {route === 'sources' && (
              <SourcesPage
                onNavigate={navigateTo}
                onSearchPlatforms={handleSearchPlatforms}
                onStartNewSearch={handleStartNewSearch}
              />
            )}
            {route === 'about' && <AboutPage onNavigate={navigateTo} onStartNewSearch={handleStartNewSearch} />}
            {route === 'contact' && <ContactPage onNavigate={navigateTo} />}
            {route === 'changelog' && <ChangelogPage onNavigate={navigateTo} onStartNewSearch={handleStartNewSearch} />}
            {route === 'takedown' && <TakedownPage onNavigate={navigateTo} />}
            {route === 'privacy' && <PrivacyPage onNavigate={navigateTo} />}
            {route === 'terms' && <TermsPage onNavigate={navigateTo} />}
            {route === 'not_found' && (
              <NotFoundPage onNavigate={navigateTo} onStartNewSearch={handleStartNewSearch} />
            )}
          </Suspense>
        </main>

        <Footer
          activeRoute={route}
          onNavigate={navigateTo}
          onNewSearch={handleStartNewSearch}
          onOpenShortcuts={() => setShortcutsOpen(true)}
          onLogoEasterEgg={() => setEasterEggOpen(true)}
        />

        {mode === 'admin' && (
          <Suspense fallback={null}>
            <CommandPalette
              open={commandOpen}
              onOpenChange={setCommandOpen}
              onNewSearch={handleStartNewSearch}
              onEditSearch={() => {
                navigateTo('search');
                handleEditSearch();
              }}
              onRunAgain={() => {
                navigateTo('search');
                session.executeSearch();
              }}
              onClearSaved={session.handleClearSavedResults}
              onDownloadCsv={handleDownloadCsv}
              onDownloadJson={handleDownloadJson}
              onFocusFilter={() => navigateTo('search')}
              onOpenShortcuts={() => setShortcutsOpen(true)}
              onSwitchToWorkspace={() => navigateTo('search')}
              theme={theme}
              onToggleTheme={handleToggleTheme}
              hasResults={session.rawResults.length > 0}
              hasSavedResults={Boolean(session.savedTimestamp)}
            />
          </Suspense>
        )}

        {shortcutsOpen && (
          <Suspense fallback={null}>
            <ShortcutsModal isOpen={shortcutsOpen} onClose={() => setShortcutsOpen(false)} mode={mode} />
          </Suspense>
        )}

        {easterEggOpen && (
          <Suspense fallback={null}>
            <BottomPotEasterEgg open={easterEggOpen} onClose={() => setEasterEggOpen(false)} theme={theme} />
          </Suspense>
        )}

        <Toaster theme={theme} />
      </div>
    );
  } else if (isAdminRoute && adminAuth !== 'authenticated') {
    pageContent =
      adminAuth === 'checking' ? (
        <div
          className="min-h-screen w-full transition-colors duration-150"
          style={{ backgroundColor: 'var(--bg)' }}
          aria-busy="true"
          aria-label="Verifying administrator session"
        />
      ) : (
        <Suspense fallback={null}>
          <AdminLogin
            onLoginSuccess={() => setAdminAuth('authenticated')}
            theme={theme}
            onToggleTheme={handleToggleTheme}
            onNavigate={navigateTo}
          />
        </Suspense>
      );
  } else if (mode === 'admin' && adminView === 'dashboard') {
    pageContent = (
      <Suspense fallback={null}>
        <AdminDashboard
          onOpenSearchWorkspace={() => setAdminView('workspace')}
          onLogout={handleAdminLogout}
        />
      </Suspense>
    );
  } else if (mode === 'admin' && adminView === 'workspace') {
    pageContent = (
      <Suspense fallback={null}>
        <AdminSearchTelemetry
          onBackToDashboard={() => setAdminView('dashboard')}
          onLogout={handleAdminLogout}
          searchParams={searchParams}
          setSearchParams={setSearchParams}
          onSubmit={handleSubmit}
          onCancelSearch={session.handleCancelSearch}
          isStreaming={session.isStreaming}
          loadingMessage={session.loadingMessage}
          errorMessage={session.errorMessage}
          applicantCountry={applicantCountry}
          onChangeApplicantCountry={setApplicantCountry}
          rawResults={session.rawResults}
          filteredResults={sortedResults}
          metrics={session.metrics}
          tableSearch={tableSearch}
          setTableSearch={setTableSearch}
          providerFilter={providerFilter}
          setProviderFilter={setProviderFilter}
          remoteFilter={remoteFilter}
          setRemoteFilter={setRemoteFilter}
          eligibilityFilter={eligibilityFilter}
          setEligibilityFilter={setEligibilityFilter}
          availableProviders={availableProviders}
          onClearFilters={handleClearFilters}
        />
      </Suspense>
    );
  } else {
    pageContent = (
      <>
        <Suspense fallback={null}>
          <Workspace
            mode={mode}
            onLogout={handleAdminLogout}
            search={{
              searchParams,
              setSearchParams,
              handleSubmit,
              handleCancelSearch: session.handleCancelSearch,
              handleEditSearch,
              handleNewSearch,
              handleBrowseAllJobs,
              executeSearch: session.executeSearch,
              selectedPlatforms,
              setSelectedPlatforms,
              applicantCountry,
              setApplicantCountry,
              recentSearches,
              handleSelectRecentSearch,
              handleClearRecentSearches: () => setRecentSearches(clearRecentSearches()),
              savedCount,
              handleOpenSavedShortlist,
              handleWidenDateRange,
              loadingMessage: session.loadingMessage,
              errorMessage: session.errorMessage,
              isRateLimited: session.isRateLimited,
            }}
            filters={{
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
              feedCategory,
              onSelectCategory: handleSelectCategory,
              feedFacets: session.feedFacets,
              isFeedMode: session.isFeedMode,
            }}
            results={{
              rawResults: session.rawResults,
              normalizedList,
              sortedResults,
              totalAvailable: session.totalAvailable,
              hasMore: session.hasMore,
              isLoadingMore: session.isLoadingMore,
              handleLoadMore: session.handleLoadMore,
              metrics: session.metrics,
              savedTimestamp: session.savedTimestamp,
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
              handleClearSavedResults: session.handleClearSavedResults,
              handleDownloadCsv,
              handleDownloadJson,
              handleCopyShareLink,
              resultsContainerRef,
            }}
            shell={{
              activeRoute: route,
              onNavigate: navigateTo,
              isStreaming: session.isStreaming,
              screen: session.screen,
              switchScreen: session.switchScreen,
              theme,
              handleToggleTheme,
              telemetryOpen,
              setTelemetryOpen,
              commandOpen,
              setCommandOpen,
              shortcutsOpen,
              setShortcutsOpen,
              onLogoEasterEgg: () => setEasterEggOpen(true),
            }}
          />
        </Suspense>
        {easterEggOpen && (
          <Suspense fallback={null}>
            <BottomPotEasterEgg open={easterEggOpen} onClose={() => setEasterEggOpen(false)} theme={theme} />
          </Suspense>
        )}
      </>
    );
  }

  return (
    <>
      {pageContent}
      {analyticsEnabled && <Analytics />}
    </>
  );
}

export default App;
