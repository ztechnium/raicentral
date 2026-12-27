"use client";

import { useMemo } from "react";
import { Activity, Coins, Layers, Network, ShieldCheck, TriangleAlert } from "lucide-react";
import { DashLink as Link } from "@/components/dashboard/dash-link";
import { usePeriod } from "@/components/dashboard/dashboard-shell";
import { SetupEntry } from "@/components/dashboard/setup-entry";
import { WidgetBody } from "@/components/dashboard/widget-body";
import {
  AttentionPanel,
  DashboardHeader,
  DashboardEmptyState,
  DistributionChart,
  MetricCard,
  RankedBreakdown,
  TimeSeriesChart,
  type DistributionItem,
  type RankedRow,
} from "@/components/dashboard/v2";
import {
  getFinOpsBreakdown,
  getFinOpsDashboard,
  getGatewayTrafficShare,
  getPortfolioAiSystems,
  getPortfolioDashboard,
  getReportSummary,
  getRiskReport,
} from "@/lib/api";
import { normalizeSeverity, type AttentionItem } from "@/lib/dashboard/attention";
import { currencyOf } from "@/lib/dashboard/metrics";
import {
  PERIODS,
  buildAttentionQueue,
  budgetAttention,
  severityRank,
} from "@/lib/dashboard/overview";
import { useWidget } from "@/lib/dashboard/use-widget";
import { formatAmount, formatCount } from "@/lib/finops-format";
import { useOrganization } from "@/lib/hooks/use-auth";

const LIFECYCLE_LABEL: Record<string, string> = {
  PRODUCTION: "Production",
  PILOT: "Pilot",
  DEVELOPMENT: "Development",
  DRAFT: "Draft",
  SUSPENDED: "Suspended",
  RETIRED: "Retired",
};

const SEVERITY_COLOR: Record<string, string> = {
  critical: "var(--danger-600)",
  high: "var(--warn-600)",
  medium: "var(--chart-navy)",
  low: "var(--chart-navy-soft)",
  info: "var(--ink-300)",
};

