import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import EvaluationRunDetailPage from "@/app/(app)/risk/evaluations/runs/[runId]/page";

vi.mock("next/link", () => ({
  default: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
}));

vi.mock("next/navigation", () => ({
  useParams: () => ({ runId: "run-1" }),
}));

vi.mock("@/lib/api", () => ({
  getEvaluationRun: vi.fn(),
}));

import { getEvaluationRun } from "@/lib/api";

describe("Evaluation run detail (RAI-WP31)", () => {
  beforeEach(() => {
    vi.mocked(getEvaluationRun).mockResolvedValue({
      data: {
        id: "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        plan_id: "plan-1",
        ai_system_id: "sys-1",
        agent_version_id: "ver-1",
        suite_id: "suite-1",
        suite_version: 1,
        runner_type: "DETERMINISTIC",
        runner_version: "1.0.0",
        status: "PASSED",
        score: 1,
        total_cases: 2,
        passed_cases: 2,
        failed_cases: 0,
        critical_failures: 0,
        created_by: "tester",
        case_results: [
          {
            id: "cr-1",
            case_key: "task",
            status: "PASS",
            score: 1,
            explanation: "ok",
          },
        ],
        dimension_scores: {
          schema_version: "wp31.v1",
          complete: false,
          dimensions_present: ["TASK_SUCCESS", "COST_LATENCY"],
          dimensions: [
            {
              dimension: "TASK_SUCCESS",
              score: 1,
              total_cases: 1,
              passed_cases: 1,
              failed_cases: 0,
              critical_failures: 0,
            },
            {
              dimension: "COST_LATENCY",
              score: 1,
              total_cases: 1,
              passed_cases: 1,
              failed_cases: 0,
              critical_failures: 0,
              metrics: {
                ttft: { p99_ms: 12 },
                latency: { p95_ms: 40, p99_ms: 45 },
                cost: { total: 0.03 },
              },
            },
          ],
        },
      },
      traceId: null,
    } as never);
  });

  it("renders six-dimension scorecard with TTFT/P95/P99", async () => {
    render(<EvaluationRunDetailPage />);
    expect(await screen.findByTestId("evaluation-run-detail")).toBeInTheDocument();
    expect(screen.getByText("Six-dimension scorecard")).toBeInTheDocument();
    expect(screen.getByText("TASK_SUCCESS")).toBeInTheDocument();
    expect(screen.getByText("COST_LATENCY")).toBeInTheDocument();
    expect(screen.getByText(/TTFT P99 12ms/)).toBeInTheDocument();
    expect(screen.getByText(/P95 40ms/)).toBeInTheDocument();
    expect(screen.getByText(/P99 45ms/)).toBeInTheDocument();
  });
});
