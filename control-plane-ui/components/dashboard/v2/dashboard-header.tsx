"use client";

import type { ReactNode } from "react";
import { PERIODS, type PeriodKey } from "@/lib/dashboard/overview";
import { PeriodControl } from "@/components/dashboard/dashboard-shell";

export interface SelectFilter {
  id: string;
  label: string;
  value: string;
  options: { value: string; label: string }[];
  onChange: (value: string) => void;
}

/**
 * One compact row: title and scope on the left; period, AI-system and currency filters on
 * the right. The long descriptions of v1 are folded into the scope line.
 */
export function DashboardHeader({
  title,
  scope,
  period,
  onPeriodChange,
  selects = [],
  extra,
}: {
  title: string;
  scope: string;
  period?: PeriodKey;
  onPeriodChange?: (next: PeriodKey) => void;
  selects?: SelectFilter[];
  extra?: ReactNode;
}) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-x-4 gap-y-2">
      <div className="min-w-0">
        <h1 className="text-xl font-semibold leading-tight text-ink-900">{title}</h1>
        <p className="mt-0.5 text-xs text-ink-500" data-testid="dashboard-scope">
          Scope: {scope}
          {period ? ` · UTC window, last ${PERIODS[period].label}` : ""}
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {selects.map((f) => (
          <label key={f.id} className="flex items-center gap-1.5 text-xs text-ink-500">
            <span>{f.label}</span>
            <select
              aria-label={f.label}
              value={f.value}
              onChange={(e) => f.onChange(e.target.value)}
              className="rounded-md border border-base-200 bg-base-50 px-2 py-1 text-xs text-ink-700"
            >
              {f.options.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
        ))}
        {extra}
        {period && onPeriodChange ? (
          <PeriodControl period={period} onChange={onPeriodChange} />
        ) : null}
      </div>
    </header>
  );
}
