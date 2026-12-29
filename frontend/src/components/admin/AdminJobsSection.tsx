import React, { useMemo, useState } from 'react';
import { X } from 'lucide-react';
import { toast } from 'sonner';
import { apiUrl } from '../../lib/apiBase';
import { formatWorkModelLabel, toSafeExternalUrl } from '../../lib/normalize';
import { Button } from '../ui/button';
import { Checkbox } from '../ui/checkbox';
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
import {
  type AdminJobDetail,
  type AdminJobRow,
  type JobCategoryFilter,
  type JobEnrichmentFilter,
  type JobHygieneFilter,
  type JobSortKey,
  type JobStatusTab,
  type JobWorkModelFilter,
} from './adminTypes';
import { PaginationBar } from './AdminPaginationBar';

const ALL_JOB_SOURCES = [
  'greenhouse',
  'lever',
  'ashby',
  'workable',
  'smartrecruiters',
  'teamtailor',
  'recruitee',
  'personio',
  'pinpointhq',
  'myjobmag',
  'hotnigerianjobs',
  'jobberman',
  'simplify',
  'stapply',
];


const WORK_MODEL_LABELS: Record<string, string> = {
  all: 'All work models',
  remote: 'Remote',
  hybrid: 'Hybrid',
  onsite: 'On-site',
  unstated: 'Unstated',
};

const ENRICHMENT_LABELS: Record<string, string> = {
  all: 'All pipeline states',
  published: 'Published',
  hydrated: 'Hydrated',
  in_batch: 'In batch',
  retryable: 'Retryable',
  dead_letter: 'Dead letter',
  untracked: 'Untracked',
};

const JOB_SORT_LABELS: Record<JobSortKey, string> = {
  checked: 'Sort: Recently checked',
  posted: 'Sort: Recently posted',
  company: 'Sort: Company A–Z',
  title: 'Sort: Title A–Z',
};

const CATEGORY_FILTER_LABELS: Record<string, string> = {
  all: 'All categories',
  engineering: 'Engineering',
  data_ai: 'Data & AI',
  design: 'Design',
  product: 'Product',
  operations: 'Operations',
  marketing_sales: 'Marketing & Sales',
  finance: 'Finance',
  other: 'Other',
};

const HYGIENE_FILTER_LABELS: Record<string, string> = {
  all: 'All hygiene states',
  hollow: 'Hollow shells (<120 chars)',
  leaked: 'Leaked nav chrome',
  unknown: 'Unverified / check listing',
  eligible: 'Eligible',
  restricted: 'Restricted',
};


interface AdminJobsSectionProps {
  jobs: AdminJobRow[];
  totalCount?: number;
  jobQuery: string;
  jobCompany?: string;
  jobProvider?: string;
  jobWorkModel?: JobWorkModelFilter;
  jobEnrichment?: JobEnrichmentFilter;
  jobCategory?: JobCategoryFilter;
  jobHygiene?: JobHygieneFilter;
  jobSort?: JobSortKey;
  jobStatus: JobStatusTab;
  jobOffset?: number;
  jobLimit?: number;
  busyKey: string | null;
  searchInputRef?: React.RefObject<HTMLInputElement | null>;
  onChangeQuery: (q: string) => void;
  onChangeStatus: (s: JobStatusTab) => void;
  onChangeCompany?: (company: string) => void;
  onChangeProvider?: (provider: string) => void;
  onChangeWorkModel?: (wm: JobWorkModelFilter) => void;
  onChangeEnrichment?: (state: JobEnrichmentFilter) => void;
  onChangeCategory?: (cat: JobCategoryFilter) => void;
  onChangeHygiene?: (hyg: JobHygieneFilter) => void;
  onChangeSort?: (sort: JobSortKey) => void;
  onChangeOffset?: (offset: number) => void;
  onChangeLimit?: (limit: number) => void;
  onSearch: () => void;
  onFilterCompany?: (company: string) => void;
  onFilterProvider?: (provider: string) => void;
  onClearFilters?: () => void;
  onSetJobStatus: (jobId: string, status: 'active' | 'closed' | 'flagged_review') => void;
  onRequeueJob: (jobId: string) => void;
  onBatchAction?: (jobIds: string[], action: 'hide' | 'restore' | 'requeue') => Promise<void>;
}

