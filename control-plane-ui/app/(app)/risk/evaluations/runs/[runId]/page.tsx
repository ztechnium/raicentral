"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { SectionHeader } from "@/components/section-header";
import { Table } from "@/components/ui/table";
import { getEvaluationRun } from "@/lib/api";
import type { EvaluationRunDetail } from "@/lib/types";

export default function EvaluationRunDetailPage() {
  const params = useParams<{ runId: string }>();
  const runId = params.runId;
  const [run, setRun] = useState<EvaluationRunDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await getEvaluationRun(runId);
      setRun(res.data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load run");
      setRun(null);
    } finally {
      setLoading(false);
    }
  }, [runId]);

  useEffect(() => {
    void load();
  }, [load]);

  if (loading) return <p className="text-sm text-ink-500">Loading run…</p>;
  if (error || !run) {
    return (
      <p className="text-sm text-danger-600" role="alert">
        {error ?? "Run not found"}
      </p>
    );
  }

  const caseResults = run.case_results ?? [];

  return (
    <div className="space-y-6" data-testid="evaluation-run-detail">
      <SectionHeader
        title={`Run ${run.id.slice(0, 8)}…`}
        subtitle={`${run.runner_type} ${run.runner_version} · suite v${run.suite_version}`}
        actions={
          <Link
            href="/risk/evaluations/runs"
            className="rai-btn inline-flex h-9 items-center rounded-md border border-base-200 bg-surface px-4 text-sm"
          >
            All runs
          </Link>
        }
      />

      <div className="flex flex-wrap items-center gap-3">
        <StatusBadge status={run.status} />
        <span className="text-sm text-ink-500">
          Score {run.score == null ? "—" : run.score.toFixed(4)} · {run.passed_cases}/
          {run.total_cases} passed · {run.failed_cases} failed
        </span>
      </div>

      <Panel title="Case results">
        {caseResults.length === 0 ? (
          <p className="text-sm text-ink-500">No case results recorded.</p>
        ) : (
          <Table
            columns={["Case", "Score", "Status", "Explanation"]}
            rows={caseResults.map((cr) => [
              <span key={`${cr.id}-key`} className="font-mono text-xs">
                {cr.case_key}
              </span>,
              cr.score,
              <StatusBadge key={`${cr.id}-status`} status={cr.status} />,
              <span key={`${cr.id}-exp`} className="max-w-md truncate text-xs text-ink-500">
                {cr.explanation ?? "—"}
              </span>,
            ])}
          />
        )}
      </Panel>

      {run.evidence ? (
        <Panel title="Evidence">
          <pre className="max-h-64 overflow-auto rounded bg-surface-muted p-3 text-xs">
            {JSON.stringify(run.evidence, null, 2)}
          </pre>
        </Panel>
      ) : null}
    </div>
  );
}
