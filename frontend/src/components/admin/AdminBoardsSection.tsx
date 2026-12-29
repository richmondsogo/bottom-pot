import React, { useState } from 'react';
import { toSafeExternalUrl } from '../../lib/normalize';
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
import {
  formatRelativeTs,
  type BoardRow,
  type BoardSortKey,
  type BoardStatusTab,
  type BoardTabCounts,
} from './adminTypes';
import { PaginationBar } from './AdminPaginationBar';

const MONITORABLE_PROVIDERS = [
  'greenhouse',
  'lever',
  'ashby',
  'workable',
  'smartrecruiters',
  'teamtailor',
  'recruitee',
  'personio',
  'pinpointhq',
];


const BOARD_SORT_LABELS: Record<BoardSortKey, string> = {
  failures: 'Sort: Failures',
  jobs: 'Sort: Most jobs',
  name: 'Sort: Name A–Z',
  stale: 'Sort: Oldest check',
};


interface AdminBoardsSectionProps {
  boards: BoardRow[];
  totalCount?: number;
  counts?: BoardTabCounts;
  boardQuery: string;
  boardFilter: BoardStatusTab;
  boardProvider?: string;
  boardSort?: BoardSortKey;
  boardOffset?: number;
  boardLimit?: number;
  busyKey: string | null;
  searchInputRef?: React.RefObject<HTMLInputElement | null>;
  onChangeQuery: (q: string) => void;
  onChangeFilter: (f: BoardStatusTab) => void;
  onChangeProvider?: (p: string) => void;
  onChangeSort?: (s: BoardSortKey) => void;
  onChangeOffset?: (offset: number) => void;
  onChangeLimit?: (limit: number) => void;
  onSearch: () => void;
  onBoardAction: (boardId: number, action: 'reset_failures' | 'force_due' | 'pause' | 'resume') => void;
  onAddBoard: (provider: string, token: string, companyName: string) => Promise<boolean>;
  onViewBoardJobs?: (board: BoardRow) => void;
}

