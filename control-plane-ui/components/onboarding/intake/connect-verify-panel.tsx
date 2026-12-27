"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  activateControls,
  getActivationPlan,
  getRuntimeContext,
  getVerificationPlan,
  newIdempotencyKey,
  prepareActivationPlan,
  prepareVerificationPlan,
  saveRuntimeContext,
  startVerification,
  type ActivationPlan,
  type RuntimeContextView,
  type SelectableControl,
  type SessionDetail,
  type VerificationPlan,
} from "@/lib/onboarding-api";
import { pollDelay } from "@/lib/onboarding-intake";

const GROUPS = [
  { list: "tool_rules", selection: "tool_rule_ids", label: "Tool rules" },
  { list: "content_rules", selection: "content_rule_ids", label: "Content rules" },
  { list: "budgets", selection: "budget_ids", label: "Budgets" },
] as const;

const MAX_POLLS = 20;

const ACTIVATION_ERRORS: Record<string, string> = {
  CONTROL_CHANGED: "A control was edited after you reviewed it. Review the activation again.",
  CONTROL_MISSING: "A selected control no longer exists. Review the activation again.",
  SELECTION_STALE: "The selection changed. Review the activation again.",
};

const VERDICTS = {
  VERIFIED: { variant: "accent", text: "Verified: every check ran and passed." },
  INCOMPLETE: {
    variant: "warn",
    text: "Not fully verified: nothing failed, but some checks could not run.",
  },
  FAILED: { variant: "danger", text: "Verification failed." },
} as const;

const CHECKS = {
  SUCCEEDED: { variant: "accent", text: "Passed" },
  FAILED: { variant: "danger", text: "Failed" },
  SKIPPED: { variant: "warn", text: "Not run" },
  PENDING: { variant: "neutral", text: "Waiting" },
} as const;

function message(err: unknown, fallback: string) {
  return err instanceof Error ? err.message : fallback;
}

