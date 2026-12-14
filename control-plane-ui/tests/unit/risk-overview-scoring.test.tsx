import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import RiskOverviewPage from "@/app/(app)/risk/page";

vi.mock("next/link", () => ({
  default: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
}));

vi.mock("@/lib/api", () => ({
  getRiskOverview: vi.fn(),
}));

import { getRiskOverview } from "@/lib/api";

describe("Risk overview explainable scoring (RAI-WP33)", () => {
  beforeEach(() => {
    vi.mocked(getRiskOverview).mockResolvedValue({
      data: {
        active_findings: 0,
        critical_findings: 0,
        high_critical_risks: 0,
        monitored_scopes: 0,
        pending_interventions: 0,
        open_recommendations: 0,
        evaluator: { status: "NOT_ACTIVE" },
        scoring_formula: {
          schema_version: "wp33.v1",
          severity_weights: { INFO: 2, HIGH: 30, CRITICAL: 45 },
        },
        top_attribution: [
          {
            facet: "tool",
            key: "tool-1",
            label: "export",
            points: 30,
            signal_count: 1,
            max_severity: "HIGH",
          },
        ],
      },
      traceId: null,
    } as never);
  });

  it("renders scoring formula and attribution", async () => {
    render(<RiskOverviewPage />);
    expect(await screen.findByTestId("risk-overview-page")).toBeInTheDocument();
    expect(screen.getByTestId("risk-scoring-formula")).toBeInTheDocument();
    expect(screen.getByText(/HIGH=30/)).toBeInTheDocument();
    expect(screen.getByTestId("risk-attribution")).toBeInTheDocument();
    expect(screen.getByText("export")).toBeInTheDocument();
  });
});
