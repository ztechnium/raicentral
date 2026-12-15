"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { SectionHeader } from "@/components/section-header";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { Table } from "@/components/ui/table";
import {
  getAnomalyRules,
  getBehaviorChannels,
  getBehaviorObservations,
  getPolicyRecommendations,
  getRiskAnomalies,
  getRiskBehaviorTrends,
  getRiskMonitors,
} from "@/lib/api";
import type { PolicyRecommendation, RiskMonitor, RuntimeRiskFinding } from "@/lib/types";

function humanWindow(seconds?: number | null) {
  if (!seconds) return "";
  if (seconds % 86400 === 0) return `${seconds / 86400}d`;
  if (seconds % 3600 === 0) return `${seconds / 3600}h`;
  if (seconds % 60 === 0) return `${seconds / 60}m`;
  return `${seconds}s`;
}

/** What the monitor has measured so far. */
function observed(m: RiskMonitor): string {
  if (m.source === "RULE" && m.aggregation === "SUM") return `${m.current_sum} total`;
  if (m.source === "RULE")
    return `${m.current_count} matching event${m.current_count === 1 ? "" : "s"}`;
  return `${m.current_count} flagged call${m.current_count === 1 ? "" : "s"}`;
}

/** The numeric line that triggered the monitor, if there is one. */
function triggerLimit(m: RiskMonitor): string {
  if (m.source === "RULE" && m.threshold != null) {
    const unit = m.aggregation === "SUM" ? "total" : "events";
    const window = m.window_seconds ? ` in ${humanWindow(m.window_seconds)}` : "";
    return `More than ${m.threshold} ${unit}${window}`;
  }
  return "No fixed threshold (set by the policy or budget; see Reason)";
}

type BehaviorChannel = {
  channel: string;
  label: string;
  description: string;
  event_types: string[];
};

type BehaviorObservation = {
  id: string;
  channel: string;
  event_type: string;
  occurred_at?: string | null;
  trajectory_id: string;
  decision?: string | null;
  tool_name?: string | null;
  findings: Array<{ id: string; finding_type: string; severity: string; status: string }>;
};

type RiskTrends = {
  totals: {
    inputs: number;
    outputs: number;
    actions: number;
    findings: number;
    findings_high_critical: number;
    signals: number;
    denies: number;
  };
  series: Array<{
    bucket_start: string;
    inputs: number;
    outputs: number;
    actions: number;
    findings: number;
  }>;
};

type AnomalyRule = {
  rule_id: string;
  title: string;
  channel: string;
  metric: string;
  window_seconds: number;
  threshold: number;
  severity: string;
  auto_policy_change: boolean;
};

