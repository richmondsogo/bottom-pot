import React, { useState, useEffect, useRef } from 'react';
import type { SearchParams } from '../types';
import type { RecentSearchPreset } from '../lib/urlState';
import { ALL_PLATFORMS, DEFAULT_POST_AGE, QUICK_COUNTRY_PICKS } from '../lib/constants';
import { areAllNigerianSelected, toggleNigerianPlatforms } from '../lib/nigerianPlatforms';
import { Search, ChevronDown, Check, SlidersHorizontal, Bookmark, MapPin, Clock } from 'lucide-react';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Badge } from './ui/badge';
import { CountryCombobox } from './CountryCombobox';
import { Collapsible, CollapsibleTrigger, CollapsibleContent } from './ui/collapsible';

const POST_AGE_OPTIONS = [
  { value: '1', label: 'Past 24 hours' },
  { value: '3', label: 'Past 3 days' },
  { value: '7', label: 'Past 7 days' },
  { value: '14', label: 'Past 14 days' },
  { value: '30', label: 'Past 30 days' },
];

const WORK_MODEL_SEGMENTS: Array<{ value: string; label: string; title: string }> = [
  { value: 'any', label: 'All', title: 'Any arrangement' },
  { value: 'remote', label: 'Remote', title: 'Remote only' },
  { value: 'onsite', label: 'Hybrid / On-site', title: 'Exclude remote (hybrid or in-person)' },
];

interface SearchFormProps {
  searchParams: SearchParams;
  setSearchParams: React.Dispatch<React.SetStateAction<SearchParams>>;
  onSubmit: (e: React.FormEvent) => void;
  selectedPlatforms: string[];
  setSelectedPlatforms: (platforms: string[]) => void;
  applicantCountry?: string;
  onChangeApplicantCountry?: (code: string) => void;
  recentSearches?: RecentSearchPreset[];
  onSelectRecentSearch?: (preset: RecentSearchPreset) => void;
  onClearRecentSearches?: () => void;
  savedCount?: number;
  onOpenSavedShortlist?: () => void;
  variant?: 'default' | 'embedded';
  autoFocus?: boolean;
  mode?: 'user' | 'admin';
}

