"use client";

import { DashLink as Link } from "@/components/dashboard/dash-link";
import { Panel } from "@/components/registry/panel";
import { Table } from "@/components/ui/table";
import { DashboardShell, usePeriod } from "@/components/dashboard/dashboard-shell";
import { AttentionQueue } from "@/components/dashboard/attention-queue";
import { WidgetBody } from "@/components/dashboard/widget-body";
import { Kpi, ResultBody } from "@/components/dashboard/widget-result";
import { getApprovalRequests } from "@/lib/api";
import { normalizeSeverity, type AttentionItem } from "@/lib/dashboard/attention";
import { getAssignedSummary, type AssignedCost } from "@/lib/dashboard/projections";
import { useDashboardKey } from "@/lib/dashboard/use-dashboard-key";
import { useWidget } from "@/lib/dashboard/use-widget";
import { formatAmount } from "@/lib/finops-format";

type Kind = "business" | "owner";

const COPY: Record<Kind, { title: string; subtitle: string; scope: string; empty: string }> = {
  business: {
    title: "My business AI operations",
    subtitle:
      "How the AI systems you are accountable for perform, what they cost and what needs you.",
    scope: "AI systems assigned to your business-owner accountability",
    empty:
      "No AI systems are assigned to you as business owner. Ask an organization admin to assign one.",
  },
  owner: {
    title: "My AI systems",
    subtitle: "Technical health, findings, incidents and readiness of the AI systems you own.",
    scope: "AI systems assigned to your AI-system-owner accountability",
    empty:
      "No AI systems are assigned to you yet. Ask an organization admin to name you as the owner of a system.",
  },
};

/** One scoped aggregate request; per-system rows come back in the same response (no N+1). */
function costLabel(cost: AssignedCost[]): string {
  if (cost.length === 0) return "No activity recorded";
  return cost
    .map((c) => {
      const measured = c.measured === null ? "Unavailable" : formatAmount(c.measured, c.currency);
      const est = c.estimated === null ? "" : ` · ≈ ${formatAmount(c.estimated, c.currency)} est.`;
      const unpriced = c.unpriced_spans > 0 ? ` · ${c.unpriced_spans} unpriced` : "";
      return `${measured}${est}${unpriced}`;
    })
    .join(" | ");
}

