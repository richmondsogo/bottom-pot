import type { EligibilityFilterMode, FeedCategoryId } from '../types';
import { ALL_PLATFORMS, DEFAULT_POST_AGE } from './constants';

export const LOW_RESULTS_THRESHOLD = 15;

export interface NarrowingCriteriaInput {
  keywords: string;
  location: string;
  workModel: string;
  postAge: string;
  selectedPlatformsCount: number;
  feedCategory: FeedCategoryId;
  tableSearch: string;
  providerFilter: string;
  remoteFilter: string;
  employmentFilter: string;
  applicantCountry: string;
  eligibilityFilter: EligibilityFilterMode;
  onlySalaryListed: boolean;
}

export interface LowResultsNoteInput {
  visibleCount: number;
  hasMore: boolean;
  isStreaming: boolean;
  onlySavedJobs: boolean;
  mode: 'user' | 'admin';
}

export function hasNarrowingSearchCriteria(input: NarrowingCriteriaInput): boolean {
  return Boolean(
    input.keywords.trim() !== '' ||
      input.location.trim() !== '' ||
      input.workModel !== 'any' ||
      input.postAge !== DEFAULT_POST_AGE ||
      input.selectedPlatformsCount < ALL_PLATFORMS.length ||
      (input.feedCategory !== 'all' && input.feedCategory !== 'saved') ||
      input.tableSearch.trim() !== '' ||
      input.providerFilter !== '' ||
      input.remoteFilter !== '' ||
      input.employmentFilter !== '' ||
      (input.applicantCountry !== '' && input.eligibilityFilter !== '') ||
      input.onlySalaryListed
  );
}

export function shouldShowLowResultsNote(input: LowResultsNoteInput): boolean {
  if (input.mode === 'admin') return false;
  if (input.onlySavedJobs) return false;
  if (input.isStreaming) return false;
  if (input.hasMore) return false;
  if (input.visibleCount <= 0) return false;
  return input.visibleCount <= LOW_RESULTS_THRESHOLD;
}