export const SearchForm: React.FC<SearchFormProps> = ({
  searchParams,
  setSearchParams,
  onSubmit,
  selectedPlatforms,
  setSelectedPlatforms,
  applicantCountry = '',
  onChangeApplicantCountry,
  recentSearches = [],
  onSelectRecentSearch,
  onClearRecentSearches,
  savedCount = 0,
  onOpenSavedShortlist,
  variant = 'default',
  autoFocus,
  mode = 'user',
}) => {
  const [showMoreFilters, setShowMoreFilters] = useState(false);
  const keywordInputRef = useRef<HTMLInputElement>(null);
  const shouldAutoFocus = autoFocus ?? variant !== 'embedded';

  // Focus keyword field only when enabled and on fine pointer (desktop / mouse) devices
  useEffect(() => {
    if (!shouldAutoFocus) return;
    if (typeof window !== 'undefined' && window.matchMedia('(pointer: fine)').matches) {
      keywordInputRef.current?.focus({ preventScroll: true });
    }
  }, [shouldAutoFocus]);

  const togglePlatform = (id: string) => {
    if (selectedPlatforms.includes(id)) {
      setSelectedPlatforms(selectedPlatforms.filter((p) => p !== id));
    } else {
      setSelectedPlatforms([...selectedPlatforms, id]);
    }
  };

  const selectAllPlatforms = () => {
    setSelectedPlatforms(ALL_PLATFORMS.map((p) => p.id));
  };

  const selectNonePlatforms = () => {
    setSelectedPlatforms([]);
  };

  // Active secondary filters count for the badge
  const activeSecondaryCount =
    (searchParams.location.trim() ? 1 : 0) +
    (searchParams.postAge !== DEFAULT_POST_AGE ? 1 : 0) +
    (selectedPlatforms.length !== ALL_PLATFORMS.length ? 1 : 0);

  const activeFilterSummaryParts: string[] = [];
  if (searchParams.location.trim()) {
    activeFilterSummaryParts.push(`Location: ${searchParams.location.trim()}`);
  }
  if (searchParams.postAge !== DEFAULT_POST_AGE) {
    const ageLabel =
      POST_AGE_OPTIONS.find((opt) => opt.value === searchParams.postAge)?.label ??
      `Past ${searchParams.postAge} days`;
    activeFilterSummaryParts.push(`Posted: ${ageLabel}`);
  }
  if (selectedPlatforms.length !== ALL_PLATFORMS.length) {
    activeFilterSummaryParts.push(
      `Sources: ${selectedPlatforms.length} of ${ALL_PLATFORMS.length}`
    );
  }

  const handleResetFilters = () => {
    setSearchParams((prev) => ({
      ...prev,
      location: '',
      postAge: DEFAULT_POST_AGE,
    }));
    setSelectedPlatforms(ALL_PLATFORMS.map((p) => p.id));
  };

  return (
    <div
      className={`w-full flex flex-col ${
        variant === 'embedded' ? '' : 'pt-14 pb-24 sm:pt-20 sm:pb-32 max-md:pt-4 max-md:pb-12'
      }`}
    >
      {/* Centered Hero on standalone /app form screen */}
      {variant !== 'embedded' &&
        (mode === 'admin' ? (
          <div className="hero-region text-center mx-auto mb-10 sm:mb-12 max-w-3xl">
            <h1 className="text-display text-center tracking-tight">
              Find the signal behind the noise.
            </h1>
            <p className="text-lead max-w-[60ch] mx-auto text-center leading-relaxed text-[var(--ink-muted)] mt-4 sm:mt-5">
              Search public applicant tracking systems directly for fresh software and engineering
              postings. No aggregators, no ghost jobs.
            </p>
          </div>
        ) : (
          <div className="hero-region text-center mx-auto mb-9 sm:mb-11 max-w-3xl bp-fade-up">
            <h1 className="text-section text-center text-[var(--ink)]">
              What role are you looking for?
            </h1>
            <p className="text-lead max-w-[50ch] mx-auto text-center mt-4">
              Search by job title, company, or skill. Pick your country to check eligibility before
              you click.
            </p>
          </div>
        ))}

      {/* Redesigned Floating Search Panel (matches prototype hero-composer) */}
      <div
        className={`search-form-card bp-fade-up bp-delay-1 w-full ${
          variant === 'embedded' ? '' : 'max-w-[920px] mx-auto'
        }`}
      >
        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          <Collapsible
            open={showMoreFilters}
            onOpenChange={setShowMoreFilters}
            className="flex flex-col gap-3.5"
          >
            <div
              data-testid="search-composer"
              className="w-full rounded-lg bg-[var(--surface)] border border-[var(--border-strong)] p-4 sm:p-5 shadow-[var(--shadow-elevated)] transition-[border-color,box-shadow] duration-150 ease-out focus-within:border-[var(--accent-border)] focus-within:ring-4 focus-within:ring-[var(--accent-tint)] flex flex-col gap-3.5"
            >
              {/* Row 1 (Desktop): Input + Inline Neon CTA | Mobile uses flex order so CTA sits cleanly at bottom */}
              <div
                data-testid="search-top-row"
                className="flex flex-col gap-3.5 md:grid md:grid-cols-[1fr_auto] md:items-center md:pb-3.5 md:border-b md:border-[var(--border-subtle)] max-md:contents"
              >
                <div className="order-1 flex items-center gap-3 min-w-0 px-1 max-md:pb-3.5 max-md:border-b max-md:border-[var(--border-subtle)]">
                  <label htmlFor="keywords-input" className="sr-only">
                    Role or keyword
                  </label>
                  <Search
                    className="size-[18px] text-[var(--ink-subtle)] shrink-0 pointer-events-none"
                    aria-hidden="true"
                  />
                  <input
                    ref={keywordInputRef}
                    id="keywords-input"
                    name="keywords"
                    type="text"
                    value={searchParams.keywords}
                    onChange={(e) =>
                      setSearchParams({ ...searchParams, keywords: e.target.value })
                    }
                    placeholder="e.g. Backend Engineer, Python, or leave blank to browse"
                    aria-label="Role or keyword"
                    autoComplete="off"
                    className="w-full min-w-0 h-10 max-md:h-11 bg-transparent border-0 outline-none focus:outline-none focus-visible:outline-none text-base md:text-lg font-medium tracking-[-0.012em] text-[var(--ink)] placeholder:text-[13px] md:placeholder:text-sm placeholder:font-normal placeholder:text-[var(--ink-subtle)] placeholder:opacity-85"
                  />
                </div>

                {/* Primary Neon Submit CTA: inline right on desktop, full-width order-3 bottom on mobile */}
                <Button
                  type="submit"
                  className="pressable order-3 md:order-2 w-full md:w-auto h-11 px-6 rounded-md font-semibold text-[14.5px] tracking-[-0.012em] border border-[rgba(5,22,11,0.12)] transition-[background-color,opacity,transform] duration-140 ease-out hover:opacity-95 cursor-pointer select-none shrink-0"
                  style={{ backgroundColor: 'var(--accent)', color: 'var(--accent-foreground)' }}
                >
                  <Search className="size-3.5 mr-1.5" aria-hidden="true" />
                  <span>{searchParams.keywords.trim() ? 'Search jobs' : 'Browse live jobs'}</span>
                </Button>
              </div>

              {/* Row 2: Country Selector + Quick Picks + Work Setup Segmented Control + Filters */}
              <div className="order-2 flex flex-col gap-2.5">
                <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-2.5 md:gap-3">
                  {/* Left: Selectable Applicant Country */}
                  {onChangeApplicantCountry && (
                    <div className="w-full md:w-[260px] shrink-0">
                      <CountryCombobox
                        pill
                        align="start"
                        value={applicantCountry}
                        onChange={onChangeApplicantCountry}
                        idPrefix="form-applicant-country"
                      />
                    </div>
                  )}

                  {/* Right: Intrinsic-width Segmented Work Setup + Filters Trigger */}
                  <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2.5 w-full md:w-auto md:ml-auto">
                    <div
                      role="radiogroup"
                      aria-label="Work arrangement"
                      id="work-model-segmented"
                      className="flex items-center p-[3px] gap-[3px] rounded-md bg-[var(--surface-subtle)] border border-[var(--border)] w-full sm:w-auto"
                    >
                      {WORK_MODEL_SEGMENTS.map((seg) => {
                        const active = searchParams.workModel === seg.value;
                        return (
                          <button
                            key={seg.value}
                            type="button"
                            role="radio"
                            aria-checked={active}
                            title={seg.title}
                            onClick={() =>
                              setSearchParams({ ...searchParams, workModel: seg.value })
                            }
                            className={`pressable h-[34px] max-md:h-[38px] px-3 sm:px-3.5 rounded-[4px] text-[12.5px] sm:text-[13px] font-medium whitespace-nowrap flex-1 sm:flex-initial transition-[background-color,color,box-shadow] duration-140 ease-out cursor-pointer select-none ${
                              active
                                ? 'bg-[var(--surface)] text-[var(--ink)] shadow-[var(--shadow-sm)]'
                                : 'bg-transparent text-[var(--ink-muted)] hover:text-[var(--ink)]'
                            }`}
                          >
                            {seg.label}
                          </button>
                        );
                      })}
                    </div>

                  {/* Canonical accessible sr-only select for screen readers & form semantics */}
                  <label htmlFor="work-model-select" className="sr-only">
                    Work arrangement
                  </label>
                  <select
                    id="work-model-select"
                    name="workModel"
                    aria-label="Work arrangement"
                    value={searchParams.workModel}
                    onChange={(e) =>
                      setSearchParams({ ...searchParams, workModel: e.target.value })
                    }
                    className="sr-only"
                    tabIndex={-1}
                  >
                    <option value="any">Any arrangement</option>
                    <option value="remote">Remote only</option>
                    <option value="onsite">Exclude remote (hybrid or in-person)</option>
                  </select>

                  {/* Filters Expandable Trigger */}
                  <CollapsibleTrigger
                    aria-label="More filters"
                    className={`flex items-center justify-center gap-1.5 rounded-[10px] border px-3.5 h-10 max-md:h-11 text-[13.5px] font-medium outline-none focus-visible:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent-border)] transition-[background-color,border-color,color,box-shadow,transform] duration-140 ease-out active:scale-[0.98] motion-reduce:transform-none cursor-pointer select-none shrink-0 ${
                      showMoreFilters || activeSecondaryCount > 0
                        ? 'bg-[var(--surface)] border-[var(--border-strong)] text-[var(--ink)] shadow-[var(--shadow-sm)]'
                        : 'bg-[var(--surface-subtle)] border-[var(--border)] text-[var(--ink-muted)] hover:text-[var(--ink)] hover:border-[var(--border-strong)]'
                    }`}
                  >
                    <SlidersHorizontal
                      className={`size-3.5 shrink-0 ${
                        showMoreFilters || activeSecondaryCount > 0
                          ? 'text-[var(--ink)]'
                          : 'text-[var(--ink-muted)]'
                      }`}
                      aria-hidden="true"
                    />
                    <span>Filters</span>
                    {activeSecondaryCount > 0 && (
                      <Badge
                        variant="secondary"
                        className="px-1.5 py-0 text-[11px] bg-[var(--accent-tint)] text-[var(--neon-text)] border border-[var(--accent-border)] shrink-0"
                      >
                        {activeSecondaryCount}
                      </Badge>
                    )}
                    <ChevronDown
                      className={`size-3.5 shrink-0 transition-transform duration-150 ease-out motion-reduce:transition-none ${
                        showMoreFilters
                          ? 'rotate-180 text-[var(--ink)]'
                          : activeSecondaryCount > 0
                            ? 'text-[var(--ink)]'
                            : 'text-[var(--ink-muted)]'
                      }`}
                      aria-hidden="true"
                    />
                  </CollapsibleTrigger>
                </div>
                </div>
                {onChangeApplicantCountry && (
                  <div className="flex flex-wrap items-center gap-1.5 pt-0.5" role="group" aria-label="Quick country picks">
                    <span className="text-xs text-[var(--ink-subtle)] mr-1">Quick pick:</span>
                    {QUICK_COUNTRY_PICKS.map((item) => {
                      const active = applicantCountry === item.code;
                      return (
                        <button
                          key={item.label}
                          type="button"
                          onClick={() => onChangeApplicantCountry(item.code)}
                          aria-pressed={active}
                          className={`pressable h-7 max-md:h-9 px-2.5 rounded-md text-xs font-medium border transition-[background-color,border-color,color] duration-140 cursor-pointer select-none whitespace-nowrap ${
                            active
                              ? 'bg-[var(--ink)] text-[var(--bg)] border-[var(--ink)]'
                              : 'bg-[var(--surface)] text-[var(--ink-muted)] border-[var(--border)] hover:text-[var(--ink)] hover:border-[var(--border-strong)]'
                          }`}
                        >
                          {item.label}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            </div>

            {/* Expandable Advanced Filters Drawer (Location, Posted within, Nigerian boards, 13 sources) */}
            <CollapsibleContent
              keepMounted
              data-testid="filters-drawer"
              className="p-5 sm:p-6 rounded-lg bg-[var(--surface)] border border-[var(--border)] shadow-[var(--shadow-sm)] flex flex-col gap-5"
            >
              {/* Active Filters Summary + Reset */}
              <div className="flex flex-wrap items-center justify-between gap-2 pb-3.5 border-b border-[var(--border-subtle)]">
                <span
                  data-testid="filters-active-summary"
                  className="text-xs text-[var(--ink-muted)]"
                >
                  {activeFilterSummaryParts.length > 0
                    ? activeFilterSummaryParts.join(' · ')
                    : `All ${ALL_PLATFORMS.length} sources · Past 30 days`}
                </span>
                {activeSecondaryCount > 0 && (
                  <button
                    type="button"
                    onClick={handleResetFilters}
                    className="h-8 max-md:h-11 max-md:px-3 px-3 rounded-lg text-xs font-medium text-[var(--ink)] border border-[var(--border)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] transition-[background-color,border-color,color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer select-none"
                  >
                    Reset filters
                  </button>
                )}
              </div>

              {/* Location (optional) */}
              <div className="flex flex-col gap-1.5 pb-4 border-b border-[var(--border-subtle)]">
                <label
                  htmlFor="location-input"
                  className="text-xs font-medium text-[var(--ink)]"
                >
                  Location (optional)
                </label>
                <div className="relative flex items-center w-full sm:max-w-sm">
                  <MapPin
                    className="absolute left-3 size-4 text-[var(--ink-subtle)] pointer-events-none"
                    aria-hidden="true"
                  />
                  <Input
                    id="location-input"
                    name="location"
                    type="text"
                    value={searchParams.location}
                    onChange={(e) =>
                      setSearchParams({ ...searchParams, location: e.target.value })
                    }
                    placeholder="e.g. Lagos, London, Berlin"
                    aria-label="Location (optional)"
                    className="h-10 max-md:h-11 !pl-9 pr-3 text-sm rounded-[10px] text-[var(--ink)] placeholder:text-[var(--ink-subtle)] border-[var(--border)] bg-[var(--surface-subtle)] focus-visible:border-[var(--accent)] w-full shadow-none"
                  />
                </div>
                <p className="text-xs text-[var(--ink-subtle)]">
                  Leave blank to search across locations.
                </p>
              </div>

              {/* Posted Within (Post-age Chips) */}
              <div className="flex flex-col gap-2">
                <label htmlFor="post-age-select" className="text-xs font-medium text-[var(--ink)]">
                  Posted within
                </label>
                <div
                  className="platform-chips-grid grid grid-cols-2 sm:grid-cols-5 gap-2 pt-0.5 max-md:flex max-md:flex-wrap"
                  role="radiogroup"
                  aria-label="Posted within timeframe"
                >
                  {POST_AGE_OPTIONS.map((opt) => {
                    const isSelected = searchParams.postAge === opt.value;
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        role="radio"
                        aria-checked={isSelected}
                        onClick={() => setSearchParams({ ...searchParams, postAge: opt.value })}
                        className={`post-age-chip flex items-center justify-center px-2.5 h-9 max-md:h-11 max-md:px-3.5 max-md:whitespace-nowrap rounded-[10px] text-xs sm:text-sm border transition-[background-color,border-color,color,transform] duration-140 ease-out active:scale-[0.98] motion-reduce:transform-none cursor-pointer select-none ${
                          isSelected
                            ? 'border-[var(--ink)] bg-[var(--surface-subtle)] text-[var(--ink)] font-medium'
                            : 'border-[var(--border)] bg-transparent text-[var(--ink-muted)] hover:bg-[var(--surface-hover)]'
                        }`}
                      >
                        <span className="truncate max-md:overflow-visible max-md:text-clip">
                          {opt.label}
                        </span>
                      </button>
                    );
                  })}
                </div>
                <select
                  id="post-age-select"
                  name="postAge"
                  value={searchParams.postAge}
                  onChange={(e) => setSearchParams({ ...searchParams, postAge: e.target.value })}
                  className="sr-only"
                  tabIndex={-1}
                  aria-hidden="true"
                >
                  <option value="1">Past 24 hours</option>
                  <option value="3">Past 3 days</option>
                  <option value="7">Past 7 days</option>
                  <option value="14">Past 14 days</option>
                  <option value="30">Past 30 days</option>
                </select>
              </div>

              {/* Checkboxes: Nigerian Boards (derived) */}
              <div className="pt-1">
                <label className="flex items-center gap-2.5 h-10 max-md:h-11 cursor-pointer select-none w-fit">
                  <input
                    type="checkbox"
                    id="nigerian-boards-check"
                    name="includeNigerianBoards"
                    checked={areAllNigerianSelected(selectedPlatforms)}
                    onChange={(e) =>
                      setSelectedPlatforms(
                        toggleNigerianPlatforms(selectedPlatforms, e.target.checked)
                      )
                    }
                    className="size-4 accent-[var(--accent)] rounded-sm"
                  />
                  <span className="text-xs sm:text-sm text-[var(--ink)]">
                    Include Nigerian job boards
                  </span>
                </label>
              </div>

              {/* Target Hiring Platforms Multi-Select */}
              <div className="flex flex-col gap-2 pt-3 border-t border-[var(--border-subtle)]">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-[var(--ink)]">
                    Sources selected ({selectedPlatforms.length} of {ALL_PLATFORMS.length})
                  </span>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={selectAllPlatforms}
                      className="h-8 max-md:h-11 px-3 rounded-lg text-xs font-medium text-[var(--neon-text)] border border-[var(--border)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] transition-[background-color,border-color,color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer"
                    >
                      Select all
                    </button>
                    <button
                      type="button"
                      onClick={selectNonePlatforms}
                      className="h-8 max-md:h-11 px-3 rounded-lg text-xs text-[var(--ink-muted)] border border-[var(--border)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] transition-[background-color,border-color,color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer"
                    >
                      Select none
                    </button>
                  </div>
                </div>

                <div className="platform-chips-grid grid grid-cols-2 sm:grid-cols-4 gap-2 pt-1">
                  {ALL_PLATFORMS.map((platform) => {
                    const isSelected = selectedPlatforms.includes(platform.id);
                    return (
                      <button
                        key={platform.id}
                        type="button"
                        onClick={() => togglePlatform(platform.id)}
                        className={`platform-chip-btn flex items-center justify-between px-3 h-9 max-md:h-11 rounded-[10px] text-xs sm:text-sm border transition-[background-color,border-color,color,transform] duration-140 ease-out active:scale-[0.98] motion-reduce:transform-none text-left cursor-pointer ${
                          isSelected
                            ? 'border-[var(--ink)] bg-[var(--surface-subtle)] text-[var(--ink)] font-medium'
                            : 'border-[var(--border)] bg-transparent text-[var(--ink-muted)] hover:bg-[var(--surface-hover)]'
                        }`}
                      >
                        <span className="truncate">{platform.name}</span>
                        {isSelected && (
                          <Check className="size-3.5 text-[var(--neon-text)] shrink-0 ml-1.5" />
                        )}
                      </button>
                    );
                  })}
                </div>
              </div>
            </CollapsibleContent>
          </Collapsible>

          {/* Shortlist Footer Banner */}
          {savedCount > 0 && onOpenSavedShortlist && (
            <div className="flex items-center justify-between gap-3 pt-2 text-xs text-[var(--ink-muted)]">
              <span className="flex items-center gap-1.5">
                <Bookmark className="size-3.5 text-[var(--ink)]" aria-hidden="true" />
                <span>
                  <strong className="font-semibold text-[var(--ink)]">{savedCount}</strong> saved{' '}
                  {savedCount === 1 ? 'job' : 'jobs'} in your shortlist
                </span>
              </span>
              <button
                type="button"
                onClick={onOpenSavedShortlist}
                className="h-8 max-md:h-11 px-3.5 rounded-lg text-xs font-medium border border-[var(--border)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-[var(--ink)] transition-[background-color,border-color,color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer select-none"
              >
                View shortlist
              </button>
            </div>
          )}
        </form>

        {/* Quiet /app pre-search utility strip: verified source caption + conditional recent searches */}
        {variant !== 'embedded' && (
          <div className="mt-5 flex flex-col gap-3">
            <p
              data-testid="search-scope-caption"
              className="text-xs text-[var(--ink-subtle)] text-center"
            >
              Search company career pages and selected job boards. No account needed.
            </p>

            {recentSearches.length > 0 && onSelectRecentSearch && (
              <div
                data-testid="recent-searches-strip"
                className="pt-3.5 border-t border-[var(--border-subtle)] flex flex-col gap-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-[var(--ink-subtle)]">
                    Recent searches
                  </span>
                  {onClearRecentSearches && (
                    <button
                      type="button"
                      onClick={onClearRecentSearches}
                      aria-label="Clear recent searches"
                      className="h-8 max-md:h-11 max-md:min-w-11 px-3 rounded-lg text-xs text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-[color,background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none cursor-pointer select-none"
                    >
                      Clear
                    </button>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {recentSearches.map((preset) => {
                    const detailParts: string[] = [];
                    if (preset.location) detailParts.push(preset.location);
                    if (preset.workModel === 'remote') detailParts.push('Remote');
                    else if (preset.workModel === 'onsite') detailParts.push('In-person / Hybrid');
                    const label =
                      detailParts.length > 0
                        ? `${preset.keywords} · ${detailParts.join(' · ')}`
                        : preset.keywords;
                    return (
                      <button
                        key={preset.id}
                        type="button"
                        data-testid="recent-search-chip"
                        onClick={() => onSelectRecentSearch(preset)}
                        className="pressable h-8 max-md:h-11 max-md:min-w-11 px-3 rounded-md text-xs border border-[var(--border)] bg-[var(--surface)] text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-[color,background-color,border-color] duration-140 ease-out cursor-pointer select-none inline-flex items-center gap-1.5 max-w-full"
                      >
                        <Clock className="size-3 text-[var(--ink-subtle)] shrink-0" aria-hidden="true" />
                        <span className="truncate">{label}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* How Bottom Pot Works: 3 columns, visible only in admin mode */}
      {variant !== 'embedded' && mode === 'admin' && (
        <div className="w-full mt-20 sm:mt-24 border-t border-[var(--border)] pt-12 sm:pt-16">
          <h2 className="text-title mb-6 font-semibold text-[var(--ink)]">How Bottom Pot works</h2>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-8 lg:gap-12">
            <div className="flex flex-col gap-2">
              <h3 className="text-sm font-semibold text-[var(--ink)]">
                Direct career page search
              </h3>
              <p className="text-sm text-[var(--ink-muted)] leading-relaxed">
                Searches primary company career boards (Greenhouse, Lever, Ashby, Workable)
                directly without aggregators.
              </p>
            </div>
            <div className="flex flex-col gap-2">
              <h3 className="text-sm font-semibold text-[var(--ink)]">Verified postings only</h3>
              <p className="text-sm text-[var(--ink-muted)] leading-relaxed">
                Every listing connects to a canonical ATS application link. Expired and phantom
                postings are omitted.
              </p>
            </div>
            <div className="flex flex-col gap-2">
              <h3 className="text-sm font-semibold text-[var(--ink)]">Transparent metadata</h3>
              <p className="text-sm text-[var(--ink-muted)] leading-relaxed">
                Strict classification for remote, hybrid, and on-site roles with source evidence
                and exact timestamps.
              </p>
            </div>
          </div>

          <div className="mt-8 pt-6 border-t border-[var(--border-subtle)]">
            <p className="text-xs text-[var(--ink-subtle)]">
              Supported platforms: Greenhouse · Lever · Ashby · Workable · Recruitee ·
              SmartRecruiters · Teamtailor · Personio · Pinpoint · Workday · MyJobMag ·
              HotNigerianJobs
            </p>
          </div>
        </div>
      )}
    </div>
  );
};