/** Step 07: turn on the controls onboarding created, then check that they work. */
export function ConnectVerifyPanel({
  session,
  canManage,
}: {
  session: SessionDetail;
  canManage: boolean;
}) {
  const [ctx, setCtx] = useState<RuntimeContextView | null>(null);
  const [systemId, setSystemId] = useState("");
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set());
  const [activation, setActivation] = useState<ActivationPlan | null>(null);
  const [verification, setVerification] = useState<VerificationPlan | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const refresh = useCallback(async () => {
    try {
      const next = await getRuntimeContext(session.id);
      if (mounted.current) setCtx(next);
    } catch (err) {
      if (mounted.current) setError(message(err, "Could not load runtime context"));
    }
  }, [session.id]);

  useEffect(() => {
    void refresh();
  }, [refresh, session.row_version]);

  const run = async (label: string, work: () => Promise<void>) => {
    setBusy(label);
    setError(null);
    try {
      await work();
    } catch (err) {
      if (mounted.current) setError(message(err, "The request failed"));
    } finally {
      if (mounted.current) setBusy(null);
    }
  };

  /** Follow a background job until it leaves its running state. */
  const follow = async <T extends { status: string }>(
    load: () => Promise<T>,
    running: string,
  ): Promise<T | null> => {
    for (let attempt = 0; attempt < MAX_POLLS; attempt += 1) {
      const plan = await load();
      if (plan.status !== running || !mounted.current) return plan;
      await new Promise((resolve) => setTimeout(resolve, pollDelay(attempt)));
    }
    return null;
  };

  if (!ctx) {
    return error ? (
      <p className="text-sm text-danger-600" role="alert">
        {error}
      </p>
    ) : (
      <p className="text-sm text-ink-500">Loading connect &amp; verify…</p>
    );
  }

  const systems = ctx.selectable.ai_systems ?? [];
  const system = systemId || systems[0]?.id || "";
  const groups = GROUPS.map((group) => ({
    ...group,
    controls: ((ctx.selectable[group.list] ?? []) as SelectableControl[]).filter(
      (c) => c.ai_system_id === system,
    ),
  })).filter((group) => group.controls.length > 0);
  const selectedCount = groups.flatMap((g) => g.controls).filter((c) => chosen.has(c.id)).length;

  const resetPlans = () => {
    setActivation(null);
    setVerification(null);
  };

  const toggle = (id: string) => {
    resetPlans();
    setChosen((current) => {
      const next = new Set(current);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  };

  const review = () =>
    run("review", async () => {
      if (!ctx.application) return;
      resetPlans();
      const controls = Object.fromEntries(
        groups.map((g) => [
          g.selection,
          g.controls.filter((c) => chosen.has(c.id)).map((c) => c.id),
        ]),
      );
      const saved = await saveRuntimeContext(session.id, {
        expected_row_version: session.row_version,
        delegation_mode: "NONE",
        selected: { application_id: ctx.application.id, ai_system_id: system, controls },
      });
      setCtx(saved);
      if (!saved.context) return;
      setActivation(
        await prepareActivationPlan(session.id, {
          expected_row_version: saved.context.row_version,
          expected_selection_digest: saved.context.selection_digest,
        }),
      );
    });

  const activate = () =>
    run("activate", async () => {
      if (!activation || !ctx.context) return;
      await activateControls(activation.id, {
        expected_row_version: ctx.context.row_version,
        payload_digest: activation.payload_digest,
        key: newIdempotencyKey(),
      });
      const done = await follow(() => getActivationPlan(activation.id), "ACTIVATING");
      if (!mounted.current) return;
      if (!done) {
        setActivation({ ...activation, status: "ACTIVATING" });
        setError(
          "Activation is still waiting for the onboarding worker. Nothing is on until it finishes.",
        );
        return;
      }
      setActivation(done);
      await refresh();
    });

  const verify = () =>
    run("verify", async () => {
      if (!activation || !ctx.context) return;
      setVerification(null);
      const plan = await prepareVerificationPlan(session.id, {
        activation_plan_id: activation.id,
        expected_row_version: ctx.context.row_version,
      });
      await startVerification(plan.id, {
        expected_row_version: ctx.context.row_version,
        payload_digest: plan.payload_digest,
        key: newIdempotencyKey(),
      });
      const done = await follow(() => getVerificationPlan(plan.id), "VERIFYING");
      if (!mounted.current) return;
      if (!done) {
        setError(
          "The checks are still waiting for the onboarding worker. Nothing is verified yet.",
        );
        return;
      }
      setVerification(done);
    });

  const verdict = verification && VERDICTS[verification.status as keyof typeof VERDICTS];

  return (
    <section className="space-y-3 rounded-xl border border-base-200 p-4">
      <h3 className="text-sm font-semibold text-ink-900">Connect &amp; verify</h3>
      <p className="text-xs text-ink-500">
        Onboarding creates rules and budgets switched off. Choose which to turn on, review them,
        then check that they work.
      </p>
      {ctx.eligibility !== "READY" && (
        <p className="text-sm text-ink-600">Not available yet: {ctx.reasons.join("; ")}</p>
      )}
      {error && (
        <p className="text-sm text-danger-600" role="alert">
          {error}
        </p>
      )}

      {systems.length > 1 && (
        <label className="flex items-center gap-2 text-sm text-ink-700">
          AI system
          <select
            className="rounded-md border border-base-200 bg-surface px-2 py-1 text-sm"
            value={system}
            disabled={busy !== null}
            onChange={(event) => {
              setSystemId(event.target.value);
              setChosen(new Set());
              resetPlans();
            }}
          >
            {systems.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
      )}

      {ctx.eligibility === "READY" && groups.length === 0 && (
        <p className="text-sm text-ink-600">
          The applied changes contain no rules or budgets to turn on.
        </p>
      )}
      {groups.map((group) => (
        <fieldset key={group.list} className="space-y-1">
          <legend className="text-xs font-semibold text-ink-600">{group.label}</legend>
          {group.controls.map((control) => (
            <label key={control.id} className="flex items-center gap-2 text-sm text-ink-800">
              <input
                type="checkbox"
                checked={chosen.has(control.id)}
                disabled={!canManage || busy !== null}
                onChange={() => toggle(control.id)}
              />
              <span>{control.title}</span>
              <Badge>{control.effect}</Badge>
              <Badge variant={control.enabled ? "accent" : "neutral"}>
                {control.enabled ? "On" : "Off"}
              </Badge>
            </label>
          ))}
        </fieldset>
      ))}

      {groups.length > 0 && (
        <Button
          variant="outline"
          size="sm"
          disabled={!canManage || busy !== null || selectedCount === 0}
          onClick={() => void review()}
        >
          {busy === "review" ? "Preparing…" : "Review activation"}
        </Button>
      )}

      {activation && (
        <div className="space-y-2 border-t border-base-200 pt-3">
          {activation.status === "PREPARED" && (
            <>
              <p className="text-sm text-ink-700">These will be turned on:</p>
              <ul className="space-y-1 text-sm text-ink-800">
                {activation.payload.targets.map((target) => (
                  <li key={target.id}>
                    {target.title} ({target.effect})
                    {target.warnings.map((warning) => (
                      <span key={warning} className="block text-xs text-warn-700">
                        {warning}
                      </span>
                    ))}
                  </li>
                ))}
              </ul>
              <Button
                size="sm"
                disabled={!canManage || busy !== null}
                onClick={() => void activate()}
              >
                {busy === "activate"
                  ? "Turning on…"
                  : `Turn on ${activation.payload.targets.length}`}
              </Button>
            </>
          )}
          {activation.status === "FAILED" && (
            <p className="text-sm text-danger-600" role="alert">
              Nothing was turned on.{" "}
              {ACTIVATION_ERRORS[activation.error_code ?? ""] ?? "Activation failed."}
            </p>
          )}
          {activation.status === "ACTIVATED" && (
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-sm text-ink-700">The selected controls are on.</p>
              <Button
                variant="outline"
                size="sm"
                disabled={!canManage || busy !== null}
                onClick={() => void verify()}
              >
                {busy === "verify" ? "Checking…" : "Run checks"}
              </Button>
            </div>
          )}
        </div>
      )}

      {verification && verdict && (
        <div className="space-y-2 border-t border-base-200 pt-3">
          <p className="flex items-center gap-2 text-sm text-ink-800">
            <Badge variant={verdict.variant}>{verification.status}</Badge>
            {verdict.text}
          </p>
          <ul className="space-y-2 text-sm">
            {(verification.latest_attempt?.dispatches ?? []).map((check, index) => (
              <li key={check.scenario_key}>
                <span className="flex items-center gap-2">
                  <Badge variant={CHECKS[check.status].variant}>{CHECKS[check.status].text}</Badge>
                  {verification.payload.scenarios[index]?.description ?? check.scenario_key}
                </span>
                {check.evidence.message && (
                  <span className="block text-xs text-ink-500">{check.evidence.message}</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
