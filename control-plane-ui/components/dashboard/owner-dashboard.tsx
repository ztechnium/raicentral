"use client";

import { useMemo } from "react";
import Link from "next/link";
import { useSearchParams, usePathname, useRouter } from "next/navigation";
import { KpiCard } from "@/components/kpi-card";
import { SectionHeader } from "@/components/section-header";
import { Badge } from "@/components/ui/badge";
import { Panel } from "@/components/registry/panel";
import { WidgetBody } from "@/components/dashboard/widget-body";
import { getAISystems, getAiSystemReport, getApprovalRequests, listIncidents } from "@/lib/api";
import type { AISystemReport, AISystemSummary } from "@/lib/types";
import { PERIODS, parsePeriod, periodRange, type PeriodKey } from "@/lib/dashboard/overview";
import { useWidget } from "@/lib/dashboard/use-widget";
import { useRolePreview } from "@/lib/hooks/use-role-preview";
import { formatMoney } from "@/lib/finops-format";
import { cn } from "@/lib/utils";

const CLOSED_INCIDENT = new Set(["RESOLVED", "CLOSED"]);

interface OwnedSystemRow {
  system: AISystemSummary;
  report: AISystemReport | null;
}

/**
 * Dashboard for AI system owners: only the systems they own, built from
 * endpoints an owner may call (organization-wide reports, FinOps and portfolio
 * views are not available to them).
 */
