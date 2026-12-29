import React, { type RefObject } from 'react';
import { Search, SlidersHorizontal, X } from 'lucide-react';
import type { EligibilityFilterMode } from '../types';
import { formatJobType } from '../lib/normalize';
import { Input } from './ui/input';
import { Button } from './ui/button';
import { Kbd } from './ui/kbd';
import { CountryCombobox } from './CountryCombobox';
import { Popover, PopoverTrigger, PopoverContent } from './ui/popover';
import {
  Select,
  SelectTrigger,
  SelectValue,
  SelectContent,
  SelectItem,
} from './ui/select';

interface ToolbarProps {
  tableSearch: string;
  setTableSearch: (val: string) => void;
  providerFilter: string;
  setProviderFilter: (val: string) => void;
  remoteFilter: string;
  setRemoteFilter: (val: string) => void;
  employmentFilter: string;
  setEmploymentFilter: (val: string) => void;
  applicantCountry?: string;
  onChangeApplicantCountry?: (code: string) => void;
  eligibilityFilter?: EligibilityFilterMode;
  setEligibilityFilter?: (val: EligibilityFilterMode) => void;
  onlySalaryListed: boolean;
  setOnlySalaryListed: (val: boolean) => void;
  onlySavedJobs?: boolean;
  setOnlySavedJobs?: (val: boolean) => void;
  savedCount?: number;
  availableProviders: string[];
  availableEmploymentTypes: string[];
  totalResults: number;
  filteredCount: number;
  onClearFilters: () => void;
  searchInputRef: RefObject<HTMLInputElement | null>;
  onDownloadCsv?: () => void;
  onDownloadJson?: () => void;
  fullWidth?: boolean;
}

const ELIGIBILITY_FILTER_LABELS: Record<EligibilityFilterMode, string> = {
  '': 'All statuses',
  eligible_or_likely: 'Eligible or likely open',
  eligible_and_unknown: 'Eligible or check listing',
  eligible: 'Eligible only',
  likely_open: 'Likely open',
  unknown: 'Check listing',
  likely_restricted: 'Likely restricted',
  restricted: 'Restricted only',
};

