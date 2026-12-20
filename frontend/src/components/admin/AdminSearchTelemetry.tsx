import React, { useState } from 'react';
import type {
  DoneMetrics,
  EligibilityFilterMode,
  JobListing,
  NormalizedJob,
  SearchParams,
} from '../../types';
import { LogoSymbol } from '../BottomPotLogo';
import { toSafeExternalUrl } from '../../lib/normalize';
import { TelemetryDeck } from '../TelemetryDeck';
import { Button } from '../ui/button';
import { Input } from '../ui/input';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '../ui/select';
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '../ui/sheet';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '../ui/table';
import { Tabs, TabsList, TabsTrigger } from '../ui/tabs';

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
  { code: 'any', label: 'Any country' },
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

const POST_AGE_LABELS: Record<string, string> = {
  '7': 'Past 7d',
  '14': 'Past 14d',
  '30': 'Past 30d',
  '90': 'Past 90d',
};

const REMOTE_LABELS: Record<string, string> = {
  all: 'All models',
  remote: 'Remote',
  hybrid: 'Hybrid',
  in_person: 'On-site',
  not_specified: 'Unstated',
};

const ELIG_LABELS: Record<string, string> = {
  all: 'All eligibility',
  eligible: 'Eligible',
  unknown: 'Unverified',
  restricted: 'Restricted',
};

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

  const countryLabel =
    COUNTRY_PRESETS.find((c) => c.code === (applicantCountry || 'any'))?.label ?? 'Any country';

  return (
    <div
      data-testid="admin-search-telemetry"
      className="min-h-screen w-full bg-[var(--bg)] text-[var(--ink)] font-sans flex flex-col"
    >
      {/* Single Minimal Top Bar */}
      <header className="h-[68px] w-full border-b border-[var(--border)] px-6 sm:px-10 flex items-center justify-between gap-4 shrink-0">
        <div className="flex items-center gap-3 min-w-0">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onBackToDashboard}
            className="-ml-2 text-[var(--ink-muted)] hover:text-[var(--ink)]"
          >
            &larr; Operations
          </Button>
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

        <div className="flex items-center gap-4 shrink-0">
          {metrics && !isStreaming && (
            <span className="hidden sm:inline text-[13.5px] tabular-nums text-[var(--ink-muted)]">
              {rawResults.length.toLocaleString()} {rawResults.length === 1 ? 'listing' : 'listings'}
              {durationSec ? ` · ${durationSec}` : ''}
              {metrics.cached ? ' · Cached' : ''}
            </span>
          )}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onLogout}
            className="text-[var(--ink-muted)] hover:text-[var(--ink)]"
          >
            Sign out
          </Button>
        </div>
      </header>

      {/* Main Open Canvas */}
      <main className="flex-1 w-full px-6 sm:px-10 py-10 sm:py-12 pb-24">
        <div className="max-w-[1080px] mx-auto flex flex-col gap-10">
          <h1 className="text-[28px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)]">
            Search &amp; telemetry
          </h1>

          {/* Single Search Strip using Bottom Pot Primitives */}
          <form
            onSubmit={onSubmit}
            className="flex flex-wrap items-center gap-2.5"
            aria-label="Admin search query"
          >
            <Input
              type="text"
              value={searchParams.keywords}
              onChange={(e) => setSearchParams((p) => ({ ...p, keywords: e.target.value }))}
              placeholder="Role, skill, or company"
              aria-label="Search keywords"
              className="h-10 max-md:h-11 flex-1 min-w-[220px]"
            />
            <Input
              type="text"
              value={searchParams.location}
              onChange={(e) => setSearchParams((p) => ({ ...p, location: e.target.value }))}
              placeholder="Location"
              aria-label="Search location"
              className="h-10 max-md:h-11 w-full sm:w-44"
            />
            <Select
              value={applicantCountry || 'any'}
              onValueChange={(val) => onChangeApplicantCountry(val === 'any' || !val ? '' : val)}
            >
              <SelectTrigger
                aria-label="Test country eligibility"
                className="h-10 max-md:h-11 min-w-[156px]"
              >
                <SelectValue>{countryLabel}</SelectValue>
              </SelectTrigger>
              <SelectContent align="start">
                {COUNTRY_PRESETS.map((c) => (
                  <SelectItem key={c.code} value={c.code}>
                    {c.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Select
              value={POST_AGE_LABELS[searchParams.postAge] ? searchParams.postAge : '30'}
              onValueChange={(val) => {
                if (val) setSearchParams((p) => ({ ...p, postAge: val }));
              }}
            >
              <SelectTrigger aria-label="Posted window" className="h-10 max-md:h-11 min-w-[118px]">
                <SelectValue>{POST_AGE_LABELS[searchParams.postAge] ?? 'Past 30d'}</SelectValue>
              </SelectTrigger>
              <SelectContent align="start">
                <SelectItem value="7">Past 7d</SelectItem>
                <SelectItem value="14">Past 14d</SelectItem>
                <SelectItem value="30">Past 30d</SelectItem>
                <SelectItem value="90">Past 90d</SelectItem>
              </SelectContent>
            </Select>
            {isStreaming ? (
              <Button
                type="button"
                variant="outline"
                size="lg"
                onClick={onCancelSearch}
                className="rounded-full px-5 cursor-pointer"
              >
                Stop
              </Button>
            ) : (
              <Button
                type="submit"
                size="lg"
                className="rounded-full px-6 bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] font-semibold cursor-pointer"
              >
                Search
              </Button>
            )}
          </form>

          {isStreaming && (
            <div role="status" className="flex items-center gap-3 text-[14px] text-[var(--ink-muted)]">
              <span className="size-2 rounded-full bg-[var(--neon)] bp-live-dot shrink-0" aria-hidden="true" />
              <span>{loadingMessage || 'Searching tracked boards…'}</span>
            </div>
          )}

          {errorMessage && !isStreaming && (
            <div role="alert" className="text-[14px] text-destructive">
              {errorMessage}
            </div>
          )}

          {hasRun && (
            <div className="flex flex-col gap-6">
              <div className="flex flex-wrap items-center justify-between gap-4">
                <Tabs
                  value={activeTab}
                  onValueChange={(val) => setActiveTab(val as 'results' | 'telemetry')}
                >
                  <TabsList variant="line" aria-label="Search view" className="gap-5 p-0">
                    <TabsTrigger value="results" className="px-0.5 text-[14.5px] cursor-pointer">
                      <span>Results</span>
                      <span className="text-[13px] tabular-nums text-[var(--ink-subtle)]">
                        {filteredResults.length.toLocaleString()}
                      </span>
                    </TabsTrigger>
                    <TabsTrigger value="telemetry" className="px-0.5 text-[14.5px] cursor-pointer">
                      <span>Telemetry</span>
                      {durationSec && (
                        <span className="text-[13px] tabular-nums text-[var(--ink-subtle)]">
                          {durationSec}
                        </span>
                      )}
                    </TabsTrigger>
                  </TabsList>
                </Tabs>

                {activeTab === 'results' && rawResults.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2.5">
                    <Input
                      type="search"
                      value={tableSearch}
                      onChange={(e) => setTableSearch(e.target.value)}
                      placeholder="Filter results, -exclude"
                      aria-label="Filter returned results"
                      className="h-9 max-md:h-11 w-52"
                    />
                    {availableProviders.length > 0 && (
                      <Select
                        value={providerFilter || 'all'}
                        onValueChange={(val) => setProviderFilter(val === 'all' || !val ? '' : val)}
                      >
                        <SelectTrigger aria-label="Filter by source" className="h-9 max-md:h-11">
                          <SelectValue>{providerFilter || 'All sources'}</SelectValue>
                        </SelectTrigger>
                        <SelectContent align="start">
                          <SelectItem value="all">All sources</SelectItem>
                          {availableProviders.map((p) => (
                            <SelectItem key={p} value={p}>
                              {p}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    )}
                    <Select
                      value={remoteFilter || 'all'}
                      onValueChange={(val) => setRemoteFilter(val === 'all' || !val ? '' : val)}
                    >
                      <SelectTrigger aria-label="Filter by work model" className="h-9 max-md:h-11">
                        <SelectValue>{REMOTE_LABELS[remoteFilter || 'all']}</SelectValue>
                      </SelectTrigger>
                      <SelectContent align="start">
                        <SelectItem value="all">All models</SelectItem>
                        <SelectItem value="remote">Remote</SelectItem>
                        <SelectItem value="hybrid">Hybrid</SelectItem>
                        <SelectItem value="in_person">On-site</SelectItem>
                        <SelectItem value="not_specified">Unstated</SelectItem>
                      </SelectContent>
                    </Select>
                    {applicantCountry && (
                      <Select
                        value={eligibilityFilter || 'all'}
                        onValueChange={(val) =>
                          setEligibilityFilter(
                            (val === 'all' || !val ? '' : val) as EligibilityFilterMode
                          )
                        }
                      >
                        <SelectTrigger aria-label="Filter by eligibility" className="h-9 max-md:h-11">
                          <SelectValue>{ELIG_LABELS[eligibilityFilter || 'all']}</SelectValue>
                        </SelectTrigger>
                        <SelectContent align="start">
                          <SelectItem value="all">All eligibility</SelectItem>
                          <SelectItem value="eligible">Eligible</SelectItem>
                          <SelectItem value="unknown">Unverified</SelectItem>
                          <SelectItem value="restricted">Restricted</SelectItem>
                        </SelectContent>
                      </Select>
                    )}
                    {hasResultFilters && (
                      <Button type="button" variant="ghost" size="sm" onClick={onClearFilters}>
                        Reset
                      </Button>
                    )}
                  </div>
                )}
              </div>

              {activeTab === 'results' && (
                <Table>
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead>Role</TableHead>
                      <TableHead>Location</TableHead>
                      <TableHead>Model</TableHead>
                      <TableHead>Eligibility</TableHead>
                      <TableHead>Source</TableHead>
                      <TableHead className="text-right">Posted</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {filteredResults.length === 0 ? (
                      <TableRow className="hover:bg-transparent">
                        <TableCell colSpan={6} className="py-12 text-[14.5px] text-[var(--ink-muted)]">
                          {isStreaming
                            ? 'Streaming listings…'
                            : hasResultFilters
                              ? 'No listings match these filters.'
                              : 'No listings returned. Check Telemetry for drops.'}
                        </TableCell>
                      </TableRow>
                    ) : (
                      filteredResults.map((job) => {
                        const eligStatus = job.displayEligibility?.status;
                        const eligLabel =
                          job.displayEligibility?.statusLabel ||
                          job.eligibility?.classification ||
                          'Unverified';
                        return (
                          <TableRow
                            key={job.id}
                            onClick={() => setInspectedJob(job)}
                            className="group cursor-pointer"
                          >
                            <TableCell className="max-w-[340px]">
                              <div className="text-[14.5px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors truncate">
                                {job.displayTitle}
                              </div>
                              <div className="text-[13px] text-[var(--ink-muted)] truncate mt-0.5">
                                {job.displayCompany}
                              </div>
                            </TableCell>
                            <TableCell className="text-[13.5px] text-[var(--ink-muted)] max-w-[200px] truncate">
                              {job.displayLocation || '—'}
                            </TableCell>
                            <TableCell className="text-[13.5px] text-[var(--ink-muted)]">
                              {job.displayWorkModel || 'Unstated'}
                            </TableCell>
                            <TableCell
                              className={`text-[13.5px] font-medium ${
                                eligStatus === 'eligible'
                                  ? 'text-[var(--neon-text)]'
                                  : eligStatus === 'restricted'
                                    ? 'text-[var(--danger-text)]'
                                    : 'text-[var(--ink-muted)]'
                              }`}
                            >
                              {eligLabel}
                            </TableCell>
                            <TableCell className="text-[13.5px] text-[var(--ink-muted)]">
                              {job.provider}
                            </TableCell>
                            <TableCell className="text-right text-[13.5px] tabular-nums text-[var(--ink-subtle)]">
                              {job.relativePostedDate || job.displayPostedDate || '—'}
                            </TableCell>
                          </TableRow>
                        );
                      })
                    )}
                  </TableBody>
                </Table>
              )}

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
        </div>
      </main>

      {/* Product Sheet Drawer */}
      <Sheet open={Boolean(inspectedJob)} onOpenChange={(open) => !open && setInspectedJob(null)}>
        <SheetContent
          side="right"
          className="w-full sm:max-w-[560px] p-7 sm:p-9 overflow-y-auto flex flex-col gap-6 bg-[var(--surface)] border-l border-[var(--border)]"
        >
          {inspectedJob && (
            <>
              <SheetHeader className="p-0 pr-8">
                <SheetTitle className="text-[20px] font-semibold tracking-[-0.02em] leading-snug text-[var(--ink)]">
                  {inspectedJob.displayTitle}
                </SheetTitle>
                <SheetDescription className="text-[14px] text-[var(--ink-muted)] mt-1">
                  {inspectedJob.displayCompany}
                  {inspectedJob.displayLocation ? ` · ${inspectedJob.displayLocation}` : ''}
                </SheetDescription>
              </SheetHeader>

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
                  <div className="font-medium tabular-nums text-[var(--ink)] mt-0.5">
                    {inspectedJob.displaySalary || 'Not stated'}
                  </div>
                </div>
              </div>

              {inspectedJob.displayEligibility?.reason && (
                <div className="flex flex-col gap-1">
                  <span className="text-[12.5px] text-[var(--ink-subtle)]">Eligibility note</span>
                  <p className="text-[14px] text-[var(--ink-muted)] leading-relaxed">
                    {inspectedJob.displayEligibility.reason}
                  </p>
                </div>
              )}

              <div className="flex flex-wrap items-center gap-4">
                {(() => {
                  const safeEmployerUrl = toSafeExternalUrl(
                    inspectedJob.apply_url || inspectedJob.source_url,
                    { allowMailto: true }
                  );
                  if (!safeEmployerUrl) return null;
                  return (
                    <a
                      href={safeEmployerUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="h-9 px-5 rounded-full bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] inline-flex items-center text-[13.5px] font-semibold"
                    >
                      Open employer listing
                    </a>
                  );
                })()}
                <span className="text-[12.5px] text-[var(--ink-subtle)] break-all">
                  {inspectedJob.id}
                </span>
              </div>

              <div className="flex flex-col gap-2">
                <h3 className="text-[15px] font-semibold text-[var(--ink)]">Description</h3>
                <p className="text-[14px] text-[var(--ink-muted)] leading-relaxed whitespace-pre-wrap">
                  {inspectedJob.description || 'No description available.'}
                </p>
              </div>
            </>
          )}
        </SheetContent>
      </Sheet>
    </div>
  );
};
