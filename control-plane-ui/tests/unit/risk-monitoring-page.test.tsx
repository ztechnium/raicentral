import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import RiskMonitoringPage from "@/app/(app)/risk/monitoring/page";

vi.mock("next/link", () => ({
  default: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
}));

vi.mock("@/lib/api", () => ({
  getRiskMonitors: vi.fn(),
  getBehaviorChannels: vi.fn(),
  getBehaviorObservations: vi.fn(),
  getRiskBehaviorTrends: vi.fn(),
  getAnomalyRules: vi.fn(),
  getRiskAnomalies: vi.fn(),
  getPolicyRecommendations: vi.fn(),
}));

import {
  getAnomalyRules,
  getBehaviorChannels,
  getBehaviorObservations,
  getPolicyRecommendations,
  getRiskAnomalies,
  getRiskBehaviorTrends,
  getRiskMonitors,
} from "@/lib/api";

describe("Risk monitoring page (RAI-WP34/WP35)", () => {
  beforeEach(() => {
    vi.mocked(getRiskMonitors).mockResolvedValue({
      data: { items: [], limit: 100, offset: 0 },
      traceId: null,
    } as never);
    vi.mocked(getBehaviorChannels).mockResolvedValue({
      data: {
        schema: "rai.behavior_channels.v1",
        count: 3,
        items: [
          {
            channel: "INPUT",
            label: "Input",
            description: "Prompts",
            event_types: ["PROMPT_OBSERVED"],
          },
          {
            channel: "OUTPUT",
            label: "Output",
            description: "Outputs",
            event_types: ["AGENT_OUTPUT_OBSERVED"],
          },
          {
            channel: "ACTION",
            label: "Action",
            description: "Actions",
            event_types: ["ACTION_DENIED"],
          },
        ],
      },
      traceId: null,
    } as never);
    vi.mocked(getBehaviorObservations).mockResolvedValue({
      data: { schema: "rai.behavior_observations.v1", count: 0, items: [] },
      traceId: null,
    } as never);
    vi.mocked(getRiskBehaviorTrends).mockResolvedValue({
      data: {
        schema: "rai.risk_trends.v1",
        totals: {
          inputs: 2,
          outputs: 1,
          actions: 3,
          findings: 1,
          findings_high_critical: 1,
          signals: 0,
          denies: 1,
        },
        series: [],
      },
      traceId: null,
    } as never);
    vi.mocked(getAnomalyRules).mockResolvedValue({
      data: {
        schema: "rai.anomaly_rules.v1",
        count: 1,
        notes: [],
        items: [
          {
            rule_id: "behavior.action.deny_frequency",
            title: "Elevated action deny frequency",
            description: "denies",
            channel: "ACTION",
            metric: "DENY_COUNT",
            window_seconds: 600,
            threshold: 10,
            severity: "HIGH",
            anomaly_type: "BEHAVIOR_DENY_FREQUENCY",
            auto_policy_change: false,
          },
        ],
      },
      traceId: null,
    } as never);
    vi.mocked(getRiskAnomalies).mockResolvedValue({
      data: { items: [], limit: 25, offset: 0 },
      traceId: null,
    } as never);
    vi.mocked(getPolicyRecommendations).mockResolvedValue({
      data: { items: [], limit: 25, offset: 0 },
      traceId: null,
    } as never);
  });

  it("surfaces channels, trend totals, and anomaly rule catalog", async () => {
    render(<RiskMonitoringPage />);
    expect(await screen.findByTestId("risk-monitoring-page")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByTestId("behavior-channels")).toBeInTheDocument();
    });
    expect(screen.getByText("Input")).toBeInTheDocument();
    expect(screen.getByText("Output")).toBeInTheDocument();
    expect(screen.getByText("Action")).toBeInTheDocument();
    expect(screen.getByTestId("behavior-trend-totals")).toHaveTextContent("2");
    expect(screen.getByTestId("observations-empty")).toBeInTheDocument();
    expect(await screen.findByTestId("anomaly-rules")).toBeInTheDocument();
    expect(screen.getByText("Elevated action deny frequency")).toBeInTheDocument();
    expect(screen.getByTestId("anomalies-panel")).toBeInTheDocument();
    expect(screen.getByTestId("recommendations-panel")).toBeInTheDocument();
    expect(screen.getByText(/never auto-change policies/i)).toBeInTheDocument();
  });
});