export const AdminJobsSection: React.FC<AdminJobsSectionProps> = ({
  jobs,
  totalCount,
  jobQuery,
  jobCompany = '',
  jobProvider = '',
  jobWorkModel = '',
  jobEnrichment = '',
  jobCategory = '',
  jobHygiene = '',
  jobSort = 'checked',
  jobStatus,
  jobOffset = 0,
  jobLimit = 100,
  busyKey,
  searchInputRef,
  onChangeQuery,
  onChangeStatus,
  onChangeCompany,
  onChangeProvider,
  onChangeWorkModel,
  onChangeEnrichment,
  onChangeCategory,
  onChangeHygiene,
  onChangeSort,
  onChangeOffset,
  onChangeLimit,
  onSearch,
  onFilterCompany,
  onFilterProvider,
  onClearFilters,
  onSetJobStatus,
  onRequeueJob,
  onBatchAction,
}) => {
  const [inspectDetail, setInspectDetail] = useState<AdminJobDetail | null>(null);
  const [inspectLoading, setInspectLoading] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());

  const visibleIdSet = useMemo(() => new Set(jobs.map((j) => j.job_id)), [jobs]);
  const activeSelectedIds = useMemo(
    () => Array.from(selectedIds).filter((id) => visibleIdSet.has(id)),
    [selectedIds, visibleIdSet]
  );
  const allOnPageSelected = jobs.length > 0 && activeSelectedIds.length === jobs.length;

  const toggleRowSelection = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const toggleSelectAll = () => {
    if (allOnPageSelected) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(jobs.map((j) => j.job_id)));
    }
  };

  const runBatch = async (action: 'hide' | 'restore' | 'requeue') => {
    if (!onBatchAction || activeSelectedIds.length === 0) return;
    await onBatchAction(activeSelectedIds, action);
    setSelectedIds(new Set());
  };

  const openInspector = async (jobId: string) => {
    setInspectLoading(true);
    try {
      const res = await fetch(apiUrl(`/api/admin/jobs/${encodeURIComponent(jobId)}/detail`), {
        credentials: 'include',
      });
      if (res.ok) {
        setInspectDetail((await res.json()) as AdminJobDetail);
      }
    } finally {
      setInspectLoading(false);
    }
  };

  const resolvedTotal = totalCount ?? jobs.length;
  const activeChips: Array<{ label: string; onRemove: () => void }> = [];
  if (jobCompany) {
    activeChips.push({
      label: `Company: ${jobCompany}`,
      onRemove: () => onChangeCompany?.(''),
    });
  }
  if (jobProvider) {
    activeChips.push({
      label: `Source: ${jobProvider}`,
      onRemove: () => onChangeProvider?.(''),
    });
  }
  if (jobWorkModel) {
    activeChips.push({
      label: `Model: ${jobWorkModel}`,
      onRemove: () => onChangeWorkModel?.(''),
    });
  }
  if (jobEnrichment) {
    activeChips.push({
      label: `Pipeline: ${jobEnrichment}`,
      onRemove: () => onChangeEnrichment?.(''),
    });
  }
  if (jobCategory) {
    activeChips.push({
      label: `Category: ${CATEGORY_FILTER_LABELS[jobCategory] || jobCategory}`,
      onRemove: () => onChangeCategory?.(''),
    });
  }
  if (jobHygiene) {
    activeChips.push({
      label: `Hygiene: ${HYGIENE_FILTER_LABELS[jobHygiene] || jobHygiene}`,
      onRemove: () => onChangeHygiene?.(''),
    });
  }
  if (jobQuery.trim()) {
    activeChips.push({
      label: `Query: "${jobQuery.trim()}"`,
      onRemove: () => onChangeQuery(''),
    });
  }

  return (
    <div className="flex flex-col gap-10">
      <header className="flex flex-wrap items-baseline justify-between gap-4">
        <h1 className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)]">
          Jobs Inspector
        </h1>
        <span className="text-[14px] tabular-nums text-[var(--ink-muted)]">
          {resolvedTotal.toLocaleString()} listings
        </span>
      </header>

      <div className="flex flex-col gap-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <Tabs value={jobStatus} onValueChange={(val) => onChangeStatus(val as JobStatusTab)}>
            <TabsList variant="line" aria-label="Filter jobs by status" className="gap-5 p-0">
              <TabsTrigger value="all" className="px-0.5 cursor-pointer">
                All
              </TabsTrigger>
              <TabsTrigger value="active" className="px-0.5 cursor-pointer">
                Active
              </TabsTrigger>
              <TabsTrigger value="flagged_review" className="px-0.5 cursor-pointer">
                Flagged
              </TabsTrigger>
              <TabsTrigger value="closed" className="px-0.5 cursor-pointer">
                Closed
              </TabsTrigger>
            </TabsList>
          </Tabs>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              onSearch();
            }}
            className="flex flex-wrap items-center gap-2.5"
          >
            <Input
              ref={searchInputRef}
              type="search"
              value={jobQuery}
              onChange={(e) => onChangeQuery(e.target.value)}
              placeholder="Search title, location, -exclude"
              aria-label="Search jobs"
              className="h-9 max-md:h-11 w-64"
            />
            {onChangeProvider && (
              <Select
                value={jobProvider || 'all'}
                onValueChange={(val) => onChangeProvider(val === 'all' || !val ? '' : val)}
              >
                <SelectTrigger aria-label="Filter jobs by source" className="h-9 max-md:h-11">
                  <SelectValue>{jobProvider || 'All sources'}</SelectValue>
                </SelectTrigger>
                <SelectContent align="start">
                  <SelectItem value="all">All sources</SelectItem>
                  {ALL_JOB_SOURCES.map((src) => (
                    <SelectItem key={src} value={src}>
                      {src}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
            {onChangeWorkModel && (
              <Select
                value={jobWorkModel || 'all'}
                onValueChange={(val) =>
                  onChangeWorkModel((val === 'all' || !val ? '' : val) as JobWorkModelFilter)
                }
              >
                <SelectTrigger aria-label="Filter jobs by work model" className="h-9 max-md:h-11">
                  <SelectValue>{WORK_MODEL_LABELS[jobWorkModel || 'all']}</SelectValue>
                </SelectTrigger>
                <SelectContent align="start">
                  <SelectItem value="all">All work models</SelectItem>
                  <SelectItem value="remote">Remote</SelectItem>
                  <SelectItem value="hybrid">Hybrid</SelectItem>
                  <SelectItem value="onsite">On-site</SelectItem>
                  <SelectItem value="unstated">Unstated</SelectItem>
                </SelectContent>
              </Select>
            )}
            {onChangeEnrichment && (
              <Select
                value={jobEnrichment || 'all'}
                onValueChange={(val) =>
                  onChangeEnrichment((val === 'all' || !val ? '' : val) as JobEnrichmentFilter)
                }
              >
                <SelectTrigger aria-label="Filter jobs by pipeline state" className="h-9 max-md:h-11">
                  <SelectValue>{ENRICHMENT_LABELS[jobEnrichment || 'all']}</SelectValue>
                </SelectTrigger>
                <SelectContent align="start">
                  <SelectItem value="all">All pipeline states</SelectItem>
                  <SelectItem value="published">Published</SelectItem>
                  <SelectItem value="hydrated">Hydrated</SelectItem>
                  <SelectItem value="in_batch">In batch</SelectItem>
                  <SelectItem value="retryable">Retryable</SelectItem>
                  <SelectItem value="dead_letter">Dead letter</SelectItem>
                  <SelectItem value="untracked">Untracked</SelectItem>
                </SelectContent>
              </Select>
            )}
            {onChangeCategory && (
              <Select
                value={jobCategory || 'all'}
                onValueChange={(val) =>
                  onChangeCategory((val === 'all' || !val ? '' : val) as JobCategoryFilter)
                }
              >
                <SelectTrigger aria-label="Filter jobs by category" className="h-9 max-md:h-11">
                  <SelectValue>{CATEGORY_FILTER_LABELS[jobCategory || 'all']}</SelectValue>
                </SelectTrigger>
                <SelectContent align="start">
                  <SelectItem value="all">All categories</SelectItem>
                  <SelectItem value="engineering">Engineering</SelectItem>
                  <SelectItem value="data_ai">Data &amp; AI</SelectItem>
                  <SelectItem value="design">Design</SelectItem>
                  <SelectItem value="product">Product</SelectItem>
                  <SelectItem value="operations">Operations</SelectItem>
                  <SelectItem value="marketing_sales">Marketing &amp; Sales</SelectItem>
                  <SelectItem value="finance">Finance</SelectItem>
                  <SelectItem value="other">Other</SelectItem>
                </SelectContent>
              </Select>
            )}
            {onChangeHygiene && (
              <Select
                value={jobHygiene || 'all'}
                onValueChange={(val) =>
                  onChangeHygiene((val === 'all' || !val ? '' : val) as JobHygieneFilter)
                }
              >
                <SelectTrigger aria-label="Filter jobs by hygiene or eligibility" className="h-9 max-md:h-11">
                  <SelectValue>{HYGIENE_FILTER_LABELS[jobHygiene || 'all']}</SelectValue>
                </SelectTrigger>
                <SelectContent align="start">
                  <SelectItem value="all">All hygiene states</SelectItem>
                  <SelectItem value="hollow">Hollow shells (&lt;120 chars)</SelectItem>
                  <SelectItem value="leaked">Leaked nav chrome</SelectItem>
                  <SelectItem value="unknown">Unverified / check listing</SelectItem>
                  <SelectItem value="eligible">Eligible</SelectItem>
                  <SelectItem value="restricted">Restricted</SelectItem>
                </SelectContent>
              </Select>
            )}
            {onChangeSort && (
              <Select
                value={jobSort}
                onValueChange={(val) => {
                  if (val) onChangeSort(val as JobSortKey);
                }}
              >
                <SelectTrigger aria-label="Sort jobs" className="h-9 max-md:h-11">
                  <SelectValue>{JOB_SORT_LABELS[jobSort]}</SelectValue>
                </SelectTrigger>
                <SelectContent align="start">
                  <SelectItem value="checked">Sort: Recently checked</SelectItem>
                  <SelectItem value="posted">Sort: Recently posted</SelectItem>
                  <SelectItem value="company">Sort: Company A–Z</SelectItem>
                  <SelectItem value="title">Sort: Title A–Z</SelectItem>
                </SelectContent>
              </Select>
            )}
          </form>
        </div>

        {activeChips.length > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-3 text-[13px] text-[var(--ink-muted)]">
            <div className="flex flex-wrap items-center gap-2">
              {activeChips.map((chip) => (
                <button
                  key={chip.label}
                  type="button"
                  onClick={chip.onRemove}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-[var(--surface-subtle)] hover:bg-[var(--surface-hover)] text-[var(--ink)] cursor-pointer transition-colors"
                >
                  <span>{chip.label}</span>
                  <X className="size-3 text-[var(--ink-subtle)]" aria-hidden="true" />
                </button>
              ))}
            </div>
            {onClearFilters && (
              <Button type="button" variant="ghost" size="sm" onClick={onClearFilters} className="cursor-pointer">
                Clear filters
              </Button>
            )}
          </div>
        )}

        {activeSelectedIds.length > 0 && onBatchAction && (
          <div className="px-4 py-2.5 rounded-lg bg-[var(--surface-subtle)] flex flex-wrap items-center justify-between gap-4 text-[13.5px]">
            <span className="font-medium text-[var(--ink)] tabular-nums">
              {activeSelectedIds.length} selected
            </span>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={busyKey === 'jobs:batch'}
                onClick={() => void runBatch('requeue')}
                className="cursor-pointer"
              >
                Re-queue
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={busyKey === 'jobs:batch'}
                onClick={() => void runBatch('hide')}
                className="cursor-pointer"
              >
                Hide
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={busyKey === 'jobs:batch'}
                onClick={() => void runBatch('restore')}
                className="cursor-pointer"
              >
                Restore
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => setSelectedIds(new Set())}
                className="cursor-pointer"
              >
                Cancel
              </Button>
            </div>
          </div>
        )}

        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              {onBatchAction && (
                <TableHead className="w-8">
                  <Checkbox
                    aria-label="Select all jobs on this page"
                    checked={allOnPageSelected}
                    onCheckedChange={() => toggleSelectAll()}
                    className="cursor-pointer"
                  />
                </TableHead>
              )}
              <TableHead>Role</TableHead>
              <TableHead>Source</TableHead>
              <TableHead>Model</TableHead>
              <TableHead>Eligibility</TableHead>
              <TableHead>Status</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {jobs.length === 0 ? (
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={onBatchAction ? 7 : 6} className="py-12 text-[14.5px] text-[var(--ink-muted)]">
                  No jobs match these filters.
                </TableCell>
              </TableRow>
            ) : (
              jobs.map((j) => {
                const checked = selectedIds.has(j.job_id);
                return (
                  <TableRow
                    key={j.job_id}
                    data-state={checked ? 'selected' : undefined}
                    onClick={() => void openInspector(j.job_id)}
                    className="group cursor-pointer"
                  >
                    {onBatchAction && (
                      <TableCell onClick={(e) => e.stopPropagation()}>
                        <Checkbox
                          aria-label={`Select ${j.title}`}
                          checked={checked}
                          onCheckedChange={() => toggleRowSelection(j.job_id)}
                          className="cursor-pointer"
                        />
                      </TableCell>
                    )}
                    <TableCell className="max-w-[340px]">
                      <div className="text-[14.5px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors truncate">
                        {j.title}
                      </div>
                      <div className="text-[13px] text-[var(--ink-muted)] truncate mt-0.5">
                        {onFilterCompany ? (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              onFilterCompany(j.company);
                            }}
                            className="hover:text-[var(--ink)] hover:underline underline-offset-4 cursor-pointer"
                          >
                            {j.company}
                          </button>
                        ) : (
                          j.company
                        )}
                        {j.location ? ` · ${j.location}` : ''}
                        {j.category ? ` · ${CATEGORY_FILTER_LABELS[j.category] ?? j.category.replace(/_/g, ' ')}` : ''}
                        {typeof j.desc_len === 'number' ? ` · ${j.desc_len}c` : ''}
                      </div>
                    </TableCell>
                    <TableCell className="text-[13.5px] text-[var(--ink-muted)]">
                      {onFilterProvider ? (
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            onFilterProvider(j.provider);
                          }}
                          className="hover:text-[var(--ink)] hover:underline underline-offset-4 cursor-pointer"
                        >
                          {j.provider}
                        </button>
                      ) : (
                        j.provider
                      )}
                    </TableCell>
                    <TableCell className="text-[13.5px] text-[var(--ink-muted)]">
                      {formatWorkModelLabel(j.work_model) ?? 'Unstated'}
                    </TableCell>
                    <TableCell className="text-[13.5px] text-[var(--ink-muted)]">
                      {j.eligibility}
                      {j.llm_checked ? ' · AI' : ''}
                    </TableCell>
                    <TableCell
                      className={`text-[13.5px] font-medium capitalize ${
                        j.status === 'active'
                          ? 'text-[var(--neon-text)]'
                          : j.status === 'flagged_review'
                            ? 'text-destructive'
                            : 'text-[var(--ink-subtle)]'
                      }`}
                    >
                      {j.status.replace('_', ' ')}
                    </TableCell>
                    <TableCell
                      className="text-right space-x-1"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <Button
                        type="button"
                        variant="ghost"
                        size="xs"
                        disabled={busyKey === `job:${j.job_id}`}
                        onClick={() => onRequeueJob(j.job_id)}
                        className="text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer"
                      >
                        Re-queue
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="xs"
                        disabled={busyKey === `job:${j.job_id}`}
                        onClick={() => onSetJobStatus(j.job_id, j.status === 'active' ? 'closed' : 'active')}
                        className="text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer"
                      >
                        {j.status === 'active' ? 'Hide' : 'Restore'}
                      </Button>
                    </TableCell>
                  </TableRow>
                );
              })
            )}
          </TableBody>
        </Table>

        {onChangeOffset && (
          <PaginationBar
            total={resolvedTotal}
            offset={jobOffset}
            limit={jobLimit}
            shownCount={jobs.length}
            onChangeOffset={onChangeOffset}
            onChangeLimit={onChangeLimit}
          />
        )}
      </div>

      {/* Product Sheet Drawer */}
      <Sheet
        open={Boolean(inspectDetail || inspectLoading)}
        onOpenChange={(open) => {
          if (!open) setInspectDetail(null);
        }}
      >
        <SheetContent
          side="right"
          className="w-full sm:max-w-[580px] p-7 sm:p-9 overflow-y-auto flex flex-col gap-6 bg-[var(--surface)] border-l border-[var(--border)]"
        >
          <SheetHeader className="p-0 pr-8">
            <SheetTitle className="text-[20px] font-semibold tracking-[-0.02em] leading-snug text-[var(--ink)]">
              {inspectLoading ? 'Loading listing…' : inspectDetail?.title}
            </SheetTitle>
            {inspectDetail && (
              <SheetDescription className="text-[13.5px] text-[var(--ink-muted)] mt-1 break-all">
                {onFilterCompany ? (
                  <button
                    type="button"
                    onClick={() => {
                      const co = inspectDetail.company;
                      setInspectDetail(null);
                      onFilterCompany(co);
                    }}
                    className="font-medium text-[var(--ink)] hover:text-[var(--neon-text)] hover:underline underline-offset-4 cursor-pointer"
                  >
                    {inspectDetail.company}
                  </button>
                ) : (
                  inspectDetail.company
                )}{' '}
                · {inspectDetail.job_id}
              </SheetDescription>
            )}
          </SheetHeader>

          {inspectDetail && (
            <>
              <div className="flex flex-wrap items-center gap-2.5">
                <Button
                  type="button"
                  size="sm"
                  onClick={() => onRequeueJob(inspectDetail.job_id)}
                  className="pressable rounded-md px-4 bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] font-semibold cursor-pointer"
                >
                  Re-queue for Gemini
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() =>
                    onSetJobStatus(
                      inspectDetail.job_id,
                      inspectDetail.status === 'active' ? 'closed' : 'active'
                    )
                  }
                  className="pressable rounded-md px-4 cursor-pointer"
                >
                  {inspectDetail.status === 'active' ? 'Hide listing' : 'Restore listing'}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    if (navigator.clipboard) {
                      navigator.clipboard.writeText(inspectDetail.job_id).catch(() => {});
                    }
                    toast.success('Copied job ID');
                  }}
                  className="cursor-pointer"
                >
                  Copy ID
                </Button>
              </div>

              <div className="grid grid-cols-2 gap-y-4 gap-x-6 text-[14px]">
                <div>
                  <div className="text-[12.5px] text-[var(--ink-subtle)]">Provider</div>
                  <div className="font-medium text-[var(--ink)] mt-0.5">{inspectDetail.provider}</div>
                </div>
                <div>
                  <div className="text-[12.5px] text-[var(--ink-subtle)]">Status</div>
                  <div className="font-medium capitalize text-[var(--ink)] mt-0.5">
                    {inspectDetail.status}
                  </div>
                </div>
                <div>
                  <div className="text-[12.5px] text-[var(--ink-subtle)]">Work model</div>
                  <div className="font-medium text-[var(--ink)] mt-0.5">
                    {inspectDetail.work_model || 'Not stated'}
                  </div>
                </div>
                <div>
                  <div className="text-[12.5px] text-[var(--ink-subtle)]">Salary</div>
                  <div className="font-medium tabular-nums text-[var(--ink)] mt-0.5">
                    {inspectDetail.salary || 'Not stated'}
                  </div>
                </div>
              </div>

              {(() => {
                const safeSourceUrl = toSafeExternalUrl(inspectDetail.source_url);
                if (!safeSourceUrl) return null;
                return (
                  <a
                    href={safeSourceUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-[13.5px] font-medium text-[var(--neon-text)] underline underline-offset-4 break-all"
                  >
                    {safeSourceUrl}
                  </a>
                );
              })()}

              <div className="flex flex-col gap-2">
                <h3 className="text-[15px] font-semibold text-[var(--ink)]">Description preview</h3>
                <p className="text-[14px] text-[var(--ink-muted)] leading-relaxed whitespace-pre-wrap">
                  {inspectDetail.description_preview || 'No description stored.'}
                </p>
              </div>

              <div className="flex flex-col gap-2">
                <h3 className="text-[15px] font-semibold text-[var(--ink)]">Canonical JSON</h3>
                <pre className="p-4 rounded-lg bg-[var(--bg)] text-[12.5px] font-mono text-[var(--ink-muted)] overflow-x-auto leading-relaxed">
                  {JSON.stringify(inspectDetail.canonical, null, 2)}
                </pre>
              </div>
            </>
          )}
        </SheetContent>
      </Sheet>
    </div>
  );
};
