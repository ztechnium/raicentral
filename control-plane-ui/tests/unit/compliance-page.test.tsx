import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";

vi.mock("@/lib/api", () => ({
  listComplianceFrameworks: vi.fn(async () => ({
    data: {
      items: [
        {
          framework_key: "rai-pilot-v1",
          name: "RAI Pilot",
          version: "1.0",
          kind: "internal",
          mapping_count: 3,
          certification_claim: false,
        },
      ],
      certification_claim: false,
    },
  })),
  listComplianceMappings: vi.fn(async () => ({
    data: {
      items: [
        {
          id: "1",
          internal_requirement_key: "GOV-01",
          external_framework: "NIST AI RMF",
          external_requirement_id: "GOVERN-1.1",
          external_requirement_title: "Policies",
          certification_claim: false,
        },
      ],
      certification_claim: false,
    },
  })),
  getComplianceReport: vi.fn(async () => ({
    data: {
      report_type: "COMPLIANCE_REPORT",
      certification_claim: false,
      control_effectiveness: {
        assessments_total: 1,
        effective_pass: 1,
        effective_partial: 0,
        effective_fail: 0,
        not_assessed: 0,
        effectiveness_pct: 100,
      },
      mappings_total: 1,
      report_digest: "abc123digest",
      notes: "test",
    },
  })),
  exportComplianceReport: vi.fn(),
}));

import CompliancePage from "@/app/(app)/risk/compliance/page";

describe("Risk Compliance page (RAI-WP37)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("renders framework registry and effectiveness", async () => {
    render(<CompliancePage />);
    await waitFor(() => {
      expect(screen.getByTestId("risk-compliance-page")).toBeTruthy();
    });
    expect(await screen.findByTestId("frameworks-table")).toBeTruthy();
    expect(await screen.findByTestId("effectiveness-panel")).toBeTruthy();
    expect(screen.getByTestId("compliance-export-button")).toBeTruthy();
  });
});
