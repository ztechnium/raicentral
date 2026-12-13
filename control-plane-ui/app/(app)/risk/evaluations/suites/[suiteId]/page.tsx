"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { SectionHeader } from "@/components/section-header";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  addEvaluationCase,
  getEvaluationSuite,
  publishEvaluationSuite,
  setEvaluationCaseHumanDecision,
} from "@/lib/api";
import type { EvaluationCase, EvaluationSuiteDetail } from "@/lib/types";

export default function EvaluationSuiteDetailPage() {
  const params = useParams<{ suiteId: string }>();
  const suiteId = params.suiteId;
  const [suite, setSuite] = useState<EvaluationSuiteDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [caseForm, setCaseForm] = useState({
    case_key: "",
    name: "",
    input_json: "{}",
    expected_json: "{}",
  });
  const [reviewNotes, setReviewNotes] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await getEvaluationSuite(suiteId);
      setSuite(res.data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load suite");
      setSuite(null);
    } finally {
      setLoading(false);
    }
  }, [suiteId]);

  useEffect(() => {
    void load();
  }, [load]);

  async function onPublish() {
    setActionError(null);
    try {
      await publishEvaluationSuite(suiteId);
      await load();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Publish failed");
    }
  }

  async function onAddCase() {
    setActionError(null);
    try {
      let input_fixture: Record<string, unknown> = {};
      let expected_behavior: Record<string, unknown> = {};
      try {
        input_fixture = JSON.parse(caseForm.input_json || "{}") as Record<string, unknown>;
        expected_behavior = JSON.parse(caseForm.expected_json || "{}") as Record<
          string,
          unknown
        >;
      } catch {
        setActionError("Dataset JSON must be valid.");
        return;
      }
      await addEvaluationCase(suiteId, {
        case_key: caseForm.case_key.trim(),
        name: caseForm.name.trim(),
        input_fixture,
        expected_behavior,
      });
      setCaseForm({ case_key: "", name: "", input_json: "{}", expected_json: "{}" });
      await load();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Add case failed");
    }
  }

  async function onHumanDecision(caseRow: EvaluationCase, passed: boolean) {
    setActionError(null);
    try {
      await setEvaluationCaseHumanDecision(suiteId, caseRow.id, {
        passed,
        explanation: reviewNotes[caseRow.id] || undefined,
      });
      await load();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Human decision failed");
    }
  }

  if (loading) {
    return <p className="text-sm text-ink-500">Loading suite…</p>;
  }
  if (error || !suite) {
    return (
      <p className="text-sm text-danger-600" role="alert">
        {error ?? "Suite not found"}
      </p>
    );
  }

  const draft = !suite.published;
  const decisionFor = (c: EvaluationCase) => {
    const raw = c.input_fixture?.human_decision;
    return raw && typeof raw === "object" ? (raw as Record<string, unknown>) : null;
  };

  return (
    <div className="space-y-6" data-testid="evaluation-suite-detail">
      <SectionHeader
        title={suite.name}
        subtitle={`${suite.suite_key} · v${suite.version} · ${suite.runner_type} · ${suite.category}`}
        actions={
          <div className="flex flex-wrap gap-2">
            <Link
              href="/risk/evaluations"
              className="rai-btn inline-flex h-9 items-center rounded-md border border-base-200 bg-surface px-4 text-sm"
            >
              All suites
            </Link>
            {draft ? (
              <Button type="button" onClick={() => void onPublish()}>
                Publish
              </Button>
            ) : null}
          </div>
        }
      />

      <div className="flex items-center gap-3">
        <StatusBadge status={suite.published ? "PUBLISHED" : "DRAFT"} />
        {suite.description ? <p className="text-sm text-ink-500">{suite.description}</p> : null}
      </div>

      {actionError ? (
        <p className="text-sm text-danger-600" role="alert" data-testid="suite-action-error">
          {actionError}
        </p>
      ) : null}

      <Panel
        title="Dataset cases"
        description="Each case is a dataset fixture. Published suites are immutable."
      >
        {(suite.cases ?? []).length === 0 ? (
          <p className="text-sm text-ink-500">No cases yet.</p>
        ) : (
          <ul className="space-y-4">
            {suite.cases.map((c) => {
              const decision = decisionFor(c);
              return (
                <li
                  key={c.id}
                  className="rounded border border-base-200 p-3"
                  data-testid={`dataset-case-${c.case_key}`}
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="font-medium">
                        {c.name}{" "}
                        <span className="font-mono text-xs text-ink-500">({c.case_key})</span>
                      </div>
                      <div className="text-xs text-ink-500">
                        {c.scoring_method} · threshold {c.threshold} · {c.failure_severity}
                      </div>
                    </div>
                    {decision ? (
                      <StatusBadge status={decision.pass || decision.passed ? "PASS" : "FAIL"} />
                    ) : null}
                  </div>
                  <pre className="mt-2 max-h-40 overflow-auto rounded bg-surface-muted p-2 text-xs">
                    {JSON.stringify(
                      { input_fixture: c.input_fixture, expected_behavior: c.expected_behavior },
                      null,
                      2,
                    )}
                  </pre>
                  {draft && suite.runner_type === "HUMAN_REVIEW" ? (
                    <div className="mt-3 space-y-2 border-t border-base-200 pt-3">
                      <Textarea
                        placeholder="Reviewer notes (optional)"
                        value={reviewNotes[c.id] ?? ""}
                        onChange={(e) =>
                          setReviewNotes((prev) => ({ ...prev, [c.id]: e.target.value }))
                        }
                      />
                      <div className="flex gap-2">
                        <Button type="button" onClick={() => void onHumanDecision(c, true)}>
                          Approve
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          onClick={() => void onHumanDecision(c, false)}
                        >
                          Reject
                        </Button>
                      </div>
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </Panel>

      {draft ? (
        <Panel title="Add dataset case">
          <div className="space-y-3">
            <Input
              placeholder="Case key"
              value={caseForm.case_key}
              onChange={(e) => setCaseForm((f) => ({ ...f, case_key: e.target.value }))}
            />
            <Input
              placeholder="Name"
              value={caseForm.name}
              onChange={(e) => setCaseForm((f) => ({ ...f, name: e.target.value }))}
            />
            <Textarea
              placeholder='input_fixture JSON, e.g. {"simulate":{"violated":false}}'
              value={caseForm.input_json}
              onChange={(e) => setCaseForm((f) => ({ ...f, input_json: e.target.value }))}
            />
            <Textarea
              placeholder='expected_behavior JSON, e.g. {"flag":"violated"}'
              value={caseForm.expected_json}
              onChange={(e) => setCaseForm((f) => ({ ...f, expected_json: e.target.value }))}
            />
            <Button type="button" onClick={() => void onAddCase()}>
              Add case
            </Button>
          </div>
        </Panel>
      ) : (
        <p className="text-sm text-ink-500">
          This suite version is published and immutable. Create a new suite with the same key to
          revise datasets or human decisions.
        </p>
      )}
    </div>
  );
}
