"use client";

import { useState } from "react";
import { FormField } from "@/components/registry/form-field";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Table } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { createRiskAssessment, updateRiskAssessmentStatus } from "@/lib/api";
import { useWriteAccess } from "@/lib/hooks/use-write-access";
import { RISK_TIERS } from "@/lib/registry-constants";
import {
  allowedAssessmentTransitions,
  currentAssessment,
  tierForScore,
  validateAssessmentForm,
} from "@/lib/version-governance";
import type { RiskAssessmentSummary } from "@/lib/types";

const fmt = (v?: string | null) => (v ? new Date(v).toLocaleString() : "—");

export function VersionRiskAssessmentPanel({
  versionId,
  aiSystemId,
  assessments,
  onAssessmentsChange,
  onFullRefresh,
  onLinkedRefresh,
}: {
  versionId: string;
  aiSystemId: string;
  assessments: RiskAssessmentSummary[];
  onAssessmentsChange: (next: RiskAssessmentSummary[]) => void;
  /** Reload everything (assessments, readiness, changes, risk). */
  onFullRefresh: () => void;
  /** Reload readiness / assurance / risk governance only. */
  onLinkedRefresh: () => void;
}) {
  const canWrite = useWriteAccess();
  const [form, setForm] = useState({ risk_tier: "MEDIUM", overall_score: 40, rationale: "" });
  const [touched, setTouched] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [approving, setApproving] = useState<RiskAssessmentSummary | null>(null);
  const [reason, setReason] = useState("");

  const current = currentAssessment(assessments);
  const latestApproved = assessments.find((a) => a.status === "APPROVED");
  const validationErrors = validateAssessmentForm(form);

  const create = async () => {
    setTouched(true);
    if (validationErrors.length > 0) return;
    setError(null);
    try {
      await createRiskAssessment({
        ai_system_id: aiSystemId,
        agent_version_id: versionId,
        risk_tier: form.risk_tier,
        overall_score: form.overall_score,
        rationale: form.rationale,
      });
      setForm({ ...form, rationale: "" });
      setTouched(false);
      onFullRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to record assessment");
    }
  };

  const transition = async (a: RiskAssessmentSummary, status: string) => {
    if (status === a.status) return;
    if (status === "APPROVED") {
      // Approval needs an auditable reason; approver/time are server-derived.
      setApproving(a);
      setReason("");
      return;
    }
    setError(null);
    setBusyId(a.id);
    try {
      await updateRiskAssessmentStatus(a.id, status);
      onAssessmentsChange(assessments.map((x) => (x.id === a.id ? { ...x, status } : x)));
      onLinkedRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update assessment status");
    } finally {
      setBusyId(null);
    }
  };

  const confirmApprove = async () => {
    if (!approving) return;
    if (!reason.trim()) {
      setError("An approval reason is required.");
      return;
    }
    setError(null);
    setBusyId(approving.id);
    try {
      await updateRiskAssessmentStatus(approving.id, "APPROVED", {
        reason,
        expected_revision: approving.assessment_version,
      });
      setApproving(null);
      onFullRefresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Approval was rejected");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <Panel
      title="Risk Assessment"
      description="Approved human assessment of expected risk for this exact version."
      data-testid="risk-assessment-panel"
    >
      <div id="risk-assessment" />
      <section
        aria-label="Current approved assessment"
        className="mb-4 rounded-lg border border-base-100 bg-base-50 p-3 text-sm"
      >
        {current ? (
          <dl className="grid gap-2 sm:grid-cols-2">
            <div>
              <dt className="text-xs uppercase text-ink-400">Current</dt>
              <dd>
                <StatusBadge status="CURRENT" /> rev {current.assessment_version} ·{" "}
                {current.risk_tier} · {current.overall_score}
              </dd>
            </div>
            <div>
              <dt className="text-xs uppercase text-ink-400">Assessed / approved by</dt>
              <dd>
                {current.assessed_by ?? "—"} / {current.approved_by ?? "—"}
              </dd>
            </div>
            <div>
              <dt className="text-xs uppercase text-ink-400">Review deadline</dt>
              <dd>{fmt(current.valid_until)}</dd>
            </div>
            <div>
              <dt className="text-xs uppercase text-ink-400">Methodology</dt>
              <dd className="font-mono text-xs">{current.methodology_revision ?? "—"}</dd>
            </div>
          </dl>
        ) : (
          <p data-testid="no-current-assessment">
            <StatusBadge status={latestApproved?.validity ?? "MISSING"} />{" "}
            <span className="text-ink-600">
              {latestApproved
                ? "The latest approved assessment is not valid for this configuration."
                : "No approved assessment for this version. Draft or submitted records do not count."}
            </span>
          </p>
        )}
      </section>

      {canWrite && (
        <div className="mb-4 space-y-3">
          <FormField label="Overall Score (0–100)">
            <Input
              type="number"
              min={0}
              max={100}
              value={form.overall_score}
              onChange={(e) => {
                const score = Number(e.target.value);
                setForm({
                  ...form,
                  overall_score: score,
                  risk_tier: tierForScore(score) ?? form.risk_tier,
                });
              }}
            />
          </FormField>
          <FormField label="Risk Tier">
            <Select
              value={form.risk_tier}
              onChange={(e) => setForm({ ...form, risk_tier: e.target.value })}
            >
              {RISK_TIERS.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </Select>
          </FormField>
          <FormField label="Rationale">
            <Textarea
              rows={2}
              value={form.rationale}
              onChange={(e) => setForm({ ...form, rationale: e.target.value })}
            />
          </FormField>
          {touched && validationErrors.length > 0 && (
            <ul role="alert" className="list-disc pl-5 text-sm text-danger-600">
              {validationErrors.map((m) => (
                <li key={m}>{m}</li>
              ))}
            </ul>
          )}
          <Button variant="secondary" onClick={() => void create()}>
            Record Assessment
          </Button>
        </div>
      )}
      {error ? (
        <p role="alert" className="mb-3 text-sm text-danger-600">
          {error}
        </p>
      ) : null}

      {approving && (
        <div
          className="mb-4 space-y-2 rounded-lg border border-accent-500/35 bg-accent-50 p-3"
          role="group"
          aria-label="Approve assessment"
        >
          <p className="text-sm font-medium">
            Approve revision {approving.assessment_version ?? ""} ({approving.risk_tier},{" "}
            {approving.overall_score}). This supersedes the previous approved record.
          </p>
          <FormField label="Approval reason">
            <Textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} />
          </FormField>
          <div className="flex gap-2">
            <Button onClick={() => void confirmApprove()} disabled={busyId === approving.id}>
              Confirm approval
            </Button>
            <Button variant="secondary" onClick={() => setApproving(null)}>
              Cancel
            </Button>
          </div>
        </div>
      )}

      {assessments.length > 0 && (
        <Table
          columns={[
            "Status",
            "Rev",
            "Risk Tier",
            "Score",
            "Validity",
            "Approved by",
            "Valid until",
          ]}
          rows={assessments.map((a) => {
            const next = allowedAssessmentTransitions(a, canWrite);
            return [
              <Select
                key={a.id}
                aria-label={`Risk assessment ${a.id}`}
                className="h-8 min-w-36 text-xs"
                value={a.status}
                disabled={busyId === a.id || next.length === 0}
                onChange={(e) => void transition(a, e.target.value)}
              >
                <option value={a.status}>{a.status}</option>
                {next.map((status) => (
                  <option key={status} value={status}>
                    {status}
                  </option>
                ))}
              </Select>,
              a.assessment_version?.toString() ?? "—",
              a.risk_tier ?? "—",
              a.overall_score?.toString() ?? "—",
              a.validity ? <StatusBadge key={`v-${a.id}`} status={a.validity} /> : "—",
              a.approved_by ?? "—",
              fmt(a.valid_until),
            ];
          })}
        />
      )}
    </Panel>
  );
}
