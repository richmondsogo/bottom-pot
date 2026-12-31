import React, { createContext, useContext, useMemo } from 'react';
import { ResponsiveContainer, Tooltip as RechartsTooltip } from 'recharts';
import { cn } from '@/lib/utils';

export type ChartConfig = Record<
  string,
  {
    label?: React.ReactNode;
    color?: string;
  }
>;

interface ChartContextValue {
  config: ChartConfig;
}

const ChartContext = createContext<ChartContextValue | null>(null);

export function useChart(): ChartContextValue {
  const ctx = useContext(ChartContext);
  if (!ctx) {
    throw new Error('useChart must be used within a <ChartContainer />');
  }
  return ctx;
}

export interface ChartContainerProps extends React.HTMLAttributes<HTMLDivElement> {
  config: ChartConfig;
  children: React.ReactElement;
}

export const ChartContainer: React.FC<ChartContainerProps> = ({
  config,
  className,
  style,
  children,
  ...props
}) => {
  const cssVars = useMemo(() => {
    const vars: Record<string, string> = {};
    for (const [key, item] of Object.entries(config)) {
      if (item.color) {
        vars[`--color-${key}`] = item.color;
      }
    }
    return vars as React.CSSProperties;
  }, [config]);

  return (
    <ChartContext.Provider value={{ config }}>
      <div
        data-slot="chart"
        className={cn(
          'w-full text-xs [&_.recharts-cartesian-axis-tick_text]:fill-[var(--ink-subtle)] [&_.recharts-cartesian-grid_line]:stroke-[var(--chart-grid)]',
          className
        )}
        style={{ ...cssVars, ...style }}
        {...props}
      >
        <ResponsiveContainer width="100%" height="100%">
          {children}
        </ResponsiveContainer>
      </div>
    </ChartContext.Provider>
  );
};

export const ChartTooltip = RechartsTooltip;

export interface ChartTooltipItem {
  dataKey?: string | number;
  name?: string | number;
  value?: number | string | Array<number | string>;
  color?: string;
  payload?: Record<string, unknown>;
}

export interface ChartTooltipContentProps {
  active?: boolean;
  payload?: ReadonlyArray<ChartTooltipItem>;
  label?: string | number;
  className?: string;
  labelFormatter?: (label: string | number | undefined) => React.ReactNode;
  valueFormatter?: (value: number, name: string) => React.ReactNode;
}

export const ChartTooltipContent: React.FC<ChartTooltipContentProps> = ({
  active,
  payload,
  label,
  className,
  labelFormatter,
  valueFormatter,
}) => {
  const { config } = useChart();
  if (!active || !payload || payload.length === 0) return null;

  const formattedLabel = labelFormatter ? labelFormatter(label) : label;

  return (
    <div
      className={cn(
        'min-w-[148px] rounded-md border border-[var(--border-strong)] bg-[var(--popover)] px-3 py-2 text-[12px] text-[var(--popover-foreground)] shadow-[var(--shadow-sm)]',
        className
      )}
    >
      {formattedLabel !== undefined && formattedLabel !== '' && (
        <div className="mb-1.5 font-medium text-[var(--ink)]">{formattedLabel}</div>
      )}
      <div className="flex flex-col gap-1">
        {payload.map((entry, idx) => {
          const rawKey = String(entry.dataKey ?? entry.name ?? idx);
          const itemConfig = config[rawKey];
          const displayName =
            typeof itemConfig?.label === 'string'
              ? itemConfig.label
              : String(entry.name ?? rawKey);
          const numVal =
            typeof entry.value === 'number'
              ? entry.value
              : Number(entry.value ?? 0);
          const displayVal = Number.isFinite(numVal)
            ? valueFormatter
              ? valueFormatter(numVal, rawKey)
              : numVal.toLocaleString()
            : String(entry.value ?? '—');
          const swatchColor = itemConfig?.color || entry.color || 'var(--chart-1)';

          return (
            <div key={`${rawKey}-${idx}`} className="flex items-center justify-between gap-4">
              <div className="flex items-center gap-2 min-w-0">
                <span
                  className="size-2 shrink-0 rounded-[2px]"
                  style={{ backgroundColor: swatchColor }}
                  aria-hidden="true"
                />
                <span className="text-[var(--ink-muted)] truncate">{displayName}</span>
              </div>
              <span className="font-medium tabular-nums text-[var(--ink)]">{displayVal}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
};
