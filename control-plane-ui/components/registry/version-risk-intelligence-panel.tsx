"use client";

import Link from "next/link";
import { useState } from "react";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { Button } from "@/components/ui/button";
import { startReassessment } from "@/lib/api";
import { useWriteAccess } from "@/lib/hooks/use-write-access";
import type { VersionRiskGovernance } from "@/lib/types";

export function VersionRiskIntelligencePanel({
  versionId,
  governance,
  fetchFailed,
  onChanged,
}: {
  versionId: string;
  governance: VersionRiskGovernance | null;
  fetchFailed: boolean;
  onChanged: () => void;
}) {
  const canWrite = useWriteAccess();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<string | null>(null);

  if (!governance) {
    return (
      <Panel title="Risk Intelligence" data-testid="risk-intelligence-panel">
        <p className="text-sm text-ink-500">
          {fetchFailed
            ? "Observed risk could not be loaded (UNKNOWN). Absence of data is not treated as zero risk."
            : "Loading observed risk…"}
        </p>
      </Panel>
    );
  }

  const {
    observed_cumulative: cum,
    observed_recent: rec,
    open_reassessment_triggers: triggers,
  } = governance;
  const noTelemetry = rec.coverage === "UNKNOWN" && cum.signal_count === 0;
  const openIds = triggers.map((t) => t.id);

  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await startReassessment(versionId, openIds);
      setCreated(res.data.id);
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start reassessment");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Panel
      title="Risk Intelligence"
      description="Observed runtime risk, shown beside (never merged with) the approved assessment."
      data-testid="risk-intelligence-panel"
    >
      <dl className="mb-4 grid gap-3 text-sm sm:grid-cols-3">
        <div>
          <dt className="text-xs uppercase text-ink-400">Approved assessment (baseline)</dt>
          <dd>
            <StatusBadge status={governance.assessment_baseline.validity} />{" "}
            {governance.assessment_baseline.risk_tier ?? "—"} ·{" "}
            {governance.assessment_baseline.overall_score ?? "—"}
          </dd>
        </div>
        <div>
          <dt className="text-xs uppercase text-ink-400">
            Observed cumulative (cap {cum.score_cap})
          </dt>
          <dd data-testid="observed-cumulative">
            {noTelemetry ? (
              <StatusBadge status="UNKNOWN" />
            ) : (
              <>
                {cum.score ?? 0} · <StatusBadge status={cum.level ?? "NONE"} /> · {cum.signal_count}{" "}
                signals
              </>
            )}
          </dd>
        </div>
        <div>
          <dt className="text-xs uppercase text-ink-400">Observed recent ({rec.window_days}d)</dt>
          <dd data-testid="observed-recent">
            {rec.score === null ? (
              <StatusBadge status="UNKNOWN" />
            ) : (
              <>
                {rec.score} · <StatusBadge status={rec.level ?? "NONE"} />
              </>
            )}{" "}
            <span className="text-xs text-ink-500">
              coverage <StatusBadge status={rec.coverage} /> as of{" "}
              {new Date(rec.as_of).toLocaleString()}
            </span>
          </dd>
        </div>
      </dl>
      {noTelemetry && (
        <p className="mb-3 text-sm text-ink-500">
          No telemetry recorded yet. This is unknown, not an observed zero.
        </p>
      )}
      {governance.baseline_vs_observed === "OBSERVED_ABOVE_BASELINE" && (
        <p role="status" className="mb-3 rounded-lg bg-warn-50 px-3 py-2 text-sm text-warn-700">
          Observed risk level is above the approved assessment tier. Human review is recommended;
          the approved assessment is unchanged.
        </p>
      )}
      {rec.top_drivers.length > 0 && (
        <p className="mb-3 text-xs text-ink-500">
          Drivers: {rec.top_drivers.map((d) => `${d.driver} (+${d.points})`).join(", ")}
        </p>
      )}

      {governance.open_findings.length > 0 && (
        <div className="mb-3">
          <p className="text-xs uppercase text-ink-400">
            Open findings (
            <Link className="text-brand-600 hover:underline" href="/risk/findings">
              view
            </Link>
            )
          </p>
          <ul className="mt-1 space-y-1 text-sm">
            {governance.open_findings.map((f) => (
              <li key={f.id}>
                <StatusBadge status={f.severity} /> {f.title}{" "}
                <span className="text-xs text-ink-400">{f.status}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div>
        <p className="text-xs uppercase text-ink-400">Open reassessment triggers</p>
        {triggers.length === 0 ? (
          <p className="mt-1 text-sm text-ink-500">None.</p>
        ) : (
          <ul className="mt-1 space-y-2 text-sm" data-testid="open-triggers">
            {triggers.map((t) => (
              <li key={t.id} className="rounded-lg border border-base-100 bg-base-50 p-2">
                <StatusBadge status={t.blocking ? "BLOCKING" : "REVIEW"} />{" "}
                {t.reason ?? t.trigger_type}
                {t.evidence_refs.length > 0 && (
                  <span className="ml-2 font-mono text-xs text-ink-400">
                    {t.evidence_refs.slice(0, 3).join(", ")}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
        {canWrite && triggers.length > 0 && (
          <Button className="mt-3" variant="secondary" disabled={busy} onClick={() => void start()}>
            Start reassessment
          </Button>
        )}
        {created && (
          <p role="status" className="mt-2 text-sm text-ink-600">
            Draft assessment created. It must still be reviewed and approved.
          </p>
        )}
        {error ? (
          <p role="alert" className="mt-2 text-sm text-danger-600">
            {error}
          </p>
        ) : null}
      </div>
    </Panel>
  );
}
