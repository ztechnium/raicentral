import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const m = vi.hoisted(() => ({
  updateRiskAssessmentStatus: vi.fn(),
  getDeploymentReadiness: vi.fn(),
  getVersionAssurance: vi.fn(),
  getVersionRiskGovernance: vi.fn(),
  getVersionRiskAssessments: vi.fn(),
  getMaterialChanges: vi.fn(),
  getAgentVersion: vi.fn(),
  startReassessment: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useParams: () => ({ versionId: "ver-1" }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

vi.mock("@/lib/api", () => ({
  createRiskAssessment: vi.fn(),
  updateRiskAssessmentStatus: m.updateRiskAssessmentStatus,
  getAgent: vi.fn().mockResolvedValue({
    data: { id: "agent-1", ai_system_id: "sys-1", name: "Lapeep Sales Agent", status: "APPROVED" },
  }),
  getAgentVersion: m.getAgentVersion,
  getDeploymentReadiness: m.getDeploymentReadiness,
  getMaterialChanges: m.getMaterialChanges,
  getRuntimeIdentities: vi.fn().mockResolvedValue({ data: [] }),
  getVersionAssurance: m.getVersionAssurance,
  getVersionDependencies: vi.fn().mockResolvedValue({ data: [] }),
  getVersionRiskAssessments: m.getVersionRiskAssessments,
  getVersionRiskGovernance: m.getVersionRiskGovernance,
  startReassessment: m.startReassessment,
  transitionAgentVersion: vi.fn(),
  updateAgentVersion: vi.fn(),
  addVersionDependency: vi.fn(),
  getDataSources: vi.fn().mockResolvedValue({ data: [] }),
  getExternalServices: vi.fn().mockResolvedValue({ data: [] }),
  getMCPServers: vi.fn().mockResolvedValue({ data: [] }),
  getModels: vi.fn().mockResolvedValue({ data: [] }),
  getTools: vi.fn().mockResolvedValue({ data: [] }),
  removeVersionDependency: vi.fn(),
}));

import VersionDetailPage from "@/app/(app)/governance/registry/versions/[versionId]/page";

const failing = (name: string, detail: string) => ({
  name,
  result: "FAIL",
  status: "FAIL",
  blocking: true,
  detail,
  reason_code: "X",
});

const draftReadiness = {
  agent_version_id: "ver-1",
  environment: "PRODUCTION",
  eligible: false,
  mode: "STRICT",
  policy_revision: 1,
  assurance_status: "MISSING",
  assessment: null,
  reassessment_required: false,
  checks: [
    failing("Risk Assessment", "No approved risk assessment"),
    failing("Deployment Gate", "MISSING"),
  ],
  open_failures: [],
  blocking_failures: [
    failing("Risk Assessment", "No approved risk assessment"),
    failing("Deployment Gate", "MISSING"),
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  m.getAgentVersion.mockResolvedValue({
    data: {
      id: "ver-1",
      agent_id: "agent-1",
      version_number: 2,
      lifecycle_status: "DRAFT",
      material_change_status: "MATERIAL",
      baseline_state: "PINNED",
      baseline_version_id: "aaaaaaaa-1111",
    },
  });
  m.getMaterialChanges.mockResolvedValue({
    data: [
      {
        change_category: "TOOL",
        change_description: "Added tool refund",
        is_material: true,
        reason: "New consequential tool",
        impacted_evaluation_categories: ["SAFETY", "TOOL_USE"],
      },
    ],
  });
  m.getVersionRiskAssessments.mockResolvedValue({
    data: [
      {
        id: "ra-1",
        status: "DRAFT",
        risk_tier: "MEDIUM",
        overall_score: 40,
        assessment_version: 1,
        validity: "NOT_APPROVED",
      },
    ],
  });
  m.getDeploymentReadiness.mockResolvedValue({ data: draftReadiness });
  m.getVersionAssurance.mockResolvedValue({
    data: {
      agent_version_id: "ver-1",
      environment: "PRODUCTION",
      current: null,
      history: [],
      reassessment_required: false,
      deployment_eligible: true,
    },
  });
  m.getVersionRiskGovernance.mockResolvedValue(null);
});

describe("Agent version governance page (TEST-22/23)", () => {
  it("DRAFT with no assessment and missing gate is INELIGIBLE with reasons, even if assurance says eligible", async () => {
    render(<VersionDetailPage />);
    const badge = await screen.findByTestId("eligibility-badge");
    expect(badge).toHaveTextContent(/INELIGIBLE/);
    expect(badge).not.toHaveTextContent(/^ELIGIBLE$/);
    const blocking = screen.getByTestId("blocking-failures");
    expect(within(blocking).getByText(/No approved risk assessment/)).toBeInTheDocument();
    expect(within(blocking).getByText(/MISSING/)).toBeInTheDocument();
  });

  it("partial API error renders UNKNOWN, not eligible", async () => {
    m.getDeploymentReadiness.mockRejectedValue(new Error("boom"));
    render(<VersionDetailPage />);
    const badge = await screen.findByTestId("eligibility-badge");
    expect(badge).toHaveTextContent(/UNKNOWN/);
    expect(screen.getByRole("alert")).toHaveTextContent(/could not be loaded/i);
  });

  it("environment switch refetches readiness for that environment only", async () => {
    render(<VersionDetailPage />);
    await screen.findByTestId("eligibility-badge");
    m.getDeploymentReadiness.mockClear();
    fireEvent.change(screen.getByLabelText("Target environment"), { target: { value: "STAGING" } });
    await waitFor(() => expect(m.getDeploymentReadiness).toHaveBeenCalledWith("ver-1", "STAGING"));
    expect(m.getAgentVersion).toHaveBeenCalledTimes(1); // no full-page reload
  });

  it("material changes show baseline, impacted categories and history toggle", async () => {
    render(<VersionDetailPage />);
    const panel = await screen.findByTestId("material-changes-panel");
    expect(within(panel).getByTestId("baseline-summary")).toHaveAttribute("data-kind", "CHANGES");
    expect(within(panel).getByText(/SAFETY, TOOL_USE/)).toBeInTheDocument();
    m.getMaterialChanges.mockResolvedValueOnce({ data: [] });
    fireEvent.click(within(panel).getByRole("button", { name: /show history/i }));
    await waitFor(() =>
      expect(m.getMaterialChanges).toHaveBeenCalledWith("ver-1", { includeHistory: true }),
    );
  });

  it("approving requires a reason, sends expected revision, then refreshes linked state", async () => {
    m.getVersionRiskAssessments.mockResolvedValue({
      data: [
        {
          id: "ra-1",
          status: "SUBMITTED",
          risk_tier: "MEDIUM",
          overall_score: 40,
          assessment_version: 3,
          validity: "NOT_APPROVED",
        },
      ],
    });
    m.updateRiskAssessmentStatus.mockResolvedValue({ data: { id: "ra-1", status: "APPROVED" } });
    render(<VersionDetailPage />);
    const select = await screen.findByRole("combobox", { name: /risk assessment ra-1/i });
    fireEvent.change(select, { target: { value: "APPROVED" } });
    // nothing sent until a reason is given
    expect(m.updateRiskAssessmentStatus).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByRole("button", { name: /confirm approval/i }));
    expect(await screen.findByText(/approval reason is required/i)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/approval reason/i), {
      target: { value: "reviewed evidence" },
    });
    m.getDeploymentReadiness.mockClear();
    fireEvent.click(screen.getByRole("button", { name: /confirm approval/i }));
    await waitFor(() =>
      expect(m.updateRiskAssessmentStatus).toHaveBeenCalledWith("ra-1", "APPROVED", {
        reason: "reviewed evidence",
        expected_revision: 3,
      }),
    );
    await waitFor(() => expect(m.getDeploymentReadiness).toHaveBeenCalled()); // refreshed
  });

  it("surfaces a server-side approval rejection (no UI-only enforcement)", async () => {
    m.getVersionRiskAssessments.mockResolvedValue({
      data: [
        {
          id: "ra-1",
          status: "SUBMITTED",
          risk_tier: "LOW",
          overall_score: 80,
          assessment_version: 1,
        },
      ],
    });
    m.updateRiskAssessmentStatus.mockRejectedValue(
      new Error("risk_tier LOW inconsistent with score 80"),
    );
    render(<VersionDetailPage />);
    fireEvent.change(await screen.findByRole("combobox", { name: /risk assessment ra-1/i }), {
      target: { value: "APPROVED" },
    });
    fireEvent.change(screen.getByLabelText(/approval reason/i), { target: { value: "x" } });
    fireEvent.click(screen.getByRole("button", { name: /confirm approval/i }));
    expect(await screen.findByText(/inconsistent with score 80/)).toBeInTheDocument();
  });

  it("assessment form blocks a tier/score mismatch client-side", async () => {
    render(<VersionDetailPage />);
    const panel = await screen.findByTestId("risk-assessment-panel");
    fireEvent.change(within(panel).getByLabelText(/Risk Tier/i, { selector: "select" }), {
      target: { value: "LOW" },
    });
    fireEvent.click(within(panel).getByRole("button", { name: /record assessment/i }));
    expect(await within(panel).findByText(/does not match score 40/i)).toBeInTheDocument();
  });
});

describe("Risk Intelligence panel", () => {
  const gov = (over: Record<string, unknown> = {}) => ({
    data: {
      agent_version_id: "ver-1",
      assessment_baseline: {
        validity: "CURRENT",
        id: "a1",
        risk_tier: "LOW",
        overall_score: 10,
        methodology_revision: "assessment-tier-v1",
        valid_until: null,
      },
      observed_cumulative: {
        score_type: "OBSERVED_CUMULATIVE",
        score: 90,
        level: "CRITICAL",
        signal_count: 6,
        score_cap: 100,
      },
      observed_recent: {
        score_type: "OBSERVED_RECENT",
        score: 45,
        level: "HIGH",
        signal_count: 3,
        high_severity_count: 1,
        window_start: "2026-11-22T00:00:00Z",
        window_end: "2026-12-22T00:00:00Z",
        window_days: 30,
        as_of: "2026-12-22T00:00:00Z",
        coverage: "PARTIAL",
        formula_revision: "wp4.recent.v1",
        top_drivers: [{ driver: "HIGH X", points: 30 }],
      },
      baseline_vs_observed: "OBSERVED_ABOVE_BASELINE",
      open_findings: [],
      open_reassessment_triggers: [
        {
          id: "t1",
          trigger_type: "RISK_REVIEW",
          status: "REQUIRED",
          severity: "CRITICAL",
          blocking: false,
          reason: "Observed risk level CRITICAL",
          evidence_refs: ["signal:s1"],
        },
      ],
      rules_revision: 1,
      ...over,
    },
  });

  it("shows baseline beside separately labelled observed scores and starts a reassessment draft only", async () => {
    m.getVersionRiskGovernance.mockResolvedValue(gov());
    m.startReassessment.mockResolvedValue({ data: { id: "draft-1", status: "DRAFT" } });
    render(<VersionDetailPage />);
    const panel = await screen.findByTestId("risk-intelligence-panel");
    expect(within(panel).getByTestId("observed-cumulative")).toHaveTextContent(/90/);
    expect(within(panel).getByTestId("observed-recent")).toHaveTextContent(/45/);
    expect(within(panel).getByText(/above the approved assessment tier/i)).toBeInTheDocument();
    expect(within(panel).getByText(/signal:s1/)).toBeInTheDocument();
    fireEvent.click(within(panel).getByRole("button", { name: /start reassessment/i }));
    await waitFor(() => expect(m.startReassessment).toHaveBeenCalledWith("ver-1", ["t1"]));
    expect(
      await within(panel).findByText(/must still be reviewed and approved/i),
    ).toBeInTheDocument();
    expect(m.updateRiskAssessmentStatus).not.toHaveBeenCalled();
  });

  it("no telemetry is UNKNOWN, not an observed zero", async () => {
    m.getVersionRiskGovernance.mockResolvedValue(
      gov({
        observed_cumulative: {
          score_type: "OBSERVED_CUMULATIVE",
          score: null,
          level: null,
          signal_count: 0,
          score_cap: 100,
        },
        observed_recent: {
          score_type: "OBSERVED_RECENT",
          score: null,
          level: null,
          signal_count: 0,
          high_severity_count: 0,
          window_start: "a",
          window_end: "b",
          window_days: 30,
          as_of: "2026-12-22T00:00:00Z",
          coverage: "UNKNOWN",
          formula_revision: "wp4.recent.v1",
          top_drivers: [],
        },
        baseline_vs_observed: "NO_DISCREPANCY",
        open_reassessment_triggers: [],
      }),
    );
    render(<VersionDetailPage />);
    const panel = await screen.findByTestId("risk-intelligence-panel");
    expect(within(panel).getByTestId("observed-cumulative")).toHaveTextContent(/UNKNOWN/);
    expect(within(panel).getByTestId("observed-recent")).toHaveTextContent(/UNKNOWN/);
    expect(within(panel).getByText(/unknown, not an observed zero/i)).toBeInTheDocument();
  });

  it("a failed risk fetch is UNKNOWN, not zero risk", async () => {
    m.getVersionRiskGovernance.mockRejectedValue(new Error("down"));
    render(<VersionDetailPage />);
    expect(await screen.findByText(/could not be loaded \(UNKNOWN\)/i)).toBeInTheDocument();
  });
});
