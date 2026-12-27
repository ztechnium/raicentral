"use client";

import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from "recharts";
import { SERIES_COLORS, chartTooltipStyle } from "@/components/reporting/chart-colors";
import { DashboardEmptyState } from "./empty-state";
import { cn } from "@/lib/utils";

export interface DistributionItem {
  key: string;
  label: string;
  value: number;
  /** Status colours (red/amber/green) may be passed only for statuses. */
  color?: string;
}

/** Donut or single stacked bar with counts and percentages in an accessible legend. */
export function DistributionChart({
  title,
  items,
  variant = "donut",
  totalLabel = "total",
  emptyTitle = "Nothing to show",
  emptyReason,
  className,
}: {
  title: string;
  items: DistributionItem[];
  variant?: "donut" | "bar";
  totalLabel?: string;
  emptyTitle?: string;
  emptyReason?: string;
  className?: string;
}) {
  const shown = items.filter((i) => i.value > 0);
  const total = shown.reduce((sum, i) => sum + i.value, 0);
  const colored = shown.map((i, n) => ({
    ...i,
    color: i.color ?? SERIES_COLORS[n % SERIES_COLORS.length],
  }));
  return (
    <section
      aria-label={title}
      className={cn("rounded-lg border border-base-200 bg-base-50 p-3", className)}
    >
      <h2 className="mb-2 text-sm font-semibold text-ink-900">{title}</h2>
      {total === 0 ? (
        <DashboardEmptyState title={emptyTitle} reason={emptyReason} />
      ) : (
        <div
          className={cn("flex gap-4", variant === "donut" ? "flex-wrap items-center" : "flex-col")}
        >
          {variant === "donut" ? (
            <div className="relative h-32 w-32 shrink-0" aria-hidden>
              <ResponsiveContainer width="100%" height="100%" minWidth={0}>
                <PieChart>
                  <Pie
                    data={colored}
                    dataKey="value"
                    nameKey="label"
                    innerRadius={38}
                    outerRadius={58}
                    paddingAngle={1}
                    stroke="none"
                    isAnimationActive={false}
                  >
                    {colored.map((i) => (
                      <Cell key={i.key} fill={i.color} />
                    ))}
                  </Pie>
                  <Tooltip contentStyle={chartTooltipStyle} />
                </PieChart>
              </ResponsiveContainer>
              <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
                <span className="font-mono text-lg font-semibold text-ink-900">{total}</span>
                <span className="text-[10px] uppercase text-ink-500">{totalLabel}</span>
              </div>
            </div>
          ) : (
            <div aria-hidden className="flex h-3 w-full overflow-hidden rounded bg-base-200">
              {colored.map((i) => (
                <div
                  key={i.key}
                  style={{ width: `${(100 * i.value) / total}%`, background: i.color }}
                />
              ))}
            </div>
          )}
          <ul className={cn("min-w-0 flex-1 space-y-1 text-xs", variant === "donut" && "basis-40")}>
            {colored.map((i) => (
              <li key={i.key} className="flex items-center justify-between gap-2">
                <span className="flex min-w-0 items-center gap-1.5 text-ink-700">
                  <span
                    aria-hidden
                    className="h-2.5 w-2.5 shrink-0 rounded-sm"
                    style={{ background: i.color }}
                  />
                  <span className="truncate">{i.label}</span>
                </span>
                <span className="shrink-0 font-mono text-ink-900">
                  {i.value}{" "}
                  <span className="text-ink-500">({((100 * i.value) / total).toFixed(0)}%)</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
