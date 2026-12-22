import React from 'react';
import { Button } from '../ui/button';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '../ui/select';

interface PaginationBarProps {
  total: number;
  offset: number;
  limit: number;
  shownCount: number;
  onChangeOffset: (nextOffset: number) => void;
  onChangeLimit?: (nextLimit: number) => void;
}

export const PaginationBar: React.FC<PaginationBarProps> = ({
  total,
  offset,
  limit,
  shownCount,
  onChangeOffset,
  onChangeLimit,
}) => {
  if (total === 0) return null;
  const start = offset + 1;
  const end = Math.min(total, offset + shownCount);
  const currentPage = Math.floor(offset / limit) + 1;
  const totalPages = Math.max(1, Math.ceil(total / limit));

  return (
    <div className="pt-6 flex flex-wrap items-center justify-between gap-4 text-[13.5px] text-[var(--ink-muted)]">
      <div className="flex items-center gap-3.5">
        <span className="tabular-nums">
          <strong className="font-medium text-[var(--ink)]">
            {start.toLocaleString()}–{end.toLocaleString()}
          </strong>{' '}
          of <strong className="font-medium text-[var(--ink)]">{total.toLocaleString()}</strong>
        </span>
        {onChangeLimit && (
          <Select
            value={String(limit)}
            onValueChange={(val) => {
              if (val) onChangeLimit(Number(val));
            }}
          >
            <SelectTrigger aria-label="Rows per page" size="sm">
              <SelectValue>{limit} / page</SelectValue>
            </SelectTrigger>
            <SelectContent align="start">
              <SelectItem value="50">50 / page</SelectItem>
              <SelectItem value="100">100 / page</SelectItem>
              <SelectItem value="200">200 / page</SelectItem>
            </SelectContent>
          </Select>
        )}
      </div>

      {totalPages > 1 && (
        <div className="flex items-center gap-2.5">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={offset <= 0}
            onClick={() => onChangeOffset(Math.max(0, offset - limit))}
            className="cursor-pointer"
          >
            Previous
          </Button>
          <span className="text-[13px] tabular-nums text-[var(--ink-subtle)] px-1">
            {currentPage.toLocaleString()} / {totalPages.toLocaleString()}
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={offset + limit >= total}
            onClick={() => onChangeOffset(offset + limit)}
            className="cursor-pointer"
          >
            Next
          </Button>
        </div>
      )}
    </div>
  );
};

