"use client";

import { useState } from "react";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { Button } from "@/components/ui/button";
import { baselineSummary } from "@/lib/version-governance";
import type { AgentVersionSummary, MaterialChange } from "@/lib/types";

export function VersionMaterialChangesPanel({
  version,
  changes,
  history,
  onLoadHistory,
}: {
  version: AgentVersionSummary;
  /** Current (non-superseded) comparison. */
  changes: MaterialChange[];
  /** Includes superseded comparisons; null until requested. */
  history: MaterialChange[] | null;
  onLoadHistory: () => Promise<void>;
}) {
  const [showHistory, setShowHistory] = useState(false);
  const summary = baselineSummary(version, changes);
  const rows = showHistory && history ? history : changes;
  const categories = Array.from(
    new Set(
      changes.filter((c) => c.is_material).flatMap((c) => c.impacted_evaluation_categories ?? []),
    ),
  ).sort();

  return (
    <Panel
      title="Material Changes"
      description="Compared with the accepted baseline (never an intervening draft)."
      data-testid="material-changes-panel"
      actions={
        <Button
          variant="secondary"
          onClick={async () => {
            if (!showHistory && history === null) await onLoadHistory();
            setShowHistory((v) => !v);
          }}
        >
          {showHistory ? "Current only" : "Show history"}
        </Button>
      }
    >
      <p
        data-testid="baseline-summary"
        data-kind={summary.kind}
        className="mb-3 text-sm text-ink-600"
      >
        {summary.label}
        {version.baseline_version_id && (
          <span className="ml-2 font-mono text-xs text-ink-400">
            baseline {version.baseline_version_id.slice(0, 8)}
          </span>
        )}
      </p>
      {categories.length > 0 && (
        <p className="mb-3 text-xs text-ink-500">
          Impacted evaluation categories: <span className="font-mono">{categories.join(", ")}</span>
        </p>
      )}
      {rows.length === 0 ? (
        <p className="text-sm text-ink-500">
          {summary.kind === "NO_CHANGES" ? "No changes detected." : "Nothing to compare."}
        </p>
      ) : (
        <div className="space-y-3">
          {rows.map((c, i) => (
            <div
              key={`${c.change_description}-${i}`}
              className={`rounded-lg border border-base-100 bg-base-50 p-3 text-sm ${
                c.superseded ? "opacity-60" : ""
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-ink-800">{c.change_description}</span>
                <span className="flex gap-1">
                  {c.superseded && <StatusBadge status="SUPERSEDED" />}
                  {c.is_material && <StatusBadge status="MATERIAL" />}
                </span>
              </div>
              <p className="mt-1 text-ink-500">{c.reason}</p>
              {(c.previous_value || c.current_value) && (
                <p className="mt-1 font-mono text-xs text-ink-400">
                  {c.previous_value ?? "—"} → {c.current_value ?? "—"}
                </p>
              )}
            </div>
          ))}
        </div>
      )}
    </Panel>
  );
}