export function AssignedSystemsDashboard({ kind }: { kind: Kind }) {
  const { period, setPeriod } = usePeriod();
  const copy = COPY[kind];
  const key = `${useDashboardKey(kind === "business" ? "business_owner" : "ai_system_owner")}|${period}`;
  const [summary, retry] = useWidget(`assigned-${kind}|${key}`, () =>
    getAssignedSummary(kind, period),
  );
  // Existing approval rules decide what is actionable for this caller.
  const [mine, retryMine] = useWidget(`assigned-appr|${key}`, () =>
    getApprovalRequests({ view: "needs_my_decision" }),
  );

  const attention: AttentionItem[] = [];
  const failed: string[] = [];
  if (mine.status === "error") failed.push("approvals");
  if (summary.status === "error") failed.push("systems");
  const nameOf = new Map(
    summary.status === "ready" ? summary.data.systems.map((s) => [s.ai_system_id, s.name]) : [],
  );
  if (mine.status === "ready") {
    for (const request of mine.data) {
      attention.push({
        sourceKey: `approval:${request.id}`,
        kind: "my_work",
        title: `Approval: ${request.tool_name ?? request.action_type}`,
        severity: normalizeSeverity(request.risk_tier),
        createdAt: request.created_at,
        systemName: nameOf.get(request.ai_system_id) ?? null,
        href: `/governance/approvals/${request.id}`,
      });
    }
  }
  if (summary.status === "ready") {
    for (const row of summary.data.systems) {
      if (row.open_critical_high_findings > 0) {
        attention.push({
          sourceKey: `findings:${row.ai_system_id}`,
          kind: "in_scope",
          title: `${row.open_critical_high_findings} open critical/high ${row.open_critical_high_findings === 1 ? "finding" : "findings"}`,
          severity: "HIGH",
          systemName: row.name,
          href: `/risk/findings?ai_system_id=${row.ai_system_id}`,
        });
      }
      if (row.open_incidents > 0) {
        attention.push({
          sourceKey: `incidents:${row.ai_system_id}`,
          kind: "in_scope",
          title: `${row.open_incidents} open ${row.open_incidents === 1 ? "incident" : "incidents"}`,
          severity: "MEDIUM",
          systemName: row.name,
          href: `/risk/incidents?ai_system_id=${row.ai_system_id}`,
        });
      }
    }
  }

  return (
    <DashboardShell
      title={copy.title}
      subtitle={copy.subtitle}
      scope={copy.scope}
      period={period}
      onPeriodChange={setPeriod}
    >
      <WidgetBody state={summary} label="your AI systems" onRetry={retry}>
        {(data) => (
          <>
            <section aria-label="Key metrics" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <Kpi
                title="My AI systems"
                value={
                  data.widgets.systems.state === "ready"
                    ? String(data.widgets.systems.data.total)
                    : "0"
                }
                detail={
                  data.widgets.systems.state === "ready"
                    ? Object.entries(data.widgets.systems.data.by_status)
                        .map(([k, v]) => `${v} ${k}`)
                        .join(" · ")
                    : "none assigned"
                }
                href="/governance/registry"
              />
              <Kpi
                title="Recorded executions"
                value={
                  data.widgets.executions?.state === "ready"
                    ? String(data.widgets.executions.data.trajectories_started)
                    : "Unavailable"
                }
                detail="trajectories started in the period; not business success"
                href="/runtime/trajectories"
              />
              <Kpi
                title="Open critical/high findings"
                value={
                  data.widgets.findings?.state === "ready"
                    ? String(data.widgets.findings.data.open_critical_high)
                    : "Unavailable"
                }
                detail={
                  data.widgets.findings?.state === "ready"
                    ? `${data.widgets.findings.data.open_total} open in total · current`
                    : undefined
                }
                tone={
                  data.widgets.findings?.state === "ready" &&
                  data.widgets.findings.data.open_critical_high > 0
                    ? "danger"
                    : "neutral"
                }
                href="/risk/findings"
              />
              <Kpi
                title={kind === "business" ? "My pending approvals" : "Open incidents"}
                value={
                  kind === "business"
                    ? mine.status === "ready"
                      ? String(mine.data.length)
                      : mine.status === "error"
                        ? "Unavailable"
                        : "…"
                    : data.widgets.incidents?.state === "ready"
                      ? String(data.widgets.incidents.data.open_total)
                      : "Unavailable"
                }
                detail={
                  kind === "business" ? "waiting on your decision" : "on your systems · current"
                }
                href={kind === "business" ? "/governance/approvals" : "/risk/incidents"}
              />
            </section>

            <div className="grid gap-4 lg:grid-cols-2">
              <Panel
                title="Known AI cost"
                description="Per currency; currencies are never combined. Estimates are separate."
              >
                <ResultBody result={data.widgets.cost}>
                  {(d) => (
                    <ul className="space-y-1 text-sm">
                      {d.by_currency.map((c) => (
                        <li key={c.currency}>
                          <span className="font-mono font-semibold">
                            {formatAmount(c.measured, c.currency)}
                          </span>{" "}
                          measured
                          {c.estimated !== null
                            ? ` · ≈ ${formatAmount(c.estimated, c.currency)} estimated`
                            : ""}
                          {c.unpriced_spans > 0
                            ? ` · ${c.unpriced_spans} of ${c.spans} calls unpriced`
                            : ""}
                        </li>
                      ))}
                    </ul>
                  )}
                </ResultBody>
              </Panel>
              <AttentionQueue
                items={attention}
                failedSources={failed}
                viewAllHref="/governance/approvals"
              />
            </div>

            <Panel
              title="My AI systems"
              actions={
                kind === "owner" ? (
                  <Link
                    href="/governance/registry"
                    className="text-sm font-semibold text-accent-700"
                  >
                    Manage systems
                  </Link>
                ) : undefined
              }
            >
              {data.systems.length === 0 ? (
                <p className="text-sm text-ink-500">{copy.empty}</p>
              ) : (
                <Table
                  columns={[
                    "System",
                    "Status",
                    "Executions",
                    "Open critical/high",
                    "Incidents",
                    "Known cost",
                  ]}
                  rows={data.systems.map((s) => [
                    <Link
                      key={s.ai_system_id}
                      href={`/governance/registry/${s.ai_system_id}`}
                      className="font-semibold text-accent-700"
                    >
                      {s.name}
                    </Link>,
                    s.status,
                    s.executions === 0 ? "No activity recorded" : String(s.executions),
                    String(s.open_critical_high_findings),
                    String(s.open_incidents),
                    costLabel(s.cost),
                  ])}
                />
              )}
            </Panel>
          </>
        )}
      </WidgetBody>
      {mine.status === "error" ? (
        <button type="button" className="text-xs font-semibold text-accent-700" onClick={retryMine}>
          Retry loading approvals
        </button>
      ) : null}
    </DashboardShell>
  );
}
