"use client";

import Link from "next/link";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { Select } from "@/components/ui/select";
import {
  assuranceLabel,
  assuranceValidUntil,
  checkLabel,
  deriveEligibility,
} from "@/lib/version-governance";
import type { AgentVersionSummary, DeploymentReadiness, VersionAssurance } from "@/lib/types";

const ENVIRONMENTS = ["PRODUCTION", "STAGING", "TEST", "DEVELOPMENT"] as const;

export function VersionAssurancePanel({
  version,
  environment,
  onEnvironmentChange,
  readiness,
  assurance,
  fetchFailed,
}: {
  version: AgentVersionSummary;
  environment: string;
  onEnvironmentChange: (env: string) => void;
  readiness: DeploymentReadiness | null;
  assurance: VersionAssurance | null;
  /** True when the readiness/assurance request errored (distinct from "missing"). */
  fetchFailed: boolean;
}) {
  const eligibility = deriveEligibility(readiness, fetchFailed);
  const label = assuranceLabel(readiness, assurance, fetchFailed);
  const validUntil = assuranceValidUntil(readiness, assurance?.current);
  const reassessment = readiness?.reassessment_required ?? assurance?.reassessment_required;
  const ready = readiness?.checks ?? [];

  return (
    <Panel
      title="Assurance"
      description="Deployment eligibility for this exact agent version. One server-evaluated decision."
      data-testid="assurance-panel"
    >
      {fetchFailed && (
        <p role="alert" className="mb-3 rounded-lg bg-warn-50 px-3 py-2 text-sm text-warn-700">
          Eligibility could not be loaded, so it is shown as UNKNOWN. It is not assumed eligible.
        </p>
      )}
      <dl className="mb-4 grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-3">
        <div>
          <dt className="text-xs uppercase text-ink-400">Target Environment</dt>
          <dd>
            <Select
              aria-label="Target environment"
              className="h-8 min-w-36 text-xs"
              value={environment}
              onChange={(e) => onEnvironmentChange(e.target.value)}
            >
              {ENVIRONMENTS.map((env) => (
                <option key={env} value={env}>
                  {env}
                </option>
              ))}
            </Select>
          </dd>
        </div>
        <div>
          <dt className="text-xs uppercase text-ink-400">{environment} Eligibility</dt>
          <dd data-testid="eligibility-badge">
            <StatusBadge status={eligibility.state} />
          </dd>
        </div>
        <div>
          <dt className="text-xs uppercase text-ink-400">Gate / Assurance</dt>
          <dd>
            <StatusBadge status={label} />
          </dd>
        </div>
        <div>
          <dt className="text-xs uppercase text-ink-400">Valid Until</dt>
          <dd>{validUntil ? new Date(validUntil).toLocaleString() : "—"}</dd>
        </div>
        <div>
          <dt className="text-xs uppercase text-ink-400">Policy</dt>
          <dd>
            {readiness?.mode
              ? `${readiness.mode} (rev ${readiness.policy_revision ?? 0})`
              : "Unknown"}
            {readiness?.mode === "COMPATIBILITY" && (
              <span className="ml-2 text-xs text-warn-700">
                legacy mode: gaps are not blocking and assurance is not verified
              </span>
            )}
          </dd>
        </div>
        <div>
          <dt className="text-xs uppercase text-ink-400">Assessment</dt>
          <dd>
            {readiness?.assessment
              ? `rev ${readiness.assessment.revision} · ${readiness.assessment.risk_tier ?? "—"}`
              : "None current"}
          </dd>
        </div>
        <div>
          <dt className="text-xs uppercase text-ink-400">Reassessment Required</dt>
          <dd>{reassessment === undefined ? "Unknown" : reassessment ? "Yes" : "No"}</dd>
        </div>
        <div>
          <dt className="text-xs uppercase text-ink-400">Config Digest</dt>
          <dd className="truncate font-mono text-xs">
            {assurance?.current?.config_digest ?? version.configuration_digest ?? "—"}
          </dd>
        </div>
        <div>
          <dt className="text-xs uppercase text-ink-400">Governance Fingerprint</dt>
          <dd className="truncate font-mono text-xs">{version.governance_fingerprint ?? "—"}</dd>
        </div>
      </dl>

      <nav aria-label="Assurance actions" className="mb-4 flex flex-wrap gap-3 text-sm">
        <a className="font-medium text-brand-600 hover:underline" href="#risk-assessment">
          Record / Review Assessment
        </a>
        <Link className="font-medium text-brand-600 hover:underline" href="/risk/evaluations">
          View Required Evaluations
        </Link>
        <Link className="font-medium text-brand-600 hover:underline" href="/risk/gates">
          Evaluate Gate
        </Link>
        <Link className="font-medium text-brand-600 hover:underline" href="/risk/evidence-packages">
          View Evidence
        </Link>
      </nav>

      {eligibility.blocking.length > 0 && (
        <div className="space-y-2" data-testid="blocking-failures">
          <p className="text-xs uppercase text-ink-400">Blocking failures</p>
          {eligibility.blocking.map((f) => (
            <div
              key={f.name}
              className="rounded-lg border border-danger-100 bg-danger-50 px-3 py-2 text-sm text-danger-700"
            >
              <span className="font-medium">{f.name}</span>: {f.detail}
            </div>
          ))}
        </div>
      )}
      {eligibility.advisory.length > 0 && (
        <div className="mt-3 space-y-2" data-testid="advisory-failures">
          <p className="text-xs uppercase text-ink-400">Non-blocking (review)</p>
          {eligibility.advisory.map((f) => (
            <div
              key={f.name}
              className="rounded-lg border border-warn-100 bg-warn-50 px-3 py-2 text-sm text-warn-700"
            >
              <span className="font-medium">{f.name}</span>: {f.detail}
            </div>
          ))}
        </div>
      )}
      {ready.length > 0 && (
        <div className="mt-4 divide-y divide-base-100">
          {ready.map((c) => (
            <div
              key={c.code ?? c.name}
              className="flex items-center justify-between gap-3 py-2 text-sm"
            >
              <span>{c.name}</span>
              <StatusBadge status={checkLabel(c)} />
            </div>
          ))}
        </div>
      )}
    </Panel>
  );
}