export const Toolbar: React.FC<ToolbarProps> = ({
  tableSearch,
  setTableSearch,
  providerFilter,
  setProviderFilter,
  remoteFilter,
  setRemoteFilter,
  employmentFilter,
  setEmploymentFilter,
  applicantCountry = '',
  onChangeApplicantCountry,
  eligibilityFilter = '',
  setEligibilityFilter,
  onlySalaryListed,
  setOnlySalaryListed,
  onlySavedJobs = false,
  setOnlySavedJobs,
  savedCount = 0,
  availableProviders,
  availableEmploymentTypes,
  onClearFilters,
  searchInputRef,
  fullWidth = false,
}) => {
  const secondaryCount =
    (providerFilter ? 1 : 0) +
    (employmentFilter ? 1 : 0) +
    (onlySalaryListed ? 1 : 0);

  const hasActiveFilters = Boolean(
    tableSearch ||
    providerFilter ||
    remoteFilter ||
    employmentFilter ||
    (applicantCountry && eligibilityFilter) ||
    onlySalaryListed ||
    onlySavedJobs
  );

  return (
    <div className="w-full shrink-0 border-b border-[var(--border-subtle)] bg-[var(--bg)] pt-1 pb-3 max-md:pt-1 max-md:pb-2.5">
      <div className={`${fullWidth ? 'w-full px-4 sm:px-6' : 'page-shell'} flex flex-col gap-2`}>
        {/* Desktop: single horizontal bar via md:contents; Mobile (< md): 2 compact rows */}
        <div className="flex flex-col md:flex-row md:flex-wrap md:items-center gap-2">
          {/* Mobile Row 1: Filter input + compact Filters popover trigger */}
          <div className="flex items-center gap-2 w-full md:contents">
            {/* Keyword filter input */}
            <div className={`relative flex-1 min-w-0 md:flex-1 md:min-w-[200px] ${fullWidth ? 'md:max-w-[340px]' : 'md:max-w-xs'} md:order-1`}>
              <Search
                className="absolute left-3 top-1/2 -translate-y-1/2 size-3.5 text-[var(--ink-subtle)] pointer-events-none"
                aria-hidden="true"
              />
              <Input
                ref={searchInputRef}
                id="table-search-input"
                name="tableSearch"
                type="text"
                className="h-8.5 max-md:h-11 !pl-8.5 !pr-8 max-md:!pr-11 rounded-lg text-[13.5px] bg-[var(--surface-subtle)]/80 hover:bg-[var(--surface-subtle)] border-transparent focus-visible:bg-[var(--surface)] focus-visible:border-[var(--border-strong)] text-[var(--ink)] placeholder:text-[var(--ink-subtle)] shadow-none transition-colors"
                placeholder="Filter these results…"
                value={tableSearch}
                onChange={(e) => setTableSearch(e.target.value)}
                aria-label="Filter results table"
              />
              {tableSearch ? (
                <button
                  type="button"
                  onClick={() => setTableSearch('')}
                  aria-label="Clear filter text"
                  className="absolute right-2 max-md:right-0 top-1/2 -translate-y-1/2 size-6 max-md:size-11 rounded-sm inline-flex items-center justify-center text-[var(--ink-subtle)] hover:text-[var(--ink)] transition-[color,background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer"
                >
                  <X className="size-3.5" aria-hidden="true" />
                </button>
              ) : (
                <Kbd className="max-md:hidden absolute right-2.5 top-1/2 -translate-y-1/2 text-[10px] pointer-events-none px-1.5 py-0.5 text-[var(--ink-subtle)] border border-[var(--border-subtle)] bg-[var(--surface-subtle)]">
                  /
                </Kbd>
              )}
            </div>

            {/* Secondary Filters Popover (Source, Job type, Salary listed) */}
            <Popover>
              <PopoverTrigger
                type="button"
                id="more-filters-trigger"
                aria-label="More filters"
                className={`h-8.5 max-md:h-11 max-md:min-w-11 px-3 rounded-lg text-[13px] border inline-flex items-center justify-center md:justify-start gap-1.5 shrink-0 w-auto md:order-5 transition-[background-color,border-color,color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer select-none whitespace-nowrap ${
                  secondaryCount > 0
                    ? 'border-[var(--accent-border)] bg-[var(--accent-tint)] text-[var(--neon-text)] font-medium'
                    : 'border-transparent bg-[var(--surface-subtle)]/80 text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]'
                }`}
              >
                <SlidersHorizontal className="size-3.5 shrink-0" aria-hidden="true" />
                <span className="max-md:hidden">More filters</span>
                <span className="md:hidden">Filters</span>
                {secondaryCount > 0 && (
                  <span
                    data-testid="toolbar-filters-count"
                    className="px-1.5 py-0 rounded-sm text-[11px] tabular-nums bg-[var(--bg)] border border-[var(--border)] text-[var(--ink)]"
                  >
                    {secondaryCount}
                  </span>
                )}
              </PopoverTrigger>
              <PopoverContent align="end" className="w-72 p-4 flex flex-col gap-3.5">
                <div className="flex flex-col gap-1.5">
                  <span className="text-xs font-medium text-[var(--ink)]">Source</span>
                  <Select
                    value={providerFilter || 'all'}
                    onValueChange={(val) => setProviderFilter(val === 'all' || !val ? '' : val)}
                  >
                    <SelectTrigger
                      id="platform-filter-trigger"
                      aria-label="Select source"
                      className="h-9 max-md:data-[size=default]:h-11 px-3 text-sm w-full"
                    >
                      <SelectValue placeholder="All sources">
                        {providerFilter
                          ? providerFilter.charAt(0).toUpperCase() + providerFilter.slice(1)
                          : 'All sources'}
                      </SelectValue>
                    </SelectTrigger>
                    <SelectContent align="start">
                      <SelectItem value="all">All sources</SelectItem>
                      {availableProviders.map((p) => (
                        <SelectItem key={p} value={p}>
                          {p.charAt(0).toUpperCase() + p.slice(1)}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                {availableEmploymentTypes.length > 0 && (
                  <div className="flex flex-col gap-1.5">
                    <span className="text-xs font-medium text-[var(--ink)]">Job type</span>
                    <Select
                      value={employmentFilter || 'all'}
                      onValueChange={(val) => setEmploymentFilter(val === 'all' || !val ? '' : val)}
                    >
                      <SelectTrigger
                        id="employment-filter-trigger"
                        aria-label="Select employment type"
                        className="h-9 max-md:data-[size=default]:h-11 px-3 text-sm w-full"
                      >
                        <SelectValue placeholder="All job types">
                          {employmentFilter
                            ? formatJobType(employmentFilter, 'table')
                            : 'All job types'}
                        </SelectValue>
                      </SelectTrigger>
                      <SelectContent align="start">
                        <SelectItem value="all">All job types</SelectItem>
                        {availableEmploymentTypes.map((et) => (
                          <SelectItem key={et} value={et}>
                            {formatJobType(et, 'table')}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                )}

                <div className="pt-1 border-t border-[var(--border-subtle)] flex items-center justify-between">
                  <span className="text-xs font-medium text-[var(--ink)]">Salary available only</span>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={onlySalaryListed}
                    onClick={() => setOnlySalaryListed(!onlySalaryListed)}
                    className={`h-8 max-md:h-11 max-md:min-w-11 px-3 rounded-md text-xs border inline-flex items-center gap-2 transition-[color,background-color,border-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer select-none ${
                      onlySalaryListed
                        ? 'border-[var(--ink)] bg-[var(--surface-subtle)] text-[var(--ink)] font-medium'
                        : 'border-[var(--border)] bg-[var(--surface)] text-[var(--ink-muted)] hover:bg-[var(--surface-hover)]'
                    }`}
                  >
                    <span
                      className={`size-2 inline-block ${
                        onlySalaryListed ? 'bg-[var(--accent)]' : 'bg-[var(--border-strong)]'
                      }`}
                    />
                    <span>{onlySalaryListed ? 'On' : 'Off'}</span>
                  </button>
                </div>
              </PopoverContent>
            </Popover>
          </div>

          {/* Mobile Row 2: One tight inner-scrollable horizontal strip for Country, Work model, Saved & Clear */}
          <div
            data-testid="mobile-filter-strip"
            className="flex items-center gap-2 w-full overflow-x-auto md:overflow-visible md:contents"
            style={{ scrollbarWidth: 'none' }}
          >
            {/* Applicant country selector ("Where can you work from?") */}
            {onChangeApplicantCountry && (
              <CountryCombobox
                compact
                value={applicantCountry}
                onChange={onChangeApplicantCountry}
                idPrefix="toolbar-applicant-country"
                className="shrink-0 md:w-auto md:order-3"
              />
            )}

            {/* Work model selector */}
            <div className="relative shrink-0 md:order-2">
              <Select
                value={remoteFilter || 'all'}
                onValueChange={(val) => setRemoteFilter(val === 'all' || !val ? '' : val)}
              >
                <SelectTrigger
                  id="workmodel-filter-trigger"
                  aria-label="Work arrangement"
                  className="h-8.5 max-md:data-[size=default]:h-11 px-3 rounded-lg text-[13px] w-auto md:min-w-[136px] whitespace-nowrap border-transparent bg-[var(--surface-subtle)]/80 hover:bg-[var(--surface-hover)] shadow-none"
                >
                  <SelectValue placeholder="All arrangements">
                    {remoteFilter === 'remote' ? (
                      'Remote'
                    ) : remoteFilter === 'hybrid' ? (
                      'Hybrid'
                    ) : remoteFilter === 'in_person' ? (
                      'On-site'
                    ) : (
                      <>
                        <span className="max-md:hidden">All arrangements</span>
                        <span className="md:hidden">Work arrangement</span>
                      </>
                    )}
                  </SelectValue>
                </SelectTrigger>
                <SelectContent align="start">
                  <SelectItem value="all">All arrangements</SelectItem>
                  <SelectItem value="remote">Remote</SelectItem>
                  <SelectItem value="hybrid">Hybrid</SelectItem>
                  <SelectItem value="in_person">On-site</SelectItem>
                </SelectContent>
              </Select>
              <select
                id="workmodel-filter-select"
                name="workModelFilter"
                value={remoteFilter}
                onChange={(e) => setRemoteFilter(e.target.value)}
                aria-label="Work arrangement"
                className="sr-only"
                tabIndex={-1}
              >
                <option value="">All arrangements</option>
                <option value="remote">Remote</option>
                <option value="hybrid">Hybrid</option>
                <option value="in_person">On-site</option>
              </select>
            </div>

            {/* Eligibility filter (visible when applicant country is selected) */}
            {applicantCountry && setEligibilityFilter && (
              <div className="relative shrink-0 md:order-4">
                <Select
                  value={eligibilityFilter || 'all'}
                  onValueChange={(val) =>
                    setEligibilityFilter(
                      val === 'all' || !val ? '' : (val as EligibilityFilterMode)
                    )
                  }
                >
                  <SelectTrigger
                    id="eligibility-filter-trigger"
                    aria-label="Country eligibility"
                    className={`h-8.5 max-md:data-[size=default]:h-11 px-3 rounded-lg text-[13px] w-auto md:min-w-[144px] whitespace-nowrap shadow-none ${
                      eligibilityFilter
                        ? 'border-[var(--accent-border)] bg-[var(--accent-tint)] text-[var(--neon-text)] font-medium'
                        : 'border-transparent bg-[var(--surface-subtle)]/80 hover:bg-[var(--surface-hover)]'
                    }`}
                  >
                    <SelectValue placeholder="All statuses">
                      {ELIGIBILITY_FILTER_LABELS[eligibilityFilter]}
                    </SelectValue>
                  </SelectTrigger>
                  <SelectContent align="start">
                    <SelectItem value="all">All statuses</SelectItem>
                    <SelectItem value="eligible_or_likely">Eligible or likely open</SelectItem>
                    <SelectItem value="eligible">Eligible only</SelectItem>
                    <SelectItem value="likely_open">Likely open</SelectItem>
                    <SelectItem value="unknown">Check listing</SelectItem>
                    <SelectItem value="likely_restricted">Likely restricted</SelectItem>
                    <SelectItem value="restricted">Restricted only</SelectItem>
                  </SelectContent>
                </Select>
                <select
                  id="eligibility-filter-select"
                  name="eligibilityFilter"
                  value={eligibilityFilter}
                  onChange={(e) =>
                    setEligibilityFilter(e.target.value as EligibilityFilterMode)
                  }
                  aria-label="Country eligibility"
                  className="sr-only"
                  tabIndex={-1}
                >
                  <option value="">All statuses</option>
                  <option value="eligible_or_likely">Eligible or likely open</option>
                  <option value="eligible">Eligible only</option>
                  <option value="likely_open">Likely open</option>
                  <option value="unknown">Check listing</option>
                  <option value="likely_restricted">Likely restricted</option>
                  <option value="restricted">Restricted only</option>
                </select>
              </div>
            )}

            {/* Saved shortlist toggle */}
            {setOnlySavedJobs && (
              <button
                type="button"
                role="switch"
                aria-checked={onlySavedJobs}
                onClick={() => setOnlySavedJobs(!onlySavedJobs)}
                className={`h-8.5 max-md:h-11 max-md:min-w-11 px-3 rounded-lg text-[13px] border inline-flex items-center justify-center md:justify-start gap-1.5 shrink-0 w-auto md:order-4 whitespace-nowrap transition-[background-color,border-color,color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer select-none ${
                  onlySavedJobs
                    ? 'border-[var(--accent-border)] bg-[var(--accent-tint)] text-[var(--neon-text)] font-medium'
                    : 'border-transparent bg-[var(--surface-subtle)]/80 text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]'
                }`}
              >
                <span
                  className={`size-1.5 rounded-full inline-block ${
                    onlySavedJobs ? 'bg-[var(--accent)]' : 'bg-[var(--border-strong)]'
                  }`}
                />
                <span>{savedCount > 0 ? `Saved (${savedCount})` : 'Saved'}</span>
              </button>
            )}

            {/* Clear active filters button */}
            {hasActiveFilters && (
              <Button
                variant="ghost"
                size="sm"
                onClick={onClearFilters}
                aria-label="Clear filters"
                className="h-8.5 max-md:h-11 max-md:min-w-11 text-[13px] px-2.5 text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)] cursor-pointer shrink-0 w-auto md:order-6 whitespace-nowrap"
              >
                <X className="size-3.5 mr-1" aria-hidden="true" />
                <span>Clear</span>
              </Button>
            )}

            {/* Keep sr-only selects mounted outside popover for assistive tech */}
            <select
              id="platform-filter-select"
              name="platformFilter"
              value={providerFilter}
              onChange={(e) => setProviderFilter(e.target.value)}
              aria-label="Filter by source"
              className="sr-only"
              tabIndex={-1}
            >
              <option value="">All sources</option>
              {availableProviders.map((p) => (
                <option key={p} value={p}>
                  {p.charAt(0).toUpperCase() + p.slice(1)}
                </option>
              ))}
            </select>

            {availableEmploymentTypes.length > 0 && (
              <select
                id="employment-filter-select"
                name="employmentFilter"
                value={employmentFilter}
                onChange={(e) => setEmploymentFilter(e.target.value)}
                aria-label="Filter by employment type"
                className="sr-only"
                tabIndex={-1}
              >
                <option value="">All job types</option>
                {availableEmploymentTypes.map((et) => (
                  <option key={et} value={et}>
                    {formatJobType(et, 'table')}
                  </option>
                ))}
              </select>
            )}
          </div>
        </div>

        {/* Removable active pills for secondary filters tucked in More filters */}
        {secondaryCount > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            {providerFilter && (
              <button
                type="button"
                onClick={() => setProviderFilter('')}
                className="h-7 max-md:h-11 max-md:min-w-11 px-2.5 rounded-md inline-flex items-center gap-1.5 border border-[var(--border-strong)] bg-[var(--surface-subtle)] text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-[color,background-color,border-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer"
              >
                <span>Source: {providerFilter}</span>
                <X className="size-3 text-[var(--ink-muted)]" aria-hidden="true" />
              </button>
            )}
            {employmentFilter && (
              <button
                type="button"
                onClick={() => setEmploymentFilter('')}
                className="h-7 max-md:h-11 max-md:min-w-11 px-2.5 rounded-md inline-flex items-center gap-1.5 border border-[var(--border-strong)] bg-[var(--surface-subtle)] text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-[color,background-color,border-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer"
              >
                <span>Job type: {employmentFilter.replace(/_/g, ' ')}</span>
                <X className="size-3 text-[var(--ink-muted)]" aria-hidden="true" />
              </button>
            )}
            {onlySalaryListed && (
              <button
                type="button"
                onClick={() => setOnlySalaryListed(false)}
                className="h-7 max-md:h-11 max-md:min-w-11 px-2.5 rounded-md inline-flex items-center gap-1.5 border border-[var(--border-strong)] bg-[var(--surface-subtle)] text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-[color,background-color,border-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer"
              >
                <span>Salary listed</span>
                <X className="size-3 text-[var(--ink-muted)]" aria-hidden="true" />
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
