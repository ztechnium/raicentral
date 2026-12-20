"use client";

import type { ReactNode } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useMemo } from "react";
import { SectionHeader } from "@/components/section-header";
import { PERIODS, parsePeriod, periodRange, type PeriodKey } from "@/lib/dashboard/overview";
import { cn } from "@/lib/utils";

/** One resolved interval per render so every widget shares the same window. */
export function usePeriod() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const period = parsePeriod(searchParams.get("period"));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const range = useMemo(() => periodRange(period), [period]);
  const setPeriod = (next: PeriodKey) => {
    const params = new URLSearchParams(searchParams.toString());
    params.set("period", next);
    router.replace(`${pathname}?${params.toString()}`);
  };
  return { period, range, setPeriod };
}

export function PeriodControl({
  period,
  onChange,
}: {
  period: PeriodKey;
  onChange: (next: PeriodKey) => void;
}) {
  return (
    <div
      role="group"
      aria-label="Reporting period"
      className="flex overflow-hidden rounded-md border border-base-200"
    >
      {(Object.keys(PERIODS) as PeriodKey[]).map((option) => (
        <button
          key={option}
          type="button"
          aria-pressed={period === option}
          onClick={() => onChange(option)}
          className={cn(
            "px-3 py-1.5 text-xs font-medium focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-600",
            period === option
              ? "bg-accent-600 text-white"
              : "bg-base-50 text-ink-600 hover:bg-base-100",
          )}
        >
          {PERIODS[option].label}
        </button>
      ))}
    </div>
  );
}

/** Shared heading, scope line and period control for every profile dashboard. */
export function DashboardShell({
  title,
  subtitle,
  scope,
  period,
  onPeriodChange,
  children,
}: {
  title: string;
  subtitle: string;
  /** Visible statement of whose data this is, for example "Systems assigned to you". */
  scope: string;
  period?: PeriodKey;
  onPeriodChange?: (next: PeriodKey) => void;
  children: ReactNode;
}) {
  return (
    <div className="space-y-6">
      <SectionHeader
        eyebrow="Overview"
        title={title}
        subtitle={subtitle}
        actions={
          period && onPeriodChange ? (
            <PeriodControl period={period} onChange={onPeriodChange} />
          ) : undefined
        }
      />
      <p className="-mt-3 text-xs text-ink-500" data-testid="dashboard-scope">
        Scope: {scope}
        {period ? ` · UTC window, last ${PERIODS[period].label}` : ""}
      </p>
      {children}
    </div>
  );
}
