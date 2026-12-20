"use client";

import { Panel } from "@/components/registry/panel";
import { Table } from "@/components/ui/table";
import { DashboardShell } from "@/components/dashboard/dashboard-shell";
import { AttentionQueue } from "@/components/dashboard/attention-queue";
import { WidgetBody } from "@/components/dashboard/widget-body";
import { Kpi, ResultBody } from "@/components/dashboard/widget-result";
import type { AttentionItem } from "@/lib/dashboard/attention";
import { getSecuritySummary } from "@/lib/dashboard/projections";
import { useDashboardKey } from "@/lib/dashboard/use-dashboard-key";
import { useWidget } from "@/lib/dashboard/use-widget";

/** AI security posture from sanitized projections only: no titles, payloads or secrets. */
export function InformationSecurityDashboard() {
  const key = useDashboardKey("information_security");
  const [summary, retry] = useWidget(`sec|${key}`, () => getSecuritySummary());

  const widgets = summary.status === "ready" ? summary.data.widgets : null;
  const inc = widgets?.incidents.state === "ready" ? widgets.incidents.data : null;
  const traffic = widgets?.gateway_traffic.state === "ready" ? widgets.gateway_traffic.data : null;
  const idn = widgets?.identity.state === "ready" ? widgets.identity.data : null;

  const attention: AttentionItem[] = [];
  if (inc && inc.open_critical_high > 0) {
    attention.push({
      sourceKey: "security:critical-high",
      kind: "in_scope",
      title: `${inc.open_critical_high} critical/high security incidents are open`,
      severity: "HIGH",
      href: "/risk/incidents",
    });
  }
  if (idn && idn.active_past_expiry > 0) {
    attention.push({
      sourceKey: "identity:active-past-expiry",
      kind: "in_scope",
      title: `${idn.active_past_expiry} credentials are active past their expiry`,
      severity: "MEDIUM",
      href: "/governance/runtime-identities",
    });
  }

  return (
    <DashboardShell
      title="AI security posture"
      subtitle="Security incidents, credential posture and control gaps."
      scope="Current organization, sanitized security metadata"
    >
      <WidgetBody state={summary} label="security posture" onRetry={retry}>
        {(data) => (
          <>
            <section aria-label="Key metrics" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <Kpi
                title="Open security incidents"
                value={
                  data.widgets.incidents.state === "ready"
                    ? String(data.widgets.incidents.data.open_total)
                    : "Unavailable"
                }
                detail="classified SECURITY, DATA_EXPOSURE, UNAUTHORIZED_ACTION, TOOL_MISUSE · current"
                tone={inc && inc.open_critical_high > 0 ? "danger" : "neutral"}
              />
              <Kpi
                title="Open critical/high security findings"
                value="Unavailable"
                detail={
                  data.widgets.findings.state === "unavailable"
                    ? data.widgets.findings.reason
                    : undefined
                }
              />
              <Kpi
                title="Observed gateway traffic share"
                value={traffic ? `${traffic.share_pct}%` : "Unavailable"}
                detail={
                  traffic
                    ? `${traffic.via_gateway} of ${traffic.observed_ai_connections} observed AI connections via the gateway · ${traffic.direct} direct${traffic.unclassified_ai_destinations > 0 ? ` · ${traffic.unclassified_ai_destinations} unclassified excluded` : ""}`
                    : "reason" in data.widgets.gateway_traffic
                      ? data.widgets.gateway_traffic.reason
                      : undefined
                }
                tone={traffic && traffic.direct > 0 ? "warn" : "neutral"}
              />
              <Kpi
                title="Credentials active past expiry"
                value={idn ? String(idn.active_past_expiry) : "Unavailable"}
                detail="from runtime credential metadata · current"
                tone={idn && idn.active_past_expiry > 0 ? "warn" : "neutral"}
              />
            </section>
            <div className="grid gap-4 lg:grid-cols-2">
              <Panel title="Incidents by category and severity">
                <ResultBody result={data.widgets.incidents}>
                  {(d) =>
                    d.open_total === 0 ? (
                      <p className="text-sm text-ink-500">No open security-classified incidents.</p>
                    ) : (
                      <Table
                        compact
                        columns={["Group", "Open"]}
                        rows={[
                          ...Object.entries(d.by_category).map(([k, v]) => [
                            `Category ${k}`,
                            String(v),
                          ]),
                          ...Object.entries(d.by_severity).map(([k, v]) => [
                            `Severity ${k}`,
                            String(v),
                          ]),
                        ]}
                      />
                    )
                  }
                </ResultBody>
              </Panel>
              <AttentionQueue items={attention} viewAllHref="/risk/incidents" />
            </div>
            <Panel title="Credential status">
              <ResultBody result={data.widgets.identity}>
                {(d) => (
                  <Table
                    compact
                    columns={["Status", "Credentials"]}
                    rows={Object.entries(d.credentials_by_status).map(([k, v]) => [k, String(v)])}
                  />
                )}
              </ResultBody>
            </Panel>
            <Panel title="Systems with most open security incidents">
              <ResultBody result={data.widgets.incidents}>
                {(d) =>
                  d.top_systems.length === 0 ? (
                    <p className="text-sm text-ink-500">None.</p>
                  ) : (
                    <Table
                      compact
                      columns={["AI system", "Open incidents"]}
                      rows={d.top_systems.map((s) => [
                        s.name ?? s.ai_system_id,
                        String(s.open_incidents),
                      ])}
                    />
                  )
                }
              </ResultBody>
            </Panel>
          </>
        )}
      </WidgetBody>
    </DashboardShell>
  );
}
