import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import PolicyLifecyclePage from "@/app/(app)/governance/policies/lifecycle/page";

vi.mock("next/link", () => ({
  default: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
}));

vi.mock("@/lib/api", () => ({
  getAISystems: vi.fn(),
  getPolicyLifecycleHistory: vi.fn(),
  snapshotPolicyLifecycle: vi.fn(),
}));

import { getAISystems, getPolicyLifecycleHistory } from "@/lib/api";

describe("Policy lifecycle page (RAI-WP54)", () => {
  beforeEach(() => {
    vi.mocked(getAISystems).mockResolvedValue({
      data: [{ id: "sys-1", name: "Demo System" }],
      traceId: null,
    } as never);
    vi.mocked(getPolicyLifecycleHistory).mockResolvedValue({
      data: {
        schema: "rai.policy_history.v1",
        ai_system_id: "sys-1",
        count: 1,
        items: [
          {
            id: "rev-1",
            revision: 1,
            status: "DRAFT",
            created_by: "tester",
            approved_by: null,
            created_at: "2026-12-15T00:00:00Z",
          },
        ],
      },
      traceId: null,
    } as never);
  });

  it("shows revision history", async () => {
    render(<PolicyLifecyclePage />);
    expect(await screen.findByTestId("policy-lifecycle-page")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByTestId("lifecycle-history")).toBeInTheDocument();
    });
    expect(screen.getByText("r1")).toBeInTheDocument();
    expect(screen.getByText("DRAFT")).toBeInTheDocument();
  });
});
