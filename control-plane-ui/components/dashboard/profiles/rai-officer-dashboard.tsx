"use client";

import { useState } from "react";
import {
  Activity,
  Gauge,
  GitPullRequestArrow,
  OctagonX,
  ShieldAlert,
  TriangleAlert,
} from "lucide-react";
import { DashLink as Link } from "@/components/dashboard/dash-link";
import { usePeriod } from "@/components/dashboard/dashboard-shell";
import { WidgetBody } from "@/components/dashboard/widget-body";
import {
  AttentionPanel,
  DashboardEmptyState,
  DashboardHeader,
  DistributionChart,
  MetricCard,
  RankedBreakdown,
  TimeSeriesChart,
  type DistributionItem,
  type RankedRow,
} from "@/components/dashboard/v2";
import {
  getApprovalRequests,
  getAssuranceReport,
  getPolicyRecommendations,
  getPolicyReport,
  getReportSummary,
  getRiskReport,
  getRuntimeReport,
} from "@/lib/api";
import { normalizeSeverity, type AttentionItem } from "@/lib/dashboard/attention";
import { useDashboardKey } from "@/lib/dashboard/use-dashboard-key";
import { useWidget } from "@/lib/dashboard/use-widget";
import { formatCount } from "@/lib/finops-format";

// The report endpoints already return percentages (0-100).
const pct = (v: number) => `${v.toFixed(1)}%`;
const titleCase = (v: string) => {
  const t = v.replace(/_/g, " ").toLowerCase();
  return t.charAt(0).toUpperCase() + t.slice(1);
};
const SEV: Record<string, string> = {
  critical: "var(--danger-600)",
  high: "var(--warn-600)",
  medium: "var(--chart-navy)",
  low: "var(--chart-navy-soft)",
  info: "var(--ink-300)",
};

const RISK_DIMENSIONS = [
  { id: "system", label: "AI systems" },
  { id: "agent", label: "Agents" },
  { id: "model", label: "Models" },
  { id: "tool", label: "Tools" },
] as const;

