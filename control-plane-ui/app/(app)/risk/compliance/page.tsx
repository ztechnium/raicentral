"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { SectionHeader } from "@/components/section-header";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { Table } from "@/components/ui/table";
import {
  exportComplianceReport,
  getComplianceReport,
  listComplianceFrameworks,
  listComplianceMappings,
} from "@/lib/api";

type FrameworkRow = {
  framework_key: string;
  name: string;
  version: string;
  kind: string;
  mapping_count: number;
  certification_claim: boolean;
};

type MappingRow = {
  id: string;
  internal_requirement_key: string;
  external_framework: string;
  external_requirement_id: string;
  external_requirement_title: string | null;
};

export default function RiskCompliancePage() {
  const [frameworks, setFrameworks] = useState<FrameworkRow[]>([]);
  const [mappings, setMappings] = useState<MappingRow[]>([]);
  const [effectiveness, setEffectiveness] = useState<{
    assessments_total: number;
    effective_pass: number;
    effective_partial: number;
    effective_fail: number;
    not_assessed: number;
    effectiveness_pct: number;
  } | null>(null);
  const [digest, setDigest] = useState<string | null>(null);
  const [exportDigest, setExportDigest] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [fw, map, report] = await Promise.all([
        listComplianceFrameworks(),
        listComplianceMappings(),
        getComplianceReport(),
      ]);
      setFrameworks(fw.data.items ?? []);
      setMappings(map.data.items ?? []);
      setEffectiveness(report.data.control_effectiveness);
      setDigest(report.data.report_digest);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load compliance data");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const frameworkRows = useMemo(
    () =>
      frameworks.map((f) => [
        f.name,
        f.framework_key,
        f.version,
        <StatusBadge key={`${f.framework_key}-kind`} status={f.kind} />,
        String(f.mapping_count),
        f.certification_claim ? "Yes" : "No",
      ]),
    [frameworks],
  );

  const mappingRows = useMemo(
    () =>
      mappings
        .slice(0, 40)
        .map((m) => [
          m.internal_requirement_key,
          m.external_framework,
          m.external_requirement_id,
          m.external_requirement_title || "—",
        ]),
    [mappings],
  );

  async function runExport() {
    setExporting(true);
    setError(null);
    try {
      const res = await exportComplianceReport({ include_mappings: true });
      setExportDigest(res.data.export_digest);
      const blob = new Blob([JSON.stringify(res.data, null, 2)], {
        type: "application/json",
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `raicentral-compliance-export-${res.data.export_digest.slice(0, 12)}.json`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Export failed");
    } finally {
      setExporting(false);
    }
  }

  return (
    <div className="space-y-6" data-testid="risk-compliance-page">
      <SectionHeader
        title="Compliance"
        subtitle="Framework registry, NIST/ISO/EU mappings, control effectiveness, and manual export (RAI-WP37). Not a certification claim."
      />

      {error ? <p className="text-sm text-red-600">{error}</p> : null}
      {loading ? <p className="text-sm text-muted-foreground">Loading…</p> : null}

      <Panel title="Framework registry">
        {frameworks.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="frameworks-empty">
            No frameworks registered yet.
          </p>
        ) : (
          <div data-testid="frameworks-table">
            <Table
              columns={["Name", "Key", "Version", "Kind", "Mappings", "Certification claim"]}
              rows={frameworkRows}
            />
          </div>
        )}
      </Panel>

      <Panel title="Control effectiveness">
        {effectiveness ? (
          <div className="grid gap-3 sm:grid-cols-3" data-testid="effectiveness-panel">
            <div>
              <p className="text-xs text-muted-foreground">Effectiveness</p>
              <p className="text-lg font-semibold">{effectiveness.effectiveness_pct}%</p>
            </div>
            <div>
              <p className="text-xs text-muted-foreground">Pass / partial / fail</p>
              <p className="text-lg font-semibold">
                {effectiveness.effective_pass} / {effectiveness.effective_partial} /{" "}
                {effectiveness.effective_fail}
              </p>
            </div>
            <div>
              <p className="text-xs text-muted-foreground">Assessments</p>
              <p className="text-lg font-semibold">
                {effectiveness.assessments_total} ({effectiveness.not_assessed} not assessed)
              </p>
            </div>
            {digest ? (
              <p className="sm:col-span-3 text-xs text-muted-foreground">
                Report digest: <code>{digest.slice(0, 24)}…</code>
              </p>
            ) : null}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">No effectiveness data.</p>
        )}
      </Panel>

      <Panel title="NIST / ISO / EU mappings">
        {mappings.length === 0 ? (
          <p className="text-sm text-muted-foreground">No mappings.</p>
        ) : (
          <div data-testid="mappings-table">
            <Table
              columns={["Internal control", "Framework", "External ID", "Title"]}
              rows={mappingRows}
            />
            {mappings.length > 40 ? (
              <p className="mt-2 text-xs text-muted-foreground">
                Showing 40 of {mappings.length} mappings.
              </p>
            ) : null}
          </div>
        )}
      </Panel>

      <Panel title="Manual export">
        <p className="mb-3 text-sm text-ink-600">
          Download a JSON compliance export with digest. Exports never set a certification claim.
        </p>
        <button
          type="button"
          className="rounded-md border border-base-300 px-3 py-1.5 text-sm"
          disabled={exporting}
          data-testid="compliance-export-button"
          onClick={() => void runExport()}
        >
          {exporting ? "Exporting…" : "Export compliance JSON"}
        </button>
        {exportDigest ? (
          <p className="mt-2 text-xs text-muted-foreground" data-testid="export-digest">
            Last export digest: <code>{exportDigest.slice(0, 24)}…</code>
          </p>
        ) : null}
      </Panel>
    </div>
  );
}
