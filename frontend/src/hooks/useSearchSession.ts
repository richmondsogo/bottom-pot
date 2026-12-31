import { useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import type {
  DoneMetrics,
  FeedCategoryId,
  FeedFacets,
  JobListing,
  NormalizedJob,
  SearchParams,
} from '../types';
import { apiCredentials, apiUrl } from '../lib/apiBase';
import { ALL_PLATFORMS, DEFAULT_POST_AGE } from '../lib/constants';
import { normalizeCountryCode } from '../lib/countries';
import { matchesJobIdentity, upsertJobBatch } from '../lib/identity';
import { generateMockJobs, getMockMetrics, getMockModeType, isMockModeActive } from '../lib/mock';
import { normalizeJob } from '../lib/normalize';
import { getSavedJobsMap } from '../lib/savedJobs';
import { runViewTransition } from '../lib/viewTransition';
import { trackProductEvent } from '../lib/analytics';

export interface QuerySignatureInput {
  keywords: string;
  location: string;
  workModel: string;
  postAge: string;
  platforms: string[];
  applicantCountry?: string;
  category?: FeedCategoryId;
}

export function buildQuerySignature(input: QuerySignatureInput): string {
  const sortedPlats = [...input.platforms].map((p) => p.trim().toLowerCase()).filter(Boolean).sort();
  return JSON.stringify({
    q: input.keywords.trim().toLowerCase(),
    loc: input.location.trim().toLowerCase(),
    wm: (input.workModel || 'any').toLowerCase(),
    age: input.postAge || DEFAULT_POST_AGE,
    p: sortedPlats,
    cc: normalizeCountryCode(input.applicantCountry || '') || '',
    cat: input.category && input.category !== 'saved' ? input.category : 'all',
  });
}

export interface SavedResultsPayload {
  rawResults: JobListing[];
  metrics: DoneMetrics | null;
  savedAt: number;
  totalAvailable?: number | null;
  hasMore?: boolean;
  cardsQuery?: string | null;
  feedMode?: boolean;
  feedFacets?: FeedFacets | null;
  querySignature?: string | null;
}

export function loadSavedResultsFromStorage(): SavedResultsPayload | null {
  try {
    const raw = localStorage.getItem('bp.savedResults');
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (parsed && Array.isArray(parsed.rawResults) && parsed.rawResults.length > 0) {
      return parsed as SavedResultsPayload;
    }
  } catch {
    // Ignore corrupt local data
  }
  return null;
}

interface UseSearchSessionOptions {
  isAdminRoute: boolean;
  applicantCountry: string;
  searchParams: SearchParams;
  selectedPlatforms: string[];
  initialOnlySavedJobs: boolean;
  initialUrlSignature?: string | null;
  initialHasUrlSearch?: boolean;
  selectedJob: NormalizedJob | null;
  setSelectedJob: React.Dispatch<React.SetStateAction<NormalizedJob | null>>;
  onResetFiltersForNewSearch: () => void;
  onRecordRecentSearch: (params: SearchParams) => void;
}

export interface LoadFeedOptions {
  category?: FeedCategoryId;
  applicantCountry?: string;
  workModel?: string;
  location?: string;
  platforms?: string[];
  postAge?: string;
  offset?: number;
  append?: boolean;
}

export function useSearchSession({
  isAdminRoute,
  applicantCountry,
  searchParams,
  selectedPlatforms,
  initialOnlySavedJobs,
  initialUrlSignature = null,
  initialHasUrlSearch = false,
  selectedJob,
  setSelectedJob,
  onResetFiltersForNewSearch,
  onRecordRecentSearch,
}: UseSearchSessionOptions) {
  const savedResultsData = useMemo(() => {
    const stored = loadSavedResultsFromStorage();
    if (!stored) return null;
    // Bug #1 fix: ignore stale saved results whenever a direct URL specifies a different search
    if (
      initialHasUrlSearch &&
      initialUrlSignature &&
      stored.querySignature !== initialUrlSignature
    ) {
      return null;
    }
    return stored;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const [rawResults, setRawResults] = useState<JobListing[]>(() => {
    if (isMockModeActive()) {
      const mode = getMockModeType();
      return mode === 'default' || mode === 'slow' ? generateMockJobs() : [];
    }
    if (savedResultsData?.rawResults?.length) return savedResultsData.rawResults;
    if (initialOnlySavedJobs) {
      const entries = Object.values(getSavedJobsMap());
      if (entries.length > 0) return entries.map((e) => e.job);
    }
    return [];
  });

  const [metrics, setMetrics] = useState<DoneMetrics | null>(() => {
    if (isMockModeActive()) {
      const mode = getMockModeType();
      if (mode === 'default' || mode === 'slow') return getMockMetrics(150);
      if (mode === 'empty') return getMockMetrics(0);
      return null;
    }
    return savedResultsData?.metrics || null;
  });

  const [savedTimestamp, setSavedTimestamp] = useState<number | null>(
    () => savedResultsData?.savedAt || null
  );
  const [totalAvailable, setTotalAvailable] = useState<number | null>(() =>
    typeof savedResultsData?.totalAvailable === 'number' ? savedResultsData.totalAvailable : null
  );
  const [hasMore, setHasMore] = useState<boolean>(() => Boolean(savedResultsData?.hasMore));
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [isFeedMode, setIsFeedMode] = useState<boolean>(() => Boolean(savedResultsData?.feedMode));
  const [feedFacets, setFeedFacets] = useState<FeedFacets | null>(
    () => savedResultsData?.feedFacets ?? null
  );
  const lastCardsQueryRef = useRef<string | null>(savedResultsData?.cardsQuery ?? null);
  const lastEndpointRef = useRef<'/api/jobs/feed' | '/api/search/cards'>(
    savedResultsData?.feedMode ? '/api/jobs/feed' : '/api/search/cards'
  );

  const [screen, setScreen] = useState<'form' | 'loading' | 'delivery' | 'error'>(() => {
    if (isMockModeActive()) {
      return getMockModeType() === 'error' ? 'error' : 'delivery';
    }
    if (savedResultsData?.rawResults?.length) return 'delivery';
    if (initialOnlySavedJobs && Object.keys(getSavedJobsMap()).length > 0) return 'delivery';
    return 'form';
  });

  const switchScreen = (newScreen: 'form' | 'loading' | 'delivery' | 'error') => {
    runViewTransition(() => setScreen(newScreen));
  };

  const [errorMessage, setErrorMessage] = useState<string>(() =>
    isMockModeActive() && getMockModeType() === 'error'
      ? 'Simulation error: HTTP 500 downstream ATS indexing error.'
      : ''
  );
  const [isRateLimited, setIsRateLimited] = useState(false);
  const [isStreaming, setIsStreaming] = useState(false);
  const [loadingMessage, setLoadingMessage] = useState('');
  const abortControllerRef = useRef<AbortController | null>(null);

  const persistResults = (
    results: JobListing[],
    currentMetrics: DoneMetrics | null,
    pagination?: {
      totalAvailable: number | null;
      hasMore: boolean;
      cardsQuery: string | null;
      feedMode?: boolean;
      feedFacets?: FeedFacets | null;
      querySignature?: string | null;
    }
  ) => {
    try {
      const timestamp = Date.now();
      const payload = JSON.stringify({
        rawResults: results,
        metrics: currentMetrics,
        savedAt: timestamp,
        ...(pagination ?? {}),
      });
      if (payload.length <= 3 * 1024 * 1024) {
        localStorage.setItem('bp.savedResults', payload);
        setSavedTimestamp(timestamp);
      }
    } catch {
      // Ignore QuotaExceededError
    }
  };

  // Re-evaluate backend eligibility whenever applicant country changes
  const evaluatedEligibilityKeysRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    const evaluatedKeys = evaluatedEligibilityKeysRef.current;
    if (rawResults.length === 0) {
      evaluatedKeys.clear();
      return;
    }
    if (isMockModeActive()) return;
    const cc = normalizeCountryCode(applicantCountry);
    if (!cc) return;

    const pending = rawResults.filter((job) => {
      const existingCc = normalizeCountryCode(job.eligibility?.applicant_assessment?.applicant_country_code);
      if (existingCc === cc) return false;
      return !evaluatedKeys.has(`${cc}::${job.id}`);
    });
    if (pending.length === 0) return;

    for (const job of pending) evaluatedKeys.add(`${cc}::${job.id}`);
    let settled = false;
    const controller = new AbortController();

    fetch(apiUrl('/api/eligibility/evaluate'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      signal: controller.signal,
      body: JSON.stringify({
        applicant_country: cc,
        jobs: pending.map((job) => ({
          id: job.id,
          provider: job.provider ?? null,
          eligibility: job.eligibility ?? null,
          work_model: job.work_model ?? null,
          location: job.location ?? null,
        })),
      }),
    })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        settled = true;
        const assessments = data?.assessments;
        if (!assessments || typeof assessments !== 'object') return;
        setRawResults((prev) => {
          let changed = false;
          const next = prev.map((job) => {
            const assessment = assessments[job.id];
            if (!assessment) return job;
            changed = true;
            return {
              ...job,
              eligibility: { ...(job.eligibility ?? {}), applicant_assessment: assessment },
            };
          });
          return changed ? next : prev;
        });
      })
      .catch(() => {
        settled = true;
      });

    return () => {
      if (!settled) {
        for (const job of pending) evaluatedKeys.delete(`${cc}::${job.id}`);
      }
      controller.abort();
    };
  }, [applicantCountry, rawResults]);

  const loadFeed = async (opts: LoadFeedOptions = {}) => {
    const effCategory: FeedCategoryId =
      opts.category && opts.category !== 'saved' ? opts.category : 'all';
    const effCountry =
      opts.applicantCountry !== undefined ? opts.applicantCountry : applicantCountry;
    const effWorkModel = opts.workModel !== undefined ? opts.workModel : searchParams.workModel;
    const effLocation = opts.location !== undefined ? opts.location : searchParams.location;
    const effPlatforms = opts.platforms ?? selectedPlatforms;
    const effPostAge = opts.postAge ?? searchParams.postAge ?? DEFAULT_POST_AGE;
    const effOffset = opts.offset ?? 0;

    if (!opts.append) {
      abortControllerRef.current?.abort();
      setIsRateLimited(false);
      setIsStreaming(true);
      setSelectedJob(null);
      setIsFeedMode(true);
      setLoadingMessage('Loading open roles...');
      if (rawResults.length === 0) {
        switchScreen('loading');
      }
    }

    if (isMockModeActive()) {
      const mockJobs = generateMockJobs();
      const mockMetrics = getMockMetrics(mockJobs.length);
      setRawResults(mockJobs);
      setMetrics(mockMetrics);
      setTotalAvailable(mockJobs.length);
      setHasMore(false);
      setIsFeedMode(true);
      setIsStreaming(false);
      switchScreen('delivery');
      return;
    }

    const controller = new AbortController();
    abortControllerRef.current = controller;

    const queryParams = new URLSearchParams();
    if (effCategory !== 'all') queryParams.set('category', effCategory);
    if (effLocation.trim()) queryParams.set('location', effLocation.trim());
    if (effWorkModel === 'remote') queryParams.set('work_model', 'remote');
    else if (effWorkModel === 'hybrid') queryParams.set('work_model', 'hybrid');
    else if (effWorkModel === 'onsite' || effWorkModel === 'in_person') {
      queryParams.set('work_model', 'in_person');
    }
    if (effPlatforms.length > 0 && effPlatforms.length < ALL_PLATFORMS.length) {
      queryParams.set('platforms', effPlatforms.join(','));
    }
    if (effPostAge && /^\d+$/.test(effPostAge) && Number(effPostAge) < 90) {
      queryParams.set('days_back', effPostAge);
    }
    const normCc = normalizeCountryCode(effCountry);
    if (normCc) queryParams.set('applicant_country', normCc);

    const baseFeedQuery = queryParams.toString();
    const requestParams = new URLSearchParams(queryParams);
    requestParams.set('limit', '40');
    requestParams.set('offset', String(effOffset));

    const sig = buildQuerySignature({
      keywords: '',
      location: effLocation,
      workModel: effWorkModel,
      postAge: effPostAge,
      platforms: effPlatforms,
      applicantCountry: normCc || '',
      category: effCategory,
    });

    try {
      const res = await fetch(apiUrl(`/api/jobs/feed?${requestParams.toString()}`), {
        signal: controller.signal,
        credentials: apiCredentials(),
        headers: { Accept: 'application/json' },
      });
      if (res.status === 429) {
        setIsRateLimited(true);
        throw new Error('Please wait a little before trying again.');
      }
      if (!res.ok) {
        throw new Error(`Could not load live jobs (HTTP ${res.status}).`);
      }
      const payload = (await res.json()) as {
        items?: JobListing[];
        jobs?: JobListing[];
        total?: number;
        total_count?: number;
        has_more?: boolean;
        facets?: FeedFacets;
      };
      const items = Array.isArray(payload.items)
        ? payload.items
        : Array.isArray(payload.jobs)
          ? payload.jobs
          : [];
      const totalCount =
        typeof payload.total === 'number'
          ? payload.total
          : typeof payload.total_count === 'number'
            ? payload.total_count
            : items.length;
      const moreAvailable = Boolean(payload.has_more);
      if (payload.facets) {
        setFeedFacets(payload.facets);
      }

      const nextJobs = opts.append ? upsertJobBatch(rawResults, items).results : items;
      const nextTotal = !moreAvailable ? nextJobs.length : Math.max(totalCount, nextJobs.length);
      const nextMetrics: DoneMetrics = { total: nextJobs.length, cached: true, partial: false };
      lastCardsQueryRef.current = baseFeedQuery;
      lastEndpointRef.current = '/api/jobs/feed';
      setTotalAvailable(nextTotal);
      setHasMore(moreAvailable);
      setIsFeedMode(true);
      setRawResults(nextJobs);
      setMetrics(nextMetrics);
      persistResults(nextJobs, nextMetrics, {
        totalAvailable: nextTotal,
        hasMore: moreAvailable,
        cardsQuery: baseFeedQuery,
        feedMode: true,
        feedFacets: payload.facets ?? feedFacets,
        querySignature: sig,
      });
      if (!opts.append && nextJobs.length === 0) {
        trackProductEvent('search_zero_results', {
          has_query: '0',
          work_model: effWorkModel || 'any',
          country: normCc || '',
        });
      }
      switchScreen('delivery');
    } catch (err: unknown) {
      if (err instanceof Error && err.name === 'AbortError') return;
      setErrorMessage(err instanceof Error ? err.message : String(err));
      switchScreen('error');
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
      }
      setIsStreaming(false);
    }
  };

  const executeSearch = async (
    customParams?: SearchParams,
    platformsOverride?: string[],
    countryOverride?: string
  ) => {
    const paramsToUse = customParams || searchParams;
    const activePlatforms = platformsOverride ?? selectedPlatforms;
    const effCountry = countryOverride !== undefined ? countryOverride : applicantCountry;
    const trimmedKeywords = paramsToUse.keywords.trim();

    if (!trimmedKeywords) {
      await loadFeed({
        category: 'all',
        applicantCountry: effCountry,
        workModel: paramsToUse.workModel,
        location: paramsToUse.location,
        platforms: activePlatforms,
        postAge: paramsToUse.postAge,
      });
      return;
    }

    onRecordRecentSearch(paramsToUse);
    setRawResults([]);
    setMetrics(null);
    setTotalAvailable(null);
    setHasMore(false);
    setIsLoadingMore(false);
    setIsFeedMode(false);
    setFeedFacets(null);
    lastCardsQueryRef.current = null;
    lastEndpointRef.current = '/api/search/cards';
    setSelectedJob(null);
    onResetFiltersForNewSearch();
    setIsRateLimited(false);
    setIsStreaming(true);
    switchScreen('loading');
    setLoadingMessage('Checking monitored boards and direct sources...');

    if (isMockModeActive()) {
      const mode = getMockModeType();
      window.setTimeout(() => {
        setIsStreaming(false);
        if (mode === 'error') {
          setErrorMessage('Simulated Search Failure: Upstream ATS service unreachable (HTTP 502).');
          switchScreen('error');
          return;
        }
        if (mode === 'empty') {
          setRawResults([]);
          setMetrics(getMockMetrics(0));
          switchScreen('delivery');
          return;
        }
        const mockJobs = generateMockJobs();
        const mockMetrics = getMockMetrics(mockJobs.length);
        setRawResults(mockJobs);
        setMetrics(mockMetrics);
        persistResults(mockJobs, mockMetrics);
        switchScreen('delivery');
      }, mode === 'slow' ? 3000 : 700);
      return;
    }

    const rawPostAge = paramsToUse.postAge || DEFAULT_POST_AGE;
    const isAllAge = rawPostAge === 'all' || !/^\d+$/.test(rawPostAge);
    const sseDaysBack = isAllAge ? '90' : String(Math.min(90, Math.max(1, Number(rawPostAge))));
    abortControllerRef.current?.abort();
    const controller = new AbortController();
    abortControllerRef.current = controller;

    const queryParams = new URLSearchParams({ q: trimmedKeywords, days_back: sseDaysBack });
    const cardsBaseParams = new URLSearchParams({ q: trimmedKeywords });
    if (!isAllAge) {
      cardsBaseParams.set('days_back', sseDaysBack);
    }
    if (paramsToUse.location.trim()) {
      queryParams.set('location', paramsToUse.location.trim());
      cardsBaseParams.set('location', paramsToUse.location.trim());
    }
    if (paramsToUse.workModel !== 'any') {
      const remVal = String(paramsToUse.workModel === 'remote');
      queryParams.set('remote', remVal);
      cardsBaseParams.set('remote', remVal);
    }
    if (activePlatforms.length === 0) {
      queryParams.set('platforms', '');
      cardsBaseParams.set('platforms', '');
    } else if (activePlatforms.length < ALL_PLATFORMS.length) {
      const pStr = activePlatforms.join(',');
      queryParams.set('platforms', pStr);
      cardsBaseParams.set('platforms', pStr);
    }
    const normCc = normalizeCountryCode(effCountry);
    if (normCc) {
      queryParams.set('applicant_country', normCc);
      cardsBaseParams.set('applicant_country', normCc);
    }

    trackProductEvent('search_submitted', {
      has_query: '1',
      work_model: paramsToUse.workModel || 'any',
      country: normCc || '',
    });

    const sig = buildQuerySignature({
      keywords: trimmedKeywords,
      location: paramsToUse.location,
      workModel: paramsToUse.workModel,
      postAge: isAllAge ? 'all' : sseDaysBack,
      platforms: activePlatforms,
      applicantCountry: normCc || '',
      category: 'all',
    });

    let accumulatedResults: JobListing[] = [];
    let finalMetrics: DoneMetrics | null = null;
    let revealedDelivery = false;
    let switchedOnDone = false;

    try {
      if (!isAdminRoute) {
        const baseCardsQuery = cardsBaseParams.toString();
        const cardsParams = new URLSearchParams(cardsBaseParams);
        cardsParams.set('limit', '50');
        cardsParams.set('offset', '0');
        const cardsUrl = apiUrl(`/api/search/cards?${cardsParams.toString()}`);

        let cardsResponse: Response | null = null;
        // Bug #10 fix: per-attempt child timeout AbortController linked to outer user-cancel controller
        for (let attempt = 0; attempt < 2; attempt++) {
          if (controller.signal.aborted) break;
          const attemptController = new AbortController();
          const onOuterAbort = () => attemptController.abort();
          controller.signal.addEventListener('abort', onOuterAbort, { once: true });
          const timeoutId = window.setTimeout(() => attemptController.abort(), 14000);
          try {
            const res = await fetch(cardsUrl, {
              signal: attemptController.signal,
              credentials: apiCredentials(),
              headers: { Accept: 'application/json' },
            });
            cardsResponse = res;
            break;
          } catch (fetchErr) {
            if (controller.signal.aborted) {
              throw fetchErr;
            }
            if (attempt === 1) break;
          } finally {
            window.clearTimeout(timeoutId);
            controller.signal.removeEventListener('abort', onOuterAbort);
          }
        }

        if (cardsResponse) {
          if (cardsResponse.status === 429) {
            setIsRateLimited(true);
            throw new Error('Please wait a little before trying again.');
          }
          if (cardsResponse.ok) {
            const payload = (await cardsResponse.json()) as {
              total_count?: number;
              has_more?: boolean;
              jobs?: JobListing[];
            };
            const fastJobs = Array.isArray(payload.jobs) ? payload.jobs : [];
            if (fastJobs.length > 0) {
              const totalCount =
                typeof payload.total_count === 'number' ? payload.total_count : fastJobs.length;
              const moreAvailable = Boolean(payload.has_more);
              accumulatedResults = fastJobs;
              finalMetrics = { total: fastJobs.length, cached: true, partial: false };
              lastCardsQueryRef.current = baseCardsQuery;
              lastEndpointRef.current = '/api/search/cards';
              setTotalAvailable(totalCount);
              setHasMore(moreAvailable);
              setIsFeedMode(false);
              setFeedFacets(null);
              setRawResults(fastJobs);
              setMetrics(finalMetrics);
              persistResults(fastJobs, finalMetrics, {
                totalAvailable: totalCount,
                hasMore: moreAvailable,
                cardsQuery: baseCardsQuery,
                feedMode: false,
                feedFacets: null,
                querySignature: sig,
              });
              setIsStreaming(false);
              switchScreen('delivery');
              return;
            }
          }
        }
      }

      const response = await fetch(apiUrl(`/api/search?${queryParams.toString()}`), {
        signal: controller.signal,
        credentials: apiCredentials(),
        headers: { Accept: 'text/event-stream' },
      });

      if (response.status === 429) {
        setIsRateLimited(true);
        throw new Error('Please wait a little before trying again.');
      }
      if (!response.ok || !response.body) {
        throw new Error(`The search service returned HTTP ${response.status}.`);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let eventName = '';
      let eventData = '';

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() ?? '';

        for (const line of lines) {
          if (line.startsWith('event:')) {
            eventName = line.slice(6).trim();
          } else if (line.startsWith('data:')) {
            eventData += line.slice(5).trim();
          } else if (line === '' && eventName && eventData) {
            const payload = JSON.parse(eventData);
            if (eventName === 'results') {
              const batch = (payload.batch || []) as JobListing[];
              const { results: updated } = upsertJobBatch(accumulatedResults, batch);
              accumulatedResults = updated;
              setRawResults(accumulatedResults);
              if (accumulatedResults.length > 0 && !revealedDelivery) {
                revealedDelivery = true;
                switchScreen('delivery');
              }
              if (selectedJob) {
                for (const item of batch) {
                  if (matchesJobIdentity(item, selectedJob)) {
                    setSelectedJob(normalizeJob(item, Date.now(), applicantCountry));
                    break;
                  }
                }
              }
              setLoadingMessage(`Found ${accumulatedResults.length} open roles...`);
            } else if (eventName === 'done') {
              finalMetrics = payload as DoneMetrics;
              setMetrics(finalMetrics);
              persistResults(accumulatedResults, finalMetrics, {
                totalAvailable: accumulatedResults.length,
                hasMore: false,
                cardsQuery: null,
                feedMode: false,
                feedFacets: null,
                querySignature: sig,
              });
              setIsStreaming(false);
              if (accumulatedResults.length === 0) {
                trackProductEvent('search_zero_results', {
                  has_query: '1',
                  work_model: paramsToUse.workModel || 'any',
                  country: normCc || '',
                });
              }
              if (!revealedDelivery) switchScreen('delivery');
              switchedOnDone = true;
            } else if (eventName === 'error') {
              throw new Error(payload.message || 'Search execution failed');
            }
            eventName = '';
            eventData = '';
          }
        }
      }

      if (!switchedOnDone && !revealedDelivery) {
        persistResults(accumulatedResults, finalMetrics);
        switchScreen('delivery');
      }
    } catch (err: unknown) {
      if (err instanceof Error && err.name === 'AbortError') {
        if (!revealedDelivery) {
          switchScreen('form');
        } else {
          setMetrics((prev) => prev ?? { total: accumulatedResults.length, partial: true });
        }
      } else {
        setErrorMessage(err instanceof Error ? err.message : String(err));
        switchScreen('error');
      }
    } finally {
      setIsStreaming(false);
      abortControllerRef.current = null;
    }
  };

  const handleLoadMore = async () => {
    if (isLoadingMore || !hasMore || !lastCardsQueryRef.current) return;
    setIsLoadingMore(true);
    try {
      const nextParams = new URLSearchParams(lastCardsQueryRef.current);
      const endpoint = lastEndpointRef.current;
      nextParams.set('limit', endpoint === '/api/jobs/feed' ? '40' : '50');
      nextParams.set('offset', String(rawResults.length));
      const url = apiUrl(`${endpoint}?${nextParams.toString()}`);

      let res: Response | null = null;
      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          res = await fetch(url, {
            credentials: apiCredentials(),
            headers: { Accept: 'application/json' },
          });
          if (res.ok || res.status === 429) break;
        } catch {
          if (attempt === 1) break;
          await new Promise((r) => window.setTimeout(r, 450));
        }
      }
      if (!res || !res.ok) {
        toast.error('Could not load more roles. Please try again.');
        return;
      }

      const payload = (await res.json()) as {
        total?: number;
        total_count?: number;
        has_more?: boolean;
        items?: JobListing[];
        jobs?: JobListing[];
        facets?: FeedFacets;
      };
      const nextBatch = Array.isArray(payload.items)
        ? payload.items
        : Array.isArray(payload.jobs)
          ? payload.jobs
          : [];
      const { results: merged } = upsertJobBatch(rawResults, nextBatch);
      const rawTotal =
        typeof payload.total === 'number'
          ? payload.total
          : typeof payload.total_count === 'number'
            ? payload.total_count
            : merged.length;
      const nextHasMore = Boolean(payload.has_more) && nextBatch.length > 0;
      const nextTotal = nextHasMore ? Math.max(rawTotal, merged.length) : merged.length;
      const nextMetrics: DoneMetrics = {
        ...(metrics ?? { cached: true, partial: false }),
        total: merged.length,
      };
      const nextFacets = payload.facets ?? feedFacets;
      if (payload.facets) {
        setFeedFacets(payload.facets);
      }
      setRawResults(merged);
      setMetrics(nextMetrics);
      setTotalAvailable(nextTotal);
      setHasMore(nextHasMore);
      persistResults(merged, nextMetrics, {
        totalAvailable: nextTotal,
        hasMore: nextHasMore,
        cardsQuery: lastCardsQueryRef.current,
        feedMode: endpoint === '/api/jobs/feed',
        feedFacets: endpoint === '/api/jobs/feed' ? nextFacets : null,
      });
    } finally {
      setIsLoadingMore(false);
    }
  };

  const handleCancelSearch = () => {
    setIsStreaming(false);
    abortControllerRef.current?.abort();
    if (screen !== 'delivery') switchScreen('form');
  };

  const handleClearSavedResults = () => {
    const previousData = localStorage.getItem('bp.savedResults');
    const oldRaw = rawResults;
    const oldMetrics = metrics;
    const oldTimestamp = savedTimestamp;

    try {
      localStorage.removeItem('bp.savedResults');
    } catch {
      // Ignore storage errors
    }

    setSavedTimestamp(null);
    setRawResults([]);
    setMetrics(null);
    setTotalAvailable(null);
    setHasMore(false);
    lastCardsQueryRef.current = null;
    setSelectedJob(null);
    switchScreen('form');

    toast('Saved jobs cleared', {
      action: {
        label: 'Undo',
        onClick: () => {
          if (!previousData) return;
          try {
            localStorage.setItem('bp.savedResults', previousData);
            setRawResults(oldRaw);
            setMetrics(oldMetrics);
            setSavedTimestamp(oldTimestamp);
            switchScreen('delivery');
            toast.success('Saved results restored');
          } catch {
            // Ignore
          }
        },
      },
    });
  };

  const abortActiveSearch = () => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    setIsStreaming(false);
  };

  return {
    savedResultsData,
    rawResults,
    setRawResults,
    metrics,
    savedTimestamp,
    totalAvailable,
    hasMore,
    isLoadingMore,
    isFeedMode,
    feedFacets,
    screen,
    setScreen,
    switchScreen,
    errorMessage,
    isRateLimited,
    isStreaming,
    loadingMessage,
    loadFeed,
    executeSearch,
    handleLoadMore,
    handleCancelSearch,
    handleClearSavedResults,
    abortActiveSearch,
  };
}
