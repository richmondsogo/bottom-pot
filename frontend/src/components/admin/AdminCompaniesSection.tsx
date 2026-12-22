import React, { type RefObject } from 'react';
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
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '../ui/table';
import { Tabs, TabsList, TabsTrigger } from '../ui/tabs';
import type { CompanyRow, JobStatusTab } from './adminTypes';

const COMPANY_SORT_LABELS: Record<'jobs' | 'name' | 'remote' | 'blocked', string> = {
  jobs: 'Sort: Most jobs',
  name: 'Sort: Name A–Z',
  remote: 'Sort: Highest remote',
  blocked: 'Sort: Blocked first',
};

interface AdminCompaniesSectionProps {
  companiesCount: number;
  visibleCompanies: CompanyRow[];
  pagedCompanies: CompanyRow[];
  companyFilter: 'all' | 'active' | 'blocked';
  setCompanyFilter: (val: 'all' | 'active' | 'blocked') => void;
  companyQuery: string;
  setCompanyQuery: (val: string) => void;
  companyProvider: string;
  setCompanyProvider: (val: string) => void;
  companyProviders: string[];
  companySort: 'jobs' | 'name' | 'remote' | 'blocked';
  setCompanySort: (val: 'jobs' | 'name' | 'remote' | 'blocked') => void;
  safeCompanyPage: number;
  companyTotalPages: number;
  companyPageSize: number;
  setCompanyPage: (page: number) => void;
  busyKey: string | null;
  searchInputRef: RefObject<HTMLInputElement | null>;
  onRunAction: (label: string, path: string) => Promise<void>;
  onToggleCompanyBlock: (slug: string, blocked: boolean) => Promise<void>;
  onOpenJobsFor: (opts: { provider?: string; company?: string; status?: JobStatusTab; q?: string }) => void;
}

