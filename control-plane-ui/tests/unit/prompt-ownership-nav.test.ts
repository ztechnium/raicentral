import { describe, expect, it } from "vitest";
import { navSections } from "@/lib/nav";

describe("prompt ownership navigation", () => {
  it("removes Prompts from Build & Govern", () => {
    const build = navSections.find((s) => s.label === "Build & Govern");
    expect(build).toBeTruthy();
    const labels = build!.items.map((i) => i.label);
    expect(labels).not.toContain("Prompts");
    expect(labels).toContain("AI Systems");
    expect(labels).toContain("RAI Rules");
  });

  it("keeps trajectories and audit explorer under Runtime", () => {
    const runtime = navSections.find((s) => s.label === "Runtime");
    expect(runtime).toBeTruthy();
    const labels = runtime!.items.map((i) => i.label);
    expect(labels).not.toContain("Conversations");
    expect(labels).toContain("Trajectories");
    expect(labels).toContain("Audit Explorer");
    expect(labels).not.toContain("Integrations");
    expect(labels).not.toContain("Test Console");
  });

  it("drops soon sections and merges team administration", () => {
    const labels = navSections.map((section) => section.label);
    expect(labels).not.toContain("Assurance");
    expect(labels).not.toContain("Governance");
    expect(labels).not.toContain("Audit");
    const items = navSections.flatMap((section) => section.items.map((item) => item.href));
    expect(items).toContain("/organization/team");
    expect(items).toContain("/risk/evaluations");
    expect(items).not.toContain("/administration/users");
    expect(items).not.toContain("/administration/feature-flags");
    expect(items).not.toContain("/audit/logs");
    expect(items).not.toContain("/pilot");
  });

  it("exposes Evaluations under Risk (RAI-WP30)", () => {
    const risk = navSections.find((s) => s.label === "Risk");
    expect(risk).toBeTruthy();
    const labels = risk!.items.map((i) => i.label);
    expect(labels).toContain("Evaluations");
  });

  it("exposes Deployment Gates under Risk (RAI-WP32)", () => {
    const risk = navSections.find((s) => s.label === "Risk");
    expect(risk).toBeTruthy();
    const labels = risk!.items.map((i) => i.label);
    expect(labels).toContain("Deployment Gates");
    const items = risk!.items.map((i) => i.href);
    expect(items).toContain("/risk/gates");
  });

  it("exposes Compliance, Reviews, Exceptions, Evidence under Risk (RAI-WP37)", () => {
    const risk = navSections.find((s) => s.label === "Risk");
    expect(risk).toBeTruthy();
    const labels = risk!.items.map((i) => i.label);
    expect(labels).toContain("Compliance");
    expect(labels).toContain("Reviews");
    expect(labels).toContain("Exceptions");
    expect(labels).toContain("Evidence Packages");
    const items = risk!.items.map((i) => i.href);
    expect(items).toContain("/risk/compliance");
    expect(items).toContain("/risk/reviews");
    expect(items).toContain("/risk/exceptions");
    expect(items).toContain("/risk/evidence-packages");
  });

  it("exposes Discovery under Risk (RAI-WP38)", () => {
    const risk = navSections.find((s) => s.label === "Risk");
    expect(risk).toBeTruthy();
    const labels = risk!.items.map((i) => i.label);
    expect(labels).toContain("Discovery");
    expect(risk!.items.map((i) => i.href)).toContain("/risk/discovery");
  });

  it("exposes Runtime Sandbox under Risk (RAI-WP64)", () => {
    const risk = navSections.find((s) => s.label === "Risk");
    expect(risk).toBeTruthy();
    const labels = risk!.items.map((i) => i.label);
    expect(labels).toContain("Runtime Sandbox");
    expect(risk!.items.map((i) => i.href)).toContain("/risk/runtime-sandbox");
  });

  it("keeps a single Integrations entry, under Organization", () => {
    const entries = navSections.flatMap((s) =>
      s.items
        .filter((i) => i.label === "Integrations")
        .map((i) => ({ section: s.label, href: i.href })),
    );
    expect(entries).toEqual([{ section: "Organization", href: "/settings/integrations" }]);
  });
});
