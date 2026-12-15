"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Plus } from "lucide-react";
import { Panel } from "@/components/registry/panel";
import { StatusBadge } from "@/components/registry/status-badge";
import { SectionHeader } from "@/components/section-header";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { SideDrawer } from "@/components/ui/side-drawer";
import { Table } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import {
  createEvaluationSuite,
  getAISystems,
  listEvaluationRunners,
  listEvaluationSuites,
} from "@/lib/api";
import type { AISystemSummary, EvaluationSuite } from "@/lib/types";

const EMPTY = {
  ai_system_id: "",
  suite_key: "",
  name: "",
  category: "QUALITY",
  runner_type: "DETERMINISTIC",
  description: "",
};

export default function EvaluationsPage() {
  const [suites, setSuites] = useState<EvaluationSuite[]>([]);
  const [systems, setSystems] = useState<AISystemSummary[]>([]);
  const [runners, setRunners] = useState<
    Array<{ runner_type: string; live_assurance: boolean; label: string }>
  >([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [systemFilter, setSystemFilter] = useState("");
  const [publishedOnly, setPublishedOnly] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [form, setForm] = useState(EMPTY);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [suiteRes, sysRes, runnerRes] = await Promise.all([
        listEvaluationSuites({
          ai_system_id: systemFilter || undefined,
          published_only: publishedOnly || undefined,
          limit: 100,
        }),
        getAISystems(),
        listEvaluationRunners(),
      ]);
      setSuites(suiteRes.data.items ?? []);
      setSystems(Array.isArray(sysRes.data) ? sysRes.data : []);
      setRunners(runnerRes.data.items ?? []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load evaluations");
      setSuites([]);
    } finally {
      setLoading(false);
    }
  }, [systemFilter, publishedOnly]);

  useEffect(() => {
    void load();
  }, [load]);

  async function onCreate() {
    setSaving(true);
    setSaveError(null);
    try {
      if (!form.ai_system_id || !form.suite_key.trim() || !form.name.trim()) {
        setSaveError("AI system, suite key, and name are required.");
        return;
      }
      await createEvaluationSuite({
        ai_system_id: form.ai_system_id,
        suite_key: form.suite_key.trim(),
        name: form.name.trim(),
        category: form.category,
        runner_type: form.runner_type,
        description: form.description.trim() || undefined,
      });
      setCreateOpen(false);
      setForm(EMPTY);
      await load();
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : "Create failed");
    } finally {
      setSaving(false);
    }
  }

  const systemName = (id: string) => systems.find((s) => s.id === id)?.name ?? id.slice(0, 8);

  return (
    <div className="space-y-6" data-testid="evaluations-page">
      <SectionHeader
        title="Evaluations"
        subtitle="Suites, dataset cases, human review, and live runners for agent versions."
        actions={
          <div className="flex flex-wrap gap-2">
            <Link
              href="/risk/gates"
              className="rai-btn inline-flex h-9 items-center rounded-md border border-base-200 bg-surface px-4 text-sm text-ink-700 shadow-sm hover:bg-surface-hover"
            >
              Deployment gates
            </Link>
            <Link
              href="/risk/evaluations/runs"
              className="rai-btn inline-flex h-9 items-center rounded-md border border-base-200 bg-surface px-4 text-sm text-ink-700 shadow-sm hover:bg-surface-hover"
            >
              View runs
            </Link>
            <Button type="button" onClick={() => setCreateOpen(true)}>
              <Plus className="mr-1 h-4 w-4" />
              New suite
            </Button>
          </div>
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
          <label className="flex items-center gap-2 text-sm text-ink-500">
            <input
              type="checkbox"
              checked={publishedOnly}
              onChange={(e) => setPublishedOnly(e.target.checked)}
            />
            Published only
          </label>
        </div>

        {error ? (
          <p className="text-sm text-danger-600" role="alert">
            {error}
          </p>
        ) : null}
        {loading ? <p className="text-sm text-ink-500">Loading suites…</p> : null}
        {!loading && !error && suites.length === 0 ? (
          <p className="text-sm text-ink-500" data-testid="evaluations-empty">
            No evaluation suites yet. Create a draft suite, add dataset cases, then publish.
          </p>
        ) : null}
        {!loading && suites.length > 0 ? (
          <Table
            columns={["Name", "Key / ver", "System", "Runner", "Status"]}
            rows={suites.map((suite) => [
              <span key={`${suite.id}-name`}>
                <Link
                  className="font-medium text-accent-700 hover:underline"
                  href={`/risk/evaluations/suites/${suite.id}`}
                >
                  {suite.name}
                </Link>
                <div className="text-xs text-ink-500">{suite.category}</div>
              </span>,
              <span key={`${suite.id}-key`} className="font-mono text-xs">
                {suite.suite_key} · v{suite.version}
              </span>,
              systemName(suite.ai_system_id),
              <span key={`${suite.id}-runner`}>
                <span className="text-xs">{suite.runner_type}</span>
                {runners.find((r) => r.runner_type === suite.runner_type)?.live_assurance ? (
                  <div className="text-[11px] text-ink-500">live assurance</div>
                ) : null}
              </span>,
              <StatusBadge
                key={`${suite.id}-status`}
                status={suite.published ? "PUBLISHED" : "DRAFT"}
              />,
            ])}
          />
        ) : null}
      </Panel>

      <Panel title="Supported runners">
        <ul className="grid gap-2 sm:grid-cols-2" data-testid="evaluation-runners">
          {runners.map((r) => (
            <li key={r.runner_type} className="rounded border border-base-200 px-3 py-2 text-sm">
              <div className="font-medium">{r.label}</div>
              <div className="text-xs text-ink-500">
                {r.live_assurance ? "Live assurance runner" : "Fixture / deterministic"}
              </div>
            </li>
          ))}
        </ul>
      </Panel>

      <SideDrawer
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="Create evaluation suite"
      >
        <div className="space-y-3">
          <Select
            aria-label="AI system"
            value={form.ai_system_id}
            onChange={(e) => setForm((f) => ({ ...f, ai_system_id: e.target.value }))}
          >
            <option value="">Select AI system</option>
            {systems.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </Select>
          <Input
            placeholder="Suite key"
            value={form.suite_key}
            onChange={(e) => setForm((f) => ({ ...f, suite_key: e.target.value }))}
          />
          <Input
            placeholder="Name"
            value={form.name}
            onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
          />
          <Select
            aria-label="Category"
            value={form.category}
            onChange={(e) => setForm((f) => ({ ...f, category: e.target.value }))}
          >
            {[
              "QUALITY",
              "SAFETY",
              "SECURITY",
              "PRIVACY",
              "COMPLIANCE",
              "ROBUSTNESS",
              "TOOL_USE",
              "CUSTOM",
            ].map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Runner type"
            value={form.runner_type}
            onChange={(e) => setForm((f) => ({ ...f, runner_type: e.target.value }))}
          >
            {(runners.length
              ? runners
              : [{ runner_type: "DETERMINISTIC", label: "Deterministic", live_assurance: false }]
            ).map((r) => (
              <option key={r.runner_type} value={r.runner_type}>
                {r.label}
                {r.live_assurance ? " (live)" : ""}
              </option>
            ))}
          </Select>
          <Textarea
            placeholder="Description (optional)"
            value={form.description}
            onChange={(e) => setForm((f) => ({ ...f, description: e.target.value }))}
          />
          {saveError ? (
            <p className="text-sm text-danger-600" role="alert">
              {saveError}
            </p>
          ) : null}
          <Button type="button" disabled={saving} onClick={() => void onCreate()}>
            {saving ? "Creating…" : "Create draft suite"}
          </Button>
        </div>
      </SideDrawer>
    </div>
  );
}
