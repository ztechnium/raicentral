/**
 * Typed display adapters for dashboard metrics. They never recompute business
 * metrics; they only choose the right canonical field and label it honestly.
 */

type SpendTotals = {
  billed_cost?: number | null;
  metered_cost?: number | null;
  actual_cost?: number | null;
};

/**
 * Known measured spend. The backend's `actual_cost` is already billed + metered,
 * so it is used on its own when present. The parts are summed only when
 * `actual_cost` is absent, and never together with it (that double counts).
 * Returns null when no measured state reported an amount: unknown is not zero.
 */
export function measuredSpend(totals?: SpendTotals | null): number | null {
  if (!totals) return null;
  if (typeof totals.actual_cost === "number") return totals.actual_cost;
  const parts = [totals.billed_cost, totals.metered_cost].filter(
    (v): v is number => typeof v === "number",
  );
  return parts.length ? parts.reduce((a, b) => a + b, 0) : null;
}

/**
 * Currency to show for an amount. Unknown or MIXED currencies are never
 * defaulted to USD; callers render `formatAmount`, which says "Mixed currencies"
 * or "Unavailable".
 */
export function currencyOf(totals?: { currency?: string | null } | null): string | null {
  const value = totals?.currency;
  return value && value !== "MIXED" ? value : null;
}
