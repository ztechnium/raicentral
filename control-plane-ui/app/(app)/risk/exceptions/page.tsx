"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { SectionHeader } from "@/components/section-header";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { Table } from "@/components/ui/table";
import {
  approveGovernanceException,
  listGovernanceExceptions,
  rejectGovernanceException,
  revokeGovernanceException,
} from "@/lib/api";
import type { GovernanceException } from "@/lib/types";

export default function RiskExceptionsPage() {
  const [items, setItems] = useState<GovernanceException[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await listGovernanceExceptions({ limit: 50 });
      const next = res.data.items ?? [];
      setItems(next);
      setSelectedId((prev) => prev ?? next[0]?.id ?? null);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load exceptions");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const selected = useMemo(
    () => items.find((i) => i.id === selectedId) ?? null,
    [items, selectedId],
  );

  const rows = useMemo(
    () =>
      items.map((exc) => [
        <button
          key={`${exc.id}-just`}
          type="button"
          className="text-left text-sm font-medium text-accent-700 hover:underline"
          onClick={() => setSelectedId(exc.id)}
        >
          {(exc.business_justification || "Exception").slice(0, 48)}
        </button>,
        <StatusBadge key={`${exc.id}-st`} status={exc.status} />,
        exc.requester || "—",
        exc.approver || "—",
        exc.created_at ? new Date(exc.created_at).toLocaleString() : "—",
      ]),
    [items],
  );

  async function run(kind: "approve" | "reject" | "revoke") {
    if (!selectedId) return;
    setBusy(true);
    setError(null);
    try {
      if (kind === "approve") {
        await approveGovernanceException(selectedId, "Approved from console");
      } else if (kind === "reject") {
        await rejectGovernanceException(selectedId, "Rejected from console");
      } else {
        await revokeGovernanceException(selectedId, "Revoked from console");
      }
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Action failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6" data-testid="risk-exceptions-page">
      <SectionHeader
        title="Exceptions"
        subtitle="Request, approve, reject, and revoke control exceptions (RAI-WP37)."
      />
      {error ? <p className="text-sm text-red-600">{error}</p> : null}
      {loading ? <p className="text-sm text-muted-foreground">Loading…</p> : null}

      <Panel title="Exceptions">
        {items.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="exceptions-empty">
            No exceptions yet.
          </p>
        ) : (
          <div data-testid="exceptions-table">
            <Table
              columns={["Justification", "Status", "Requester", "Approver", "Created"]}
              rows={rows}
            />
          </div>
        )}
      </Panel>

      <Panel title="Selected exception">
        {selected ? (
          <div className="space-y-3" data-testid="exception-detail">
            <StatusBadge status={selected.status} />
            <p className="text-sm text-ink-600">{selected.business_justification}</p>
            <p className="text-xs text-muted-foreground">
              Risk: {selected.risk || "—"} · Decision: {selected.decision_reason || "—"}
            </p>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                className="rounded-md border border-base-300 px-3 py-1.5 text-sm"
                disabled={busy}
                onClick={() => void run("approve")}
              >
                Approve
              </button>
              <button
                type="button"
                className="rounded-md border border-base-300 px-3 py-1.5 text-sm"
                disabled={busy}
                onClick={() => void run("reject")}
              >
                Reject
              </button>
              <button
                type="button"
                className="rounded-md border border-base-300 px-3 py-1.5 text-sm"
                disabled={busy}
                onClick={() => void run("revoke")}
              >
                Revoke
              </button>
            </div>
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">Select an exception.</p>
        )}
      </Panel>
    </div>
  );
}
