import type { EligibilityFilterMode, FeedCategoryId, SearchParams } from '../types';
import { DEFAULT_POST_AGE } from './constants';
import { readStorage, removeStorage, writeStorage } from './storage';
import { hasAnyNigerianSelected } from './nigerianPlatforms';
import { normalizeCountryCode } from './countries';

const VALID_ELIG_MODES = new Set<EligibilityFilterMode>([
  'eligible_or_likely',
  'eligible_and_unknown',
  'eligible',
  'likely_open',
  'likely_restricted',
  'unknown',
  'restricted',
]);

const VALID_FEED_CATEGORIES = new Set<FeedCategoryId>([
  'all',
  'engineering',
  'data_ai',
  'design',
  'product',
  'ops_growth',
  'intern_junior',
  'saved',
]);

export interface RecentSearchPreset {
  id: string;
  keywords: string;
  location: string;
  workModel: string;
  postAge: string;
  timestamp: number;
}

const RECENT_SEARCHES_KEY = 'bp.recentSearches.v1';
const MAX_RECENT_SEARCHES = 5;

export function getRecentSearches(): RecentSearchPreset[] {
  return readStorage<RecentSearchPreset[]>(RECENT_SEARCHES_KEY, []);
}

export function recordRecentSearch(params: SearchParams): RecentSearchPreset[] {
  const kw = params.keywords.trim();
  if (!kw) return getRecentSearches();

  const loc = params.location.trim();
  const id = `${kw.toLowerCase()}|${loc.toLowerCase()}|${params.workModel}`;
  const existing = getRecentSearches().filter((item) => item.id !== id);
  const next: RecentSearchPreset[] = [
    {
      id,
      keywords: kw,
      location: loc,
      workModel: params.workModel || 'any',
      postAge: params.postAge || DEFAULT_POST_AGE,
      timestamp: Date.now(),
    },
    ...existing,
  ].slice(0, MAX_RECENT_SEARCHES);

  writeStorage(RECENT_SEARCHES_KEY, next);
  return next;
}

export function clearRecentSearches(): RecentSearchPreset[] {
  removeStorage(RECENT_SEARCHES_KEY);
  return [];
}

export interface UrlSyncedState {
  searchParams?: Partial<SearchParams>;
  applicantCountry?: string;
  eligibilityFilter?: EligibilityFilterMode;
  feedCategory?: FeedCategoryId;
  tableSearch?: string;
  providerFilter?: string;
  remoteFilter?: string;
  employmentFilter?: string;
  onlySalaryListed?: boolean;
  onlySavedJobs?: boolean;
  ngParam?: '0' | '1' | null;
}

export interface WorkspaceUrlState {
  searchParams: SearchParams;
  selectedPlatforms?: string[];
  applicantCountry?: string;
  eligibilityFilter?: EligibilityFilterMode;
  feedCategory?: FeedCategoryId;
  tableSearch: string;
  providerFilter: string;
  remoteFilter: string;
  employmentFilter: string;
  onlySalaryListed: boolean;
  onlySavedJobs: boolean;
}

export function readStateFromUrl(): UrlSyncedState | null {
  if (typeof window === 'undefined') return null;
  const params = new URLSearchParams(window.location.search);
  const hasAny =
    params.has('q') ||
    params.has('loc') ||
    params.has('wm') ||
    params.has('age') ||
    params.has('ng') ||
    params.has('cc') ||
    params.has('elig') ||
    params.has('cat') ||
    params.has('flt') ||
    params.has('prov') ||
    params.has('rem') ||
    params.has('emp') ||
    params.has('sal') ||
    params.has('saved');

  if (!hasAny) return null;

  const searchParams: Partial<SearchParams> = {};
  if (params.has('q')) searchParams.keywords = params.get('q') || '';
  if (params.has('loc')) searchParams.location = params.get('loc') || '';
  if (params.has('wm')) searchParams.workModel = params.get('wm') || 'any';
  if (params.has('age')) searchParams.postAge = params.get('age') || DEFAULT_POST_AGE;

  let ngParam: '0' | '1' | null = null;
  if (params.has('ng')) {
    const rawNg = params.get('ng');
    if (rawNg === '0' || rawNg === '1') {
      ngParam = rawNg;
    }
  }

  const applicantCountry = params.has('cc')
    ? normalizeCountryCode(params.get('cc')) || ''
    : undefined;

  const rawElig = params.get('elig') as EligibilityFilterMode | null;
  const eligibilityFilter =
    rawElig && VALID_ELIG_MODES.has(rawElig) ? rawElig : undefined;

  const rawCat = params.get('cat') as FeedCategoryId | null;
  const feedCategory =
    rawCat && VALID_FEED_CATEGORIES.has(rawCat) ? rawCat : undefined;

  return {
    searchParams: Object.keys(searchParams).length > 0 ? searchParams : undefined,
    applicantCountry,
    eligibilityFilter,
    feedCategory,
    tableSearch: params.get('flt') || undefined,
    providerFilter: params.get('prov') || undefined,
    remoteFilter: params.get('rem') || undefined,
    employmentFilter: params.get('emp') || undefined,
    onlySalaryListed: params.has('sal') ? params.get('sal') === '1' : undefined,
    onlySavedJobs: params.has('saved') ? params.get('saved') === '1' : undefined,
    ngParam,
  };
}

