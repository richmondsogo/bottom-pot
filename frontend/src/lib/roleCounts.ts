export interface ResultsSummaryInput {
  onlySavedJobs: boolean;
  keywords: string;
  totalLoaded: number;
  visibleCount: number;
  totalAvailable: number | null;
  hasActiveClientFilters: boolean;
}

export interface PaginationStatusInput {
  totalLoaded: number;
  visibleCount: number;
  totalAvailable: number | null;
  hasActiveClientFilters: boolean;
}

export function formatResultsSummary(input: ResultsSummaryInput): string {
  const {
    onlySavedJobs,
    keywords,
    totalLoaded,
    visibleCount,
    totalAvailable,
    hasActiveClientFilters,
  } = input;

  const trimmedKeywords = keywords.trim();
  const isFiltered = hasActiveClientFilters || visibleCount !== totalLoaded;
  const hasMoreInIndex =
    !onlySavedJobs && typeof totalAvailable === 'number' && totalAvailable > totalLoaded;

  if (onlySavedJobs) {
    return isFiltered
      ? `${visibleCount.toLocaleString()} of ${totalLoaded.toLocaleString()} saved ${
          totalLoaded === 1 ? 'role' : 'roles'
        }`
      : `${totalLoaded.toLocaleString()} saved ${totalLoaded === 1 ? 'role' : 'roles'}`;
  }

  if (isFiltered) {
    if (hasMoreInIndex) {
      const base = `${visibleCount.toLocaleString()} matching (${totalLoaded.toLocaleString()} loaded of ${totalAvailable.toLocaleString()})`;
      return trimmedKeywords ? `${base} · ${trimmedKeywords}` : base;
    }
    if (!trimmedKeywords) {
      return `${visibleCount.toLocaleString()} of ${totalLoaded.toLocaleString()} open ${
        totalLoaded === 1 ? 'role' : 'roles'
      }`;
    }
    return `${visibleCount.toLocaleString()} of ${totalLoaded.toLocaleString()} ${
      totalLoaded === 1 ? 'role' : 'roles'
    } · ${trimmedKeywords}`;
  }

  if (!trimmedKeywords) {
    return hasMoreInIndex
      ? `${totalLoaded.toLocaleString()} of ${totalAvailable.toLocaleString()} open roles`
      : `${totalLoaded.toLocaleString()} open ${totalLoaded === 1 ? 'role' : 'roles'}`;
  }

  return hasMoreInIndex
    ? `${totalLoaded.toLocaleString()} of ${totalAvailable.toLocaleString()} roles · ${trimmedKeywords}`
    : `${totalLoaded.toLocaleString()} ${totalLoaded === 1 ? 'role' : 'roles'} · ${trimmedKeywords}`;
}

export function formatPaginationStatus(input: PaginationStatusInput): string | null {
  const { totalLoaded, visibleCount, totalAvailable, hasActiveClientFilters } = input;
  if (typeof totalAvailable !== 'number' || totalAvailable <= totalLoaded) {
    return null;
  }
  const isFiltered = hasActiveClientFilters || visibleCount !== totalLoaded;
  if (isFiltered) {
    return `Showing ${visibleCount.toLocaleString()} matching (${totalLoaded.toLocaleString()} loaded of ${totalAvailable.toLocaleString()} roles)`;
  }
  return `Showing ${totalLoaded.toLocaleString()} of ${totalAvailable.toLocaleString()} roles`;
}
