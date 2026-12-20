import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/dashboard",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/hooks/use-auth", () => ({
  useAuth: () => ({ user: { id: "u1" } }),
  useOrganization: () => ({ activeOrganization: { id: "o1" } }),
  // Unknown permissions: links stay enabled, the server still decides.
  usePermissions: () => ({ tenant: null, platform: { roles: [], isPlatformAdmin: false } }),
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
  return { ApiError, getApprovalRequests: vi.fn() };
});
vi.mock("@/lib/dashboard/projections", () => ({
  getAssignedSummary: vi.fn(),
  getSecuritySummary: vi.fn(),
  getComplianceSummary: vi.fn(),
}));

import * as api from "@/lib/api";
import * as proj from "@/lib/dashboard/projections";
import { AssignedSystemsDashboard } from "@/components/dashboard/profiles/assigned-systems-dashboard";
import { ComplianceDashboard } from "@/components/dashboard/profiles/compliance-dashboard";
import { InformationSecurityDashboard } from "@/components/dashboard/profiles/information-security-dashboard";

const ok = <T,>(data: T) => Promise.resolve({ data }) as never;
const asOf = "2026-12-20T00:00:00Z";

beforeEach(() => vi.clearAllMocks());

describe("assigned systems dashboard", () => {
  const summary = (systems: unknown[]) => ({
    profile: "business_owner",
    scope: { mode: "assigned", periodStart: "", periodEnd: "", systemCount: systems.length },
    widgets: {
      systems: {
        state: "ready",
        data: { total: systems.length, by_status: { ACTIVE: 1 } },
        asOf,
        source: "x",
      },
      executions: { state: "ready", data: { trajectories_started: 7 }, asOf, source: "x" },
      findings: {
        state: "ready",
        data: { open_total: 3, open_critical_high: 2, by_severity: {} },
        asOf,
        source: "x",
      },
      incidents: { state: "ready", data: { open_total: 1, by_severity: {} }, asOf, source: "x" },
      cost: {
        state: "ready",
        data: {
          by_currency: [
            { currency: "USD", measured: 15, estimated: 3, spans: 4, unpriced_spans: 1 },
            { currency: "EUR", measured: 7, estimated: null, spans: 1, unpriced_spans: 0 },
          ],
        },
        asOf,
        source: "x",
      },
    },
    systems,
  });

  it("uses one aggregate request (no per-system fan-out) and shows per-currency cost", async () => {
    const rows = Array.from({ length: 30 }, (_, i) => ({
      ai_system_id: `s${i}`,
      name: `System ${i}`,
      status: "ACTIVE",
      executions: i === 0 ? 0 : 5,
      open_incidents: 0,
      open_critical_high_findings: i === 1 ? 2 : 0,
      open_findings: 0,
      cost: [],
    }));
    vi.mocked(proj.getAssignedSummary).mockReturnValue(ok(summary(rows)));
    vi.mocked(api.getApprovalRequests).mockReturnValue(ok([]));
    render(<AssignedSystemsDashboard kind="business" />);
    await screen.findByText("System 0");
    expect(proj.getAssignedSummary).toHaveBeenCalledTimes(1);
    expect(proj.getAssignedSummary).toHaveBeenCalledWith("business", "30d");
    expect(api.getApprovalRequests).toHaveBeenCalledTimes(1);
    expect(api.getApprovalRequests).toHaveBeenCalledWith({ view: "needs_my_decision" });
    expect(screen.getAllByText("No activity recorded").length).toBeGreaterThan(0);
    expect(screen.getByText(/€7\.00/)).toBeTruthy();
    expect(screen.getByText(/\$15\.00/)).toBeTruthy();
    expect(screen.getByTestId("dashboard-scope").textContent).toContain("business-owner");
  });

  it("zero assignments is an explicit empty state, not org-wide data", async () => {
    vi.mocked(proj.getAssignedSummary).mockReturnValue(
      ok({
        profile: "business_owner",
        scope: { mode: "assigned", periodStart: "", periodEnd: "", systemCount: 0 },
        widgets: { systems: { state: "no_data", reason: "No AI systems are assigned to you." } },
        systems: [],
      }),
    );
    vi.mocked(api.getApprovalRequests).mockReturnValue(ok([]));
    render(<AssignedSystemsDashboard kind="business" />);
    await screen.findByText(/No AI systems are assigned to you as business owner/);
    expect(screen.getAllByText("Unavailable").length).toBeGreaterThan(0);
  });

  it("a failed approvals source marks the queue partial instead of empty", async () => {
    vi.mocked(proj.getAssignedSummary).mockReturnValue(ok(summary([])));
    vi.mocked(api.getApprovalRequests).mockRejectedValue(new Error("boom"));
    render(<AssignedSystemsDashboard kind="owner" />);
    await screen.findByText(/Partial queue: could not load approvals/);
  });

  it("a forbidden aggregate shows the access message and does not collapse the page", async () => {
    const { ApiError } = await import("@/lib/api");
    vi.mocked(proj.getAssignedSummary).mockRejectedValue(new ApiError("no", 403));
    vi.mocked(api.getApprovalRequests).mockReturnValue(ok([]));
    render(<AssignedSystemsDashboard kind="owner" />);
    await screen.findByText(/does not have access/);
  });
});

