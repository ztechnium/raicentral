"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { SectionHeader } from "@/components/section-header";
import { Table } from "@/components/ui/table";
import { listEvaluationRuns } from "@/lib/api";
import type { EvaluationRun } from "@/lib/types";

export default function EvaluationRunsPage() {
  const [runs, setRuns] = useState<EvaluationRun[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await listEvaluationRuns({ limit: 100 });
      setRuns(res.data.items ?? []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load runs");
      setRuns([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="space-y-6" data-testid="evaluation-runs-page">
      <SectionHeader
        title="Evaluation runs"
        subtitle="Results from deterministic and live runners, including human review."
        actions={
          <Link
            href="/risk/evaluations"
            className="rai-btn inline-flex h-9 items-center rounded-md border border-base-200 bg-surface px-4 text-sm"
          >
            Suites
          </Link>
        }
      />

      <Panel>
        {error ? (
          <p className="text-sm text-danger-600" role="alert">
            {error}
          </p>
        ) : null}
        {loading ? <p className="text-sm text-ink-500">Loading runs…</p> : null}
        {!loading && !error && runs.length === 0 ? (
          <p className="text-sm text-ink-500" data-testid="evaluation-runs-empty">
            No runs yet. Publish a suite, create a plan for an agent version, then start runs via
            the API or assurance workflow.
          </p>
        ) : null}
        {!loading && runs.length > 0 ? (
          <Table
            columns={["Run", "Runner", "Score", "Cases", "Status"]}
            rows={runs.map((run) => [
              <span key={`${run.id}-id`}>
                <Link
                  className="font-mono text-xs text-accent-700 hover:underline"
                  href={`/risk/evaluations/runs/${run.id}`}
                >
                  {run.id.slice(0, 8)}…
                </Link>
                <div className="text-[11px] text-ink-500">
                  suite {run.suite_id.slice(0, 8)}… · v{run.suite_version}
                </div>
              </span>,
              run.runner_type,
              run.score == null ? "—" : run.score.toFixed(2),
              `${run.passed_cases}/${run.total_cases} pass${
                run.critical_failures ? ` · ${run.critical_failures} critical` : ""
              }`,
              <StatusBadge key={`${run.id}-status`} status={run.status} />,
            ])}
          />
        ) : null}
      </Panel>
    </div>
  );
}
