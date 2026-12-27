import { DashboardEmptyState } from "./empty-state";
import { cn } from "@/lib/utils";

export interface BudgetRow {
  id: string;
  name: string;
  scope?: string;
  limit: number;
  consumed: number;
  reserved: number;
  remaining: number;
  utilizationPct: number | null;
  status: "OK" | "WARNING" | "EXCEEDED" | "UNAVAILABLE" | "NO_ACTIVE_WINDOW" | string;
  format: (n: number) => string;
  /** Existing run-rate projection text, when the backend produced one. */
  projection?: string | null;
}

const STATUS: Record<string, { label: string; cls: string; bar: string }> = {
  OK: { label: "On track", cls: "text-accent-700", bar: "bg-accent-600" },
  WARNING: { label: "Past warning", cls: "text-warn-700", bar: "bg-warn-600" },
  EXCEEDED: { label: "Over limit", cls: "text-danger-700", bar: "bg-danger-600" },
  UNAVAILABLE: { label: "Unavailable", cls: "text-ink-500", bar: "bg-ink-300" },
  NO_ACTIVE_WINDOW: { label: "No active window", cls: "text-ink-500", bar: "bg-ink-300" },
};

/** Consumed, reserved and remaining against each budget limit. */
export function BudgetUtilization({
  title = "Budget performance",
  rows,
  emptyAction,
  className,
}: {
  title?: string;
  rows: BudgetRow[];
  emptyAction?: { label: string; href: string };
  className?: string;
}) {
  return (
    <section
      aria-label={title}
      className={cn("rounded-lg border border-base-200 bg-base-50 p-3", className)}
    >
      <h2 className="mb-2 text-sm font-semibold text-ink-900">{title}</h2>
      {rows.length === 0 ? (
        <DashboardEmptyState
          title="No budgets configured"
          reason="Budgets set a limit per AI system or tool so spend can be tracked against it."
          action={emptyAction}
        />
      ) : (
        <ul className="space-y-3">
          {rows.map((r) => {
            const s = STATUS[r.status] ?? STATUS.UNAVAILABLE;
            const known =
              r.limit > 0 && r.status !== "UNAVAILABLE" && r.status !== "NO_ACTIVE_WINDOW";
            const consumed = known ? Math.min(100, (100 * r.consumed) / r.limit) : 0;
            const reserved = known ? Math.min(100 - consumed, (100 * r.reserved) / r.limit) : 0;
            return (
              <li key={r.id}>
                <div className="flex flex-wrap items-baseline justify-between gap-x-2 text-xs">
                  <span className="min-w-0 truncate font-medium text-ink-900">
                    {r.name}
                    {r.scope ? (
                      <span className="font-normal text-ink-500"> · {r.scope}</span>
                    ) : null}
                  </span>
                  <span className={cn("font-semibold", s.cls)}>
                    {r.utilizationPct === null ? "—" : `${r.utilizationPct.toFixed(0)}%`} ·{" "}
                    {s.label}
                  </span>
                </div>
                <div
                  role="progressbar"
                  aria-label={`${r.name} utilization`}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={Math.round(consumed + reserved)}
                  className="mt-1 flex h-2 w-full overflow-hidden rounded bg-base-200"
                >
                  <div className={s.bar} style={{ width: `${consumed}%` }} />
                  <div
                    className="bg-chart-navy-soft opacity-70"
                    style={{ width: `${reserved}%`, background: "var(--chart-navy-soft)" }}
                  />
                </div>
                <p className="mt-1 text-[11px] text-ink-500">
                  Limit {r.format(r.limit)} · consumed {r.format(r.consumed)} · reserved{" "}
                  {r.format(r.reserved)} · remaining {r.format(r.remaining)}
                  {r.projection ? ` · ${r.projection}` : ""}
                </p>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