export function hasExplicitUrlQuery(urlState: UrlSyncedState | null): boolean {
  if (!urlState) return false;
  return Boolean(
    urlState.searchParams?.keywords?.trim() ||
      urlState.searchParams?.location?.trim() ||
      (urlState.searchParams?.workModel && urlState.searchParams.workModel !== 'any') ||
      urlState.searchParams?.postAge ||
      urlState.feedCategory ||
      urlState.onlySavedJobs
  );
}

export function resolveInitialSearchParams(
  urlState: UrlSyncedState | null,
  stored: SearchParams
): SearchParams {
  if (hasExplicitUrlQuery(urlState)) {
    return {
      keywords: urlState?.searchParams?.keywords ?? '',
      location: urlState?.searchParams?.location ?? '',
      workModel: urlState?.searchParams?.workModel ?? 'any',
      postAge: urlState?.searchParams?.postAge || DEFAULT_POST_AGE,
    };
  }
  return {
    keywords: stored.keywords ?? '',
    location: stored.location ?? '',
    workModel: stored.workModel || 'any',
    postAge: stored.postAge || DEFAULT_POST_AGE,
  };
}

export function buildShareableSearchUrl(state: WorkspaceUrlState, overridePath?: string): string {
  if (typeof window === 'undefined') return '';
  const url = new URL(window.location.href);
  const currentMock = url.searchParams.get('mock');
  const currentView = url.searchParams.get('view');
  const nextParams = new URLSearchParams();

  if (currentMock) {
    nextParams.set('mock', currentMock);
  }
  if (currentView) {
    nextParams.set('view', currentView);
  }
  if (state.searchParams.keywords.trim()) {
    nextParams.set('q', state.searchParams.keywords.trim());
  }
  if (state.searchParams.location.trim()) {
    nextParams.set('loc', state.searchParams.location.trim());
  }
  if (state.searchParams.workModel && state.searchParams.workModel !== 'any') {
    nextParams.set('wm', state.searchParams.workModel);
  }
  if (state.searchParams.postAge && state.searchParams.postAge !== DEFAULT_POST_AGE) {
    nextParams.set('age', state.searchParams.postAge);
  }
  if (state.feedCategory && state.feedCategory !== 'all' && state.feedCategory !== 'saved') {
    nextParams.set('cat', state.feedCategory);
  }
  if (state.applicantCountry) {
    nextParams.set('cc', state.applicantCountry);
  }
  if (state.applicantCountry && state.eligibilityFilter) {
    nextParams.set('elig', state.eligibilityFilter);
  }
  if (state.selectedPlatforms) {
    const hasAnyNigerian = hasAnyNigerianSelected(state.selectedPlatforms);
    nextParams.set('ng', hasAnyNigerian ? '1' : '0');
  }
  if (state.tableSearch.trim()) {
    nextParams.set('flt', state.tableSearch.trim());
  }
  if (state.providerFilter) {
    nextParams.set('prov', state.providerFilter);
  }
  if (state.remoteFilter) {
    nextParams.set('rem', state.remoteFilter);
  }
  if (state.employmentFilter) {
    nextParams.set('emp', state.employmentFilter);
  }
  if (state.onlySalaryListed) {
    nextParams.set('sal', '1');
  }
  if (state.onlySavedJobs) {
    nextParams.set('saved', '1');
  }

  const defaultPath = url.pathname === '/' || url.pathname === '/search' ? '/app' : url.pathname;
  const targetPath = overridePath || defaultPath;
  const qs = nextParams.toString();
  return `${url.origin}${targetPath}${qs ? `?${qs}` : ''}`;
}

export function syncStateToUrl(
  screen: 'form' | 'loading' | 'delivery' | 'error',
  state: WorkspaceUrlState,
  isWorkspace: boolean = true
): void {
  if (typeof window === 'undefined' || !window.history?.replaceState) return;
  if (!isWorkspace) {
    return;
  }

  // Bug #9a fix: never wipe ?q=... while loading or on an error state (only on clean form screen)
  if (screen === 'loading' || screen === 'error') {
    return;
  }

  if (screen === 'form') {
    const url = new URL(window.location.href);
    const currentMock = url.searchParams.get('mock');
    const currentView = url.searchParams.get('view');
    const params = new URLSearchParams();
    if (currentMock) params.set('mock', currentMock);
    if (currentView) params.set('view', currentView);
    const qs = params.toString();
    const targetPath = url.pathname === '/' || url.pathname === '/search' ? '/app' : url.pathname;
    const cleanUrl = `${targetPath}${qs ? `?${qs}` : ''}`;
    if (`${window.location.pathname}${window.location.search}` !== cleanUrl) {
      window.history.replaceState(null, '', cleanUrl);
    }
    return;
  }

  const shareable = buildShareableSearchUrl(state);
  if (shareable && shareable !== window.location.href) {
    const parsed = new URL(shareable);
    window.history.replaceState(null, '', `${parsed.pathname}${parsed.search}`);
  }
}

