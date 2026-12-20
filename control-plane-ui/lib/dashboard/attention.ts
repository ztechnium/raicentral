/**
 * Normalized attention records shared by every dashboard profile.
 *
 * "My work" is explicitly actionable by the viewer (for example approvals the
 * server says they can decide). "Needs attention in scope" is visible but not
 * assigned. Records are deduplicated by their source record, sorted
 * deterministically, and the preview length is never reported as the total.
 */

export type AttentionKind = "my_work" | "in_scope";
export type Severity = "CRITICAL" | "HIGH" | "MEDIUM" | "LOW" | "INFO";

export interface AttentionItem {
  /** Stable source identity, for example "approval:123". Used to dedupe. */
  sourceKey: string;
  kind: AttentionKind;
  title: string;
  severity: Severity;
  dueAt?: string | null;
  createdAt?: string | null;
  systemName?: string | null;
  href: string;
}

const SEVERITY_ORDER: Record<string, number> = {
  CRITICAL: 0,
  HIGH: 1,
  MEDIUM: 2,
  LOW: 3,
  INFO: 4,
};

export function normalizeSeverity(value: string | null | undefined): Severity {
  const upper = (value ?? "").toUpperCase();
  return (upper in SEVERITY_ORDER ? upper : "INFO") as Severity;
}

function time(value?: string | null): number {
  if (!value) return Number.POSITIVE_INFINITY;
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? Number.POSITIVE_INFINITY : parsed;
}

function recency(value?: string | null): number {
  const parsed = value ? Date.parse(value) : Number.NaN;
  return Number.isNaN(parsed) ? Number.NEGATIVE_INFINITY : parsed;
}

/** Severity, then earliest due, then newest, then key (deterministic ties). */
export function compareAttention(a: AttentionItem, b: AttentionItem): number {
  const due = time(a.dueAt) - time(b.dueAt);
  const newest = recency(b.createdAt) - recency(a.createdAt);
  return (
    SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity] ||
    (Number.isNaN(due) ? 0 : due) ||
    (Number.isNaN(newest) ? 0 : newest) ||
    a.sourceKey.localeCompare(b.sourceKey)
  );
}

/**
 * Dedupe by source record (keeping "my_work" over "in_scope"), sort, and cap.
 * `total` is the count of distinct records, not the preview length.
 */
export function buildQueue(
  items: readonly AttentionItem[],
  previewLimit = 8,
): { preview: AttentionItem[]; total: number; mine: number } {
  const byKey = new Map<string, AttentionItem>();
  for (const item of items) {
    const existing = byKey.get(item.sourceKey);
    if (!existing || (existing.kind === "in_scope" && item.kind === "my_work")) {
      byKey.set(item.sourceKey, item);
    }
  }
  const all = [...byKey.values()].sort(
    (a, b) => (a.kind === b.kind ? 0 : a.kind === "my_work" ? -1 : 1) || compareAttention(a, b),
  );
  return {
    preview: all.slice(0, previewLimit),
    total: all.length,
    mine: all.filter((i) => i.kind === "my_work").length,
  };
}
