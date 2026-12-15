"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { SectionHeader } from "@/components/section-header";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { Table } from "@/components/ui/table";
import { getAISystems, getPolicyLifecycleHistory, snapshotPolicyLifecycle } from "@/lib/api";

type HistoryItem = {
  id: string;
  revision: number;
  status: string;
  created_by: string;
  approved_by?: string | null;
  created_at?: string | null;
};

export default function PolicyLifecyclePage() {
  const [systems, setSystems] = useState<Array<{ id: string; name: string }>>([]);
  const [systemId, setSystemId] = useState<string>("");
  const [items, setItems] = useState<HistoryItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  const loadSystems = useCallback(async () => {
    try {
      const res = await getAISystems();
      const raw = Array.isArray(res.data)
        ? res.data
        : ((res.data as { items?: Array<{ id: string; name: string }> })?.items ?? []);
      const rows = raw.map((s: { id: string; name: string }) => ({
        id: s.id,
        name: s.name,
      }));
      setSystems(rows);
      setSystemId((prev) => prev || rows[0]?.id || "");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load systems");
    }
  }, []);

  const loadHistory = useCallback(async (id: string) => {
    if (!id) {
      setItems([]);
      return;
    }
    setLoading(true);
    try {
      const res = await getPolicyLifecycleHistory(id, { limit: 50 });
      setItems(res.data.items ?? []);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load history");
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSystems();
  }, [loadSystems]);

  useEffect(() => {
    if (systemId) void loadHistory(systemId);
  }, [systemId, loadHistory]);

  const rows = useMemo(
    () =>
      items.map((item) => [
        `r${item.revision}`,
        <StatusBadge key={`${item.id}-st`} status={item.status} />,
        item.created_by,
        item.approved_by || "—",
        item.created_at ? new Date(item.created_at).toLocaleString() : "—",
      ]),
    [items],
  );

  async function snapshot() {
    if (!systemId) return;
    setBusy(true);
    try {
      await snapshotPolicyLifecycle(systemId, "Console snapshot");
      await loadHistory(systemId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Snapshot failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6" data-testid="policy-lifecycle-page">
      <SectionHeader
        title="Policy lifecycle"
        subtitle="Versioning, history, and publish workflow for policy-as-code (RAI-WP54)."
      />
      <p className="text-sm text-muted-foreground">
        <Link href="/governance/policies" className="text-accent-700 hover:underline">
          ← Policy Library
        </Link>
      </p>

      {error ? <p className="text-sm text-red-600">{error}</p> : null}

      <Panel title="AI system">
        <div className="flex flex-wrap items-center gap-3">
          <select
            className="rounded-md border border-base-300 px-3 py-2 text-sm"
            value={systemId}
            onChange={(e) => setSystemId(e.target.value)}
            data-testid="lifecycle-system-select"
          >
            {systems.length === 0 ? <option value="">No systems</option> : null}
            {systems.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="rounded-md border border-base-300 px-3 py-1.5 text-sm"
            disabled={!systemId || busy}
            onClick={() => void snapshot()}
          >
            Snapshot live policies
          </button>
        </div>
      </Panel>

      <Panel title="Revision history">
        {loading ? <p className="text-sm text-muted-foreground">Loading…</p> : null}
        {!loading && items.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="lifecycle-empty">
            No revisions yet. Snapshot live policies to create a DRAFT.
          </p>
        ) : null}
        {items.length > 0 ? (
          <div data-testid="lifecycle-history">
            <Table
              columns={["Revision", "Status", "Created by", "Approved by", "When"]}
              rows={rows}
            />
          </div>
        ) : null}
      </Panel>
    </div>
  );
}
