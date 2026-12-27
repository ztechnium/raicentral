"use client";

import { useState } from "react";
import { Activity, Coins, Gauge, Layers, Receipt, ShieldAlert } from "lucide-react";
import { usePeriod } from "@/components/dashboard/dashboard-shell";
import { WidgetBody } from "@/components/dashboard/widget-body";
import {
  AttentionPanel,
  BudgetUtilization,
  DashboardHeader,
  DataQualityIndicator,
  DistributionChart,
  MetricCard,
  RankedBreakdown,
  TimeSeriesChart,
  type BudgetRow,
  type RankedRow,
  type TimeSeriesPoint,
} from "@/components/dashboard/v2";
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
import { formatAmount, formatCount, formatTokens } from "@/lib/finops-format";
import { formatUnitValue } from "@/lib/finops-insights";
import type { FinOpsBudgetItem } from "@/lib/types";

const DIMENSIONS = [
  { id: "ai_system", label: "AI systems" },
  { id: "agent", label: "Agents" },
  { id: "model", label: "Models" },
  { id: "provider", label: "Providers" },
  { id: "tool", label: "Tools" },
] as const;

function budgetRow(b: FinOpsBudgetItem): BudgetRow {
  const format = (n: number) => formatUnitValue(n, b.unit);
  const p = b.projection;
  return {
    id: b.budget_id,
    name: b.name,
    scope: b.ai_system_name ?? b.tool_name ?? b.scope_type,
    limit: b.limit_value,
    consumed: b.window?.usage ?? 0,
    reserved: b.window?.reserved ?? 0,
    remaining: b.window?.headroom ?? 0,
    utilizationPct: b.window?.utilization_pct ?? null,
    status: b.status,
    format,
    projection:
      p && p.status === "projected" && p.projected_utilization_pct !== null
        ? `projected ${p.projected_utilization_pct.toFixed(0)}% by window end`
        : null,
  };
}

