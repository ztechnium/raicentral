import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", () => ({
  addRagSource: vi.fn(),
  approveRagDomain: vi.fn(),
  archiveRagDomain: vi.fn(),
  createRagDomain: vi.fn(),
  getRagDomains: vi.fn(),
  getRagSource: vi.fn(),
  getRagSources: vi.fn(),
  setRagSourceStatus: vi.fn(),
}));

import RagDomainsPage from "@/app/(app)/governance/rag-domains/page";
import {
  addRagSource,
  getRagDomains,
  getRagSource,
  getRagSources,
  setRagSourceStatus,
} from "@/lib/api";

const source = {
  source_id: "leave",
  source_name: "Leave policy",
  status: "draft",
  leakage_risk_level: "medium",
  content_length: 12,
};

describe("RagDomainsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(getRagDomains).mockResolvedValue([{ domain_id: "hr", name: "HR", status: "active" }]);
    vi.mocked(getRagSources).mockResolvedValue([source]);
  });

  it("shows the text before a source is approved", async () => {
    vi.mocked(getRagSource).mockResolvedValue({ ...source, domain_id: "hr", content: "21 days" });
    vi.mocked(setRagSourceStatus).mockResolvedValue({ source_id: "leave", status: "approved" });
    render(<RagDomainsPage />);
    fireEvent.click(await screen.findByRole("button", { name: /HR/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Review Leave policy" }));
    expect(await screen.findByText("21 days")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(setRagSourceStatus).toHaveBeenCalledWith("hr", "leave", "approve"));
    await waitFor(() => expect(screen.queryByText("21 days")).not.toBeInTheDocument());
  });

  it("adds a document and keeps the form open when saving fails", async () => {
    vi.mocked(addRagSource).mockRejectedValueOnce(new Error("Source with this ID already exists"));
    render(<RagDomainsPage />);
    fireEvent.click(await screen.findByRole("button", { name: /HR/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Add document" }));
    const drawer = within(screen.getByTestId("side-drawer"));
    fireEvent.change(drawer.getByLabelText(/Source ID/), { target: { value: "s1" } });
    fireEvent.change(drawer.getByLabelText(/Name/), { target: { value: "Handbook" } });
    fireEvent.change(drawer.getByLabelText(/Text/), { target: { value: "Hello" } });
    fireEvent.click(drawer.getByRole("button", { name: "Add document" }));
    expect(await drawer.findByRole("alert")).toHaveTextContent("already exists");
    expect(addRagSource).toHaveBeenCalledWith(
      "hr",
      expect.objectContaining({ source_type: "document", content: "Hello" }),
    );
  });

  it("shows a refusal", async () => {
    vi.mocked(getRagDomains).mockRejectedValue(new Error("PLATFORM_PERMISSION_REQUIRED"));
    render(<RagDomainsPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("PLATFORM_PERMISSION_REQUIRED");
  });
});
