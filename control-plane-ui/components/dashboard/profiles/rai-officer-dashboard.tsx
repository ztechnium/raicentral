"use client";

import { DashLink as Link } from "@/components/dashboard/dash-link";
import { Panel } from "@/components/registry/panel";
import { Table } from "@/components/ui/table";
import { DashboardShell, usePeriod } from "@/components/dashboard/dashboard-shell";
import { AttentionQueue } from "@/components/dashboard/attention-queue";
import { WidgetBody } from "@/components/dashboard/widget-body";
import { Kpi } from "@/components/dashboard/widget-result";
import { TrendLineChart } from "@/components/reporting/trend-line-chart";
import { getPolicyReport, getReportSummary, getRiskReport } from "@/lib/api";
import { normalizeSeverity, type AttentionItem } from "@/lib/dashboard/attention";
import { useDashboardKey } from "@/lib/dashboard/use-dashboard-key";
import { useWidget } from "@/lib/dashboard/use-widget";

const pct = (v: number) => `${(v * 100).toFixed(1)}%`;

/** Continuous governance and runtime risk. Counts come straight from the report endpoints. */
export function RaiOfficerDashboard() {
  const { period, range, setPeriod } = usePeriod();
  const key = `${useDashboardKey("rai_officer")}|${period}`;
  const [risk, retryRisk] = useWidget(`rai-risk|${key}`, () => getRiskReport(range));
  const [summary, retrySummary] = useWidget(`rai-sum|${key}`, () => getReportSummary(range));
  const [policy, retryPolicy] = useWidget(`rai-pol|${key}`, () => getPolicyReport(range));

  const attention: AttentionItem[] = [];
  const failed: string[] = [];
  if (risk.status === "error") failed.push("risk report");
  if (summary.status === "error") failed.push("summary report");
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

  return (
    <DashboardShell
      title="Responsible AI operations"
      subtitle="Where risk occurs, whether controls are working and what needs intervention."
      scope="Current organization"
      period={period}
      onPeriodChange={setPeriod}
    >
      <section aria-label="Key metrics" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Kpi
          title="Open critical + high findings"
          value={
            risk.status === "ready"
              ? String(risk.data.critical_findings + risk.data.high_findings)
              : "…"
          }
          detail={
            risk.status === "ready"
              ? `${risk.data.critical_findings} critical · ${risk.data.high_findings} high · current, finding records not unique incidents`
              : undefined
          }
          tone={risk.status === "ready" && risk.data.critical_findings > 0 ? "danger" : "neutral"}
          href="/risk/findings"
        />
        <Kpi
          title="New findings"
          value={risk.status === "ready" ? String(risk.data.new_findings) : "…"}
          detail="created in the selected period"
          href="/risk/findings"
        />
        <Kpi
          title="Governed actions"
          value={summary.status === "ready" ? String(summary.data.governed_actions.value) : "…"}
          detail="receipts in the period; not evaluations or outcomes"
          href="/runtime/trajectories"
        />
        <Kpi
          title="Policy intervention rate"
          value={policy.status === "ready" ? pct(policy.data.intervention_rate) : "…"}
          detail={
            policy.status === "ready"
              ? `${pct(policy.data.deny_rate)} denied · of ${policy.data.evaluations} policy evaluations`
              : undefined
          }
          href="/governance/policies"
        />
      </section>

      <div className="grid gap-4 lg:grid-cols-2">
        <Panel
          title="Findings created over time"
          description="Findings created per bucket, not an open backlog."
        >
          <WidgetBody state={risk} label="finding trend" onRetry={retryRisk}>
            {(data) =>
              data.finding_trends.length === 0 ? (
                <p className="text-sm text-ink-500">No findings created in this period.</p>
              ) : (
                <TrendLineChart
                  title="Findings created"
                  data={data.finding_trends.map((p) => ({
                    timestamp: p.timestamp,
                    value: p.value,
                  }))}
                />
              )
            }
          </WidgetBody>
        </Panel>
        <AttentionQueue items={attention} failedSources={failed} viewAllHref="/risk" />
      </div>

      <Panel
        title="Highest-risk AI systems"
        actions={
          <Link href="/risk" className="text-sm font-semibold text-accent-700">
            Open risk
          </Link>
        }
      >
        <WidgetBody state={risk} label="risk by AI system" onRetry={retryRisk}>
          {(data) =>
            data.risk_by_ai_system.length === 0 ? (
              <p className="text-sm text-ink-500">No open findings on any AI system.</p>
            ) : (
              <Table
                compact
                columns={["AI system", "Highest severity", "Open findings"]}
                rows={data.risk_by_ai_system.slice(0, 8).map((item) => [
                  <Link
                    key={item.id}
                    href={item.link ?? `/governance/registry/${item.id}`}
                    className="font-semibold text-accent-700"
                  >
                    {item.name}
                  </Link>,
                  item.severity ?? "Unknown",
                  String(item.value),
                ])}
              />
            )
          }
        </WidgetBody>
      </Panel>
      {risk.status === "error" || summary.status === "error" || policy.status === "error" ? (
        <button
          type="button"
          className="text-xs font-semibold text-accent-700"
          onClick={() => {
            retryRisk();
            retrySummary();
            retryPolicy();
          }}
        >
          Retry loading reports
        </button>
      ) : null}
    </DashboardShell>
  );
}
