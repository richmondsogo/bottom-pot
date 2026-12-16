import React, { useState } from 'react';
import { X } from 'lucide-react';
import type {
  DoneMetrics,
  EligibilityFilterMode,
  JobListing,
  NormalizedJob,
  SearchParams,
} from '../../types';
import { LogoSymbol } from '../BottomPotLogo';
import { TelemetryDeck } from '../TelemetryDeck';

export interface AdminSearchTelemetryProps {
  onBackToDashboard: () => void;
  onLogout: () => void;
  searchParams: SearchParams;
  setSearchParams: React.Dispatch<React.SetStateAction<SearchParams>>;
  onSubmit: (e: React.FormEvent) => void;
  onCancelSearch: () => void;
  isStreaming: boolean;
  loadingMessage: string;
  errorMessage: string;
  applicantCountry: string;
  onChangeApplicantCountry: (code: string) => void;
  rawResults: JobListing[];
  filteredResults: NormalizedJob[];
  metrics: DoneMetrics | null;
  tableSearch: string;
  setTableSearch: (val: string) => void;
  providerFilter: string;
  setProviderFilter: (val: string) => void;
  remoteFilter: string;
  setRemoteFilter: (val: string) => void;
  eligibilityFilter: EligibilityFilterMode;
  setEligibilityFilter: (val: EligibilityFilterMode) => void;
  availableProviders: string[];
  onClearFilters: () => void;
}

const COUNTRY_PRESETS: Array<{ code: string; label: string }> = [
  { code: '', label: 'Any country' },
  { code: 'NG', label: 'Nigeria (NG)' },
  { code: 'GB', label: 'United Kingdom (GB)' },
  { code: 'US', label: 'United States (US)' },
  { code: 'CA', label: 'Canada (CA)' },
  { code: 'FR', label: 'France (FR)' },
  { code: 'DE', label: 'Germany (DE)' },
  { code: 'KE', label: 'Kenya (KE)' },
  { code: 'ZA', label: 'South Africa (ZA)' },
  { code: 'GH', label: 'Ghana (GH)' },
];

