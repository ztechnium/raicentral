"use client";

import { useMemo, useState, type ReactNode } from "react";
import { DashLink } from "@/components/dashboard/dash-link";
import { DashboardEmptyState } from "./empty-state";
import { cn } from "@/lib/utils";

export interface RankedColumn {
  id: string;
  header: string;
  /** Sortable numeric metric id (key into row.metrics); omit for display-only columns. */
  metric?: string;
  align?: "left" | "right";
}

export interface RankedRow {
  id: string;
  label: string;
  href?: string;
  /** Numeric metrics for sorting and the embedded bar. null = unknown (sorts last). */
  metrics: Record<string, number | null>;
  /** Pre-formatted cell content per column id. */
  cells: Record<string, ReactNode>;
}

/** Ranked table with an embedded horizontal bar on the primary metric. */
export function RankedBreakdown({
  title,
  columns,
  rows,
  barMetric,
  dimensions,
  dimension,
  onDimensionChange,
  emptyTitle = "No data in this period",
  emptyReason,
  footer,
  className,
}: {
  title: string;
  columns: RankedColumn[];
  rows: RankedRow[];
  barMetric: string;
  dimensions?: { id: string; label: string; disabledReason?: string }[];
  dimension?: string;
  onDimensionChange?: (id: string) => void;
  emptyTitle?: string;
  emptyReason?: string;
  footer?: ReactNode;
  className?: string;
}) {
  const [sortBy, setSortBy] = useState(barMetric);
  const sorted = useMemo(() => {
    const val = (r: RankedRow) => r.metrics[sortBy];
    return [...rows].sort((a, b) => {
      const av = val(a);
      const bv = val(b);
      if (av === null || av === undefined) return bv === null || bv === undefined ? 0 : 1;
      if (bv === null || bv === undefined) return -1;
      return bv - av;
    });
  }, [rows, sortBy]);
  const max = Math.max(0, ...rows.map((r) => r.metrics[barMetric] ?? 0));

  return (
    <section
      aria-label={title}
      className={cn("rounded-lg border border-base-200 bg-base-50 p-3", className)}
    >
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-ink-900">{title}</h2>
        {dimensions && dimensions.length > 1 ? (
          <div
            role="group"
            aria-label="Group by"
            className="flex flex-wrap overflow-hidden rounded-md border border-base-200"
          >
            {dimensions.map((d) => (
              <button
                key={d.id}
                type="button"
                disabled={!!d.disabledReason}
                title={d.disabledReason}
                aria-pressed={dimension === d.id}
                onClick={() => onDimensionChange?.(d.id)}
                className={cn(
                  "px-2.5 py-1 text-xs font-medium disabled:cursor-not-allowed disabled:text-ink-300",
                  dimension === d.id
                    ? "bg-accent-600 text-white"
                    : "bg-base-50 text-ink-600 hover:bg-base-100",
                )}
              >
                {d.label}
              </button>
            ))}
          </div>
        ) : null}
      </div>
      {rows.length === 0 ? (
        <DashboardEmptyState title={emptyTitle} reason={emptyReason} />
      ) : (
        <div role="region" aria-label={`${title} table`} tabIndex={0} className="overflow-x-auto">
          <table
            className={cn(
              "w-full text-left text-xs",
              columns.length > 1 ? "min-w-[30rem]" : "min-w-[18rem]",
            )}
          >
            <thead>
              <tr className="border-b border-base-200 text-[11px] uppercase tracking-wide text-ink-500">
                <th scope="col" className="py-1.5 pr-3 font-semibold">
                  Resource
                </th>
                <th scope="col" className="w-[22%] min-w-[72px] py-1.5 pr-3 font-semibold">
                  <span className="sr-only">Share of {barMetric}</span>
                </th>
                {columns.map((c) => (
                  <th
                    key={c.id}
                    scope="col"
                    aria-sort={c.metric && sortBy === c.metric ? "descending" : undefined}
                    className={cn(
                      "py-1.5 pl-3 font-semibold",
                      c.align === "left" ? "text-left" : "text-right",
                    )}
                  >
                    {c.metric ? (
                      <button
                        type="button"
                        onClick={() => setSortBy(c.metric!)}
                        className={cn(
                          "uppercase",
                          sortBy === c.metric ? "text-ink-900" : "hover:text-ink-700",
                        )}
                      >
                        {c.header}
                        {sortBy === c.metric ? " ↓" : ""}
                      </button>
                    ) : (
                      c.header
                    )}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-base-200">
              {sorted.map((r) => {
                const v = r.metrics[barMetric];
                const pct = v && max > 0 ? Math.max(2, (100 * v) / max) : 0;
                return (
                  <tr key={r.id}>
                    <td className="max-w-[14rem] min-w-[9rem] truncate py-1.5 pr-3 font-medium text-ink-900">
                      {r.href ? (
                        <DashLink href={r.href} className="hover:text-accent-700">
                          {r.label}
                        </DashLink>
                      ) : (
                        r.label
                      )}
                    </td>
                    <td className="py-1.5 pr-3">
                      <div aria-hidden className="h-2 w-full rounded bg-base-200">
                        <div className="h-2 rounded bg-accent-600" style={{ width: `${pct}%` }} />
                      </div>
                    </td>
                    {columns.map((c) => (
                      <td
                        key={c.id}
                        className={cn(
                          "py-1.5 pl-3 font-mono text-ink-800",
                          c.align === "left" ? "text-left" : "text-right",
                        )}
                      >
                        {r.cells[c.id] ?? "—"}
                      </td>
                    ))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {footer ? <div className="mt-2 text-[11px] text-ink-500">{footer}</div> : null}
    </section>
  );
}
