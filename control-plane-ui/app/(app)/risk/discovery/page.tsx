"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { SectionHeader } from "@/components/section-header";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { Table } from "@/components/ui/table";
import {
  listDiscoveryFindings,
  listDiscoveryInventory,
  runDiscoveryBypassScan,
  upsertDiscoveryInventory,
} from "@/lib/api";

type InventoryItem = {
  id: string;
  asset_key: string;
  name: string;
  source: string;
  provider: string | null;
  destination_hostname: string | null;
  status: string;
};

type Finding = {
  id: string;
  title: string;
  finding_type: string;
  severity: string;
  status: string;
};

export default function RiskDiscoveryPage() {
  const [items, setItems] = useState<InventoryItem[]>([]);
  const [findings, setFindings] = useState<Finding[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [scanSummary, setScanSummary] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [inv, finds] = await Promise.all([
        listDiscoveryInventory({ limit: 50 }),
        listDiscoveryFindings({ limit: 50 }),
      ]);
      setItems((inv.data.items ?? []) as InventoryItem[]);
      setFindings((finds.data.items ?? []) as Finding[]);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load discovery data");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const inventoryRows = useMemo(
    () =>
      items.map((item) => [
        item.name,
        item.asset_key,
        <StatusBadge key={`${item.id}-src`} status={item.source} />,
        item.provider || "—",
        item.destination_hostname || "—",
        <StatusBadge key={`${item.id}-st`} status={item.status} />,
      ]),
    [items],
  );

  const findingRows = useMemo(
    () =>
      findings.map((f) => [
        f.title,
        f.finding_type,
        <StatusBadge key={`${f.id}-sev`} status={f.severity} />,
        <StatusBadge key={`${f.id}-st`} status={f.status} />,
      ]),
    [findings],
  );

  async function addManual() {
    setBusy(true);
    setError(null);
    try {
      const key = `manual:demo:${Date.now()}`;
      await upsertDiscoveryInventory({
        asset_key: key,
        name: "Manual discovered asset",
        source: "MANUAL",
        provider: "UNKNOWN",
        destination_hostname: "example.invalid",
      });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to add inventory item");
    } finally {
      setBusy(false);
    }
  }

  async function runScan() {
    setBusy(true);
    setError(null);
    try {
      const res = await runDiscoveryBypassScan({ max_inventory: 50, max_findings: 25 });
      const d = res.data;
      setScanSummary(
        `Scanned ${d.scanned_events}: +${d.inventory_created} inventory, +${d.findings_created} findings` +
          (d.truncated ? " (truncated by coverage limit)" : ""),
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Bypass scan failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-6" data-testid="risk-discovery-page">
      <SectionHeader
        title="Discovery & shadow AI"
        subtitle="SDK/manual inventory and bypass discovery with coverage limits (RAI-WP38)."
      />
      {error ? <p className="text-sm text-red-600">{error}</p> : null}
      {loading ? <p className="text-sm text-muted-foreground">Loading…</p> : null}

      <Panel title="Actions">
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className="rounded-md border border-base-300 px-3 py-1.5 text-sm"
            disabled={busy}
            data-testid="discovery-add-manual"
            onClick={() => void addManual()}
          >
            Add manual inventory item
          </button>
          <button
            type="button"
            className="rounded-md border border-base-300 px-3 py-1.5 text-sm"
            disabled={busy}
            data-testid="discovery-bypass-scan"
            onClick={() => void runScan()}
          >
            Run bypass scan
          </button>
        </div>
        {scanSummary ? (
          <p className="mt-2 text-xs text-muted-foreground" data-testid="discovery-scan-summary">
            {scanSummary}
          </p>
        ) : null}
      </Panel>

      <Panel title="Discovered inventory">
        {items.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="discovery-inventory-empty">
            No discovered assets yet.
          </p>
        ) : (
          <div data-testid="discovery-inventory-table">
            <Table
              columns={["Name", "Key", "Source", "Provider", "Host", "Status"]}
              rows={inventoryRows}
            />
          </div>
        )}
      </Panel>

      <Panel title="Discovery findings">
        {findings.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="discovery-findings-empty">
            No discovery findings yet. Run a bypass scan after network observations.
          </p>
        ) : (
          <div data-testid="discovery-findings-table">
            <Table columns={["Title", "Type", "Severity", "Status"]} rows={findingRows} />
          </div>
        )}
      </Panel>
    </div>
  );
}