export const AdminSearchTelemetry: React.FC<AdminSearchTelemetryProps> = ({
  onBackToDashboard,
  onLogout,
  searchParams,
  setSearchParams,
  onSubmit,
  onCancelSearch,
  isStreaming,
  loadingMessage,
  errorMessage,
  applicantCountry,
  onChangeApplicantCountry,
  rawResults,
  filteredResults,
  metrics,
  tableSearch,
  setTableSearch,
  providerFilter,
  setProviderFilter,
  remoteFilter,
  setRemoteFilter,
  eligibilityFilter,
  setEligibilityFilter,
  availableProviders,
  onClearFilters,
}) => {
  const [activeTab, setActiveTab] = useState<'results' | 'telemetry'>('results');
  const [inspectedJob, setInspectedJob] = useState<NormalizedJob | null>(null);

  const hasRun = Boolean(metrics || rawResults.length > 0 || isStreaming || errorMessage);
  const durationSec =
    metrics?.search_time_ms != null ? `${(metrics.search_time_ms / 1000).toFixed(2)}s` : null;

  const hasResultFilters = Boolean(
    tableSearch.trim() || providerFilter || remoteFilter || (applicantCountry && eligibilityFilter)
  );

  const handleSelectSourceFromTelemetry = (provider: string) => {
    const next = providerFilter.toLowerCase() === provider.toLowerCase() ? '' : provider;
    setProviderFilter(next);
    if (next) setActiveTab('results');
  };

  return (
    <div
      data-testid="admin-search-telemetry"
      className="min-h-screen w-full bg-[var(--bg)] text-[var(--ink)] font-sans flex flex-col"
    >
      {/* Single Minimal Top Bar (Zero stacked public headers) */}
      <header className="h-[68px] w-full border-b border-[var(--border)] px-6 sm:px-10 flex items-center justify-between gap-4 shrink-0">
        <div className="flex items-center gap-4 min-w-0">
          <button
            type="button"
            onClick={onBackToDashboard}
            className="text-[14px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] transition-colors cursor-pointer whitespace-nowrap"
          >
            &larr; Operations
          </button>
          <span className="text-[var(--border-strong)]" aria-hidden="true">
            /
          </span>
          <div className="flex items-center gap-2 select-none min-w-0">
            <LogoSymbol className="h-4 w-auto text-[var(--logo-symbol)] shrink-0" aria-hidden="true" />
            <span className="text-[14.5px] font-medium text-[var(--ink)] truncate">
              Search &amp; telemetry
            </span>
          </div>
        </div>

        <div className="flex items-center gap-5 shrink-0">
          {metrics && !isStreaming && (
            <span className="hidden sm:inline font-mono text-[13px] tabular-nums text-[var(--ink-muted)]">
              {rawResults.length.toLocaleString()} {rawResults.length === 1 ? 'listing' : 'listings'}
              {durationSec ? ` · ${durationSec}` : ''}
              {metrics.cached ? ' · Cached' : ''}
            </span>
          )}
          <button
            type="button"
            onClick={onLogout}
            className="text-[13.5px] text-[var(--ink-muted)] hover:text-[var(--ink)] transition-colors cursor-pointer"
          >
            Sign out
          </button>
        </div>
      </header>

      {/* Main Open Canvas */}
      <main className="flex-1 w-full px-6 sm:px-10 py-10 sm:py-12 pb-24">
        <div className="max-w-[1080px] mx-auto flex flex-col gap-10">
          <div className="flex flex-col gap-2">
            <h1 className="text-[28px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)] [text-wrap:balance]">
              Search &amp; telemetry
            </h1>
            <p className="text-[15.5px] text-[var(--ink-muted)] leading-[1.6] max-w-[60ch] [text-wrap:pretty]">
              Run live queries against indexed boards and external sources, verify country eligibility, and inspect real per-source performance.
            </p>
          </div>

          {/* Single Always-Accessible Search Strip */}
          <form
            onSubmit={onSubmit}
            className="flex flex-wrap items-center gap-2.5"
            aria-label="Admin search query"
          >
            <input
              type="text"
              value={searchParams.keywords}
              onChange={(e) => setSearchParams((p) => ({ ...p, keywords: e.target.value }))}
              placeholder="Role, skill, or company (e.g. Frontend, Nursing)"
              aria-label="Search keywords"
              className="h-10 max-md:h-11 px-3.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[14px] text-[var(--ink)] flex-1 min-w-[220px] focus:outline-none focus:border-[var(--border-strong)]"
            />
            <input
              type="text"
              value={searchParams.location}
              onChange={(e) => setSearchParams((p) => ({ ...p, location: e.target.value }))}
              placeholder="Location (optional)"
              aria-label="Search location"
              className="h-10 max-md:h-11 px-3.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[14px] text-[var(--ink)] w-full sm:w-44 focus:outline-none focus:border-[var(--border-strong)]"
            />
            <select
              aria-label="Test country eligibility"
              value={applicantCountry}
              onChange={(e) => onChangeApplicantCountry(e.target.value)}
              className="h-10 max-md:h-11 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)]"
            >
              {COUNTRY_PRESETS.map((c) => (
                <option key={c.code || 'any'} value={c.code}>
                  {c.label}
                </option>
              ))}
            </select>
            <select
              aria-label="Posted window"
              value={searchParams.postAge}
              onChange={(e) => setSearchParams((p) => ({ ...p, postAge: e.target.value }))}
              className="h-10 max-md:h-11 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)]"
            >
              <option value="7">Past 7d</option>
              <option value="14">Past 14d</option>
              <option value="30">Past 30d</option>
              <option value="any">Any date</option>
            </select>
            {isStreaming ? (
              <button
                type="button"
                onClick={onCancelSearch}
                className="h-10 max-md:h-11 px-5 rounded-full border border-[var(--border-strong)] bg-[var(--surface)] hover:bg-[var(--surface-hover)] text-[14px] font-medium text-[var(--ink)] cursor-pointer shrink-0"
              >
                Stop
              </button>
            ) : (
              <button
                type="submit"
                className="h-10 max-md:h-11 px-6 rounded-full bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] text-[14px] font-semibold transition-[background-color,transform] duration-140 active:scale-[0.97] cursor-pointer shrink-0"
              >
                Search
              </button>
            )}
          </form>

          {/* Quiet Live Streaming Line */}
          {isStreaming && (
            <div role="status" className="flex items-center gap-3 text-[14px] text-[var(--ink-muted)]">
              <span className="size-2 rounded-full bg-[var(--neon)] bp-live-dot shrink-0" aria-hidden="true" />
              <span>{loadingMessage || 'Searching tracked boards and live sources…'}</span>
            </div>
          )}

          {/* Error Notice */}
          {errorMessage && !isStreaming && (
            <div role="alert" className="text-[14px] text-destructive">
              {errorMessage}
            </div>
          )}

          {/* Two Clear Tabs: Results | Telemetry */}
          {hasRun && (
            <div className="flex flex-col gap-6">
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="flex items-center gap-7" role="tablist" aria-label="Search view">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeTab === 'results'}
                    onClick={() => setActiveTab('results')}
                    className={`pb-2 text-[14.5px] border-b-2 transition-colors cursor-pointer flex items-center gap-2 ${
                      activeTab === 'results'
                        ? 'border-[var(--ink)] text-[var(--ink)] font-semibold'
                        : 'border-transparent text-[var(--ink-subtle)] hover:text-[var(--ink)] font-normal'
                    }`}
                  >
                    <span>Results</span>
                    <span className="font-mono text-[12.5px] tabular-nums text-[var(--ink-subtle)]">
                      {filteredResults.length.toLocaleString()}
                    </span>
                  </button>

                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeTab === 'telemetry'}
                    onClick={() => setActiveTab('telemetry')}
                    className={`pb-2 text-[14.5px] border-b-2 transition-colors cursor-pointer flex items-center gap-2 ${
                      activeTab === 'telemetry'
                        ? 'border-[var(--ink)] text-[var(--ink)] font-semibold'
                        : 'border-transparent text-[var(--ink-subtle)] hover:text-[var(--ink)] font-normal'
                    }`}
                  >
                    <span>Telemetry</span>
                    {durationSec && (
                      <span className="font-mono text-[12.5px] tabular-nums text-[var(--ink-subtle)]">
                        {durationSec}
                      </span>
                    )}
                  </button>
                </div>

                {/* Inline Result Filters (Only shown on Results tab when there are results) */}
                {activeTab === 'results' && rawResults.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2.5">
                    <input
                      type="search"
                      value={tableSearch}
                      onChange={(e) => setTableSearch(e.target.value)}
                      placeholder="Filter results, -exclude…"
                      aria-label="Filter returned results"
                      className="h-9 max-md:h-11 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)] w-52 focus:outline-none focus:border-[var(--border-strong)]"
                    />
                    {availableProviders.length > 0 && (
                      <select
                        aria-label="Filter by source"
                        value={providerFilter}
                        onChange={(e) => setProviderFilter(e.target.value)}
                        className="h-9 max-md:h-11 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)]"
                      >
                        <option value="">All sources</option>
                        {availableProviders.map((p) => (
                          <option key={p} value={p}>
                            {p}
                          </option>
                        ))}
                      </select>
                    )}
                    <select
                      aria-label="Filter by work model"
                      value={remoteFilter}
                      onChange={(e) => setRemoteFilter(e.target.value)}
                      className="h-9 max-md:h-11 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)]"
                    >
                      <option value="">All models</option>
                      <option value="remote">Remote</option>
                      <option value="hybrid">Hybrid</option>
                      <option value="in_person">On-site</option>
                      <option value="not_specified">Unstated</option>
                    </select>
                    {applicantCountry && (
                      <select
                        aria-label="Filter by eligibility"
                        value={eligibilityFilter}
                        onChange={(e) => setEligibilityFilter(e.target.value as EligibilityFilterMode)}
                        className="h-9 max-md:h-11 px-3 rounded-lg border border-[var(--border)] bg-[var(--surface)] text-[13.5px] text-[var(--ink)]"
                      >
                        <option value="">All eligibility</option>
                        <option value="eligible">Eligible</option>
                        <option value="unknown">Unverified</option>
                        <option value="restricted">Restricted</option>
                      </select>
                    )}
                    {hasResultFilters && (
                      <button
                        type="button"
                        onClick={onClearFilters}
                        className="text-[13px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] underline underline-offset-4 px-1 cursor-pointer"
                      >
                        Reset
                      </button>
                    )}
                  </div>
                )}
              </div>

              {/* Tab 1: Clean Open Results Table */}
              {activeTab === 'results' && (
                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse">
                    <thead>
                      <tr className="border-b border-[var(--border)] text-[12.5px] text-[var(--ink-subtle)]">
                        <th className="py-3 pr-6 font-medium">Role</th>
                        <th className="py-3 pr-6 font-medium">Location</th>
                        <th className="py-3 pr-6 font-medium">Model</th>
                        <th className="py-3 pr-6 font-medium">Eligibility</th>
                        <th className="py-3 pr-6 font-medium">Source</th>
                        <th className="py-3 text-right font-medium">Posted</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filteredResults.length === 0 ? (
                        <tr>
                          <td colSpan={6} className="py-12 text-[14.5px] text-[var(--ink-muted)]">
                            {isStreaming
                              ? 'Streaming listings…'
                              : hasResultFilters
                                ? 'No listings match the current result filters.'
                                : 'No listings returned for this query. Switch to Telemetry to inspect drops and sources.'}
                          </td>
                        </tr>
                      ) : (
                        filteredResults.map((job) => {
                          const eligStatus = job.displayEligibility?.status;
                          const eligLabel =
                            job.displayEligibility?.statusLabel ||
                            job.eligibility?.classification ||
                            'Unverified';
                          return (
                            <tr
                              key={job.id}
                              onClick={() => setInspectedJob(job)}
                              className="group cursor-pointer hover:bg-[var(--surface-hover)]/65 transition-colors"
                            >
                              <td className="py-3.5 pr-6 max-w-[340px]">
                                <div className="text-[14.5px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors truncate">
                                  {job.displayTitle}
                                </div>
                                <div className="text-[13px] text-[var(--ink-muted)] truncate mt-0.5">
                                  {job.displayCompany}
                                </div>
                              </td>
                              <td className="py-3.5 pr-6 text-[13.5px] text-[var(--ink-muted)] max-w-[200px] truncate">
                                {job.displayLocation || '—'}
                              </td>
                              <td className="py-3.5 pr-6 text-[13.5px] text-[var(--ink-muted)] whitespace-nowrap">
                                {job.displayWorkModel || 'Unstated'}
                              </td>
                              <td
                                className={`py-3.5 pr-6 text-[13.5px] font-medium whitespace-nowrap ${
                                  eligStatus === 'eligible'
                                    ? 'text-[var(--neon-text)]'
                                    : eligStatus === 'restricted'
                                      ? 'text-[var(--danger-text)]'
                                      : 'text-[var(--ink-muted)]'
                                }`}
                              >
                                {eligLabel}
                              </td>
                              <td className="py-3.5 pr-6 text-[13.5px] text-[var(--ink-muted)] whitespace-nowrap">
                                {job.provider}
                              </td>
                              <td className="py-3.5 text-right font-mono text-[13px] text-[var(--ink-subtle)] whitespace-nowrap">
                                {job.relativePostedDate || job.displayPostedDate || '—'}
                              </td>
                            </tr>
                          );
                        })
                      )}
                    </tbody>
                  </table>
                </div>
              )}

              {/* Tab 2: Dedicated Zero-Noise Telemetry View */}
              {activeTab === 'telemetry' && (
                <TelemetryDeck
                  metrics={metrics}
                  totalResults={rawResults.length}
                  jobs={rawResults}
                  activeProvider={providerFilter}
                  onSelectProvider={handleSelectSourceFromTelemetry}
                  isStreaming={false}
                  isOpen={true}
                  showSummaryStrip={false}
                />
              )}
            </div>
          )}

          {!hasRun && (
            <p className="text-[14.5px] text-[var(--ink-subtle)] pt-2">
              Enter a role or leave the query blank to test live index search and inspect real per-source timings and filter drops.
            </p>
          )}
        </div>
      </main>

      {/* Clean Slide-Over Job Inspector */}
      {inspectedJob && (
        <div
          className="fixed inset-0 z-50 flex justify-end bg-black/45"
          onClick={() => setInspectedJob(null)}
          role="dialog"
          aria-modal="true"
          aria-label="Listing inspection drawer"
        >
          <div
            className="w-full max-w-[580px] h-full bg-[var(--surface)] border-l border-[var(--border)] p-7 sm:p-9 overflow-y-auto flex flex-col gap-7"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-4">
              <div className="min-w-0">
                <h2 className="text-[20px] font-semibold tracking-[-0.02em] leading-snug text-[var(--ink)]">
                  {inspectedJob.displayTitle}
                </h2>
                <p className="text-[14px] text-[var(--ink-muted)] mt-1">
                  {inspectedJob.displayCompany}
                  {inspectedJob.displayLocation ? ` · ${inspectedJob.displayLocation}` : ''}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setInspectedJob(null)}
                aria-label="Close inspector"
                className="p-2 text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer shrink-0"
              >
                <X className="size-5" />
              </button>
            </div>

            <div className="grid grid-cols-2 gap-y-4 gap-x-6 text-[14px]">
              <div>
                <div className="text-[12.5px] text-[var(--ink-subtle)]">Source</div>
                <div className="font-medium text-[var(--ink)] mt-0.5">{inspectedJob.provider}</div>
              </div>
              <div>
                <div className="text-[12.5px] text-[var(--ink-subtle)]">Work model</div>
                <div className="font-medium text-[var(--ink)] mt-0.5">
                  {inspectedJob.displayWorkModel || 'Unstated'}
                </div>
              </div>
              <div>
                <div className="text-[12.5px] text-[var(--ink-subtle)]">Eligibility</div>
                <div className="font-medium text-[var(--ink)] mt-0.5">
                  {inspectedJob.displayEligibility?.statusLabel ||
                    inspectedJob.eligibility?.classification ||
                    'Unverified'}
                </div>
              </div>
              <div>
                <div className="text-[12.5px] text-[var(--ink-subtle)]">Salary</div>
                <div className="font-mono text-[13px] text-[var(--ink)] mt-0.5">
                  {inspectedJob.displaySalary || 'Not stated'}
                </div>
              </div>
            </div>

            {inspectedJob.displayEligibility?.reason && (
              <div className="flex flex-col gap-1">
                <span className="text-[12.5px] text-[var(--ink-subtle)]">Eligibility reasoning</span>
                <p className="text-[14px] text-[var(--ink-muted)] leading-relaxed">
                  {inspectedJob.displayEligibility.reason}
                </p>
              </div>
            )}

            <div className="flex flex-wrap items-center gap-4">
              <a
                href={inspectedJob.apply_url || inspectedJob.source_url}
                target="_blank"
                rel="noopener noreferrer"
                className="h-9 px-5 rounded-full bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] inline-flex items-center text-[13.5px] font-semibold"
              >
                Open employer listing
              </a>
              <span className="font-mono text-[12.5px] text-[var(--ink-subtle)] break-all">
                {inspectedJob.id}
              </span>
            </div>

            <div className="flex flex-col gap-2">
              <h3 className="text-[15px] font-semibold text-[var(--ink)]">Description</h3>
              <p className="text-[14px] text-[var(--ink-muted)] leading-relaxed whitespace-pre-wrap">
                {inspectedJob.description || 'No description available.'}
              </p>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