export const AdminBoardsSection: React.FC<AdminBoardsSectionProps> = ({
  boards,
  totalCount,
  counts,
  boardQuery,
  boardFilter,
  boardProvider = '',
  boardSort = 'failures',
  boardOffset = 0,
  boardLimit = 100,
  busyKey,
  searchInputRef,
  onChangeQuery,
  onChangeFilter,
  onChangeProvider,
  onChangeSort,
  onChangeOffset,
  onChangeLimit,
  onSearch,
  onBoardAction,
  onAddBoard,
  onViewBoardJobs,
}) => {
  const [showAdd, setShowAdd] = useState(false);
  const [newProvider, setNewProvider] = useState('greenhouse');
  const [newToken, setNewToken] = useState('');
  const [newCompany, setNewCompany] = useState('');

  const handleSubmitNew = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newToken.trim()) return;
    const ok = await onAddBoard(newProvider, newToken.trim(), newCompany.trim());
    if (ok) {
      setNewToken('');
      setNewCompany('');
      setShowAdd(false);
    }
  };

  const resolvedTotal = totalCount ?? boards.length;
  const hasFilters = Boolean(boardQuery.trim() || boardProvider || boardFilter !== 'all');

  return (
    <div className="flex flex-col gap-10">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <h1 className="text-[30px] sm:text-[34px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)]">
          Tracked Boards
        </h1>
        <Button
          type="button"
          size="lg"
          variant={showAdd ? 'outline' : 'default'}
          onClick={() => setShowAdd((v) => !v)}
          className={
            showAdd
              ? 'pressable rounded-md px-5 cursor-pointer'
              : 'pressable rounded-md px-5 bg-[var(--neon)] text-[var(--neon-ink)] hover:bg-[var(--neon-hover)] font-semibold cursor-pointer'
          }
        >
          {showAdd ? 'Cancel' : 'Add board'}
        </Button>
      </header>

      {showAdd && (
        <form
          onSubmit={(e) => void handleSubmitNew(e)}
          className="p-5 rounded-lg bg-[var(--surface-subtle)] flex flex-wrap items-end gap-4"
        >
          <div className="flex flex-col gap-1.5 text-[13px] text-[var(--ink-muted)]">
            <span>Provider</span>
            <Select
              value={newProvider}
              onValueChange={(val) => {
                if (val) setNewProvider(val);
              }}
            >
              <SelectTrigger aria-label="New board provider" className="min-w-[150px]">
                <SelectValue>{newProvider}</SelectValue>
              </SelectTrigger>
              <SelectContent align="start">
                {MONITORABLE_PROVIDERS.map((p) => (
                  <SelectItem key={p} value={p}>
                    {p}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <label className="flex flex-col gap-1.5 text-[13px] text-[var(--ink-muted)]">
            <span>Board slug or token</span>
            <Input
              type="text"
              required
              placeholder="stripe"
              value={newToken}
              onChange={(e) => setNewToken(e.target.value)}
              className="w-48"
            />
          </label>
          <label className="flex flex-col gap-1.5 text-[13px] text-[var(--ink-muted)]">
            <span>Company name</span>
            <Input
              type="text"
              placeholder="Stripe"
              value={newCompany}
              onChange={(e) => setNewCompany(e.target.value)}
              className="w-52"
            />
          </label>
          <Button
            type="submit"
            disabled={busyKey === 'board:add'}
            className="rounded-full px-4 bg-[var(--ink)] text-[var(--bg)] hover:opacity-90 cursor-pointer"
          >
            {busyKey === 'board:add' ? 'Saving…' : 'Register board'}
          </Button>
        </form>
      )}

      <div className="flex flex-col gap-5">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <Tabs value={boardFilter} onValueChange={(val) => onChangeFilter(val as BoardStatusTab)}>
            <TabsList variant="line" aria-label="Filter boards" className="gap-5 p-0">
              {(['all', 'due', 'failing', 'paused'] as const).map((tab) => {
                const tabCount = counts?.[tab];
                return (
                  <TabsTrigger key={tab} value={tab} className="px-0.5 capitalize cursor-pointer">
                    <span>{tab}</span>
                    {tabCount !== undefined && (
                      <span className="text-[12.5px] tabular-nums text-[var(--ink-subtle)]">
                        {tabCount.toLocaleString()}
                      </span>
                    )}
                  </TabsTrigger>
                );
              })}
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
              value={boardQuery}
              onChange={(e) => onChangeQuery(e.target.value)}
              placeholder="Search company, slug, -exclude"
              aria-label="Filter boards"
              className="h-9 max-md:h-11 w-60"
            />
            {onChangeProvider && (
              <Select
                value={boardProvider || 'all'}
                onValueChange={(val) => onChangeProvider(val === 'all' || !val ? '' : val)}
              >
                <SelectTrigger aria-label="Filter boards by provider" className="h-9 max-md:h-11">
                  <SelectValue>{boardProvider || 'All providers'}</SelectValue>
                </SelectTrigger>
                <SelectContent align="start">
                  <SelectItem value="all">All providers</SelectItem>
                  {MONITORABLE_PROVIDERS.map((p) => (
                    <SelectItem key={p} value={p}>
                      {p}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
            {onChangeSort && (
              <Select
                value={boardSort}
                onValueChange={(val) => {
                  if (val) onChangeSort(val as BoardSortKey);
                }}
              >
                <SelectTrigger aria-label="Sort boards" className="h-9 max-md:h-11">
                  <SelectValue>{BOARD_SORT_LABELS[boardSort]}</SelectValue>
                </SelectTrigger>
                <SelectContent align="start">
                  <SelectItem value="failures">Sort: Failures</SelectItem>
                  <SelectItem value="jobs">Sort: Most jobs</SelectItem>
                  <SelectItem value="name">Sort: Name A–Z</SelectItem>
                  <SelectItem value="stale">Sort: Oldest check</SelectItem>
                </SelectContent>
              </Select>
            )}
            {hasFilters && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => {
                  onChangeQuery('');
                  onChangeProvider?.('');
                  onChangeFilter('all');
                }}
                className="cursor-pointer"
              >
                Reset
              </Button>
            )}
          </form>
        </div>

        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>Company</TableHead>
              <TableHead>Provider</TableHead>
              <TableHead>Jobs</TableHead>
              <TableHead>Failures</TableHead>
              <TableHead>Last check</TableHead>
              <TableHead>Status</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {boards.length === 0 ? (
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={7} className="py-12 text-[14.5px] text-[var(--ink-muted)]">
                  No tracked boards match this filter.
                </TableCell>
              </TableRow>
            ) : (
              boards.map((b) => {
                const paused = b.verification_status === 'rejected';
                const safeBoardUrl = toSafeExternalUrl(b.board_url);
                return (
                  <TableRow
                    key={b.id}
                    onClick={() => onViewBoardJobs?.(b)}
                    className="group cursor-pointer"
                  >
                    <TableCell>
                      <div className="text-[14.5px] font-medium text-[var(--ink)] group-hover:text-[var(--neon-text)] transition-colors">
                        {b.company_name || b.board_token}
                      </div>
                      {safeBoardUrl ? (
                        <a
                          href={safeBoardUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                          onClick={(e) => e.stopPropagation()}
                          className="text-[12.5px] text-[var(--ink-subtle)] hover:text-[var(--ink)] hover:underline underline-offset-4 mt-0.5 inline-block"
                        >
                          {b.board_token}
                        </a>
                      ) : (
                        <span className="text-[12.5px] text-[var(--ink-subtle)] mt-0.5 inline-block">
                          {b.board_token}
                        </span>
                      )}
                    </TableCell>
                    <TableCell className="text-[13.5px] text-[var(--ink-muted)]">
                      {b.ats_provider}
                    </TableCell>
                    <TableCell className="text-[14px] tabular-nums text-[var(--ink)]">
                      {b.active_job_count.toLocaleString()}
                    </TableCell>
                    <TableCell
                      className={`text-[14px] tabular-nums ${
                        b.failure_count > 0 ? 'text-destructive font-semibold' : 'text-[var(--ink-muted)]'
                      }`}
                    >
                      {b.failure_count}
                    </TableCell>
                    <TableCell className="text-[13.5px] tabular-nums text-[var(--ink-muted)]">
                      {formatRelativeTs(b.last_successful_check)}
                    </TableCell>
                    <TableCell
                      className={`text-[13.5px] font-medium ${
                        paused
                          ? 'text-[var(--ink-subtle)]'
                          : b.is_due
                            ? 'text-[var(--ink)]'
                            : 'text-[var(--neon-text)]'
                      }`}
                    >
                      {paused ? 'Paused' : b.is_due ? 'Due' : 'Healthy'}
                    </TableCell>
                    <TableCell
                      className="text-right space-x-1"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <Button
                        type="button"
                        variant="ghost"
                        size="xs"
                        disabled={busyKey === `board:${b.id}`}
                        onClick={() => onBoardAction(b.id, 'force_due')}
                        className="text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer"
                      >
                        Queue now
                      </Button>
                      {b.failure_count > 0 && (
                        <Button
                          type="button"
                          variant="ghost"
                          size="xs"
                          disabled={busyKey === `board:${b.id}`}
                          onClick={() => onBoardAction(b.id, 'reset_failures')}
                          className="text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer"
                        >
                          Reset
                        </Button>
                      )}
                      <Button
                        type="button"
                        variant="ghost"
                        size="xs"
                        disabled={busyKey === `board:${b.id}`}
                        onClick={() => onBoardAction(b.id, paused ? 'resume' : 'pause')}
                        className="text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer"
                      >
                        {paused ? 'Resume' : 'Pause'}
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
            offset={boardOffset}
            limit={boardLimit}
            shownCount={boards.length}
            onChangeOffset={onChangeOffset}
            onChangeLimit={onChangeLimit}
          />
        )}
      </div>
    </div>
  );
};

