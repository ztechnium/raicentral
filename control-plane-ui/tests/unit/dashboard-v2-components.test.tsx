import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("recharts", async (orig) => {
  const actual = await orig<typeof import("recharts")>();
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: React.ReactNode }) => (
      <div data-testid="chart" style={{ width: 400, height: 200 }}>
        {children}
      </div>
    ),
  };
});
vi.mock("@/components/dashboard/dash-link", () => ({
  DashLink: ({ href, children, ...r }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...r}>
      {children}
    </a>
  ),
}));

import {
  BudgetUtilization,
  DistributionChart,
  RankedBreakdown,
  TimeSeriesChart,
  aggregateWeekly,
} from "@/components/dashboard/v2";

describe("aggregateWeekly", () => {
  it("sums days into Monday weeks and keeps unknown as null, never zero", () => {
    const out = aggregateWeekly([
      { date: "2026-03-02T00:00:00Z", values: { a: 1, b: null } },
      { date: "2026-03-03T00:00:00Z", values: { a: 2, b: null } },
      { date: "2026-03-09T00:00:00Z", values: { a: 5, b: 4 } },
    ]);
    expect(out).toEqual([
      { date: "2026-03-02", values: { a: 3, b: null } },
      { date: "2026-03-09", values: { a: 5, b: 4 } },
    ]);
  });
});

describe("TimeSeriesChart", () => {
  const metrics = [
    {
      id: "cost",
      label: "Cost",
      format: (n: number) => `$${n}`,
      series: [{ key: "a", label: "A" }],
    },
    { id: "dur", label: "Duration", format: String, series: [], disabledReason: "Not reported" },
  ];
  it("renders an empty state, not axes, without data", () => {
    render(<TimeSeriesChart title="T" points={[]} metrics={metrics} />);
    expect(screen.getByRole("status")).toBeTruthy();
    expect(screen.queryByTestId("chart")).toBeNull();
  });
  it("disables unreported metrics and toggles aggregation", () => {
    render(
      <TimeSeriesChart
        title="T"
        points={[{ date: "2026-03-02", values: { a: 1 } }]}
        metrics={metrics}
      />,
    );
    expect((screen.getByRole("button", { name: "Duration" }) as HTMLButtonElement).disabled).toBe(
      true,
    );
    fireEvent.click(screen.getByRole("button", { name: "Weekly" }));
    expect(screen.getByRole("button", { name: "Weekly" }).getAttribute("aria-pressed")).toBe(
      "true",
    );
  });
});

describe("DistributionChart", () => {
  it("shows counts and percentages and an empty state when all zero", () => {
    const { rerender } = render(
      <DistributionChart
        title="D"
        variant="bar"
        items={[
          { key: "a", label: "A", value: 3 },
          { key: "b", label: "B", value: 1 },
        ]}
      />,
    );
    expect(screen.getByText("(75%)")).toBeTruthy();
    rerender(<DistributionChart title="D" items={[{ key: "a", label: "A", value: 0 }]} />);
    expect(screen.getByRole("status")).toBeTruthy();
  });
});

describe("RankedBreakdown", () => {
  it("sorts by the clicked metric and sends unknown values last", () => {
    render(
      <RankedBreakdown
        title="R"
        barMetric="cost"
        columns={[
          { id: "cost", header: "Cost", metric: "cost" },
          { id: "tok", header: "Tokens", metric: "tok" },
        ]}
        rows={[
          {
            id: "1",
            label: "alpha",
            metrics: { cost: 10, tok: null },
            cells: { cost: "10", tok: "—" },
          },
          {
            id: "2",
            label: "beta",
            metrics: { cost: 5, tok: 100 },
            cells: { cost: "5", tok: "100" },
          },
        ]}
      />,
    );
    const first = () => screen.getAllByRole("row")[1].textContent;
    expect(first()).toContain("alpha");
    fireEvent.click(screen.getByRole("button", { name: /Tokens/ }));
    expect(first()).toContain("beta");
  });
});

describe("BudgetUtilization", () => {
  it("shows consumed, reserved and remaining, and an empty state with no budgets", () => {
    const fmt = (n: number) => `${n}u`;
    const { rerender } = render(
      <BudgetUtilization
        rows={[
          {
            id: "b",
            name: "Claims",
            limit: 100,
            consumed: 50,
            reserved: 10,
            remaining: 40,
            utilizationPct: 50,
            status: "OK",
            format: fmt,
          },
        ]}
      />,
    );
    expect(screen.getByText(/consumed 50u · reserved 10u · remaining 40u/)).toBeTruthy();
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("60");
    rerender(<BudgetUtilization rows={[]} />);
    expect(screen.getByRole("status")).toBeTruthy();
  });
});