describe("information security dashboard", () => {
  it("shows unavailable reasons instead of zeros and no raw incident text", async () => {
    vi.mocked(proj.getSecuritySummary).mockReturnValue(
      ok({
        widgets: {
          incidents: {
            state: "ready",
            asOf,
            source: "x",
            data: {
              open_total: 2,
              open_critical_high: 1,
              by_category: { SECURITY: 2 },
              by_severity: { CRITICAL: 1, LOW: 1 },
              top_systems: [],
              categories_counted: [],
              trend: [],
              needs_investigation: [],
            },
          },
          findings: {
            state: "unavailable",
            reason: "Risk findings have no verified security category mapping",
          },
          identity: {
            state: "ready",
            asOf,
            source: "x",
            data: { credentials_by_status: { ACTIVE: 4 }, active_past_expiry: 0 },
          },
          gateway_traffic: { state: "unavailable", reason: "collector not available" },
        },
      }),
    );
    render(<InformationSecurityDashboard />);
    await screen.findByText("Open security incidents");
    expect(screen.getByText(/no verified security category mapping/)).toBeTruthy();
    expect(screen.getByText(/collector not available/)).toBeTruthy();
    expect(screen.getAllByText("Unavailable").length).toBeGreaterThanOrEqual(2);
  });
});

describe("compliance dashboard", () => {
  it("no applicable controls is unavailable, never 0% or 100%", async () => {
    vi.mocked(proj.getComplianceSummary).mockReturnValue(
      ok({
        asOf,
        widgets: {
          controls: { state: "no_data", reason: "No applicable control assessments exist yet." },
          governance_work: {
            state: "ready",
            asOf,
            source: "x",
            data: {
              horizon_days: 14,
              reviews: { open: 0, overdue: 0, due_within_horizon: 0, open_without_due_date: 0 },
              exceptions: { approved_expiring_within_horizon: 0, approved_past_valid_until: 0 },
            },
          },
          assurance: { state: "unavailable", reason: "needs a scoped projection" },
          evidence: { state: "unavailable", reason: "linkage not modelled" },
        },
      }),
    );
    render(<ComplianceDashboard />);
    await screen.findByText("Applicable control satisfaction");
    expect(screen.queryByText("0.0%")).toBeNull();
    expect(screen.queryByText("100.0%")).toBeNull();
    expect(
      screen.getAllByText("No applicable control assessments exist yet.").length,
    ).toBeGreaterThan(0);
    expect(screen.getByText(/not a certification/i)).toBeTruthy();
  });

  it("shows the satisfaction rate and per-framework rows without summing frameworks", async () => {
    const tally = (applicable: number, sat: number) => ({
      applicable,
      satisfaction_rate: applicable ? sat / applicable : null,
      counts: { satisfied: sat },
      gaps: applicable - sat,
    });
    vi.mocked(proj.getComplianceSummary).mockReturnValue(
      ok({
        asOf,
        widgets: {
          controls: {
            state: "ready",
            asOf,
            source: "x",
            data: {
              grain: "g",
              overall: tally(4, 1),
              by_framework: { "NIST AI RMF": tally(2, 1), "ISO/IEC 42001": tally(2, 0) },
              records_without_framework_mapping: 0,
              note: "n",
            },
          },
          governance_work: { state: "unavailable", reason: "failed" },
          assurance: { state: "unavailable", reason: "x" },
          evidence: { state: "unavailable", reason: "y" },
        },
      }),
    );
    render(<ComplianceDashboard />);
    await waitFor(() => expect(screen.getByText("25.0%")).toBeTruthy());
    expect(screen.getByText("NIST AI RMF")).toBeTruthy();
    expect(screen.getByText("ISO/IEC 42001")).toBeTruthy();
  });
});
