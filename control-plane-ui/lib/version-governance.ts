/**
 * Pure presentation logic for the Agent Version governance panels.
 *
 * The server is the single source of truth for eligibility. Nothing here ORs
 * independent booleans or invents a "valid" state: missing / failed / partial
 * data is surfaced as MISSING / UNKNOWN, never as ELIGIBLE.
 */
import type {
  AgentVersionSummary,
  AssuranceRecord,
  DeploymentReadiness,
  MaterialChange,
  ReadinessCheck,
  RiskAssessmentSummary,
  VersionAssurance,
} from "@/lib/types";

/** Must stay aligned with backend ASSESSMENT_TRANSITIONS. */
export const ASSESSMENT_TRANSITIONS: Record<string, string[]> = {
  DRAFT: ["SUBMITTED", "SUPERSEDED"],
  SUBMITTED: ["APPROVED", "DRAFT", "SUPERSEDED"],
  APPROVED: ["SUPERSEDED"],
  SUPERSEDED: [],
};

/** Mirrors backend `assessment-tier-v1` (inclusive bounds). Server re-validates. */
export const TIER_BANDS: ReadonlyArray<readonly [string, number, number]> = [
  ["LOW", 0, 24],
  ["MEDIUM", 25, 49],
  ["HIGH", 50, 74],
  ["CRITICAL", 75, 100],
];

export function tierForScore(score: number): string | null {
  if (!Number.isInteger(score) || score < 0 || score > 100) return null;
  return TIER_BANDS.find(([, lo, hi]) => score >= lo && score <= hi)?.[0] ?? null;
}

export function validateAssessmentForm(form: {
  risk_tier: string;
  overall_score: number;
  rationale: string;
}): string[] {
  const errors: string[] = [];
  const expected = tierForScore(form.overall_score);
  if (expected === null) {
    errors.push("Overall score must be a whole number between 0 and 100.");
  } else if (expected !== form.risk_tier) {
    errors.push(
      `Risk tier ${form.risk_tier} does not match score ${form.overall_score} (expected ${expected}).`,
    );
  }
  if (!form.rationale.trim()) errors.push("Rationale is required.");
  return errors;
}

export type EligibilityState = "ELIGIBLE" | "INELIGIBLE" | "UNKNOWN";

export function isBlockingFailure(c: ReadinessCheck): boolean {
  const failing = (c.status ?? c.result) === "FAIL" || c.status === "NOT_EVIDENCED";
  return failing && (c.blocking ?? true);
}

export function deriveEligibility(
  readiness: DeploymentReadiness | null | undefined,
  fetchFailed: boolean,
): { state: EligibilityState; blocking: ReadinessCheck[]; advisory: ReadinessCheck[] } {
  if (fetchFailed || !readiness) return { state: "UNKNOWN", blocking: [], advisory: [] };
  const failing = readiness.checks.filter(
    (c) => (c.status ?? c.result) === "FAIL" || c.status === "NOT_EVIDENCED",
  );
  const blocking = readiness.blocking_failures ?? failing.filter(isBlockingFailure);
  const advisory = failing.filter((c) => !blocking.some((b) => b.name === c.name));
  // Defensive: a server "eligible" can never override a blocking failure.
  if (blocking.length > 0) return { state: "INELIGIBLE", blocking, advisory };
  // Older servers (no blocking_failures): any failed check means not eligible.
  if (readiness.blocking_failures === undefined && failing.length > 0) {
    return { state: "INELIGIBLE", blocking: failing, advisory: [] };
  }
  return { state: readiness.eligible ? "ELIGIBLE" : "INELIGIBLE", blocking, advisory };
}

/** Gate/assurance label: MISSING / NOT_CONFIGURED are distinct from VALID. */
export function assuranceLabel(
  readiness: DeploymentReadiness | null | undefined,
  assurance: VersionAssurance | null | undefined,
  fetchFailed: boolean,
): string {
  if (fetchFailed && !readiness && !assurance) return "UNKNOWN";
  if (readiness?.assurance_status) return readiness.assurance_status;
  return assurance?.current?.status ?? (assurance || readiness ? "MISSING" : "UNKNOWN");
}

export function checkLabel(c: ReadinessCheck): string {
  const status = c.status ?? c.result;
  if (status === "FAIL" && c.blocking === false) return "ADVISORY";
  return status;
}

export type BaselineKind =
  | "PENDING"
  | "FIRST_VERSION"
  | "BASELINE_MISSING"
  | "CHANGES"
  | "NO_CHANGES"
  | "UNKNOWN";

export function baselineSummary(
  version: Pick<AgentVersionSummary, "baseline_state" | "material_change_status">,
  changes: MaterialChange[],
): { kind: BaselineKind; label: string } {
  if (version.material_change_status === "PENDING") {
    return { kind: "PENDING", label: "Comparison pending" };
  }
  if (version.baseline_state === "FIRST_VERSION") {
    return {
      kind: "FIRST_VERSION",
      label: "First version: no baseline to compare. Initial assessment and evaluation are still required.",
    };
  }
  if (version.baseline_state === "BASELINE_MISSING") {
    return {
      kind: "BASELINE_MISSING",
      label: "No accepted baseline: this is not an approved, unchanged release.",
    };
  }
  if (changes.length > 0) {
    return { kind: "CHANGES", label: `${changes.length} change(s) vs accepted baseline` };
  }
  if (!version.baseline_state) {
    return { kind: "UNKNOWN", label: "Baseline unknown (legacy record): review required" };
  }
  return { kind: "NO_CHANGES", label: "No changes vs accepted baseline" };
}

/** Actions are offered only for legal transitions and only with write access; the
 * server re-authorizes every transition. */
export function allowedAssessmentTransitions(
  a: Pick<RiskAssessmentSummary, "status">,
  canWrite: boolean,
): string[] {
  return canWrite ? (ASSESSMENT_TRANSITIONS[a.status] ?? []) : [];
}

export function currentAssessment(
  assessments: RiskAssessmentSummary[],
): RiskAssessmentSummary | null {
  return assessments.find((a) => a.validity === "CURRENT") ?? null;
}

export function assuranceValidUntil(
  readiness: DeploymentReadiness | null | undefined,
  record: AssuranceRecord | null | undefined,
): string | null {
  return readiness?.effective_valid_until ?? record?.valid_until ?? null;
}
