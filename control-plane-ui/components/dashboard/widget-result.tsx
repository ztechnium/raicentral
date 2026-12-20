"use client";

import { DashLink as Link } from "@/components/dashboard/dash-link";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import type { WidgetResult } from "@/lib/dashboard/projections";

/**
 * Renders a typed projection result. Unavailable and no-data states always show
 * their reason; they are never rendered as a zero.
 */
export function ResultBody<T>({
  result,
  children,
}: {
  result: WidgetResult<T> | undefined;
  children: (data: T, partialReason?: string) => ReactNode;
}) {
  if (!result) return <p className="text-sm text-ink-500">Not available for your role.</p>;
  if (result.state === "unavailable") {
    return (
      <p className="text-sm text-ink-500" data-state="unavailable">
        Unavailable: {result.reason}
      </p>
    );
  }
  if (result.state === "no_data") {
    return (
      <p className="text-sm text-ink-500" data-state="no_data">
        {result.reason}
      </p>
    );
  }
  return (
    <>
      {result.state === "partial" ? (
        <p role="note" className="mb-2 text-xs text-warn-700">
          Partial data: {result.reason}
        </p>
      ) : null}
      {children(result.data, result.state === "partial" ? result.reason : undefined)}
    </>
  );
}

/** KPI card whose value is a string chosen by the caller; unknown stays "Unavailable". */
export function Kpi({
  title,
  value,
  detail,
  tone = "neutral",
  href,
}: {
  title: string;
  value: string;
  detail?: string;
  tone?: "neutral" | "warn" | "danger";
  href?: string;
}) {
  const valueClass = {
    neutral: "text-ink-900",
    warn: "text-warn-700",
    danger: "text-danger-700",
  }[tone];
  const inner = (
    <div className="bg-base-50 px-4 py-3">
      <p className="text-[10px] font-semibold uppercase tracking-wide text-ink-400">{title}</p>
      <p className={cn("mt-1 font-mono text-lg font-semibold", valueClass)}>{value}</p>
      {detail ? <p className="mt-1 text-[11px] text-ink-500">{detail}</p> : null}
    </div>
  );
  return href ? (
    <Link
      href={href}
      aria-label={`${title}: ${value}`}
      className="block focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent-600"
    >
      {inner}
    </Link>
  ) : (
    inner
  );
}