/** AI economics and budget control. All figures come from the canonical FinOps queries. */
export function FinancialDashboard() {
  const { period, range, setPeriod } = usePeriod();
  const key = `${useDashboardKey("financial")}|${period}`;
  const [dimension, setDimension] = useState<string>("ai_system");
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
  const [ranked, retryRanked] = useWidget(`fin-rank|${key}|${gate}|${dimension}`, () =>
    gate === "wait"
      ? pending<Awaited<ReturnType<typeof getFinOpsBreakdown>>["data"]>()
      : getFinOpsBreakdown({ ...scoped, dimension, limit: 10 }),
  );
  const [budgets, retryBudgets] = useWidget(`fin-bud|${key}`, () => getFinOpsBudgets());

  const totals = dash.status === "ready" ? dash.data.totals : null;
  const coverage = dash.status === "ready" ? dash.data.coverage : null;
  const comparison = dash.status === "ready" ? dash.data.comparison : null;
  const currency = currencyOf(totals);
  const measured = measuredSpend(totals);
  const pressure = budgets.status === "ready" ? budgets.data.summary : null;
  const loading = dash.status !== "ready";
  const money = (n: number | null | undefined) => formatAmount(n ?? null, currency);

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

  const points: TimeSeriesPoint[] =
    series.status === "ready"
      ? series.data.points.flatMap((p) =>
          p.timestamp
            ? [
                {
                  date: p.timestamp,
                  values: {
                    billed: p.billed_cost,
                    metered: p.metered_cost,
                    estimated: p.estimated_cost,
                    tokens: p.tokens,
                    trajectories: p.trajectories,
                  },
                },
              ]
            : [],
        )
      : [];

  const rankedRows: RankedRow[] =
    ranked.status === "ready"
      ? ranked.data.items.map((i, n) => ({
          id: `${i.key ?? "none"}-${n}`,
          label: i.label ?? "Unattributed",
          metrics: {
            cost: i.cost,
            tokens: i.tokens,
            trajectories: i.trajectories,
            avg: i.avg_cost_per_trajectory,
            coverage: i.calls > 0 ? (100 * i.priced_calls) / i.calls : null,
          },
          cells: {
            cost: formatAmount(i.cost, i.currency ?? currency),
            tokens: i.tokens === null ? "—" : formatTokens(i.tokens),
            trajectories: formatCount(i.trajectories),
            avg:
              i.avg_cost_per_trajectory === null
                ? "—"
                : formatAmount(i.avg_cost_per_trajectory, i.currency ?? currency),
            coverage: i.calls > 0 ? `${((100 * i.priced_calls) / i.calls).toFixed(0)}%` : "—",
          },
        }))
      : [];

  const spanCounts = totals?.span_counts;
  const change = comparison?.like_for_like ? comparison.total_cost_change_pct : null;

  return (
    <div className="space-y-3">
      <DashboardHeader
        title="AI economics"
        scope="Current organization, financial metadata only"
        period={period}
        onPeriodChange={setPeriod}
        selects={
          options.length > 1
            ? [
                {
                  id: "currency",
                  label: "Currency",
                  value: effective ?? "",
                  options: options.map((c) => ({ value: c, label: c })),
                  onChange: setChosen,
                },
              ]
            : []
        }
        extra={
          effective ? (
            <span className="text-[11px] text-ink-500">Currencies are never combined.</span>
          ) : null
        }
      />

      <section
        aria-label="Key metrics"
        className="grid grid-cols-2 gap-3 lg:grid-cols-3 2xl:grid-cols-6"
      >
        <MetricCard
          title="Known expenditure"
          icon={Coins}
          value={loading ? "…" : measured === null ? "Unavailable" : money(measured)}
          support={
            totals && totals.estimated_cost !== null
              ? `measured · ≈ ${money(totals.estimated_cost)} estimated, separate`
              : `billed + metered${effective ? ` · ${effective}` : ""}`
          }
          trend={{ pct: change, goodWhen: "down" }}
          quality={
            loading
              ? undefined
              : measured === null
                ? "unavailable"
                : totals && !totals.cost_complete
                  ? "partial"
                  : "measured"
          }
          href="/finops"
        />
        <MetricCard
          title="Tokens"
          icon={Layers}
          value={
            loading
              ? "…"
              : totals?.total_tokens == null
                ? "Unavailable"
                : formatTokens(totals.total_tokens)
          }
          support={
            totals?.input_tokens != null && totals.output_tokens != null
              ? `${formatTokens(totals.input_tokens)} in · ${formatTokens(totals.output_tokens)} out${totals.cached_tokens ? ` · ${formatTokens(totals.cached_tokens)} cached` : ""}`
              : undefined
          }
          href="/finops"
        />
        <MetricCard
          title="Trajectories"
          icon={Activity}
          value={loading ? "…" : formatCount(totals?.trajectories ?? 0)}
          support={totals ? `${totals.model_calls} model calls` : undefined}
          href="/finops"
        />
        <MetricCard
          title="Avg cost / trajectory"
          icon={Receipt}
          value={
            loading
              ? "…"
              : totals?.avg_cost_per_trajectory == null
                ? "Unavailable"
                : money(totals.avg_cost_per_trajectory)
          }
          support={
            totals
              ? `${totals.known_cost_trajectories} of ${totals.trajectories} with known cost`
              : undefined
          }
          href="/finops"
        />
        <MetricCard
          title="Cost coverage"
          icon={Gauge}
          value={
            !coverage
              ? "…"
              : coverage.cost_coverage_pct === null
                ? "Unavailable"
                : `${coverage.cost_coverage_pct.toFixed(1)}%`
          }
          support={coverage ? `of ${coverage.span_count} spans priced` : undefined}
          progress={coverage?.cost_coverage_pct ?? null}
          href="/finops"
        />
        <MetricCard
          title="Budget exceptions"
          icon={ShieldAlert}
          value={pressure ? String(pressure.exceeded + pressure.warning) : "…"}
          support={
            pressure
              ? `${pressure.exceeded} over limit · ${pressure.warning} past warning`
              : undefined
          }
          tone={
            pressure && pressure.exceeded > 0
              ? "danger"
              : pressure && pressure.warning > 0
                ? "warn"
                : "neutral"
          }
          href="/finops/budgets"
        />
      </section>

      <WidgetBody state={series} label="consumption" onRetry={retrySeries}>
        {() => (
          <TimeSeriesChart
            title={`Consumption${effective ? ` · ${effective}` : currency ? ` · ${currency}` : ""}`}
            points={points}
            initialMetric="cost"
            metrics={[
              {
                id: "cost",
                label: "Cost",
                format: (v) => money(v),
                series: [
                  { key: "billed", label: "Billed" },
                  { key: "metered", label: "Metered" },
                  { key: "estimated", label: "Estimated" },
                ],
              },
              {
                id: "tokens",
                label: "Tokens",
                format: (v) => formatTokens(v),
                series: [{ key: "tokens", label: "Tokens (total)" }],
              },
              {
                id: "trajectories",
                label: "Trajectories",
                format: (v) => formatCount(v),
                series: [{ key: "trajectories", label: "Trajectories" }],
              },
              {
                id: "duration",
                label: "Execution duration",
                format: (v) => String(v),
                series: [],
                disabledReason: "Execution duration is not reported by FinOps.",
              },
            ]}
            emptyTitle="No priced usage in this period"
            emptyReason="Spend appears once governed agents make priced model or tool calls."
          />
        )}
      </WidgetBody>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        <div className="xl:col-span-8">
          <WidgetBody state={ranked} label="resource ranking" onRetry={retryRanked}>
            {() => (
              <RankedBreakdown
                title="Resource leaderboard"
                dimensions={[...DIMENSIONS]}
                dimension={dimension}
                onDimensionChange={setDimension}
                barMetric="cost"
                rows={rankedRows}
                columns={[
                  { id: "cost", header: "Cost", metric: "cost" },
                  { id: "tokens", header: "Tokens", metric: "tokens" },
                  { id: "trajectories", header: "Trajectories", metric: "trajectories" },
                  { id: "avg", header: "Avg / traj.", metric: "avg" },
                  { id: "coverage", header: "Coverage", metric: "coverage" },
                ]}
                emptyTitle="No attributed spend in this period"
                footer="Cost is known cost only; coverage is the share of calls with a price."
              />
            )}
          </WidgetBody>
        </div>
        <div className="space-y-3 xl:col-span-4">
          <WidgetBody state={budgets} label="budgets" onRetry={retryBudgets}>
            {(data) => (
              <BudgetUtilization
                rows={(data.items ?? []).map(budgetRow)}
                emptyAction={{ label: "Set up budgets", href: "/finops/budgets" }}
              />
            )}
          </WidgetBody>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
        <DistributionChart
          title="Cost by billing state"
          variant="bar"
          items={
            totals
              ? [
                  { key: "billed", label: "Billed", value: totals.billed_cost ?? 0 },
                  { key: "metered", label: "Metered", value: totals.metered_cost ?? 0 },
                  { key: "estimated", label: "Estimated", value: totals.estimated_cost ?? 0 },
                ]
              : []
          }
          emptyTitle="No priced usage"
        />
        <DistributionChart
          title="Attribution and pricing"
          variant="bar"
          totalLabel="spans"
          items={
            spanCounts
              ? [
                  { key: "billed", label: "Billed", value: spanCounts.billed },
                  { key: "metered", label: "Metered", value: spanCounts.metered },
                  { key: "estimated", label: "Estimated", value: spanCounts.estimated },
                  {
                    key: "unavailable",
                    label: "No price",
                    value: spanCounts.unavailable,
                    color: "var(--warn-600)",
                  },
                ]
              : []
          }
          emptyTitle="No spans observed"
        />
        <AttentionPanel
          title="Anomalies and budget alerts"
          items={attention}
          failedSources={failed}
          viewAllHref="/finops"
        />
      </div>

      <p className="flex items-center gap-2 text-[11px] text-ink-500">
        <DataQualityIndicator
          quality="measured"
          detail="Billed or metered by the provider or gateway"
        />
        <DataQualityIndicator
          quality="estimated"
          detail="Computed from list prices; kept separate"
        />
        <span>Estimated cost is never added to measured spend.</span>
      </p>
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
    </div>
  );
}