export const AdminCompaniesSection: React.FC<AdminCompaniesSectionProps> = ({
  companiesCount,
  visibleCompanies,
  pagedCompanies,
  companyFilter,
  setCompanyFilter,
  companyQuery,
  setCompanyQuery,
  companyProvider,
  setCompanyProvider,
  companyProviders,
  companySort,
  setCompanySort,
  safeCompanyPage,
  companyTotalPages,
  companyPageSize,
  setCompanyPage,
  busyKey,
  searchInputRef,
  onRunAction,
  onToggleCompanyBlock,
  onOpenJobsFor,
}) => (
  <div className="flex flex-col gap-10">
    <header className="flex flex-wrap items-center justify-between gap-4">
      <div className="flex items-baseline gap-3">
        <h1 className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)]">
          Employer directory
        </h1>
        <span className="text-[14px] tabular-nums text-[var(--ink-muted)]">
          {companiesCount.toLocaleString()}
        </span>
      </div>
      <Button
        type="button"
        size="lg"
        disabled={busyKey !== null}
        onClick={() => void onRunAction('Sync companies from jobs', '/api/admin/actions/sync-companies')}
        className="rounded-full px-5 bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] font-semibold cursor-pointer"
      >
        {busyKey === '/api/admin/actions/sync-companies' ? 'Syncing…' : 'Sync from jobs'}
      </Button>
    </header>

    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <Tabs
          value={companyFilter}
          onValueChange={(val) => {
            setCompanyFilter(val as 'all' | 'active' | 'blocked');
            setCompanyPage(0);
          }}
        >
          <TabsList variant="line" aria-label="Filter companies" className="gap-5 p-0">
            {(['all', 'active', 'blocked'] as const).map((tab) => (
              <TabsTrigger key={tab} value={tab} className="px-0.5 capitalize cursor-pointer">
                {tab}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        <div className="flex flex-wrap items-center gap-2.5">
          <Input
            ref={searchInputRef}
            type="search"
            value={companyQuery}
            onChange={(e) => {
              setCompanyQuery(e.target.value);
              setCompanyPage(0);
            }}
            placeholder="Search company, domain, -exclude"
            aria-label="Filter companies"
            className="h-9 max-md:h-11 w-60"
          />
          <Select
            value={companyProvider || 'all'}
            onValueChange={(val) => {
              setCompanyProvider(val === 'all' || !val ? '' : val);
              setCompanyPage(0);
            }}
          >
            <SelectTrigger aria-label="Filter companies by source" className="h-9 max-md:h-11">
              <SelectValue>{companyProvider || 'All sources'}</SelectValue>
            </SelectTrigger>
            <SelectContent align="start">
              <SelectItem value="all">All sources</SelectItem>
              {companyProviders.map((prov) => (
                <SelectItem key={prov} value={prov}>
                  {prov}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select
            value={companySort}
            onValueChange={(val) => {
              if (val) {
                setCompanySort(val as 'jobs' | 'name' | 'remote' | 'blocked');
                setCompanyPage(0);
              }
            }}
          >
            <SelectTrigger aria-label="Sort companies" className="h-9 max-md:h-11">
              <SelectValue>{COMPANY_SORT_LABELS[companySort]}</SelectValue>
            </SelectTrigger>
            <SelectContent align="start">
              <SelectItem value="jobs">Sort: Most jobs</SelectItem>
              <SelectItem value="name">Sort: Name A–Z</SelectItem>
              <SelectItem value="remote">Sort: Highest remote</SelectItem>
              <SelectItem value="blocked">Sort: Blocked first</SelectItem>
            </SelectContent>
          </Select>
        </div>
      </div>

      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead>Company</TableHead>
            <TableHead>Source</TableHead>
            <TableHead>Jobs</TableHead>
            <TableHead>Remote</TableHead>
            <TableHead>Status</TableHead>
            <TableHead className="text-right">Action</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {pagedCompanies.length === 0 ? (
            <TableRow className="hover:bg-transparent">
              <TableCell colSpan={6} className="py-12 text-[14.5px] text-[var(--ink-muted)]">
                No employers match this filter.
              </TableCell>
            </TableRow>
          ) : (
            pagedCompanies.map((c) => (
              <TableRow
                key={c.slug}
                onClick={() => onOpenJobsFor({ company: c.canonical_name, status: 'all' })}
                className="group cursor-pointer"
              >
                <TableCell>
                  <div className="text-[14.5px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                    {c.canonical_name}
                  </div>
                  <div className="text-[12.5px] text-[var(--ink-subtle)] mt-0.5">
                    {c.domain || c.slug}
                  </div>
                </TableCell>
                <TableCell className="text-[13.5px] text-[var(--ink-muted)]">
                  {c.ats_provider ? (
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        onOpenJobsFor({ provider: c.ats_provider ?? '', status: 'active' });
                      }}
                      className="hover:text-[var(--ink)] hover:underline underline-offset-4 cursor-pointer"
                    >
                      {c.ats_provider}
                    </button>
                  ) : (
                    '—'
                  )}
                </TableCell>
                <TableCell className="text-[14px] tabular-nums text-[var(--ink)]">
                  {c.active_job_count.toLocaleString()}
                </TableCell>
                <TableCell className="text-[14px] tabular-nums text-[var(--ink-muted)]">
                  {Math.round((c.remote_rate || 0) * 100)}%
                </TableCell>
                <TableCell
                  className={`text-[13.5px] font-medium ${
                    c.is_blocked ? 'text-destructive' : 'text-[var(--neon-text)]'
                  }`}
                >
                  {c.is_blocked ? 'Blocked (410)' : 'Active'}
                </TableCell>
                <TableCell className="text-right space-x-1" onClick={(e) => e.stopPropagation()}>
                  <Button
                    type="button"
                    variant="ghost"
                    size="xs"
                    onClick={() => onOpenJobsFor({ company: c.canonical_name, status: 'all' })}
                    className="text-[var(--ink)] hover:text-[var(--neon-text)] cursor-pointer"
                  >
                    View jobs
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="xs"
                    disabled={busyKey === `co:${c.slug}`}
                    onClick={() => void onToggleCompanyBlock(c.slug, !c.is_blocked)}
                    className="text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer"
                  >
                    {c.is_blocked ? 'Restore' : 'Block (410)'}
                  </Button>
                </TableCell>
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>

      {visibleCompanies.length > companyPageSize && (
        <div className="pt-4 flex items-center justify-between text-[13.5px] text-[var(--ink-muted)]">
          <span className="tabular-nums">
            {safeCompanyPage * companyPageSize + 1}–
            {Math.min(visibleCompanies.length, (safeCompanyPage + 1) * companyPageSize)} of{' '}
            {visibleCompanies.length.toLocaleString()}
          </span>
          <div className="flex items-center gap-2.5">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={safeCompanyPage <= 0}
              onClick={() => setCompanyPage(Math.max(0, safeCompanyPage - 1))}
              className="cursor-pointer"
            >
              Previous
            </Button>
            <span className="text-[13px] tabular-nums text-[var(--ink-subtle)] px-1">
              {safeCompanyPage + 1} / {companyTotalPages}
            </span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={safeCompanyPage + 1 >= companyTotalPages}
              onClick={() => setCompanyPage(safeCompanyPage + 1)}
              className="cursor-pointer"
            >
              Next
            </Button>
          </div>
        </div>
      )}
    </div>
  </div>
);
