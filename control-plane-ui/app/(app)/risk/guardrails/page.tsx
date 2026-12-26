"use client";

import { useCallback, useEffect, useState } from "react";
import {
  GuardrailDrawer,
  MODE_LABELS,
  SURFACE_LABELS,
} from "@/components/guardrails/guardrail-drawer";
import { FormField } from "@/components/registry/form-field";
import { Panel } from "@/components/registry/panel";
import { SectionHeader } from "@/components/section-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import { useWriteAccess } from "@/lib/hooks/use-write-access";
import { getAISystems, listGuardrailTemplates, type GuardrailTemplate } from "@/lib/api";
import type { AISystemSummary } from "@/lib/types";

const MODE_VARIANT = { OFF: "neutral", OBSERVE: "warn", ENFORCE: "accent" } as const;

export default function GuardrailsPage() {
  const canWrite = useWriteAccess();
  const [systems, setSystems] = useState<AISystemSummary[]>([]);
  const [aiSystemId, setAiSystemId] = useState("");
  const [templates, setTemplates] = useState<GuardrailTemplate[] | null>(null);
  const [selected, setSelected] = useState<GuardrailTemplate | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getAISystems()
      .then((res) => setSystems(res.data ?? []))
      .catch(() => setSystems([]));
  }, []);

  useEffect(() => {
    let cancelled = false;
    setTemplates(null);
    setError(null);
    listGuardrailTemplates(aiSystemId || undefined)
      .then((res) => {
        if (!cancelled) setTemplates(res.data.items);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Could not load guardrails");
      });
    return () => {
      cancelled = true;
    };
  }, [aiSystemId]);

  const close = useCallback(() => setSelected(null), []);

  function onSaved(next: GuardrailTemplate) {
    setTemplates((items) => items?.map((item) => (item.key === next.key ? next : item)) ?? null);
    setSelected(null);
  }

  const categories = [...new Set(templates?.map((item) => item.category_label))];
  const active = templates?.filter((item) => item.configuration.mode !== "OFF").length ?? 0;

  return (
    <div className="space-y-6">
      <SectionHeader
        eyebrow="Risk intelligence"
        title="Guardrails"
        subtitle="Ready-made checks for prompts, replies and tool calls. All are off until you turn them on."
      />

      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="w-full max-w-sm">
          <FormField
            label="Applies to"
            hint="A setting saved for one AI system replaces the organization setting."
          >
            <Select
              aria-label="Applies to"
              value={aiSystemId}
              onChange={(event) => setAiSystemId(event.target.value)}
            >
              <option value="">Whole organization</option>
              {systems.map((system) => (
                <option key={system.id} value={system.id}>
                  {system.name}
                </option>
              ))}
            </Select>
          </FormField>
        </div>
        {templates ? (
          <p className="text-sm text-ink-500">
            {active} of {templates.length} on
          </p>
        ) : null}
      </div>

      {error ? (
        <div
          role="alert"
          className="rounded-lg border border-danger-200 bg-danger-50 px-4 py-3 text-sm text-danger-700"
        >
          {error}
        </div>
      ) : !templates ? (
        <p className="text-sm text-ink-500">Loading guardrails…</p>
      ) : null}

      {categories.map((category) => (
        <Panel key={category} title={category}>
          <ul className="divide-y divide-base-200">
            {templates
              ?.filter((item) => item.category_label === category)
              .map((item) => {
                const { mode, action, source, surfaces } = item.configuration;
                return (
                  <li
                    key={item.key}
                    className="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0 last:pb-0"
                  >
                    <div className="min-w-0 flex-1 basis-72">
                      <p className="text-sm font-semibold text-ink-900">{item.name}</p>
                      <p className="text-xs text-ink-500">{item.description}</p>
                      {mode !== "OFF" ? (
                        <p className="mt-1 text-xs text-ink-600">
                          {action === "MASK" ? "Mask" : "Block"}:{" "}
                          {surfaces.map((surface) => SURFACE_LABELS[surface]).join(", ")}
                        </p>
                      ) : null}
                    </div>
                    <div className="flex items-center gap-3">
                      {aiSystemId && source === "AI_SYSTEM" ? (
                        <span className="text-xs text-ink-500">Set for this system</span>
                      ) : null}
                      <Badge variant={MODE_VARIANT[mode]}>{MODE_LABELS[mode]}</Badge>
                      <Button
                        variant="secondary"
                        size="sm"
                        aria-label={`${canWrite ? "Configure" : "View"} ${item.name}`}
                        onClick={() => setSelected(item)}
                      >
                        {canWrite ? "Configure" : "View"}
                      </Button>
                    </div>
                  </li>
                );
              })}
          </ul>
        </Panel>
      ))}

      {selected ? (
        <GuardrailDrawer
          key={selected.key}
          template={selected}
          aiSystemId={aiSystemId || undefined}
          canWrite={canWrite}
          onClose={close}
          onSaved={onSaved}
        />
      ) : null}
    </div>
  );
}
