import { describe, expect, it } from "vitest";
import {
  allowedAssessmentTransitions,
  assuranceLabel,
  baselineSummary,
  checkLabel,
  deriveEligibility,
  tierForScore,
  validateAssessmentForm,
} from "@/lib/version-governance";
import type { DeploymentReadiness, ReadinessCheck } from "@/lib/types";

const check = (o: Partial<ReadinessCheck> & { name: string }): ReadinessCheck => ({
  result: "PASS",
  detail: "",
  ...o,
});
const readiness = (o: Partial<DeploymentReadiness>): DeploymentReadiness => ({
  agent_version_id: "v",
  environment: "PRODUCTION",
  checks: [],
  open_failures: [],
  eligible: false,
  ...o,
});

describe("deriveEligibility", () => {
  it("is UNKNOWN (never eligible) when the fetch failed or data is missing", () => {
    expect(deriveEligibility(null, true).state).toBe("UNKNOWN");
    expect(deriveEligibility(null, false).state).toBe("UNKNOWN");
    expect(deriveEligibility(readiness({ eligible: true }), true).state).toBe("UNKNOWN");
  });

  it("a blocking failure beats a server eligible=true (no contradictory badge)", () => {
    const r = readiness({
      eligible: true,
      checks: [check({ name: "Assessment", status: "FAIL", result: "FAIL", blocking: true })],
      blocking_failures: [
        check({ name: "Assessment", status: "FAIL", result: "FAIL", blocking: true }),
      ],
    });
    expect(deriveEligibility(r, false).state).toBe("INELIGIBLE");
  });

  it("non-blocking failures are advisory and do not deny", () => {
    const adv = check({ name: "Findings", status: "FAIL", result: "FAIL", blocking: false });
    const r = readiness({ eligible: true, checks: [adv], blocking_failures: [] });
    const d = deriveEligibility(r, false);
    expect(d.state).toBe("ELIGIBLE");
    expect(d.advisory).toHaveLength(1);
    expect(checkLabel(adv)).toBe("ADVISORY");
  });

  it("legacy servers: any failing check means INELIGIBLE, never an OR with assurance", () => {
    const r = readiness({
      eligible: true,
      checks: [check({ name: "Risk Assessment", result: "FAIL" })],
    });
    expect(deriveEligibility(r, false).state).toBe("INELIGIBLE");
  });

  it("DRAFT + no assurance + missing gate reproduces INELIGIBLE with reasons", () => {
    const r = readiness({
      eligible: false,
      checks: [
        check({
          name: "Risk Assessment",
          status: "FAIL",
          result: "FAIL",
          blocking: true,
          detail: "No approved",
        }),
        check({
          name: "Deployment Gate",
          status: "FAIL",
          result: "FAIL",
          blocking: true,
          detail: "MISSING",
        }),
      ],
    });
    const d = deriveEligibility(r, false);
    expect(d.state).toBe("INELIGIBLE");
    expect(d.blocking.map((b) => b.name)).toEqual(["Risk Assessment", "Deployment Gate"]);
  });
});

describe("assuranceLabel", () => {
  it("distinguishes MISSING, NOT_CONFIGURED and UNKNOWN from VALID", () => {
    expect(assuranceLabel(null, null, true)).toBe("UNKNOWN");
    expect(assuranceLabel(readiness({ assurance_status: "NOT_CONFIGURED" }), null, false)).toBe(
      "NOT_CONFIGURED",
    );
    expect(assuranceLabel(null, { current: null } as never, false)).toBe("MISSING");
  });
});

describe("baselineSummary", () => {
  it("separates first version, missing baseline, no changes, legacy unknown and pending", () => {
    const k = (s: string | null | undefined, m = "NONE", c = 0) =>
      baselineSummary(
        { baseline_state: s, material_change_status: m },
        Array.from({ length: c }, () => ({
          change_category: "X",
          change_description: "d",
          is_material: true,
        })),
      ).kind;
    expect(k("FIRST_VERSION")).toBe("FIRST_VERSION");
    expect(k("BASELINE_MISSING")).toBe("BASELINE_MISSING");
    expect(k("PINNED")).toBe("NO_CHANGES");
    expect(k("PINNED", "MATERIAL", 2)).toBe("CHANGES");
    expect(k(null)).toBe("UNKNOWN");
    expect(k("PINNED", "PENDING")).toBe("PENDING");
  });
});

describe("assessment form + transitions", () => {
  it("tier bands are inclusive and validated", () => {
    expect([24, 25, 49, 50, 74, 75].map(tierForScore)).toEqual([
      "LOW",
      "MEDIUM",
      "MEDIUM",
      "HIGH",
      "HIGH",
      "CRITICAL",
    ]);
    expect(tierForScore(101)).toBeNull();
    expect(
      validateAssessmentForm({ risk_tier: "LOW", overall_score: 80, rationale: "x" })[0],
    ).toMatch(/expected CRITICAL/);
    expect(validateAssessmentForm({ risk_tier: "LOW", overall_score: 10, rationale: " " })).toEqual(
      ["Rationale is required."],
    );
  });

  it("offers no transitions without write access", () => {
    expect(allowedAssessmentTransitions({ status: "SUBMITTED" }, false)).toEqual([]);
    expect(allowedAssessmentTransitions({ status: "SUBMITTED" }, true)).toContain("APPROVED");
    expect(allowedAssessmentTransitions({ status: "APPROVED" }, true)).toEqual(["SUPERSEDED"]);
  });
});
