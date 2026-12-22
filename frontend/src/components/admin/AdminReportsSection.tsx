import React from 'react';
import { Button } from '../ui/button';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '../ui/table';
import { Tabs, TabsList, TabsTrigger } from '../ui/tabs';
import type { JobStatusTab, ReportRow } from './adminTypes';

interface AdminReportsSectionProps {
  visibleReports: ReportRow[];
  reportFilter: 'all' | 'open' | 'confirmed' | 'dismissed';
  setReportFilter: (val: 'all' | 'open' | 'confirmed' | 'dismissed') => void;
  busyKey: string | null;
  onExportEval: () => Promise<void>;
  onResolveReport: (jobId: string, action: 'confirm' | 'dismiss') => Promise<void>;
  onOpenJobsFor: (opts: { q?: string; status?: JobStatusTab }) => void;
}

export const AdminReportsSection: React.FC<AdminReportsSectionProps> = ({
  visibleReports,
  reportFilter,
  setReportFilter,
  busyKey,
  onExportEval,
  onResolveReport,
  onOpenJobsFor,
}) => (
  <div className="flex flex-col gap-10">
    <header className="flex flex-wrap items-center justify-between gap-4">
      <h1 className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)]">
        User QA reports
      </h1>
      <Button
        type="button"
        variant="outline"
        size="lg"
        onClick={() => void onExportEval()}
        className="rounded-full px-5 cursor-pointer"
      >
        Export golden eval JSON
      </Button>
    </header>

    <div className="flex flex-col gap-5">
      <Tabs
        value={reportFilter}
        onValueChange={(val) =>
          setReportFilter(val as 'all' | 'open' | 'confirmed' | 'dismissed')
        }
      >
        <TabsList variant="line" aria-label="Filter QA reports" className="gap-5 p-0">
          {(['all', 'open', 'confirmed', 'dismissed'] as const).map((tab) => (
            <TabsTrigger key={tab} value={tab} className="px-0.5 capitalize cursor-pointer">
              {tab}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>

      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead>Listing</TableHead>
            <TableHead>Reports</TableHead>
            <TableHead>Reason</TableHead>
            <TableHead>Status</TableHead>
            <TableHead className="text-right">Decision</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {visibleReports.length === 0 ? (
            <TableRow className="hover:bg-transparent">
              <TableCell colSpan={5} className="py-12 text-[14.5px] text-[var(--ink-muted)]">
                No user reports in queue.
              </TableCell>
            </TableRow>
          ) : (
            visibleReports.map((r) => (
              <TableRow
                key={r.job_id}
                onClick={() => onOpenJobsFor({ q: r.job_id, status: 'all' })}
                className="group cursor-pointer"
              >
                <TableCell>
                  <div className="text-[14.5px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                    {r.title || r.job_id}
                  </div>
                  <div className="text-[13px] text-[var(--ink-muted)] mt-0.5">{r.company}</div>
                </TableCell>
                <TableCell className="text-[14px] tabular-nums text-[var(--ink)]">
                  {r.report_count}
                </TableCell>
                <TableCell className="text-[13.5px] text-[var(--ink-muted)]">
                  <span className="font-medium text-[var(--ink)]">{r.latest_reason}</span>
                  {r.latest_details ? ` · ${r.latest_details}` : ''}
                </TableCell>
                <TableCell className="text-[13.5px] capitalize text-[var(--ink-muted)]">
                  {r.status}
                </TableCell>
                <TableCell className="text-right space-x-1" onClick={(e) => e.stopPropagation()}>
                  <Button
                    type="button"
                    variant="ghost"
                    size="xs"
                    disabled={busyKey === `rep:${r.job_id}`}
                    onClick={() => void onResolveReport(r.job_id, 'confirm')}
                    className="text-[var(--ink)] hover:text-[var(--neon-text)] cursor-pointer"
                  >
                    Confirm &amp; hide
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="xs"
                    disabled={busyKey === `rep:${r.job_id}`}
                    onClick={() => void onResolveReport(r.job_id, 'dismiss')}
                    className="text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer"
                  >
                    Dismiss
                  </Button>
                </TableCell>
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
    </div>
  </div>
);