export default function RiskMonitoringPage() {
  const [items, setItems] = useState<RiskMonitor[]>([]);
  const [channels, setChannels] = useState<BehaviorChannel[]>([]);
  const [observations, setObservations] = useState<BehaviorObservation[]>([]);
  const [trends, setTrends] = useState<RiskTrends | null>(null);
  const [anomalyRules, setAnomalyRules] = useState<AnomalyRule[]>([]);
  const [anomalies, setAnomalies] = useState<RuntimeRiskFinding[]>([]);
  const [recommendations, setRecommendations] = useState<PolicyRecommendation[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [
        monitorsRes,
        channelsRes,
        obsRes,
        trendsRes,
        rulesRes,
        anomaliesRes,
        recsRes,
      ] = await Promise.all([
        getRiskMonitors({ status: "ACTIVE", limit: 100 }),
        getBehaviorChannels(),
        getBehaviorObservations({ limit: 25 }),
        getRiskBehaviorTrends({ window: "24h", bucket: "1h" }),
        getAnomalyRules(),
        getRiskAnomalies({ limit: 25 }),
        getPolicyRecommendations({ limit: 25 }),
      ]);
      setItems(monitorsRes.data.items ?? []);
      setChannels(channelsRes.data.items ?? []);
      setObservations(obsRes.data.items ?? []);
      setTrends(trendsRes.data);
      setAnomalyRules(rulesRes.data.items ?? []);
      setAnomalies(anomaliesRes.data.items ?? []);
      setRecommendations(recsRes.data.items ?? []);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load monitoring");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const rows = useMemo(
    () =>
      items.map((m) => [
        <div key={`${m.id}-scope`}>
          <div className="text-xs text-muted-foreground">{m.scope_type}</div>
          <div className="text-xs font-medium">
            {m.scope_label ?? `${m.scope_id.slice(0, 12)}…`}
          </div>
        </div>,
        <div key={`${m.id}-reason`} className="text-xs">
          <div>{m.reason || "—"}</div>
          <div className="text-muted-foreground">
            {m.source === "RULE" ? `Rule: ${m.rule_name ?? "monitor rule"}` : "Policy / budget"}
          </div>
        </div>,
        observed(m),
        triggerLimit(m),
        m.started_at ? new Date(m.started_at).toLocaleString() : "—",
        m.expires_at ? new Date(m.expires_at).toLocaleString() : "—",
        <StatusBadge key={`${m.id}-status`} status={m.status} />,
      ]),
    [items],
  );

  const observationRows = useMemo(
    () =>
      observations.map((o) => [
        <StatusBadge key={`${o.id}-ch`} status={o.channel} />,
        o.event_type,
        o.tool_name || o.decision || "—",
        o.occurred_at ? new Date(o.occurred_at).toLocaleString() : "—",
        <Link
          key={`${o.id}-traj`}
          href={`/runtime/trajectories?id=${o.trajectory_id}`}
          className="font-mono text-xs text-accent-700 hover:underline"
        >
          {o.trajectory_id.slice(0, 8)}…
        </Link>,
        o.findings.length ? `${o.findings.length}` : "0",
      ]),
    [observations],
  );

  const anomalyRows = useMemo(
    () =>
      anomalies.map((a) => [
        a.title || a.finding_type,
        <StatusBadge key={`${a.id}-sev`} status={a.severity} />,
        a.status,
        a.created_at ? new Date(a.created_at).toLocaleString() : "—",
      ]),
    [anomalies],
  );

  const recommendationRows = useMemo(
    () =>
      recommendations.map((r) => [
        r.title,
        r.recommendation_type,
        <StatusBadge key={`${r.id}-st`} status={r.status} />,
        "Draft only — never auto-enables",
      ]),
    [recommendations],
  );

  const ruleRows = useMemo(
    () =>
      anomalyRules.map((r) => [
        r.title,
        r.channel,
        r.metric,
        `${r.threshold} / ${humanWindow(r.window_seconds)}`,
        <StatusBadge key={`${r.rule_id}-sev`} status={r.severity} />,
        r.auto_policy_change ? "Yes" : "No",
      ]),
    [anomalyRules],
  );

  const totals = trends?.totals;

  return (
    <div className="space-y-6" data-testid="risk-monitoring-page">
      <SectionHeader
        title="Monitoring"
        subtitle="Behavior channels, rule-based anomalies, and draft recommendations (RAI-WP34/WP35)."
      />

      {error ? <p className="text-sm text-red-600">{error}</p> : null}
      {loading ? <p className="text-sm text-muted-foreground">Loading…</p> : null}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4" data-testid="behavior-trend-totals">
        <Panel>
          <p className="text-xs uppercase tracking-wide text-muted-foreground">Inputs (24h)</p>
          <p className="mt-2 text-3xl font-semibold">{totals?.inputs ?? "—"}</p>
        </Panel>
        <Panel>
          <p className="text-xs uppercase tracking-wide text-muted-foreground">Outputs (24h)</p>
          <p className="mt-2 text-3xl font-semibold">{totals?.outputs ?? "—"}</p>
        </Panel>
        <Panel>
          <p className="text-xs uppercase tracking-wide text-muted-foreground">Actions (24h)</p>
          <p className="mt-2 text-3xl font-semibold">{totals?.actions ?? "—"}</p>
        </Panel>
        <Panel>
          <p className="text-xs uppercase tracking-wide text-muted-foreground">
            Findings / high-critical
          </p>
          <p className="mt-2 text-3xl font-semibold">
            {totals ? `${totals.findings} / ${totals.findings_high_critical}` : "—"}
          </p>
        </Panel>
      </div>

      <Panel title="Behavior channels">
        {channels.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="channels-empty">
            No behavior channels loaded.
          </p>
        ) : (
          <div className="grid gap-3 md:grid-cols-3" data-testid="behavior-channels">
            {channels.map((c) => (
              <div key={c.channel} className="rounded-md border border-base-200 p-3 text-sm">
                <p className="font-semibold text-ink-900">{c.label}</p>
                <p className="mt-1 text-ink-600">{c.description}</p>
                <p className="mt-2 text-xs text-muted-foreground">
                  {c.event_types.length} event types
                </p>
              </div>
            ))}
          </div>
        )}
      </Panel>

      <Panel title="Recent observations">
        {observations.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="observations-empty">
            No recent input/output/action observations.
          </p>
        ) : (
          <Table
            columns={["Channel", "Event", "Tool / decision", "When", "Trajectory", "Findings"]}
            rows={observationRows}
          />
        )}
      </Panel>

      <Panel title="Anomaly rules">
        {anomalyRules.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="anomaly-rules-empty">
            No anomaly rules loaded.
          </p>
        ) : (
          <div data-testid="anomaly-rules">
            <Table
              columns={["Rule", "Channel", "Metric", "Threshold / window", "Severity", "Auto policy"]}
              rows={ruleRows}
            />
          </div>
        )}
      </Panel>

      <Panel title="Open anomalies">
        {anomalies.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="anomalies-empty">
            No open anomalies.
          </p>
        ) : (
          <Table columns={["Title", "Severity", "Status", "When"]} rows={anomalyRows} />
        )}
        <div data-testid="anomalies-panel" className="sr-only">
          anomalies
        </div>
      </Panel>

      <Panel title="Draft recommendations">
        <p className="mb-3 text-xs text-muted-foreground">
          Recommendations never auto-change policies. Accept creates a disabled draft only.
        </p>
        {recommendations.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="recommendations-empty">
            No draft recommendations.
          </p>
        ) : (
          <Table
            columns={["Title", "Type", "Status", "Policy change"]}
            rows={recommendationRows}
          />
        )}
        <div data-testid="recommendations-panel" className="sr-only">
          recommendations
        </div>
      </Panel>

      <Panel title="Active Monitors">
        {items.length === 0 ? (
          <p className="text-sm text-muted-foreground">No active monitors.</p>
        ) : (
          <Table
            columns={[
              "Scope",
              "Reason",
              "Observed",
              "Trigger",
              "Started",
              "Expires",
              "Status",
            ]}
            rows={rows}
          />
        )}
      </Panel>
    </div>
  );
}
