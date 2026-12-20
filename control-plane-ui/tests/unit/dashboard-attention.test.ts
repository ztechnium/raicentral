import { describe, expect, it } from "vitest";
import { buildQueue, normalizeSeverity, type AttentionItem } from "@/lib/dashboard/attention";

const item = (over: Partial<AttentionItem>): AttentionItem => ({
  sourceKey: "x:1",
  kind: "in_scope",
  title: "t",
  severity: "LOW",
  href: "/x",
  ...over,
});

describe("attention queue", () => {
  it("dedupes by source record and prefers my_work", () => {
    const q = buildQueue([
      item({ sourceKey: "approval:1", kind: "in_scope", severity: "HIGH" }),
      item({ sourceKey: "approval:1", kind: "my_work", severity: "HIGH" }),
    ]);
    expect(q.total).toBe(1);
    expect(q.preview[0].kind).toBe("my_work");
    expect(q.mine).toBe(1);
  });

  it("sorts my work first, then severity, then due date, deterministically", () => {
    const q = buildQueue([
      item({ sourceKey: "c", severity: "CRITICAL", kind: "in_scope" }),
      item({ sourceKey: "b", severity: "LOW", kind: "my_work" }),
      item({ sourceKey: "a", severity: "LOW", kind: "my_work", dueAt: "2026-01-01T00:00:00Z" }),
      item({ sourceKey: "d", severity: "LOW", kind: "my_work", dueAt: "2026-02-01T00:00:00Z" }),
    ]);
    expect(q.preview.map((i) => i.sourceKey)).toEqual(["a", "d", "b", "c"]);
  });

  it("reports the real total, not the preview length", () => {
    const many = Array.from({ length: 20 }, (_, i) => item({ sourceKey: `k${i}` }));
    const q = buildQueue(many, 5);
    expect(q.preview).toHaveLength(5);
    expect(q.total).toBe(20);
  });

  it("maps unknown severities to INFO", () => {
    expect(normalizeSeverity("weird")).toBe("INFO");
    expect(normalizeSeverity(null)).toBe("INFO");
    expect(normalizeSeverity("high")).toBe("HIGH");
  });
});
