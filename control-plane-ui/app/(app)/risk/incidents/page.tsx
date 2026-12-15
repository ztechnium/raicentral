"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { SectionHeader } from "@/components/section-header";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { Table } from "@/components/ui/table";
import {
  getIncidentHistory,
  listIncidents,
  remediateIncident,
  resolveIncident,
  triageIncident,
} from "@/lib/api";
import type { AIIncident } from "@/lib/types";

type HistoryEvent = {
  id: string;
  from_status: string | null;
  to_status: string;
  actor: string;
  reason: string | null;
  created_at: string | null;
};

export default function RiskIncidentsPage() {
  const [items, setItems] = useState<AIIncident[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [history, setHistory] = useState<HistoryEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [actionBusy, setActionBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await listIncidents({ limit: 50 });
      const next = res.data.items ?? [];
      setItems(next);
      setSelectedId((prev) => prev ?? next[0]?.id ?? null);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load incidents");
    } finally {
      setLoading(false);
    }
  }, []);

  const loadHistory = useCallback(async (incidentId: string) => {
    try {
      const res = await getIncidentHistory(incidentId);
      setHistory(res.data.events ?? []);
    } catch {
      setHistory([]);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (selectedId) void loadHistory(selectedId);
  }, [selectedId, loadHistory]);

  const selected = useMemo(
    () => items.find((i) => i.id === selectedId) ?? null,
    [items, selectedId],
  );

  const rows = useMemo(
    () =>
      items.map((incident) => [
        <button
          key={`${incident.id}-title`}
          type="button"
          className="text-left text-sm font-medium text-accent-700 hover:underline"
          onClick={() => setSelectedId(incident.id)}
        >
          {incident.title}
        </button>,
        <StatusBadge key={`${incident.id}-sev`} status={incident.severity} />,
        <StatusBadge key={`${incident.id}-st`} status={incident.status} />,
        incident.incident_manager || "Unassigned",
        incident.created_at ? new Date(incident.created_at).toLocaleString() : "—",
      ]),
    [items],
  );

  const historyRows = useMemo(
    () =>
      history.map((event) => [
        event.created_at ? new Date(event.created_at).toLocaleString() : "—",
        `${event.from_status ?? "—"} → ${event.to_status}`,
        event.actor,
        event.reason || "—",
      ]),
    [history],
  );

  async function runAction(kind: "triage" | "remediate" | "resolve") {
    if (!selectedId) return;
    setActionBusy(true);
    setError(null);
    try {
      if (kind === "triage") {
        await triageIncident(selectedId, { reason: "Triage from console" });
      } else if (kind === "remediate") {
        await remediateIncident(selectedId, {
          reason: "Remediation started from console",
          corrective_action: "Operator remediation step",
        });
      } else {
        await resolveIncident(selectedId, {
          reason: "Resolved from console",
          root_cause: "Addressed via operator workflow",
        });
      }
      await load();
      await loadHistory(selectedId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Action failed");
    } finally {
      setActionBusy(false);
    }
  }

  return (
    <div className="space-y-6" data-testid="risk-incidents-page">
      <SectionHeader
        title="Incidents"
        subtitle="Open, triage, remediate, and resolve with append-only audit history (RAI-WP36)."
      />

      {error ? <p className="text-sm text-red-600">{error}</p> : null}
      {loading ? <p className="text-sm text-muted-foreground">Loading…</p> : null}

      <Panel title="Incidents">
        {items.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="incidents-empty">
            No incidents yet. Open one from monitoring findings or the API.
          </p>
        ) : (
          <div data-testid="incidents-table">
            <Table
              columns={["Title", "Severity", "Status", "Manager", "Opened"]}
              rows={rows}
            />
          </div>
        )}
      </Panel>

      <Panel title="Selected incident">
        {selected ? (
          <div className="space-y-3" data-testid="incident-detail">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-base font-semibold text-ink-900">{selected.title}</h3>
              <StatusBadge status={selected.status} />
              <StatusBadge status={selected.severity} />
            </div>
            <p className="text-sm text-ink-600">
              {selected.description || "No description."}
            </p>
            <p className="text-xs text-muted-foreground">
              Manager: {selected.incident_manager || "Unassigned"} · Reported by{" "}
              {selected.reported_by}
            </p>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                className="rounded-md border border-base-300 px-3 py-1.5 text-sm"
                disabled={actionBusy}
                onClick={() => void runAction("triage")}
              >
                Triage
              </button>
              <button
                type="button"
                className="rounded-md border border-base-300 px-3 py-1.5 text-sm"
                disabled={actionBusy}
                onClick={() => void runAction("remediate")}
              >
                Remediate
              </button>
              <button
                type="button"
                className="rounded-md border border-base-300 px-3 py-1.5 text-sm"
                disabled={actionBusy}
                onClick={() => void runAction("resolve")}
              >
                Resolve
              </button>
            </div>
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">Select an incident to inspect.</p>
        )}
      </Panel>

      <Panel title="Audit history">
        {history.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="history-empty">
            No history events.
          </p>
        ) : (
          <div data-testid="incident-history">
            <Table columns={["When", "Transition", "Actor", "Reason"]} rows={historyRows} />
          </div>
        )}
      </Panel>
    </div>
  );
}
