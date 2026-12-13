import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import EvaluationsPage from "@/app/(app)/risk/evaluations/page";

vi.mock("next/link", () => ({
  default: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
}));

vi.mock("@/lib/api", () => ({
  listEvaluationSuites: vi.fn(),
  getAISystems: vi.fn(),
  listEvaluationRunners: vi.fn(),
  createEvaluationSuite: vi.fn(),
}));

import {
  getAISystems,
  listEvaluationRunners,
  listEvaluationSuites,
} from "@/lib/api";

describe("Evaluations page (RAI-WP30)", () => {
  beforeEach(() => {
    vi.mocked(listEvaluationSuites).mockResolvedValue({
      data: { items: [], limit: 100, offset: 0 },
      traceId: null,
    } as never);
    vi.mocked(getAISystems).mockResolvedValue({ data: [], traceId: null } as never);
    vi.mocked(listEvaluationRunners).mockResolvedValue({
      data: {
        items: [
          { runner_type: "DETERMINISTIC", live_assurance: false, label: "Deterministic" },
          { runner_type: "HUMAN_REVIEW", live_assurance: true, label: "Human Review" },
        ],
        live_assurance_runner_types: ["HUMAN_REVIEW"],
      },
      traceId: null,
    } as never);
  });

  it("renders empty state and runner catalog", async () => {
    render(<EvaluationsPage />);
    expect(await screen.findByTestId("evaluations-page")).toBeInTheDocument();
    expect(await screen.findByTestId("evaluations-empty")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByTestId("evaluation-runners")).toBeInTheDocument();
    });
    expect(screen.getByText("Human Review")).toBeInTheDocument();
    expect(screen.getByText("Live assurance runner")).toBeInTheDocument();
  });

  it("lists suites when present", async () => {
    vi.mocked(listEvaluationSuites).mockResolvedValue({
      data: {
        items: [
          {
            id: "suite-1",
            ai_system_id: "sys-1",
            suite_key: "quality",
            name: "Quality suite",
            category: "QUALITY",
            version: 1,
            published: false,
            runner_type: "DETERMINISTIC",
            created_by: "tester",
          },
        ],
        limit: 100,
        offset: 0,
      },
      traceId: null,
    } as never);
    vi.mocked(getAISystems).mockResolvedValue({
      data: [{ id: "sys-1", name: "Demo System" }],
      traceId: null,
    } as never);

    render(<EvaluationsPage />);
    expect(await screen.findByText("Quality suite")).toBeInTheDocument();
    expect(screen.getAllByText("Demo System").length).toBeGreaterThan(0);
  });
});
