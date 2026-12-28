import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const access = vi.hoisted(() => ({ write: true }));
vi.mock("@/lib/hooks/use-write-access", () => ({ useWriteAccess: () => access.write }));

const template = vi.hoisted(() => ({
  key: "pii",
  name: "Personal data (PII)",
  category: "PRIVACY",
  category_label: "Privacy and personal data",
  description: "Email and more.",
  detectors: [
    { key: "email", label: "Email address" },
    { key: "iban", label: "IBAN" },
  ],
  surfaces: ["INPUT", "OUTPUT"],
  actions: ["MASK", "BLOCK"],
  severity: "HIGH",
  method: "PATTERN",
  standards: ["GDPR Art. 5"],
  requires_terms: false,
  has_size_limit: false,
  configuration: {
    mode: "OFF",
    source: "DEFAULT",
    action: "MASK",
    surfaces: ["INPUT", "OUTPUT"],
    detectors: ["email", "iban"],
    mask_style: "LABEL",
    terms: [],
    allow_terms: [],
    max_chars: 100000,
    updated_by: null,
    updated_at: null,
  },
}));

vi.mock("@/lib/api", () => ({
  getAISystems: vi.fn().mockResolvedValue({ data: [{ id: "sys-1", name: "Payments" }] }),
  listGuardrailTemplates: vi.fn().mockResolvedValue({ data: { items: [template] } }),
  saveGuardrail: vi.fn(),
  resetGuardrail: vi.fn(),
  testGuardrails: vi.fn(),
}));

import GuardrailsPage from "@/app/(app)/risk/guardrails/page";
import { listGuardrailTemplates, saveGuardrail, testGuardrails } from "@/lib/api";

describe("GuardrailsPage", () => {
  beforeEach(() => {
    access.write = true;
    vi.clearAllMocks();
  });

  it("shows templates off by default and turns one on", async () => {
    vi.mocked(saveGuardrail).mockResolvedValue({
      data: {
        ...template,
        configuration: { ...template.configuration, mode: "ENFORCE", source: "ORGANIZATION" },
      },
    } as never);
    render(<GuardrailsPage />);

    fireEvent.click(await screen.findByRole("button", { name: "Configure Personal data (PII)" }));
    expect(screen.getByText("0 of 1 on")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Mode"), { target: { value: "ENFORCE" } });
    fireEvent.click(screen.getByLabelText("IBAN"));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("1 of 1 on")).toBeInTheDocument();
    expect(saveGuardrail).toHaveBeenCalledWith("pii", {
      mode: "ENFORCE",
      ai_system_id: undefined,
      settings: expect.objectContaining({ detectors: ["email"], action: "MASK" }),
    });
  });

  it("tries a template before it is on, and shows errors", async () => {
    vi.mocked(testGuardrails)
      .mockResolvedValueOnce({
        data: {
          decision: "MASK",
          output: "write to [EMAIL]",
          evaluated: 1,
          findings: [{ detector: "email", label: "Email address", count: 1 }],
        },
      } as never)
      .mockRejectedValueOnce(new Error("Test is unavailable"));
    render(<GuardrailsPage />);

    fireEvent.click(await screen.findByRole("button", { name: /Configure/ }));
    fireEvent.change(screen.getByLabelText("Sample text"), { target: { value: "a@b.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Test" }));
    expect(await screen.findByText("write to [EMAIL]")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Test" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Test is unavailable");
  });

  it("reloads for one AI system", async () => {
    render(<GuardrailsPage />);
    await screen.findByRole("option", { name: "Payments" });
    fireEvent.change(screen.getByLabelText("Applies to"), { target: { value: "sys-1" } });
    await waitFor(() => expect(listGuardrailTemplates).toHaveBeenLastCalledWith("sys-1"));
  });

  it("is read only without write access", async () => {
    access.write = false;
    render(<GuardrailsPage />);
    fireEvent.click(await screen.findByRole("button", { name: /View/ }));
    expect(screen.getByLabelText("Mode")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
  });
});
