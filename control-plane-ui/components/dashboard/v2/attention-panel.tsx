"use client";

import { useState } from "react";
import { DashLink } from "@/components/dashboard/dash-link";
import { buildQueue, type AttentionItem } from "@/lib/dashboard/attention";
import { DashboardEmptyState } from "./empty-state";
import { cn } from "@/lib/utils";

const DOT: Record<string, string> = {
  CRITICAL: "bg-danger-600",
  HIGH: "bg-warn-600",
  MEDIUM: "bg-warn-600",
  LOW: "bg-ink-400",
  INFO: "bg-ink-300",
};

/** Compact prioritized list. Items link to the place the viewer can act. */
export function AttentionPanel({
  title = "Needs attention",
  items,
  failedSources = [],
  viewAllHref,
  limit = 5,
  className,
}: {
  title?: string;
  items: readonly AttentionItem[];
  failedSources?: readonly string[];
  viewAllHref?: string;
  limit?: number;
  className?: string;
}) {
  const queue = buildQueue(items, Number.MAX_SAFE_INTEGER);
  const all = queue.preview;
  const [expanded, setExpanded] = useState(false);
  const shown = expanded ? all : all.slice(0, limit);
  return (
    <section
      aria-label={title}
      className={cn("rounded-lg border border-base-200 bg-base-50 p-3", className)}
    >
      <div className="mb-1 flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-ink-900">
          {title}
          {queue.total > 0 ? (
            <span className="ml-1.5 font-mono text-xs text-ink-500">{queue.total}</span>
          ) : null}
        </h2>
        {viewAllHref ? (
          <DashLink href={viewAllHref} className="text-xs font-semibold text-accent-700">
            View all
          </DashLink>
        ) : null}
      </div>
      {failedSources.length > 0 ? (
        <p role="alert" className="mb-1 text-[11px] text-warn-700">
          Partial: could not load {failedSources.join(", ")}.
        </p>
      ) : null}
      {queue.total === 0 ? (
        <DashboardEmptyState
          title={
            failedSources.length > 0
              ? "No items from the sources that loaded"
              : "Nothing needs attention"
          }
          className="min-h-[64px]"
        />
      ) : (
        <>
          <ul className="divide-y divide-base-200">
            {shown.map((item) => (
              <li key={item.sourceKey} className="flex items-center gap-2 py-1.5 text-xs">
                <span
                  aria-hidden
                  className={cn("h-2 w-2 shrink-0 rounded-full", DOT[item.severity] ?? DOT.INFO)}
                />
                <DashLink
                  href={item.href}
                  className="min-w-0 flex-1 truncate font-medium text-ink-900 hover:text-accent-700"
                >
                  {item.title}
                </DashLink>
                <span className="shrink-0 text-[11px] text-ink-500">
                  {item.kind === "my_work" ? "Yours · " : ""}
                  {item.systemName ? `${item.systemName} · ` : ""}
                  <span className="font-semibold uppercase">{item.severity}</span>
                </span>
              </li>
            ))}
          </ul>
          {all.length > limit ? (
            <button
              type="button"
              onClick={() => setExpanded((v) => !v)}
              className="mt-1 text-xs font-semibold text-accent-700"
            >
              {expanded ? "Show fewer" : `Show all ${all.length}`}
            </button>
          ) : null}
        </>
      )}
    </section>
  );
}