export function OwnerDashboard() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { isPreviewing } = useRolePreview();
  const period = parsePeriod(searchParams.get("period"));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const range = useMemo(() => periodRange(period), [period]);

  const [systems, retrySystems] = useWidget<OwnedSystemRow[]>(
    `owner-systems|${period}`,
    async () => {
      const list = (await getAISystems()).data;
      const rows = await Promise.all(
        list.map(async (system) => {
          try {
            return { system, report: (await getAiSystemReport(system.id, range)).data };
          } catch {
            // A missing report must not hide the system itself.
            return { system, report: null };
          }
        }),
      );
      return { data: rows };
    },
  );
  const [incidents, retryIncidents] = useWidget(`owner-incidents|${period}`, () =>
    listIncidents({ limit: 100 }),
  );
  const [approvals, retryApprovals] = useWidget("owner-approvals", () =>
    getApprovalRequests({ status: "PENDING" }),
  );

  const setPeriod = (next: PeriodKey) => {
    const params = new URLSearchParams(searchParams.toString());
    params.set("period", next);
    router.replace(`${pathname}?${params.toString()}`);
  };

  const openIncidents =
    incidents.status === "ready"
      ? incidents.data.items.filter((i) => !CLOSED_INCIDENT.has(i.status))
      : null;
  const systemName = (id: string) =>
    systems.status === "ready"
      ? (systems.data.find((r) => r.system.id === id)?.system.name ?? id)
      : id;
  const totals =
    systems.status === "ready"
      ? systems.data.reduce(
          (acc, { report }) => ({
            findings: acc.findings + (report?.open_findings ?? 0),
            critical: acc.critical + (report?.critical_findings ?? 0),
          }),
          { findings: 0, critical: 0 },
        )
      : null;

  return (
    <div className="space-y-6">
      <SectionHeader
        eyebrow="Overview"
        title="My AI Systems"
        subtitle="Status, findings, incidents and approvals for the AI systems you own."
        actions={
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
                onClick={() => setPeriod(option)}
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
        }
      />
      {isPreviewing ? (
        <p
          role="note"
          className="rounded-md border border-warn-200 bg-warn-50 p-3 text-xs text-ink-700"
        >
          Preview only. Data below is loaded with your own administrator permissions, so it can
          include systems an owner would not see.
        </p>
      ) : null}

      <section aria-label="Key metrics" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard
          title="My AI systems"
          value={systems.status === "ready" ? String(systems.data.length) : "…"}
          trend={
            systems.status === "ready"
              ? `${systems.data.filter((r) => r.system.status === "ACTIVE").length} active`
              : "Loading"
          }
        />
        <KpiCard
          title="Open findings"
          value={totals ? String(totals.findings) : "…"}
          trend={totals ? `${totals.critical} critical` : "Loading"}
          tone={totals && totals.critical > 0 ? "danger" : "neutral"}
        />
        <KpiCard
          title="Open incidents"
          value={openIncidents ? String(openIncidents.length) : "…"}
          trend="On your systems"
        />
        <KpiCard
          title="Pending approvals"
          value={approvals.status === "ready" ? String(approvals.data.length) : "…"}
          trend="On your systems"
        />
      </section>

      <Panel
        title="My AI systems"
        description={`${PERIODS[period].label}. Figures are for each system over the selected period.`}
        actions={
          <Link href="/governance/registry" className="text-sm font-semibold text-accent-700">
            Manage systems
          </Link>
        }
      >
        <WidgetBody state={systems} label="your AI systems" onRetry={retrySystems}>
          {(rows) =>
            rows.length === 0 ? (
              <p className="text-sm text-ink-500">
                No AI systems are assigned to you yet. Ask an organization admin to name you as the
                owner of a system.
              </p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="text-xs uppercase text-ink-500">
                    <tr>
                      <th className="py-2 pr-4">System</th>
                      <th className="py-2 pr-4">Status</th>
                      <th className="py-2 pr-4">Agents</th>
                      <th className="py-2 pr-4">Governed actions</th>
                      <th className="py-2 pr-4">Open findings</th>
                      <th className="py-2 pr-4">Incidents</th>
                      <th className="py-2 pr-4">Cost</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map(({ system, report }) => (
                      <tr key={system.id} className="border-t border-base-200">
                        <td className="py-2 pr-4">
                          <Link
                            href={`/governance/registry/${system.id}`}
                            className="font-semibold text-accent-700 hover:text-accent-500"
                          >
                            {system.name}
                          </Link>
                        </td>
                        <td className="py-2 pr-4">
                          <Badge variant="neutral">{system.status}</Badge>
                        </td>
                        <td className="py-2 pr-4">{system.agent_count}</td>
                        <td className="py-2 pr-4">{report ? report.governed_actions : "n/a"}</td>
                        <td className="py-2 pr-4">
                          {report ? (
                            <span
                              className={
                                report.critical_findings > 0 ? "font-semibold text-danger-700" : ""
                              }
                            >
                              {report.open_findings}
                              {report.critical_findings > 0
                                ? ` (${report.critical_findings} critical)`
                                : ""}
                            </span>
                          ) : (
                            "n/a"
                          )}
                        </td>
                        <td className="py-2 pr-4">{report ? report.incidents : "n/a"}</td>
                        <td className="py-2 pr-4">
                          {report && report.cost !== null ? formatMoney(report.cost, "USD") : "n/a"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )
          }
        </WidgetBody>
      </Panel>

      <div className="grid gap-4 lg:grid-cols-2">
        <Panel
          title="Open incidents"
          actions={
            <Link href="/risk/incidents" className="text-sm font-semibold text-accent-700">
              View all
            </Link>
          }
        >
          <WidgetBody state={incidents} label="incidents" onRetry={retryIncidents}>
            {() =>
              !openIncidents || openIncidents.length === 0 ? (
                <p className="text-sm text-ink-500">No open incidents on your systems.</p>
              ) : (
                <ul className="space-y-2 text-sm">
                  {openIncidents.slice(0, 8).map((incident) => (
                    <li key={incident.id} className="flex items-center justify-between gap-3">
                      <Link
                        href={`/risk/incidents/${incident.id}`}
                        className="min-w-0 truncate font-medium text-ink-900 hover:text-accent-700"
                      >
                        {incident.title}
                      </Link>
                      <span className="flex shrink-0 items-center gap-2 text-xs text-ink-500">
                        {systemName(incident.ai_system_id)}
                        <Badge variant={incident.severity === "CRITICAL" ? "danger" : "warn"}>
                          {incident.severity}
                        </Badge>
                      </span>
                    </li>
                  ))}
                </ul>
              )
            }
          </WidgetBody>
        </Panel>

        <Panel
          title="Pending approvals"
          actions={
            <Link href="/governance/approvals" className="text-sm font-semibold text-accent-700">
              View all
            </Link>
          }
        >
          <WidgetBody state={approvals} label="approvals" onRetry={retryApprovals}>
            {(items) =>
              items.length === 0 ? (
                <p className="text-sm text-ink-500">No approvals are waiting on your systems.</p>
              ) : (
                <ul className="space-y-2 text-sm">
                  {items.slice(0, 8).map((request) => (
                    <li key={request.id} className="flex items-center justify-between gap-3">
                      <Link
                        href={`/governance/approvals/${request.id}`}
                        className="min-w-0 truncate font-medium text-ink-900 hover:text-accent-700"
                      >
                        {request.tool_name ?? request.action_type}
                      </Link>
                      <span className="shrink-0 text-xs text-ink-500">
                        {systemName(request.ai_system_id)}
                      </span>
                    </li>
                  ))}
                </ul>
              )
            }
          </WidgetBody>
        </Panel>
      </div>
    </div>
  );
}
