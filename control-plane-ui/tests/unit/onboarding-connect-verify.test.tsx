import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

// Mocked UI tests: backend enforcement is covered by
// tests/onboarding/test_activation_verification.py.
const api = vi.hoisted(() => ({
  getRuntimeContext: vi.fn(),
  saveRuntimeContext: vi.fn(),
  prepareActivationPlan: vi.fn(),
  activateControls: vi.fn(),
  getActivationPlan: vi.fn(),
  prepareVerificationPlan: vi.fn(),
  startVerification: vi.fn(),
  getVerificationPlan: vi.fn(),
  newIdempotencyKey: vi.fn(() => "key-1"),
}));
vi.mock("@/lib/onboarding-api", async () => ({
  ...(await vi.importActual<typeof import("@/lib/onboarding-api")>("@/lib/onboarding-api")),
  ...api,
}));

import { ConnectVerifyPanel } from "@/components/onboarding/intake/connect-verify-panel";

const session = { id: "sess-1", row_version: 4 } as never;
const control = (id: string, title: string, ai_system_id = "sys-1") => ({
  id,
  binding_key: id,
  title,
  effect: "DENY",
  enabled: false,
  ai_system_id,
});
const context = {
  session_id: "sess-1",
  eligibility: "READY",
  reasons: [],
  application: { id: "app-1", change_set_id: "cs", status: "SUCCEEDED" },
  selectable: {
    ai_systems: [{ id: "sys-1", binding_key: "a", name: "Claims" }],
    agents: [],
    content_rules: [],
    tool_rules: [control("rule-1", "No payments"), control("rule-2", "Other system", "sys-2")],
    budgets: [control("bud-1", "Ten actions")],
    policy_sources: [],
  },
  context: { row_version: 2, selection_digest: "digest" },
};
const plan = {
  id: "plan-1",
  status: "PREPARED",
  payload_digest: "pd",
  payload: {
    targets: [
      {
        kind: "tool_rule",
        id: "rule-1",
        title: "No payments",
        effect: "DENY",
        enabled: false,
        warnings: ["Applies to every call of this tool."],
      },
    ],
  },
};

async function review() {
  render(<ConnectVerifyPanel session={session} canManage />);
  fireEvent.click(await screen.findByRole("checkbox", { name: /No payments/ }));
  fireEvent.click(screen.getByRole("button", { name: "Review activation" }));
  return screen.findByRole("button", { name: "Turn on 1" });
}

describe("ConnectVerifyPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getRuntimeContext.mockResolvedValue(context);
    api.saveRuntimeContext.mockResolvedValue(context);
    api.prepareActivationPlan.mockResolvedValue(plan);
    api.activateControls.mockResolvedValue({ ...plan, status: "ACTIVATING" });
    api.getActivationPlan.mockResolvedValue({ ...plan, status: "ACTIVATED" });
    api.prepareVerificationPlan.mockResolvedValue({ id: "ver-1", payload_digest: "vd" });
    api.startVerification.mockResolvedValue({});
  });

  it("saves only the chosen controls and shows warnings before turning them on", async () => {
    await review();
    expect(screen.queryByText("Other system")).not.toBeInTheDocument();
    expect(api.saveRuntimeContext.mock.calls[0][1].selected).toEqual({
      application_id: "app-1",
      ai_system_id: "sys-1",
      controls: { tool_rule_ids: ["rule-1"], budget_ids: [] },
    });
    expect(screen.getByText("Applies to every call of this tool.")).toBeInTheDocument();
    expect(api.activateControls).not.toHaveBeenCalled();
  });

  it("does not call an incomplete verification verified", async () => {
    api.getVerificationPlan.mockResolvedValue({
      id: "ver-1",
      status: "INCOMPLETE",
      payload: {
        scenarios: [
          { key: "c", kind: "CONNECTIVITY", description: "Runtime" },
          { key: "r", kind: "TOOL_RULE", description: "No payments rule" },
        ],
      },
      latest_attempt: {
        dispatches: [
          { scenario_key: "c", status: "SKIPPED", evidence: { message: "No runtime selected" } },
          { scenario_key: "r", status: "SUCCEEDED", evidence: {} },
        ],
      },
    });
    fireEvent.click(await review());
    fireEvent.click(await screen.findByRole("button", { name: "Run checks" }));
    expect(await screen.findByText(/Not fully verified/)).toBeInTheDocument();
    expect(screen.getByText("Not run")).toBeInTheDocument();
    expect(screen.getByText("No runtime selected")).toBeInTheDocument();
    expect(screen.queryByText(/every check ran and passed/)).not.toBeInTheDocument();
  });

  it("says nothing was turned on when activation fails", async () => {
    api.getActivationPlan.mockResolvedValue({
      ...plan,
      status: "FAILED",
      error_code: "CONTROL_CHANGED",
    });
    fireEvent.click(await review());
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent("Nothing was turned on"),
    );
    expect(screen.queryByRole("button", { name: "Run checks" })).not.toBeInTheDocument();
  });

  it("is read-only without permission", async () => {
    render(<ConnectVerifyPanel session={session} canManage={false} />);
    expect(await screen.findByRole("checkbox", { name: /No payments/ })).toBeDisabled();
  });
});
