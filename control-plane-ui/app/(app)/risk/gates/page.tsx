"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { SectionHeader } from "@/components/section-header";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Table } from "@/components/ui/table";
import {
  compareDeploymentGates,
  createDeploymentGate,
  evaluateDeploymentGate,
  getAISystems,
  listDeploymentGates,
  listEvaluationWaivers,
  reevaluateDeploymentGate,
} from "@/lib/api";
import type { AISystemSummary, DeploymentGate, EvaluationWaiver } from "@/lib/types";

export default function DeploymentGatesPage() {
  const [gates, setGates] = useState<DeploymentGate[]>([]);
  const [waivers, setWaivers] = useState<EvaluationWaiver[]>([]);
  const [systems, setSystems] = useState<AISystemSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [systemFilter, setSystemFilter] = useState("");
  const [versionId, setVersionId] = useState("");
  const [baselineVersionId, setBaselineVersionId] = useState("");
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [comparison, setComparison] = useState<{
    regression_detected: boolean;
    decision_regression: boolean;
    baseline_decision?: string | null;
    candidate_decision?: string | null;
  } | null>(null);
  const [creating, setCreating] = useState(false);
  const [newGateName, setNewGateName] = useState("Production Gate");

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [gateRes, waiverRes, sysRes] = await Promise.all([
        listDeploymentGates({
          ai_system_id: systemFilter || undefined,
          environment: "PRODUCTION",
        }),
        listEvaluationWaivers({
          ai_system_id: systemFilter || undefined,
        }),
        getAISystems(),
      ]);
      setGates(gateRes.data.items ?? []);
      setWaivers(waiverRes.data.items ?? []);
      setSystems(Array.isArray(sysRes.data) ? sysRes.data : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load deployment gates");
      setGates([]);
      setWaivers([]);
    } finally {
      setLoading(false);
    }
  }, [systemFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  async function onCreateGate() {
    if (!systemFilter) {
      setActionMsg("Select an AI system before creating a gate.");
      return;
    }
    setCreating(true);
    setActionMsg(null);
    try {
      await createDeploymentGate({
        ai_system_id: systemFilter,
        name: newGateName.trim() || "Production Gate",
        environment: "PRODUCTION",
        auto_from_requirements: true,
      });
      await load();
      setActionMsg("Deployment gate created from current requirements.");
    } catch (err) {
      setActionMsg(err instanceof Error ? err.message : "Create failed");
    } finally {
      setCreating(false);
    }
  }

  async function onEvaluate() {
    if (!versionId.trim()) {
      setActionMsg("Agent version id is required to evaluate.");
      return;
    }
    setActionMsg(null);
    setComparison(null);
    try {
      const res = await evaluateDeploymentGate(versionId.trim(), {
        environment: "PRODUCTION",
      });
      const digest =
        (res.data.version_bound_evidence?.config_digest as string | undefined) ?? "n/a";
      setActionMsg(
        `Gate decision ${res.data.decision} (digest ${digest.slice(0, 12)}…). Evidence bound to version.`,
      );
    } catch (err) {
      setActionMsg(err instanceof Error ? err.message : "Evaluate failed");
    }
  }

  async function onReevaluate() {
    if (!versionId.trim()) {
      setActionMsg("Agent version id is required to re-evaluate.");
      return;
    }
    setActionMsg(null);
    try {
      const res = await reevaluateDeploymentGate(versionId.trim(), {
        environment: "PRODUCTION",
        require_reassessment: true,
      });
      setActionMsg(
        res.data.reassessment_completed
          ? `Re-evaluation ${res.data.gate_evaluation.decision}; reassessment completed.`
          : `Re-evaluation ${res.data.gate_evaluation.decision}; reassessment still open.`,
      );
    } catch (err) {
      setActionMsg(err instanceof Error ? err.message : "Re-evaluate failed");
    }
  }

  async function onCompare() {
    if (!versionId.trim() || !baselineVersionId.trim()) {
      setActionMsg("Candidate and baseline version ids are required to compare.");
      return;
    }
    setActionMsg(null);
    try {
      const res = await compareDeploymentGates(versionId.trim(), baselineVersionId.trim(), {
        environment: "PRODUCTION",
      });
      setComparison(res.data.comparison);
      setActionMsg(
        res.data.comparison.regression_detected
          ? "Regression detected between baseline and candidate."
          : "No regression detected.",
      );
    } catch (err) {
      setComparison(null);
      setActionMsg(err instanceof Error ? err.message : "Compare failed");
    }
  }

  const systemName = (id: string) => systems.find((s) => s.id === id)?.name ?? id.slice(0, 8);

  return (
    <div className="space-y-6" data-testid="deployment-gates-page">
      <SectionHeader
        title="Deployment Gates"
        subtitle="Version-bound gate decisions, waivers, comparison, and re-evaluation after material changes."
        actions={
          <Link
            href="/risk/evaluations"
            className="rai-btn inline-flex h-9 items-center rounded-md border border-base-200 bg-surface px-4 text-sm text-ink-700 shadow-sm hover:bg-surface-hover"
          >
            Evaluation suites
          </Link>
        }
      />

      <Panel>
        <div className="mb-4 flex flex-wrap gap-3">
          <Select
            aria-label="Filter by AI system"
            value={systemFilter}
            onChange={(e) => setSystemFilter(e.target.value)}
          >
            <option value="">All AI systems</option>
            {systems.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </Select>
          <Input
            aria-label="New gate name"
            value={newGateName}
            onChange={(e) => setNewGateName(e.target.value)}
            placeholder="Gate name"
            className="max-w-xs"
          />
          <Button type="button" onClick={() => void onCreateGate()} disabled={creating}>
            Create gate
          </Button>
        </div>

        {error ? (
          <p className="text-sm text-danger-600" role="alert">
            {error}
          </p>
        ) : null}
        {loading ? <p className="text-sm text-ink-500">Loading gates…</p> : null}
        {!loading && gates.length === 0 ? (
          <p className="text-sm text-ink-500" data-testid="gates-empty">
            No deployment gates yet. Select an AI system and create one from requirements.
          </p>
        ) : null}
        {gates.length > 0 ? (
          <Table
            columns={["Name", "System", "Environment", "Conditions", "Status"]}
            rows={gates.map((g) => [
              g.name,
              systemName(g.ai_system_id),
              g.environment,
              Array.isArray(g.conditions) ? g.conditions.length : 0,
              <StatusBadge key={`${g.id}-status`} status={g.enabled ? "ENABLED" : "DISABLED"} />,
            ])}
          />
        ) : null}
      </Panel>

      <Panel>
        <h2 className="mb-3 text-base font-semibold text-ink-900">
          Evaluate / compare / re-evaluate
        </h2>
        <div className="mb-3 flex flex-wrap gap-3">
          <Input
            aria-label="Candidate agent version id"
            value={versionId}
            onChange={(e) => setVersionId(e.target.value)}
            placeholder="Candidate agent version id"
            className="min-w-[16rem] flex-1"
            data-testid="candidate-version-id"
          />
          <Input
            aria-label="Baseline agent version id"
            value={baselineVersionId}
            onChange={(e) => setBaselineVersionId(e.target.value)}
            placeholder="Baseline agent version id"
            className="min-w-[16rem] flex-1"
            data-testid="baseline-version-id"
          />
        </div>
        <div className="flex flex-wrap gap-2">
          <Button type="button" onClick={() => void onEvaluate()} data-testid="evaluate-gate">
            Evaluate gate
          </Button>
          <Button
            type="button"
            variant="secondary"
            onClick={() => void onCompare()}
            data-testid="compare-gates"
          >
            Compare versions
          </Button>
          <Button
            type="button"
            variant="secondary"
            onClick={() => void onReevaluate()}
            data-testid="reevaluate-gate"
          >
            Re-evaluate (material change)
          </Button>
        </div>
        {actionMsg ? (
          <p className="mt-3 text-sm text-ink-600" data-testid="gates-action-msg" role="status">
            {actionMsg}
          </p>
        ) : null}
        {comparison ? (
          <div
            className="mt-3 rounded-md border border-base-200 bg-base-50 p-3 text-sm"
            data-testid="gates-comparison"
          >
            <p>
              Baseline decision: <strong>{comparison.baseline_decision ?? "n/a"}</strong>
              {" · "}
              Candidate decision: <strong>{comparison.candidate_decision ?? "n/a"}</strong>
            </p>
            <p>
              Regression detected: <strong>{comparison.regression_detected ? "yes" : "no"}</strong>
              {comparison.decision_regression ? " (decision regress)" : ""}
            </p>
          </div>
        ) : null}
      </Panel>

      <Panel>
        <h2 className="mb-3 text-base font-semibold text-ink-900">Waivers</h2>
        {waivers.length === 0 ? (
          <p className="text-sm text-ink-500" data-testid="waivers-empty">
            No evaluation waivers for this filter.
          </p>
        ) : (
          <Table
            columns={["Status", "Version", "Requester", "Environment", "Justification"]}
            rows={waivers.map((w) => [
              <StatusBadge key={`${w.id}-status`} status={w.status} />,
              <span key={`${w.id}-ver`} className="font-mono text-xs">
                {w.agent_version_id.slice(0, 8)}…
              </span>,
              w.requester,
              w.environment,
              <span key={`${w.id}-just`} className="max-w-xs truncate">
                {w.justification}
              </span>,
            ])}
          />
        )}
      </Panel>
    </div>
  );
}