function titleCase(value: string) {
  const text = value.replace(/_/g, " ").toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function count<T>(items: readonly T[], key: (item: T) => string) {
  const out = new Map<string, number>();
  for (const item of items) out.set(key(item), (out.get(key(item)) ?? 0) + 1);
  return out;
}

export function OrganizationAdminDashboard() {
  const { period, range, setPeriod } = usePeriod();
  const { activeOrganization } = useOrganization();
  const orgId = activeOrganization?.id ?? "";
  const key = `${orgId}|${period}`;

  const [summary, retrySummary] = useWidget(`summary|${key}`, () => getReportSummary(range));
  const [risk, retryRisk] = useWidget(`risk|${key}`, () => getRiskReport(range));
  const [finops, retryFinops] = useWidget(`finops|${key}`, () => getFinOpsDashboard(range));
  const [traffic] = useWidget(`traffic|${key}`, () => getGatewayTrafficShare(range));
  const [portfolio, retryPortfolio] = useWidget(`portfolio|${key}`, () =>
    orgId ? getPortfolioDashboard(orgId) : Promise.reject(new Error("No organization")),
  );
  const [inventory, retryInventory] = useWidget(`inventory|${key}`, () =>
    orgId ? getPortfolioAiSystems(orgId) : Promise.reject(new Error("No organization")),
  );

  // Spend by system is shown for ONE currency: with several, the most-observed one, labelled.
  const totals = finops.status === "ready" ? finops.data.totals : null;
  const mixed = totals?.currency === "MIXED";
  const spendCurrency = mixed
    ? ([...(totals?.by_currency ?? [])].sort((a, b) => b.spans - a.spans)[0]?.currency ?? null)
    : null;
  const gate = finops.status === "ready" ? (spendCurrency ?? "single") : "wait";
  const [spendBySystem, retrySpend] = useWidget(`spend|${key}|${gate}`, () =>
    gate === "wait"
      ? new Promise<never>(() => {})
      : getFinOpsBreakdown({
          ...range,
          dimension: "ai_system",
          limit: 10,
          ...(spendCurrency ? { currency: spendCurrency } : {}),
        }),
  );

  const attention = useMemo<AttentionItem[]>(() => {
    const merged = buildAttentionQueue(
      summary.status === "ready" ? summary.data.attention : null,
      risk.status === "ready" ? risk.data.attention : null,
      portfolio.status === "ready" ? portfolio.data.attention.items : null,
    ).concat(finops.status === "ready" ? budgetAttention(finops.data) : []);
    return [...merged]
      .sort((a, b) => severityRank(a.severity) - severityRank(b.severity))
      .map((item) => ({
        sourceKey: item.key,
        kind: "in_scope" as const,
        title: item.title,
        severity: normalizeSeverity(item.severity),
        dueAt: item.dueAt,
        href: item.href,
      }));
  }, [summary, risk, portfolio, finops]);
  const failed = (
    [
      ["reports", summary],
      ["risk", risk],
      ["portfolio", portfolio],
      ["spend", finops],
    ] as const
  )
    .filter(([, s]) => s.status === "error" || s.status === "forbidden")
    .map(([name]) => name);

  const metrics = portfolio.status === "ready" ? portfolio.data.summary.metrics : null;
  const runtime = portfolio.status === "ready" ? portfolio.data.runtime_activity : null;
  const governed =
    summary.status === "ready"
      ? summary.data.governed_actions.value
      : (runtime?.governed_actions ?? null);
  const currency = currencyOf(totals);

  const systems = inventory.status === "ready" ? inventory.data.items : null;
  const now = Date.now();
  const overdue =
    systems?.filter((s) => s.next_review_at && Date.parse(s.next_review_at) < now) ?? [];
  const gaps = systems?.filter((s) => s.missing_accountability) ?? [];

  const lifecycle: DistributionItem[] = systems
    ? [...count(systems, (s) => s.lifecycle).entries()].map(([k, v]) => ({
        key: k,
        label: LIFECYCLE_LABEL[k] ?? titleCase(k),
        value: v,
      }))
    : [];

  const assurance: DistributionItem[] =
    portfolio.status === "ready"
      ? Object.entries(portfolio.data.assurance_posture.by_status).map(([k, v]) => ({
          key: k,
          label: titleCase(k),
          value: v,
          color:
            k === "VALID"
              ? "var(--chart-teal)"
              : k === "FAILED" || k === "EXPIRED"
                ? "var(--danger-600)"
                : undefined,
        }))
      : [];
  const validPct =
    metrics && metrics.total_ai_systems > 0
      ? Math.round((100 * metrics.valid_assurance) / metrics.total_ai_systems)
      : null;

  const runtimeItems: DistributionItem[] = runtime
    ? [
        { key: "ALLOW", label: "Allowed", value: runtime.ALLOW ?? 0 },
        { key: "REQUIRE_APPROVAL", label: "Needed approval", value: runtime.REQUIRE_APPROVAL ?? 0 },
        { key: "DENY", label: "Denied", value: runtime.DENY ?? 0, color: "var(--danger-600)" },
      ]
    : [];

  const severity: DistributionItem[] =
    risk.status === "ready"
      ? (Object.entries(risk.data.severity_distribution) as [string, number][]).map(([k, v]) => ({
          key: k,
          label: titleCase(k),
          value: v,
          color: SEVERITY_COLOR[k],
        }))
      : [];

  const riskRows: RankedRow[] =
    risk.status === "ready"
      ? risk.data.risk_by_ai_system.slice(0, 8).map((r) => ({
          id: r.id,
          label: r.name,
          href: r.link || `/governance/registry/${r.id}`,
          metrics: { open: r.value },
          cells: { open: String(r.value), sev: r.severity ? titleCase(r.severity) : "—" },
        }))
      : [];

  const spendRows: RankedRow[] =
    spendBySystem.status === "ready"
      ? spendBySystem.data.items.map((i, n) => ({
          id: `${i.key ?? "none"}-${n}`,
          label: i.label ?? "Unattributed",
          href: i.key ? `/governance/registry/${i.key}` : undefined,
          metrics: { cost: i.cost },
          cells: { cost: formatAmount(i.cost, i.currency ?? spendCurrency ?? currency) },
        }))
      : [];

  const spendValue = !totals
    ? "…"
    : totals.currency === "MIXED"
      ? (totals.by_currency ?? [])
          .map((c) =>
            formatAmount(
              c.billed_cost === null && c.metered_cost === null
                ? null
                : (c.billed_cost ?? 0) + (c.metered_cost ?? 0),
              c.currency,
            ),
          )
          .join(" · ")
      : totals.actual_cost === null && totals.estimated_cost === null
        ? "Unavailable"
        : formatAmount(totals.actual_cost ?? 0, totals.currency);

  const setup = useMemo(() => {
    if (portfolio.status !== "ready") return null;
    const items = [
      {
        label: "Register an AI system",
        done: portfolio.data.summary.metrics.total_ai_systems > 0,
        href: "/governance/registry",
      },
      {
        label: "Run your first governed action",
        done: (portfolio.data.runtime_activity.governed_actions ?? 0) > 0,
        href: "/app/onboarding",
      },
    ];
    return items.every((i) => i.done) ? null : items;
  }, [portfolio]);

  const gwShare = traffic.status === "ready" ? traffic.data.share_pct : null;
  const loadingMetrics = portfolio.status === "loading";

  return (
    <div className="space-y-3">
      <DashboardHeader
        title="AI Governance Overview"
        scope={`${activeOrganization?.name ?? "No organization selected"}, all AI systems`}
        period={period}
        onPeriodChange={setPeriod}
      />

      <SetupEntry />
      {setup ? (
        <section
          aria-label="Setup checklist"
          className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-lg border border-accent-200 bg-accent-50 px-3 py-2 text-sm"
        >
          <span className="font-semibold text-ink-900">Finish setting up</span>
          {setup.map((item) =>
            item.done ? (
              <span key={item.label} className="text-ink-500 line-through">
                ✓ {item.label}
              </span>
            ) : (
              <Link key={item.label} href={item.href} className="font-semibold text-accent-700">
                ○ {item.label} →
              </Link>
            ),
          )}
        </section>
      ) : null}

      <section
        aria-label="Key metrics"
        className="grid grid-cols-2 gap-3 lg:grid-cols-3 2xl:grid-cols-6"
      >
        <MetricCard
          title="AI systems"
          icon={Layers}
          value={
            metrics
              ? String(metrics.total_ai_systems)
              : summary.status === "ready"
                ? String(summary.data.ai_systems_governed.value)
                : loadingMetrics
                  ? "…"
                  : "Unavailable"
          }
          support={metrics ? `${metrics.active_ai_systems} active registered` : undefined}
          href="/governance/registry"
        />
        <MetricCard
          title="Governed actions"
          icon={Activity}
          value={
            governed === null
              ? summary.status === "loading"
                ? "…"
                : "Unavailable"
              : formatCount(governed)
          }
          support={PERIODS[period].label}
          href="/runtime/trajectories"
        />
        <MetricCard
          title="Critical & high findings"
          icon={TriangleAlert}
          value={
            risk.status === "ready"
              ? String(risk.data.critical_findings + risk.data.high_findings)
              : risk.status === "loading"
                ? "…"
                : "Unavailable"
          }
          support={
            risk.status === "ready"
              ? `${risk.data.critical_findings} critical · ${risk.data.high_findings} high · open`
              : undefined
          }
          tone={
            risk.status === "ready"
              ? risk.data.critical_findings > 0
                ? "danger"
                : risk.data.high_findings > 0
                  ? "warn"
                  : "neutral"
              : "neutral"
          }
          href="/risk/findings?status=OPEN"
        />
        <MetricCard
          title="Valid assurance coverage"
          icon={ShieldCheck}
          value={validPct === null ? (loadingMetrics ? "…" : "Unavailable") : `${validPct}%`}
          support={
            metrics
              ? `${metrics.valid_assurance} of ${metrics.total_ai_systems} systems`
              : undefined
          }
          progress={validPct}
          href="/portfolio"
        />
        <MetricCard
          title={`Expenditure · ${PERIODS[period].label}`}
          icon={Coins}
          value={spendValue}
          support={mixed ? "Per currency, never combined" : "billed + metered"}
          quality={totals ? (totals.cost_complete ? "measured" : "partial") : undefined}
          tone={
            finops.status === "ready" && finops.data.budget_pressure.exceeded > 0
              ? "danger"
              : "neutral"
          }
          href="/finops"
        />
        <MetricCard
          title="Gateway traffic share"
          icon={Network}
          value={
            gwShare === null ? (traffic.status === "loading" ? "…" : "Unavailable") : `${gwShare}%`
          }
          support={
            traffic.status === "ready" && gwShare !== null
              ? `${traffic.data.via_gateway} of ${traffic.data.observed_ai_connections} observed connections`
              : traffic.status === "ready"
                ? "No network telemetry observed"
                : traffic.status === "forbidden"
                  ? "Not permitted for your role"
                  : undefined
          }
          progress={gwShare}
          href="/reports"
        />
      </section>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        <div className="xl:col-span-8">
          <WidgetBody state={risk} label="findings over time" onRetry={retryRisk}>
            {(data) => (
              <TimeSeriesChart
                title="New findings over time"
                points={data.finding_trends.map((p) => ({
                  date: p.timestamp,
                  values: { findings: p.value },
                }))}
                metrics={[
                  {
                    id: "findings",
                    label: "Findings",
                    format: (v) => String(Math.round(v)),
                    series: [{ key: "findings", label: "New findings" }],
                  },
                ]}
                height={220}
                emptyTitle="No findings were raised in this period"
              />
            )}
          </WidgetBody>
        </div>
        <div className="xl:col-span-4">
          <AttentionPanel
            title="Executive attention"
            items={attention}
            failedSources={failed}
            viewAllHref="/portfolio"
          />
          {failed.length > 0 ? (
            <button
              type="button"
              className="mt-1 text-xs font-semibold text-accent-700 underline"
              onClick={() => {
                retrySummary();
                retryRisk();
                retryFinops();
                retryPortfolio();
              }}
            >
              Retry
            </button>
          ) : null}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
        <WidgetBody state={inventory} label="lifecycle" onRetry={retryInventory}>
          {() => (
            <DistributionChart
              title="Lifecycle"
              items={lifecycle}
              emptyTitle="No AI systems registered"
            />
          )}
        </WidgetBody>
        <DistributionChart
          title="Findings by severity"
          variant="bar"
          items={severity}
          emptyTitle="No open findings"
        />
        <DistributionChart
          title="Assurance coverage"
          variant="bar"
          items={assurance}
          emptyTitle="No assurance records"
        />
        <DistributionChart
          title="Runtime decisions"
          variant="bar"
          totalLabel="actions"
          items={runtimeItems}
          emptyTitle="No governed actions"
        />
      </div>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
        <WidgetBody state={risk} label="AI systems by risk" onRetry={retryRisk}>
          {() => (
            <RankedBreakdown
              title="Systems ranked by risk"
              barMetric="open"
              rows={riskRows}
              columns={[
                { id: "open", header: "Open findings", metric: "open" },
                { id: "sev", header: "Highest severity" },
              ]}
              emptyTitle="No AI systems have open findings"
            />
          )}
        </WidgetBody>
        <WidgetBody state={spendBySystem} label="spend by system" onRetry={retrySpend}>
          {() => (
            <RankedBreakdown
              title={`Spend by AI system${spendCurrency ? ` · ${spendCurrency}` : ""}`}
              barMetric="cost"
              rows={spendRows}
              columns={[{ id: "cost", header: "Known cost", metric: "cost" }]}
              emptyTitle="No attributed spend in this period"
              footer={
                mixed
                  ? "Several currencies are recorded; this view shows one and never combines them."
                  : undefined
              }
            />
          )}
        </WidgetBody>
      </div>

      <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
        <section
          aria-label="Missing accountability"
          className="rounded-lg border border-base-200 bg-base-50 p-3"
        >
          <h2 className="mb-1 text-sm font-semibold text-ink-900">
            Ownership gaps
            {systems ? (
              <span className="ml-1.5 font-mono text-xs text-ink-500">{gaps.length}</span>
            ) : null}
          </h2>
          {!systems ? (
            <p className="text-xs text-ink-500">
              {inventory.status === "loading" ? "Loading…" : "Unavailable"}
            </p>
          ) : gaps.length === 0 ? (
            <DashboardEmptyState
              title="Every system has an accountable owner"
              className="min-h-[64px]"
            />
          ) : (
            <ul className="divide-y divide-base-200 text-xs">
              {gaps.slice(0, 5).map((s) => (
                <li key={s.ai_system_id} className="py-1.5">
                  <Link
                    href={`/governance/registry/${s.ai_system_id}`}
                    className="font-medium text-ink-900 hover:text-accent-700"
                  >
                    {s.name}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>
        <section
          aria-label="Overdue reviews"
          className="rounded-lg border border-base-200 bg-base-50 p-3"
        >
          <h2 className="mb-1 text-sm font-semibold text-ink-900">
            Overdue reviews
            <span className="ml-1.5 font-mono text-xs text-ink-500">
              {metrics ? metrics.overdue_reviews : systems ? overdue.length : ""}
            </span>
          </h2>
          {!systems ? (
            <p className="text-xs text-ink-500">
              {inventory.status === "loading" ? "Loading…" : "Unavailable"}
            </p>
          ) : overdue.length === 0 && metrics && metrics.overdue_reviews > 0 ? (
            <p className="text-xs text-ink-700">
              {metrics.overdue_reviews} governance review
              {metrics.overdue_reviews === 1 ? " is" : "s are"} overdue.{" "}
              <Link href="/risk/reviews" className="font-semibold text-accent-700">
                Open reviews →
              </Link>
            </p>
          ) : overdue.length === 0 ? (
            <DashboardEmptyState title="No reviews are overdue" className="min-h-[64px]" />
          ) : (
            <ul className="divide-y divide-base-200 text-xs">
              {overdue.slice(0, 5).map((s) => (
                <li key={s.ai_system_id} className="flex justify-between gap-2 py-1.5">
                  <Link
                    href={`/governance/registry/${s.ai_system_id}`}
                    className="truncate font-medium text-ink-900 hover:text-accent-700"
                  >
                    {s.name}
                  </Link>
                  <span className="shrink-0 text-ink-500">
                    due {new Date(s.next_review_at as string).toLocaleDateString()}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
        <section
          aria-label="Critical incidents"
          className="rounded-lg border border-base-200 bg-base-50 p-3"
        >
          <h2 className="mb-1 text-sm font-semibold text-ink-900">Critical incidents</h2>
          {!metrics ? (
            <p className="text-xs text-ink-500">{loadingMetrics ? "Loading…" : "Unavailable"}</p>
          ) : (
            <>
              <p className="font-mono text-2xl font-semibold text-ink-900">
                {metrics.critical_incidents}
              </p>
              <p className="text-[11px] text-ink-500">of {metrics.open_incidents} open incidents</p>
              <Link
                href="/risk/incidents"
                className="mt-1 inline-block text-xs font-semibold text-accent-700"
              >
                Open incidents →
              </Link>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
