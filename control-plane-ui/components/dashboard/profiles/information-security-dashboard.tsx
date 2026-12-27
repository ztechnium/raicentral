"use client";

import { Fingerprint, KeyRound, Network, ShieldAlert, Siren, SearchX } from "lucide-react";
import { DashLink as Link } from "@/components/dashboard/dash-link";
import { usePeriod } from "@/components/dashboard/dashboard-shell";
import { WidgetBody } from "@/components/dashboard/widget-body";
import { ResultBody } from "@/components/dashboard/widget-result";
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
import type { AttentionItem } from "@/lib/dashboard/attention";
import { getSecuritySummary } from "@/lib/dashboard/projections";
import { useDashboardKey } from "@/lib/dashboard/use-dashboard-key";
import { useWidget } from "@/lib/dashboard/use-widget";

const SEVERITIES = ["CRITICAL", "HIGH", "MEDIUM", "LOW"] as const;
const SEV_COLOR: Record<string, string> = {
  CRITICAL: "var(--danger-600)",
  HIGH: "var(--warn-600)",
  MEDIUM: "var(--chart-navy)",
  LOW: "var(--chart-navy-soft)",
};
const titleCase = (v: string) => {
  const t = v.replace(/_/g, " ").toLowerCase();
  return t.charAt(0).toUpperCase() + t.slice(1);
};