/** Continuous governance and runtime risk. Counts come straight from the report endpoints. */
export function RaiOfficerDashboard() {
  const { period, range, setPeriod } = usePeriod();
  const key = `${useDashboardKey("rai_officer")}|${period}`;
  const [dimension, setDimension] = useState<string>("system");
  const [risk, retryRisk] = useWidget(`rai-risk|${key}`, () => getRiskReport(range));
  const [summary, retrySummary] = useWidget(`rai-sum|${key}`, () => getReportSummary(range));
  const [policy, retryPolicy] = useWidget(`rai-pol|${key}`, () => getPolicyReport(range));
  const [runtime, retryRuntime] = useWidget(`rai-run|${key}`, () => getRuntimeReport(range));
  const [assurance, retryAssurance] = useWidget(`rai-asr|${key}`, () => getAssuranceReport(range));
  // Existing approval rules decide what is actionable for this caller.
  const [mine, retryMine] = useWidget(`rai-appr|${key}`, () =>
    getApprovalRequests({ view: "needs_my_decision" }),
  );
  const [recs] = useWidget(`rai-recs|${key}`, () => getPolicyRecommendations({ limit: 25 }));

  const attention: AttentionItem[] = [];
  const failed: string[] = [];
  for (const [name, s] of [
    ["risk report", risk],
    ["summary report", summary],
    ["approvals", mine],
  ] as const) {
    if (s.status === "error") failed.push(name);
  }
  if (mine.status === "ready") {
    for (const request of mine.data) {
      attention.push({
        sourceKey: `approval:${request.id}`,
        kind: "my_work",
        title: `Approval: ${request.tool_name ?? request.action_type}`,
        severity: normalizeSeverity(request.risk_tier),
        createdAt: request.created_at,
        href: `/governance/approvals/${request.id}`,
      });
    }
  }
  for (const source of [
    risk.status === "ready" ? risk.data.attention : [],
    summary.status === "ready" ? summary.data.attention : [],
  ]) {
    for (const item of source) {
      attention.push({
        sourceKey: `${item.source_type}:${item.source_id}`,
        kind: "in_scope",
        title: item.title,
        severity: normalizeSeverity(item.severity),
        dueAt: item.due_at,
        createdAt: item.created_at,
        href:
          ("drill_down" in item ? (item.drill_down as string | null | undefined) : null) || "/risk",
      });
    }
  }

  const r = risk.status === "ready" ? risk.data : null;
  const a = assurance.status === "ready" ? assurance.data : null;
  const p = policy.status === "ready" ? policy.data : null;
  const rt = runtime.status === "ready" ? runtime.data : null;
  const pending = mine.status === "ready" ? mine.data.length : null;

  const severityItems: DistributionItem[] = r
    ? (Object.entries(r.severity_distribution) as [string, number][]).map(([k, v]) => ({
        key: k,
        label: titleCase(k),
        value: v,
        color: SEV[k],
      }))
    : [];
  const categoryItems: DistributionItem[] = r
    ? Object.entries(r.category_distribution).map(([k, v]) => ({
        key: k,
        label: titleCase(k),
        value: v,
      }))
    : [];
  const policyItems: DistributionItem[] = p
    ? [
        { key: "allow", label: "Allow", value: p.effects.allow },
        { key: "monitor", label: "Monitor", value: p.effects.monitor },
        {
          key: "require_approval",
          label: "Require approval",
          value: p.effects.require_approval,
          color: "var(--warn-600)",
        },
        { key: "deny", label: "Deny", value: p.effects.deny, color: "var(--danger-600)" },
        { key: "suspend", label: "Suspend", value: p.effects.suspend, color: "var(--danger-600)" },
      ]
    : [];
  // Enforcement outcomes are what the runtime did, separate from what policy evaluated.
  const enforcementItems: DistributionItem[] = rt
    ? [
        { key: "denied", label: "Denied", value: rt.denied, color: "var(--danger-600)" },
        {
          key: "approvals",
          label: "Sent for approval",
          value: rt.approvals_required,
          color: "var(--warn-600)",
        },
        {
          key: "suspensions",
          label: "Runtime suspensions",
          value: rt.runtime_suspensions,
          color: "var(--danger-600)",
        },
      ]
    : [];
  const assuranceItems: DistributionItem[] = a
    ? [
        { key: "valid", label: "Valid", value: a.valid_assurance, color: "var(--chart-teal)" },
        {
          key: "conditional",
          label: "Conditional",
          value: a.conditional_assurance,
          color: "var(--warn-600)",
        },
        {
          key: "expired",
          label: "Expired",
          value: a.expired_assurance,
          color: "var(--danger-600)",
        },
        { key: "failed", label: "Failed", value: a.failed_assurance, color: "var(--danger-600)" },
      ]
    : [];

  const rankSource = r
    ? {
        system: r.risk_by_ai_system,
        agent: r.risk_by_agent,
        model: r.risk_by_model,
        tool: r.risk_by_tool,
      }[dimension as "system"]
    : [];
  const rankRows: RankedRow[] = (rankSource ?? []).slice(0, 8).map((item) => ({
    id: item.id,
    label: item.name,
    href: dimension === "system" ? (item.link ?? `/governance/registry/${item.id}`) : undefined,
    metrics: { open: item.value },
    cells: { open: String(item.value), sev: item.severity ? titleCase(item.severity) : "—" },
  }));

  const recItems = recs.status === "ready" ? recs.data.items : null;

  return (
    <div className="space-y-3">
      <DashboardHeader
        title="Responsible AI operations"
        scope="Current organization"
        period={period}
        onPeriodChange={setPeriod}
      />

      <section
        aria-label="Key metrics"
        className="grid grid-cols-2 gap-3 lg:grid-cols-3 2xl:grid-cols-6"
      >
        <MetricCard
          title="Open critical + high"
          icon={TriangleAlert}
          value={r ? String(r.critical_findings + r.high_findings) : "…"}
          support={
            r
              ? `${r.critical_findings} critical · ${r.high_findings} high · finding records`
              : undefined
          }
          tone={
            r && r.critical_findings > 0 ? "danger" : r && r.high_findings > 0 ? "warn" : "neutral"
          }
          href="/risk/findings"
        />
        <MetricCard
          title="New findings"
          icon={ShieldAlert}
          value={r ? String(r.new_findings) : "…"}
          support="created in the period"
          href="/risk/findings"
        />
        <MetricCard
          title="Governed actions"
          icon={Activity}
          value={
            summary.status === "ready" ? formatCount(summary.data.governed_actions.value) : "…"
          }
          support="receipts; not evaluations or outcomes"
          href="/runtime/trajectories"
        />
        <MetricCard
          title="Policy denial · intervention"
          icon={Gauge}
          value={p ? `${pct(p.deny_rate)} · ${pct(p.intervention_rate)}` : "…"}
          support={p ? `of ${formatCount(p.evaluations)} policy evaluations` : undefined}
          href="/governance/policies"
        />
        <MetricCard
          title="Pending your approval"
          icon={GitPullRequestArrow}
          value={
            pending === null ? (mine.status === "loading" ? "…" : "Unavailable") : String(pending)
          }
          support="approvals you can decide"
          tone={pending ? "warn" : "neutral"}
          href="/governance/approvals"
        />
        <MetricCard
          title="Failed deployment gates"
          icon={OctagonX}
          value={
            a
              ? String(a.failed_deployment_gates)
              : assurance.status === "loading"
                ? "…"
                : "Unavailable"
          }
          support={
            a
              ? a.evaluation_pass_rate === null || a.evaluation_pass_rate === undefined
                ? "no gate evaluations in period"
                : `${pct(a.evaluation_pass_rate)} evaluation pass rate`
              : undefined
          }
          tone={a && a.failed_deployment_gates > 0 ? "danger" : "neutral"}
          href="/risk/gates"
        />
      </section>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        <div className="xl:col-span-8">
          <WidgetBody state={risk} label="finding trend" onRetry={retryRisk}>
            {(data) => (
              <TimeSeriesChart
                title="Findings created over time"
                points={data.finding_trends.map((t) => ({
                  date: t.timestamp,
                  values: { findings: t.value },
                }))}
                metrics={[
                  {
                    id: "findings",
                    label: "Findings",
                    format: (v) => String(Math.round(v)),
                    series: [{ key: "findings", label: "Created" }],
                  },
                ]}
                height={220}
                emptyTitle="No findings created in this period"
              />
            )}
          </WidgetBody>
        </div>
        <div className="xl:col-span-4">
          <AttentionPanel
            title="High-priority"
            items={attention}
            failedSources={failed}
            viewAllHref="/risk"
          />
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
        <DistributionChart
          title="Open findings by severity"
          variant="bar"
          items={severityItems}
          emptyTitle="No open findings"
        />
        <DistributionChart
          title="Risk by category"
          variant="bar"
          items={categoryItems}
          emptyTitle="No categorized findings"
        />
        <DistributionChart
          title="Policy decisions"
          variant="bar"
          totalLabel="evaluations"
          items={policyItems}
          emptyTitle="No policy evaluations"
        />
        <DistributionChart
          title="Enforcement outcomes"
          variant="bar"
          totalLabel="events"
          items={enforcementItems}
          emptyTitle="No interventions in this period"
        />
      </div>

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        <div className="xl:col-span-8">
          <WidgetBody state={risk} label="risk ranking" onRetry={retryRisk}>
            {() => (
              <RankedBreakdown
                title="Risk ranking"
                dimensions={[...RISK_DIMENSIONS]}
                dimension={dimension}
                onDimensionChange={setDimension}
                barMetric="open"
                rows={rankRows}
                columns={[
                  { id: "open", header: "Open findings", metric: "open" },
                  { id: "sev", header: "Highest severity" },
                ]}
                emptyTitle="Nothing is attributable on this dimension"
                emptyReason="Findings are only ranked where they can be attributed to it."
              />
            )}
          </WidgetBody>
        </div>
        <div className="space-y-3 xl:col-span-4">
          <DistributionChart
            title="Assurance status"
            items={assuranceItems}
            totalLabel="records"
            emptyTitle="No assurance records"
          />
          <section
            aria-label="Expiring exceptions and waivers"
            className="rounded-lg border border-base-200 bg-base-50 p-3"
          >
            <h2 className="mb-1 text-sm font-semibold text-ink-900">
              Expiring exceptions and waivers
            </h2>
            {a ? (
              <p className="text-xs text-ink-700">
                <span className="font-mono text-base font-semibold text-ink-900">
                  {a.expiring_exceptions + a.expiring_waivers}
                </span>{" "}
                expiring ({a.expiring_exceptions} exceptions, {a.expiring_waivers} waivers) ·{" "}
                {a.open_exceptions} open exceptions ·{" "}
                <Link href="/risk/exceptions" className="font-semibold text-accent-700">
                  Review
                </Link>
              </p>
            ) : (
              <p className="text-xs text-ink-500">
                {assurance.status === "loading" ? "Loading…" : "Unavailable"}
              </p>
            )}
          </section>
        </div>
      </div>

      <section
        aria-label="Policy recommendations"
        className="rounded-lg border border-base-200 bg-base-50 p-3"
      >
        <div className="mb-1 flex items-center justify-between">
          <h2 className="text-sm font-semibold text-ink-900">Policy recommendations</h2>
          <Link href="/risk/monitoring" className="text-xs font-semibold text-accent-700">
            Open monitoring
          </Link>
        </div>
        {!recItems ? (
          <p className="text-xs text-ink-500">
            {recs.status === "loading" ? "Loading…" : "Unavailable"}
          </p>
        ) : recItems.length === 0 ? (
          <DashboardEmptyState title="No policy recommendations" className="min-h-[64px]" />
        ) : (
          <ul className="divide-y divide-base-200 text-xs">
            {recItems.slice(0, 5).map((rec) => (
              <li key={rec.id} className="flex items-center justify-between gap-2 py-1.5">
                <Link
                  href="/risk/monitoring"
                  className="truncate font-medium text-ink-900 hover:text-accent-700"
                >
                  {rec.title}
                </Link>
                <span className="shrink-0 text-ink-500">
                  {titleCase(rec.status)} · confidence {(rec.confidence * 100).toFixed(0)}%
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>

      {[risk, summary, policy, runtime, assurance, mine].some((s) => s.status === "error") ? (
        <button
          type="button"
          className="text-xs font-semibold text-accent-700"
          onClick={() => {
            retryRisk();
            retrySummary();
            retryPolicy();
            retryRuntime();
            retryAssurance();
            retryMine();
          }}
        >
          Retry loading reports
        </button>
      ) : null}
    </div>
  );
}
