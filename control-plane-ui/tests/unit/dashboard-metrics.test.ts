import { describe, expect, it } from "vitest";
import { currencyOf, measuredSpend } from "@/lib/dashboard/metrics";

describe("measuredSpend (TEST-09)", () => {
  it("uses actual_cost alone: billed=10, metered=5 -> 15, never 30", () => {
    expect(measuredSpend({ billed_cost: 10, metered_cost: 5, actual_cost: 15 })).toBe(15);
  });
  it("sums parts only when actual_cost is absent", () => {
    expect(measuredSpend({ billed_cost: 10, metered_cost: 5 })).toBe(15);
    expect(measuredSpend({ billed_cost: 10 })).toBe(10);
  });
  it("keeps a genuine zero and treats unknown as null", () => {
    expect(measuredSpend({ actual_cost: 0 })).toBe(0);
    expect(measuredSpend({})).toBeNull();
    expect(measuredSpend(null)).toBeNull();
  });
  it("estimated spend is not part of measured spend", () => {
    expect(measuredSpend({ actual_cost: 15, ...({ estimated_cost: 3 } as object) })).toBe(15);
  });
});

describe("currencyOf", () => {
  it("never defaults to USD", () => {
    expect(currencyOf({ currency: null })).toBeNull();
    expect(currencyOf({ currency: "MIXED" })).toBeNull();
    expect(currencyOf(undefined)).toBeNull();
    expect(currencyOf({ currency: "EUR" })).toBe("EUR");
  });
});
