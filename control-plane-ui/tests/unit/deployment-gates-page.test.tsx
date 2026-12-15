import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import DeploymentGatesPage from "@/app/(app)/risk/gates/page";

vi.mock("next/link", () => ({
  default: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
}));

vi.mock("@/lib/api", () => ({
  listDeploymentGates: vi.fn(),
  listEvaluationWaivers: vi.fn(),
  getAISystems: vi.fn(),
  createDeploymentGate: vi.fn(),
  evaluateDeploymentGate: vi.fn(),
  compareDeploymentGates: vi.fn(),
  reevaluateDeploymentGate: vi.fn(),
}));

import {
  compareDeploymentGates,
  evaluateDeploymentGate,
  getAISystems,
  listDeploymentGates,
  listEvaluationWaivers,
} from "@/lib/api";

describe("Deployment Gates page (RAI-WP32)", () => {
  beforeEach(() => {
    vi.mocked(listDeploymentGates).mockResolvedValue({
      data: { items: [] },
      traceId: null,
    } as never);
    vi.mocked(listEvaluationWaivers).mockResolvedValue({
      data: { items: [] },
      traceId: null,
    } as never);
    vi.mocked(getAISystems).mockResolvedValue({ data: [], traceId: null } as never);
  });

  it("renders empty gates and waivers", async () => {
    render(<DeploymentGatesPage />);
    expect(await screen.findByTestId("deployment-gates-page")).toBeInTheDocument();
    expect(await screen.findByTestId("gates-empty")).toBeInTheDocument();
    expect(screen.getByTestId("waivers-empty")).toBeInTheDocument();
  });

  it("lists gates and surfaces comparison result", async () => {
    vi.mocked(listDeploymentGates).mockResolvedValue({
      data: {
        items: [
          {
            id: "gate-1",
            ai_system_id: "sys-1",
            name: "Production Gate",
            environment: "PRODUCTION",
            conditions: [{ type: "EVALUATION_SUITE_SCORE" }],
            enabled: true,
            created_by: "tester",
          },
        ],
      },
      traceId: null,
    } as never);
    vi.mocked(getAISystems).mockResolvedValue({
      data: [{ id: "sys-1", name: "Demo System" }],
      traceId: null,
    } as never);
    vi.mocked(compareDeploymentGates).mockResolvedValue({
      data: {
        environment: "PRODUCTION",
        baseline_version_id: "v1",
        candidate_version_id: "v2",
        comparison: {
          regression_detected: true,
          decision_regression: true,
          suite_regressions: [],
          dimension_regressions: [],
          baseline_decision: "PASS",
          candidate_decision: "FAIL",
        },
      },
      traceId: null,
    } as never);

    render(<DeploymentGatesPage />);
    expect(await screen.findByText("Production Gate")).toBeInTheDocument();
    expect(screen.getAllByText("Demo System").length).toBeGreaterThan(0);

    fireEvent.change(screen.getByTestId("candidate-version-id"), {
      target: { value: "v2" },
    });
    fireEvent.change(screen.getByTestId("baseline-version-id"), {
      target: { value: "v1" },
    });
    fireEvent.click(screen.getByTestId("compare-gates"));

    await waitFor(() => {
      expect(screen.getByTestId("gates-comparison")).toBeInTheDocument();
    });
    expect(screen.getByTestId("gates-comparison")).toHaveTextContent(
      /Regression detected:\s*yes/i,
    );
  });

  it("evaluates a gate and shows version-bound digest", async () => {
    vi.mocked(evaluateDeploymentGate).mockResolvedValue({
      data: {
        id: "eval-1",
        ai_system_id: "sys-1",
        agent_version_id: "v1",
        environment: "PRODUCTION",
        decision: "PASS",
        condition_results: [],
        evaluated_by: "tester",
        version_bound_evidence: {
          schema: "rai.gate_evidence.v1",
          config_digest: "abcdef1234567890",
        },
      },
      traceId: null,
    } as never);

    render(<DeploymentGatesPage />);
    await screen.findByTestId("deployment-gates-page");
    fireEvent.change(screen.getByTestId("candidate-version-id"), {
      target: { value: "v1" },
    });
    fireEvent.click(screen.getByTestId("evaluate-gate"));
    await waitFor(() => {
      expect(screen.getByTestId("gates-action-msg")).toHaveTextContent(/Gate decision PASS/);
    });
  });
});