/** AI security posture from sanitized projections only: no titles, payloads or secrets. */
export function InformationSecurityDashboard() {
  const { period, setPeriod } = usePeriod();
  const key = `${useDashboardKey("information_security")}|${period}`;
  const [summary, retry] = useWidget(`sec|${key}`, () => getSecuritySummary(period));

  const widgets = summary.status === "ready" ? summary.data.widgets : null;
  const inc = widgets?.incidents.state === "ready" ? widgets.incidents.data : null;
  const traffic = widgets?.gateway_traffic.state === "ready" ? widgets.gateway_traffic.data : null;
  const idn = widgets?.identity.state === "ready" ? widgets.identity.data : null;
  const fnd = widgets?.findings?.state === "ready" ? widgets.findings.data : null;
  const gaps = widgets?.control_gaps?.state === "ready" ? widgets.control_gaps.data : null;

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
  if (traffic && traffic.direct > 0) {
    attention.push({
      sourceKey: "traffic:direct",
      kind: "in_scope",
      title: `${traffic.direct} observed AI connections bypassed the gateway`,
      severity: "MEDIUM",
      href: "/reports",
    });
  }

  const activeCredentials = idn?.credentials_by_status.ACTIVE ?? 0;

  const trendPoints = (inc?.trend ?? []).map((d) => ({
    date: d.date,
    values: Object.fromEntries(SEVERITIES.map((s) => [s, d.by_severity[s] ?? 0])),
  }));
  const severityItems: DistributionItem[] = inc
    ? SEVERITIES.map((s) => ({
        key: s,
        label: titleCase(s),
        value: inc.by_severity[s] ?? 0,
        color: SEV_COLOR[s],
      }))
    : [];
  const categoryItems: DistributionItem[] = inc
    ? Object.entries(inc.by_category).map(([k, v]) => ({ key: k, label: titleCase(k), value: v }))
    : [];
  const credentialItems: DistributionItem[] = idn
    ? Object.entries(idn.credentials_by_status).map(([k, v]) => ({
        key: k,
        label: titleCase(k),
        value: v,
        color:
          k === "ACTIVE"
            ? "var(--chart-teal)"
            : k === "REVOKED" || k === "EXPIRED"
              ? "var(--danger-600)"
              : undefined,
      }))
    : [];
  const trafficItems: DistributionItem[] = traffic
    ? [
        {
          key: "gateway",
          label: "Via gateway",
          value: traffic.via_gateway,
          color: "var(--chart-teal)",
        },
        { key: "direct", label: "Direct", value: traffic.direct, color: "var(--warn-600)" },
        {
          key: "unclassified",
          label: "Unclassified",
          value: traffic.unclassified_ai_destinations,
          color: "var(--ink-300)",
        },
      ]
    : [];
  const systemRows: RankedRow[] = (inc?.top_systems ?? []).map((s) => ({
    id: s.ai_system_id,
    label: s.name ?? s.ai_system_id,
    metrics: { open: s.open_incidents },
    cells: { open: String(s.open_incidents) },
  }));
  const countOf = (c: string) => inc?.by_category[c] ?? 0;

  return (
    <div className="space-y-3">
      <DashboardHeader
        title="AI security posture"
        scope="Current organization, sanitized security metadata"
        period={period}
        onPeriodChange={setPeriod}
      />
      <WidgetBody state={summary} label="security posture" onRetry={retry}>
        {(data) => (
          <>
            <section
              aria-label="Key metrics"
              className="grid grid-cols-2 gap-3 lg:grid-cols-3 2xl:grid-cols-6"
            >
              <MetricCard
                title="Open security incidents"
                icon={Siren}
                value={inc ? String(inc.open_total) : "Unavailable"}
                support="security-classified · current"
                tone={inc && inc.open_critical_high > 0 ? "danger" : "neutral"}
                href="/risk/incidents"
              />
              <MetricCard
                title="Critical / high"
                icon={ShieldAlert}
                value={inc ? String(inc.open_critical_high) : "Unavailable"}
                support="open security incidents"
                tone={inc && inc.open_critical_high > 0 ? "danger" : "neutral"}
                href="/risk/incidents"
              />
              <MetricCard
                title="Gateway traffic share"
                icon={Network}
                value={traffic ? `${traffic.share_pct}%` : "Unavailable"}
                support={
                  traffic
                    ? `${traffic.via_gateway} of ${traffic.observed_ai_connections} observed connections`
                    : "reason" in data.widgets.gateway_traffic
                      ? data.widgets.gateway_traffic.reason
                      : undefined
                }
                progress={traffic?.share_pct ?? null}
                tone={traffic && traffic.direct > 0 ? "warn" : "neutral"}
              />
              <MetricCard
                title="Active credentials"
                icon={KeyRound}
                value={idn ? String(activeCredentials) : "Unavailable"}
                support="runtime credential metadata"
                href="/governance/runtime-identities"
              />
              <MetricCard
                title="Active past expiry"
                icon={Fingerprint}
                value={idn ? String(idn.active_past_expiry) : "Unavailable"}
                support="should be rotated or revoked"
                tone={idn && idn.active_past_expiry > 0 ? "warn" : "neutral"}
                href="/governance/runtime-identities"
              />
              <MetricCard
                title="Security findings"
                icon={SearchX}
                value={
                  fnd
                    ? String(fnd.open_total)
                    : widgets?.findings?.state === "no_data"
                      ? "0"
                      : "Unavailable"
                }
                support={
                  fnd
                    ? `${fnd.open_critical_high} critical/high · ${fnd.new_in_period} new in period`
                    : widgets?.findings && widgets.findings.state !== "ready"
                      ? "reason" in widgets.findings
                        ? widgets.findings.reason
                        : undefined
                      : undefined
                }
                tone={fnd && fnd.open_critical_high > 0 ? "danger" : "neutral"}
                href="/risk/findings"
              />
            </section>

            <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
              <div className="xl:col-span-8">
                <TimeSeriesChart
                  title="Security incidents raised over time"
                  points={trendPoints}
                  metrics={[
                    {
                      id: "incidents",
                      label: "Incidents",
                      format: (v) => String(Math.round(v)),
                      series: SEVERITIES.map((s) => ({
                        key: s,
                        label: titleCase(s),
                        color: SEV_COLOR[s],
                      })),
                    },
                  ]}
                  height={220}
                  emptyTitle="No security incidents were raised in this period"
                />
              </div>
              <div className="xl:col-span-4">
                <AttentionPanel
                  title="Needs attention"
                  items={attention}
                  viewAllHref="/risk/incidents"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
              <DistributionChart
                title="Open incidents by severity"
                variant="bar"
                items={severityItems}
                emptyTitle="No open security incidents"
              />
              <DistributionChart
                title="Open incidents by category"
                variant="bar"
                items={categoryItems}
                emptyTitle="No open security incidents"
              />
              <DistributionChart
                title="AI traffic path"
                variant="bar"
                totalLabel="connections"
                items={trafficItems}
                emptyTitle="No network telemetry observed"
                emptyReason="Connect a collector to measure gateway coverage."
              />
              <DistributionChart
                title="Credential status"
                variant="bar"
                totalLabel="credentials"
                items={credentialItems}
                emptyTitle="No runtime credentials"
              />
            </div>

            <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
              <div className="xl:col-span-7">
                <section
                  aria-label="Incidents needing investigation"
                  className="rounded-lg border border-base-200 bg-base-50 p-3"
                >
                  <h2 className="mb-1 text-sm font-semibold text-ink-900">
                    Incidents needing investigation
                  </h2>
                  <ResultBody result={data.widgets.incidents}>
                    {(d) =>
                      (d.needs_investigation ?? []).length === 0 ? (
                        <DashboardEmptyState
                          title="No open critical or high security incidents"
                          className="min-h-[64px]"
                        />
                      ) : (
                        <ul className="divide-y divide-base-200 text-xs">
                          {(d.needs_investigation ?? []).map((row) => (
                            <li key={row.incident_id} className="flex items-center gap-2 py-1.5">
                              <span
                                aria-hidden
                                className="h-2 w-2 shrink-0 rounded-full"
                                style={{ background: SEV_COLOR[row.severity] ?? "var(--ink-300)" }}
                              />
                              <Link
                                href="/risk/incidents"
                                className="min-w-0 flex-1 truncate font-medium text-ink-900 hover:text-accent-700"
                              >
                                {titleCase(row.category)} · {row.ai_system_name ?? "Unknown system"}
                              </Link>
                              <span className="shrink-0 text-ink-500">
                                <span className="font-semibold uppercase">{row.severity}</span> ·{" "}
                                {titleCase(row.status)}
                                {row.created_at
                                  ? ` · ${new Date(row.created_at).toLocaleDateString()}`
                                  : ""}
                              </span>
                            </li>
                          ))}
                        </ul>
                      )
                    }
                  </ResultBody>
                </section>
              </div>
              <div className="space-y-3 xl:col-span-5">
                <RankedBreakdown
                  title="Systems by open security incidents"
                  barMetric="open"
                  rows={systemRows}
                  columns={[{ id: "open", header: "Open", metric: "open" }]}
                  emptyTitle="No open security incidents on any system"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
              <section
                aria-label="Credential lifecycle"
                className="rounded-lg border border-base-200 bg-base-50 p-3"
              >
                <h2 className="mb-1 text-sm font-semibold text-ink-900">
                  Credential lifecycle issues
                </h2>
                {idn ? (
                  idn.active_past_expiry > 0 ? (
                    <p className="text-xs text-ink-700">
                      <span className="font-mono text-base font-semibold text-ink-900">
                        {idn.active_past_expiry}
                      </span>{" "}
                      active {idn.active_past_expiry === 1 ? "credential is" : "credentials are"}{" "}
                      past expiry.{" "}
                      <Link
                        href="/governance/runtime-identities"
                        className="font-semibold text-accent-700"
                      >
                        Review identities
                      </Link>
                    </p>
                  ) : (
                    <DashboardEmptyState
                      title="No active credentials past expiry"
                      className="min-h-[56px]"
                    />
                  )
                ) : (
                  <p className="text-xs text-ink-500">Unavailable</p>
                )}
              </section>
              <section
                aria-label="Unauthorized action and data exposure"
                className="rounded-lg border border-base-200 bg-base-50 p-3"
              >
                <h2 className="mb-1 text-sm font-semibold text-ink-900">
                  Unauthorized action · data exposure
                </h2>
                {inc ? (
                  <p className="text-xs text-ink-700">
                    <span className="font-mono text-base font-semibold text-ink-900">
                      {countOf("UNAUTHORIZED_ACTION")}
                    </span>{" "}
                    unauthorized action ·{" "}
                    <span className="font-mono text-base font-semibold text-ink-900">
                      {countOf("DATA_EXPOSURE")}
                    </span>{" "}
                    data exposure open.{" "}
                    <Link href="/risk/incidents" className="font-semibold text-accent-700">
                      Open incidents
                    </Link>
                  </p>
                ) : (
                  <p className="text-xs text-ink-500">Unavailable</p>
                )}
              </section>
              <section
                aria-label="Security control gaps"
                className="rounded-lg border border-base-200 bg-base-50 p-3"
              >
                <h2 className="mb-1 text-sm font-semibold text-ink-900">Security control gaps</h2>
                {gaps ? (
                  <>
                    <p className="text-xs text-ink-700">
                      <span className="font-mono text-base font-semibold text-ink-900">
                        {gaps.gaps}
                      </span>{" "}
                      of {gaps.applicable} security controls not satisfied.
                    </p>
                    <ul className="mt-1 divide-y divide-base-200 text-xs">
                      {gaps.gap_records.slice(0, 5).map((g) => (
                        <li
                          key={`${g.ai_system_id}-${g.requirement_key}`}
                          className="flex justify-between gap-2 py-1"
                        >
                          <span className="truncate font-medium text-ink-900">
                            {g.requirement_key} · {g.ai_system_name ?? "Unknown system"}
                          </span>
                          <span className="shrink-0 text-ink-500">{titleCase(g.state)}</span>
                        </li>
                      ))}
                    </ul>
                  </>
                ) : (
                  <DashboardEmptyState
                    title={
                      widgets?.control_gaps?.state === "unavailable"
                        ? "Unavailable"
                        : "Not reported"
                    }
                    reason={
                      widgets?.control_gaps && "reason" in widgets.control_gaps
                        ? widgets.control_gaps.reason
                        : "No controls are classified as security yet."
                    }
                    className="min-h-[56px]"
                  />
                )}
              </section>
            </div>
          </>
        )}
      </WidgetBody>
    </div>
  );
}
