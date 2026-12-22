import { useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import type { DoneMetrics, JobListing, NormalizedJob, SearchParams } from '../types';
import { apiCredentials, apiUrl } from '../lib/apiBase';
import { ALL_PLATFORMS } from '../lib/constants';
import { normalizeCountryCode } from '../lib/countries';
import { matchesJobIdentity, upsertJobBatch } from '../lib/identity';
import { generateMockJobs, getMockMetrics, getMockModeType, isMockModeActive } from '../lib/mock';
import { normalizeJob } from '../lib/normalize';
import { getSavedJobsMap } from '../lib/savedJobs';
import { runViewTransition } from '../lib/viewTransition';

export interface SavedResultsPayload {
  rawResults: JobListing[];
  metrics: DoneMetrics | null;
  savedAt: number;
  totalAvailable?: number | null;
  hasMore?: boolean;
  cardsQuery?: string | null;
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
  selectedJob: NormalizedJob | null;
  setSelectedJob: React.Dispatch<React.SetStateAction<NormalizedJob | null>>;
  onResetFiltersForNewSearch: () => void;
  onRecordRecentSearch: (params: SearchParams) => void;
}

export function useSearchSession({
  isAdminRoute,
  applicantCountry,
  searchParams,
  selectedPlatforms,
  initialOnlySavedJobs,
  selectedJob,
  setSelectedJob,
  onResetFiltersForNewSearch,
  onRecordRecentSearch,
}: UseSearchSessionOptions) {
  const savedResultsData = useMemo(() => loadSavedResultsFromStorage(), []);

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
  const lastCardsQueryRef = useRef<string | null>(savedResultsData?.cardsQuery ?? null);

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
    pagination?: { totalAvailable: number | null; hasMore: boolean; cardsQuery: string | null }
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

  const executeSearch = async (customParams?: SearchParams, platformsOverride?: string[]) => {
    const paramsToUse = customParams || searchParams;
    const activePlatforms = platformsOverride ?? selectedPlatforms;
    onRecordRecentSearch(paramsToUse);
    setRawResults([]);
    setMetrics(null);
    setTotalAvailable(null);
    setHasMore(false);
    setIsLoadingMore(false);
    lastCardsQueryRef.current = null;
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

    const trimmedKeywords = paramsToUse.keywords.trim();
    if (!trimmedKeywords) {
      setIsStreaming(false);
      setErrorMessage('Enter a role, skill, or company name to search.');
      switchScreen('form');
      return;
    }

    const safeDaysBack = /^\d+$/.test(paramsToUse.postAge) ? paramsToUse.postAge : '30';
    const controller = new AbortController();
    abortControllerRef.current = controller;

    const queryParams = new URLSearchParams({ q: trimmedKeywords, days_back: safeDaysBack });
    if (paramsToUse.location.trim()) queryParams.set('location', paramsToUse.location.trim());
    if (paramsToUse.workModel !== 'any') queryParams.set('remote', String(paramsToUse.workModel === 'remote'));
    if (activePlatforms.length === 0) {
      queryParams.set('platforms', '');
    } else if (activePlatforms.length < ALL_PLATFORMS.length) {
      queryParams.set('platforms', activePlatforms.join(','));
    }
    if (applicantCountry) queryParams.set('applicant_country', applicantCountry);

    let accumulatedResults: JobListing[] = [];
    let finalMetrics: DoneMetrics | null = null;
    let revealedDelivery = false;
    let switchedOnDone = false;

    try {
      if (!isAdminRoute) {
        const baseCardsQuery = queryParams.toString();
        const cardsParams = new URLSearchParams(queryParams);
        cardsParams.set('limit', '50');
        cardsParams.set('offset', '0');
        const cardsUrl = apiUrl(`/api/search/cards?${cardsParams.toString()}`);

        let cardsResponse: Response | null = null;
        for (let attempt = 0; attempt < 2; attempt++) {
          const timeoutId = window.setTimeout(() => controller.abort(), 14000);
          try {
            const res = await fetch(cardsUrl, {
              signal: controller.signal,
              credentials: apiCredentials(),
              headers: { Accept: 'application/json' },
            });
            window.clearTimeout(timeoutId);
            cardsResponse = res;
            break;
          } catch (fetchErr) {
            window.clearTimeout(timeoutId);
            if (controller.signal.aborted || attempt === 1) {
              if (attempt === 1) break;
              throw fetchErr;
            }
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
              setTotalAvailable(totalCount);
              setHasMore(moreAvailable);
              setRawResults(fastJobs);
              setMetrics(finalMetrics);
              persistResults(fastJobs, finalMetrics, {
                totalAvailable: totalCount,
                hasMore: moreAvailable,
                cardsQuery: baseCardsQuery,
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
              persistResults(accumulatedResults, finalMetrics);
              setIsStreaming(false);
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
      nextParams.set('limit', '50');
      nextParams.set('offset', String(rawResults.length));
      const url = apiUrl(`/api/search/cards?${nextParams.toString()}`);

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
        total_count?: number;
        has_more?: boolean;
        jobs?: JobListing[];
      };
      const nextBatch = Array.isArray(payload.jobs) ? payload.jobs : [];
      const { results: merged } = upsertJobBatch(rawResults, nextBatch);
      const nextTotal =
        typeof payload.total_count === 'number'
          ? Math.max(payload.total_count, merged.length)
          : merged.length;
      const nextHasMore = Boolean(payload.has_more) && nextBatch.length > 0;
      const nextMetrics: DoneMetrics = {
        ...(metrics ?? { cached: true, partial: false }),
        total: merged.length,
      };
      setRawResults(merged);
      setMetrics(nextMetrics);
      setTotalAvailable(nextTotal);
      setHasMore(nextHasMore);
      persistResults(merged, nextMetrics, {
        totalAvailable: nextTotal,
        hasMore: nextHasMore,
        cardsQuery: lastCardsQueryRef.current,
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
    screen,
    setScreen,
    switchScreen,
    errorMessage,
    isRateLimited,
    isStreaming,
    loadingMessage,
    executeSearch,
    handleLoadMore,
    handleCancelSearch,
    handleClearSavedResults,
    abortActiveSearch,
  };
}
