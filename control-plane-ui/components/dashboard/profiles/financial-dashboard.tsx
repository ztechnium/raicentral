"use client";

import { useState } from "react";
import { DashLink as Link } from "@/components/dashboard/dash-link";
import { Panel } from "@/components/registry/panel";
import { Table } from "@/components/ui/table";
import { DashboardShell, usePeriod } from "@/components/dashboard/dashboard-shell";
import { AttentionQueue } from "@/components/dashboard/attention-queue";
import { WidgetBody } from "@/components/dashboard/widget-body";
import { Kpi } from "@/components/dashboard/widget-result";
import { TrendLineChart } from "@/components/reporting/trend-line-chart";
import {
  getFinOpsBreakdown,
  getFinOpsBudgets,
  getFinOpsDashboard,
  getFinOpsTimeseries,
} from "@/lib/api";
import type { AttentionItem } from "@/lib/dashboard/attention";
import { currencyOf, measuredSpend } from "@/lib/dashboard/metrics";
import { useDashboardKey } from "@/lib/dashboard/use-dashboard-key";
import { useWidget } from "@/lib/dashboard/use-widget";
import { formatAmount } from "@/lib/finops-format";

/** AI economics and budget control. All figures come from the canonical FinOps queries. */
export function FinancialDashboard() {
  const { period, range, setPeriod } = usePeriod();
  const key = `${useDashboardKey("financial")}|${period}`;
  // Spend in several currencies is never combined. The unfiltered request is a probe of which
  // currencies exist; when there are several, every figure is shown for ONE chosen currency.
  const [chosen, setChosen] = useState<string | null>(null);
  const [probe, retryProbe] = useWidget(`fin-dash|${key}`, () => getFinOpsDashboard(range));
  const probeTotals = probe.status === "ready" ? probe.data.totals : null;
  const mixed = probeTotals?.currency === "MIXED";
  // Most-observed currency first: it is the default view.
  const options = mixed
    ? [...(probeTotals?.by_currency ?? [])].sort((a, b) => b.spans - a.spans).map((c) => c.currency)
    : [];
  const effective = mixed
    ? chosen && options.includes(chosen)
      ? chosen
      : (options[0] ?? null)
    : null;
  const gate = probe.status === "ready" ? (effective ?? "single") : "wait";
  const scoped = effective ? { ...range, currency: effective } : range;
  const pending = <T,>() => new Promise<{ data: T }>(() => {}); // resolves once the probe is known

  const [selected, retrySelected] = useWidget(`fin-dash-sel|${key}|${gate}`, () =>
    effective
      ? getFinOpsDashboard(scoped)
      : pending<Awaited<ReturnType<typeof getFinOpsDashboard>>["data"]>(),
  );
  const dash = mixed ? selected : probe;
  const retryDash = mixed ? retrySelected : retryProbe;
  const [series, retrySeries] = useWidget(`fin-series|${key}|${gate}`, () =>
    gate === "wait"
      ? pending<Awaited<ReturnType<typeof getFinOpsTimeseries>>["data"]>()
      : getFinOpsTimeseries(scoped),
  );
  const [bySystem, retryBySystem] = useWidget(`fin-sys|${key}|${gate}`, () =>
    gate === "wait"
      ? pending<Awaited<ReturnType<typeof getFinOpsBreakdown>>["data"]>()
      : getFinOpsBreakdown({ ...scoped, dimension: "ai_system", limit: 10 }),
  );
  const [budgets, retryBudgets] = useWidget(`fin-bud|${key}`, () => getFinOpsBudgets());

  const totals = dash.status === "ready" ? dash.data.totals : null;
  const currency = currencyOf(totals);
  const measured = measuredSpend(totals);
  const coverage = dash.status === "ready" ? dash.data.coverage : null;
  const pressure = budgets.status === "ready" ? budgets.data.summary : null;

  const attention: AttentionItem[] = [];
  const failed: string[] = [];
  if (budgets.status === "error") failed.push("budgets");
  if (dash.status === "error" || probe.status === "error") failed.push("spend");
  if (pressure && pressure.exceeded > 0) {
    attention.push({
      sourceKey: "budget:exceeded",
      kind: "in_scope",
      title: `${pressure.exceeded} budget${pressure.exceeded === 1 ? "" : "s"} over limit`,
      severity: "HIGH",
      href: "/finops/budgets",
    });
  }
  if (pressure && pressure.warning > 0) {
    attention.push({
      sourceKey: "budget:warning",
      kind: "in_scope",
      title: `${pressure.warning} budget${pressure.warning === 1 ? "" : "s"} past warning threshold`,
      severity: "MEDIUM",
      href: "/finops/budgets",
    });
  }
  if (totals && totals.unavailable_cost_count > 0) {
    attention.push({
      sourceKey: "cost:unpriced",
      kind: "in_scope",
      title: `${totals.unavailable_cost_count} calls have no price`,
      severity: "MEDIUM",
      href: "/finops",
    });
  }
  if (mixed) {
    attention.push({
      sourceKey: "cost:mixed-currency",
      kind: "in_scope",
      title: `Spend is recorded in ${options.join(" and ")}; shown one currency at a time`,
      severity: "LOW",
      href: "/finops",
    });
  }

  return (
    <DashboardShell
      title="AI economics"
      subtitle="What AI costs, what drives it and which budgets are at risk."
      scope="Current organization, financial metadata only"
      period={period}
      onPeriodChange={setPeriod}
    >
      {options.length > 1 ? (
        <label className="flex items-center gap-2 text-xs text-ink-500">
          <span>Currency</span>
          <select
            aria-label="Currency"
            value={effective ?? ""}
            onChange={(e) => setChosen(e.target.value)}
            className="rounded-md border border-base-200 bg-base-50 px-2 py-1 text-xs text-ink-700"
          >
            {options.map((code) => (
              <option key={code} value={code}>
                {code}
              </option>
            ))}
          </select>
          <span>Currencies are never combined.</span>
        </label>
      ) : null}
      <section aria-label="Key metrics" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Kpi
          title="Known measured spend"
          value={
            dash.status !== "ready"
              ? "…"
              : measured === null
                ? "Unavailable"
                : formatAmount(measured, currency)
          }
          detail={
            totals && totals.estimated_cost !== null
              ? `billed + metered${effective ? ` · ${effective} only` : ""} · ≈ ${formatAmount(totals.estimated_cost, currency)} estimated, separate`
              : `billed + metered${effective ? ` · ${effective} only` : ""}`
          }
          href="/finops"
        />
        <Kpi
          title="Budget exceptions"
          value={pressure ? String(pressure.exceeded + pressure.warning) : "…"}
          detail={
            pressure
              ? `${pressure.exceeded} over limit · ${pressure.warning} past warning · current window`
              : undefined
          }
          tone={pressure && pressure.exceeded > 0 ? "danger" : "neutral"}
          href="/finops/budgets"
        />
        <Kpi
          title="Cost per recorded trajectory"
          value={
            !totals
              ? "…"
              : totals.avg_cost_per_trajectory === null
                ? "Unavailable"
                : formatAmount(totals.avg_cost_per_trajectory, currency)
          }
          detail={
            totals
              ? `over ${totals.known_cost_trajectories} of ${totals.trajectories} trajectories with known cost; not cost per business outcome`
              : undefined
          }
          href="/finops"
        />
        <Kpi
          title="Cost coverage"
          value={
            !coverage
              ? "…"
              : coverage.cost_coverage_pct === null
                ? "Unavailable"
                : `${coverage.cost_coverage_pct.toFixed(1)}%`
          }
          detail={coverage ? `of ${coverage.span_count} observed spans are priced` : undefined}
          href="/finops"
        />
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <Panel
          title="Known cost over time"
          description={
            effective
              ? `Known cost per bucket, ${effective} only.`
              : "Combined known cost per bucket."
          }
        >
          <WidgetBody state={series} label="spend trend" onRetry={retrySeries}>
            {(data) =>
              data.points.length === 0 ? (
                <p className="text-sm text-ink-500">No priced usage in this period.</p>
              ) : (
                <TrendLineChart
                  title={`Cost (${currency ?? effective ?? "currency unknown"})`}
                  data={data.points.flatMap((p) =>
                    p.timestamp ? [{ timestamp: p.timestamp, value: p.cost }] : [],
                  )}
                />
              )
            }
          </WidgetBody>
        </Panel>
        <AttentionQueue items={attention} failedSources={failed} viewAllHref="/finops" />
      </div>

      <Panel
        title="Top AI systems by known cost"
        actions={
          <Link href="/finops" className="text-sm font-semibold text-accent-700">
            Open FinOps
          </Link>
        }
      >
        <WidgetBody state={bySystem} label="cost by AI system" onRetry={retryBySystem}>
          {(data) =>
            data.items.length === 0 ? (
              <p className="text-sm text-ink-500">No attributed spend in this period.</p>
            ) : (
              <Table
                compact
                columns={["AI system", "Known cost", "Estimated", "Unpriced calls"]}
                rows={data.items.map((item) => [
                  item.label ?? "Unattributed",
                  formatAmount(item.cost, item.currency),
                  item.estimated_cost === null
                    ? "—"
                    : `≈ ${formatAmount(item.estimated_cost, item.currency)}`,
                  `${item.unpriced_calls} of ${item.calls}`,
                ])}
              />
            )
          }
        </WidgetBody>
      </Panel>
      {probe.status === "error" || dash.status === "error" || budgets.status === "error" ? (
        <button
          type="button"
          className="text-xs font-semibold text-accent-700"
          onClick={() => {
            retryProbe();
            retryDash();
            retryBudgets();
          }}
        >
          Retry loading economics
        </button>
      ) : null}
    </DashboardShell>
  );
}
