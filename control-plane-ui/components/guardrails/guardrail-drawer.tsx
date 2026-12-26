"use client";

import { useState } from "react";
import { FormField } from "@/components/registry/form-field";
import { StatusBadge } from "@/components/registry/status-badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { SideDrawer } from "@/components/ui/side-drawer";
import { Textarea } from "@/components/ui/textarea";
import {
  resetGuardrail,
  saveGuardrail,
  testGuardrails,
  type GuardrailMode,
  type GuardrailSettings,
  type GuardrailSurface,
  type GuardrailTemplate,
  type GuardrailTestResult,
} from "@/lib/api";

export const SURFACE_LABELS: Record<GuardrailSurface, string> = {
  INPUT: "User input",
  OUTPUT: "Model output",
  TOOL_CALL: "Tool calls",
  TOOL_RESULT: "Tool results",
};

export const MODE_LABELS: Record<GuardrailMode, string> = {
  OFF: "Off",
  OBSERVE: "Observe",
  ENFORCE: "Enforce",
};

const lines = (value: string) =>
  value
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);

const toggle = <T,>(list: T[], item: T) =>
  list.includes(item) ? list.filter((value) => value !== item) : [...list, item];

function Checks<T extends string>({
  legend,
  options,
  value,
  onChange,
  disabled,
}: {
  legend: string;
  options: Array<{ key: T; label: string }>;
  value: T[];
  onChange: (next: T[]) => void;
  disabled: boolean;
}) {
  return (
    <fieldset className="space-y-2" disabled={disabled}>
      <legend className="text-[11px] font-semibold uppercase tracking-wide text-ink-400">
        {legend}
      </legend>
      <div className="grid gap-2 sm:grid-cols-2">
        {options.map((option) => (
          <label key={option.key} className="flex items-start gap-2 text-sm text-ink-700">
            <input
              type="checkbox"
              className="mt-1"
              checked={value.includes(option.key)}
              onChange={() => onChange(toggle(value, option.key))}
            />
            {option.label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

export function GuardrailDrawer({
  template,
  aiSystemId,
  canWrite,
  onClose,
  onSaved,
}: {
  template: GuardrailTemplate;
  aiSystemId?: string;
  canWrite: boolean;
  onClose: () => void;
  onSaved: (next: GuardrailTemplate) => void;
}) {
  const current = template.configuration;
  const [mode, setMode] = useState<GuardrailMode>(current.mode);
  const [action, setAction] = useState(current.action);
  const [surfaces, setSurfaces] = useState(current.surfaces);
  const [detectors, setDetectors] = useState(current.detectors);
  const [maskStyle, setMaskStyle] = useState(current.mask_style);
  const [terms, setTerms] = useState(current.terms.join("\n"));
  const [allowTerms, setAllowTerms] = useState(current.allow_terms.join("\n"));
  const [maxChars, setMaxChars] = useState(String(current.max_chars));
  const [sample, setSample] = useState("");
  const [sampleSurface, setSampleSurface] = useState<GuardrailSurface>(template.surfaces[0]);
  const [result, setResult] = useState<GuardrailTestResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const usesTerms = template.detectors.some((detector) => detector.key === "custom_terms");
  const canReset = current.source === (aiSystemId ? "AI_SYSTEM" : "ORGANIZATION");

  const settings: GuardrailSettings = {
    action,
    surfaces,
    detectors,
    mask_style: maskStyle,
    terms: lines(terms),
    allow_terms: lines(allowTerms),
    max_chars: Number(maxChars) || 0,
  };

  async function run(work: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Request failed");
    } finally {
      setBusy(false);
    }
  }

  const save = () =>
    run(async () => {
      const res = await saveGuardrail(template.key, { mode, ai_system_id: aiSystemId, settings });
      onSaved(res.data);
    });

  const reset = () =>
    run(async () => {
      const res = await resetGuardrail(template.key, aiSystemId);
      onSaved(res.data);
    });

  const test = () =>
    run(async () => {
      setResult(null);
      const res = await testGuardrails({
        text: sample,
        surface: sampleSurface,
        template_key: template.key,
        settings,
      });
      setResult(res.data);
    });

  return (
    <SideDrawer
      open
      onClose={onClose}
      width="xl"
      title={template.name}
      description={template.description}
      footer={
        canWrite ? (
          <>
            {canReset ? (
              <Button variant="ghost" disabled={busy} onClick={() => void reset()}>
                {aiSystemId ? "Use organization setting" : "Reset to default"}
              </Button>
            ) : null}
            <Button disabled={busy} onClick={() => void save()}>
              Save
            </Button>
          </>
        ) : null
      }
    >
      <div className="space-y-5">
        {error ? (
          <div
            role="alert"
            className="rounded-lg border border-danger-200 bg-danger-50 px-4 py-3 text-sm text-danger-700"
          >
            {error}
          </div>
        ) : null}

        <p className="text-xs text-ink-500">
          {template.method === "PATTERN"
            ? "Matches known formats, with checksums where the format has one."
            : "Matches known phrases. It can miss rewording or flag harmless text, so start with Observe."}
          {template.standards.length ? ` Related to: ${template.standards.join(", ")}.` : ""}
        </p>

        <div className="grid gap-4 sm:grid-cols-2">
          <FormField label="Mode" hint="Observe records matches. Enforce also acts on them.">
            <Select
              aria-label="Mode"
              value={mode}
              disabled={!canWrite}
              onChange={(event) => setMode(event.target.value as GuardrailMode)}
            >
              {(Object.keys(MODE_LABELS) as GuardrailMode[]).map((key) => (
                <option key={key} value={key}>
                  {MODE_LABELS[key]}
                </option>
              ))}
            </Select>
          </FormField>
          <FormField
            label="Action"
            hint={action === "MASK" ? "Tool calls are blocked, not masked." : undefined}
          >
            <Select
              aria-label="Action"
              value={action}
              disabled={!canWrite || template.actions.length === 1}
              onChange={(event) => setAction(event.target.value as "MASK" | "BLOCK")}
            >
              {template.actions.map((key) => (
                <option key={key} value={key}>
                  {key === "MASK" ? "Mask" : "Block"}
                </option>
              ))}
            </Select>
          </FormField>
        </div>

        <Checks
          legend="Applies to"
          options={template.surfaces.map((key) => ({ key, label: SURFACE_LABELS[key] }))}
          value={surfaces}
          onChange={setSurfaces}
          disabled={!canWrite}
        />
        {surfaces.includes("OUTPUT") ? (
          <p className="text-xs text-ink-500">
            Streamed replies are checked after delivery, so they are recorded but not masked or
            blocked.
          </p>
        ) : null}

        <Checks
          legend="Detects"
          options={template.detectors}
          value={detectors}
          onChange={setDetectors}
          disabled={!canWrite}
        />

        {action === "MASK" && !template.requires_terms ? (
          <FormField label="Mask style">
            <Select
              aria-label="Mask style"
              value={maskStyle}
              disabled={!canWrite}
              onChange={(event) => setMaskStyle(event.target.value as "LABEL" | "LAST4")}
            >
              <option value="LABEL">Label, for example [IBAN]</option>
              <option value="LAST4">Last four characters where safe</option>
            </Select>
          </FormField>
        ) : null}

        {usesTerms ? (
          <FormField label="Terms" required={template.requires_terms} hint="One per line.">
            <Textarea
              aria-label="Terms"
              rows={3}
              value={terms}
              disabled={!canWrite}
              onChange={(event) => setTerms(event.target.value)}
            />
          </FormField>
        ) : null}

        {!template.requires_terms ? (
          <FormField label="Always allow" hint="Exact values to ignore, one per line.">
            <Textarea
              aria-label="Always allow"
              rows={2}
              value={allowTerms}
              disabled={!canWrite}
              onChange={(event) => setAllowTerms(event.target.value)}
            />
          </FormField>
        ) : null}

        {template.has_size_limit ? (
          <FormField label="Maximum characters per message">
            <Input
              aria-label="Maximum characters per message"
              type="number"
              min={100}
              value={maxChars}
              disabled={!canWrite}
              onChange={(event) => setMaxChars(event.target.value)}
            />
          </FormField>
        ) : null}

        <div className="space-y-3 border-t border-base-200 pt-4">
          <FormField label="Try it" hint="Uses the settings above. Nothing is saved.">
            <Textarea
              aria-label="Sample text"
              rows={3}
              value={sample}
              onChange={(event) => setSample(event.target.value)}
            />
          </FormField>
          <div className="flex gap-2">
            <Select
              aria-label="Sample type"
              value={sampleSurface}
              onChange={(event) => setSampleSurface(event.target.value as GuardrailSurface)}
            >
              {template.surfaces.map((key) => (
                <option key={key} value={key}>
                  {SURFACE_LABELS[key]}
                </option>
              ))}
            </Select>
            <Button
              variant="secondary"
              disabled={busy || !sample.trim()}
              onClick={() => void test()}
            >
              Test
            </Button>
          </div>
          {result ? (
            <div
              aria-live="polite"
              className="space-y-2 rounded-lg border border-base-200 bg-base-100 p-3 text-sm text-ink-700"
            >
              <StatusBadge status={result.decision} />
              {result.findings.length === 0 ? <p>Nothing matched.</p> : null}
              <ul>
                {result.findings.map((finding) => (
                  <li key={finding.detector}>
                    {finding.label}: {finding.count}
                  </li>
                ))}
              </ul>
              {result.output ? (
                <p dir="auto" className="whitespace-pre-wrap break-words font-mono text-xs">
                  {result.output}
                </p>
              ) : null}
            </div>
          ) : null}
        </div>
      </div>
    </SideDrawer>
  );
}
