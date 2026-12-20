import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/hooks/use-auth", () => ({
  useAuth: () => ({ user: { id: "u1" } }),
  useOrganization: () => ({ activeOrganization: { id: "o1" } }),
  usePermissions: () => ({ tenant: null, platform: { roles: [], isPlatformAdmin: false } }),
}));
vi.mock("@/components/reporting/trend-line-chart", () => ({
  TrendLineChart: ({ title }: { title: string }) => <div>{title}</div>,
}));
vi.mock("@/lib/api", () => {
  class ApiError extends Error {
    constructor(
      message: string,
      public status: number,
    ) {
      super(message);
    }
  }
  return {
    ApiError,
    getFinOpsDashboard: vi.fn(),
    getFinOpsTimeseries: vi.fn(),
    getFinOpsBreakdown: vi.fn(),
    getFinOpsBudgets: vi.fn(),
  };
});

import * as api from "@/lib/api";
import { FinancialDashboard } from "@/components/dashboard/profiles/financial-dashboard";

const mocked = vi.mocked(api);
const totals = (over: Record<string, unknown>) => ({
  total_cost: null,
  billed_cost: null,
  metered_cost: null,
  actual_cost: null,
  estimated_cost: null,
  unavailable_cost_count: 0,
  span_counts: {},
  cost_complete: true,
  currency: "USD",
  currencies: ["USD"],
  by_currency: null,
  cost_state: "BILLED",
  trajectories: 0,
  known_cost_trajectories: 0,
  avg_cost_per_trajectory: null,
  ...over,
});
const wrap = (t: unknown) => Promise.resolve({ data: { totals: t, coverage: null } }) as never;

beforeEach(() => {
  vi.clearAllMocks();
  mocked.getFinOpsBudgets.mockResolvedValue({
    data: { summary: { exceeded: 0, warning: 0 } },
  } as never);
  mocked.getFinOpsTimeseries.mockResolvedValue({ data: { points: [] } } as never);
  mocked.getFinOpsBreakdown.mockResolvedValue({ data: { items: [] } } as never);
});

describe("financial dashboard currencies", () => {
  it("shows one currency at a time and never 'Mixed currencies' for a figure", async () => {
    mocked.getFinOpsDashboard.mockImplementation(((q: { currency?: string }) =>
      q.currency
        ? wrap(totals({ currency: q.currency, currencies: ["EUR", "USD"], actual_cost: 40 }))
        : wrap(
            totals({
              currency: "MIXED",
              currencies: ["EUR", "USD"],
              by_currency: [
                { currency: "EUR", spans: 2 },
                { currency: "USD", spans: 9 },
              ],
            }),
          )) as never);

    render(<FinancialDashboard />);
    const select = (await screen.findByLabelText("Currency")) as HTMLSelectElement;
    // The most-observed currency is the default view.
    await waitFor(() => expect(select.value).toBe("USD"));
    await screen.findByText("$40.00");
    expect(screen.queryByText("Mixed currencies")).toBeNull();
    expect(mocked.getFinOpsBreakdown).toHaveBeenCalledWith(
      expect.objectContaining({ currency: "USD", dimension: "ai_system" }),
    );

    fireEvent.change(select, { target: { value: "EUR" } });
    await waitFor(() =>
      expect(mocked.getFinOpsTimeseries).toHaveBeenCalledWith(
        expect.objectContaining({ currency: "EUR" }),
      ),
    );
  });

  it("has no selector for a single currency and sends no currency filter", async () => {
    mocked.getFinOpsDashboard.mockImplementation((() =>
      wrap(totals({ actual_cost: 12 }))) as never);
    render(<FinancialDashboard />);
    await screen.findByText("$12.00");
    expect(screen.queryByLabelText("Currency")).toBeNull();
    expect(mocked.getFinOpsTimeseries.mock.calls.every(([q]) => !("currency" in (q ?? {})))).toBe(
      true,
    );
  });
});
