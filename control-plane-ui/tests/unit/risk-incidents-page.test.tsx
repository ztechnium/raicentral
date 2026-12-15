import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import RiskIncidentsPage from "@/app/(app)/risk/incidents/page";

vi.mock("@/lib/api", () => ({
  listIncidents: vi.fn(),
  getIncidentHistory: vi.fn(),
  triageIncident: vi.fn(),
  remediateIncident: vi.fn(),
  resolveIncident: vi.fn(),
}));

import { getIncidentHistory, listIncidents } from "@/lib/api";

describe("Risk incidents page (RAI-WP36)", () => {
  beforeEach(() => {
    vi.mocked(listIncidents).mockResolvedValue({
      data: {
        items: [
          {
            id: "inc-1",
            organization_id: "org",
            ai_system_id: "sys-1",
            agent_version_id: null,
            runtime_identity_id: null,
            trajectory_id: null,
            severity: "HIGH",
            category: "POLICY_VIOLATION",
            status: "OPEN",
            title: "Deny spike",
            description: "From monitoring",
            source: "MANUAL",
            source_ref: null,
            detected_at: null,
            reported_by: "alice",
            incident_manager: null,
            containment_action: null,
            containment_ref: null,
            root_cause: null,
            corrective_actions_summary: null,
            evidence_refs: null,
            external_ticket_ref: null,
            closed_at: null,
            created_at: "2026-12-15T00:00:00Z",
            updated_at: null,
          },
        ],
      },
      traceId: null,
    } as never);
    vi.mocked(getIncidentHistory).mockResolvedValue({
      data: {
        schema: "rai.incident_history.v1",
        incident_id: "inc-1",
        status: "OPEN",
        count: 1,
        events: [
          {
            id: "ev-1",
            from_status: null,
            to_status: "OPEN",
            actor: "alice",
            reason: "Incident created",
            metadata: null,
            created_at: "2026-12-15T00:00:00Z",
          },
        ],
      },
      traceId: null,
    } as never);
  });

  it("lists incidents and shows audit history", async () => {
    render(<RiskIncidentsPage />);
    expect(await screen.findByTestId("risk-incidents-page")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByTestId("incidents-table")).toBeInTheDocument();
    });
    expect(screen.getAllByText("Deny spike").length).toBeGreaterThan(0);
    expect(await screen.findByTestId("incident-detail")).toBeInTheDocument();
    expect(await screen.findByTestId("incident-history")).toBeInTheDocument();
    expect(screen.getByText(/Incident created/i)).toBeInTheDocument();
  });
});
