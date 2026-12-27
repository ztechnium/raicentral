import { expect, test, type Page } from "@playwright/test";

/**
 * Role home dashboards against mocked API responses (no backend). Each profile is loaded
 * as its own authenticated role, checks distinct content, and records every API path the
 * page requests so a profile cannot quietly call data it is not meant to use. Real
 * authorization (deny-by-default routes, assigned-system scope, cross-tenant) is proven
 * by the backend HTTP tests in tests/authorization/test_profile_scope_http.py.
 * Screenshots land in test-results/dashboards.
 */

type Profile = {
  role: string;
  permissions: string[];
  heading: string;
  expectText: string[];
  /** Paths this profile must never request. */
  forbidden: RegExp[];
  mocks: Record<string, unknown>;
};

const asOf = "2026-12-20T00:00:00Z";
const ready = (data: unknown) => ({ state: "ready", data, asOf, source: "e2e" });
const tally = (applicable: number, sat: number) => ({
  applicable,
  satisfaction_rate: applicable ? sat / applicable : null,
  counts: { satisfied: sat },
  gaps: applicable - sat,
});

const finopsTotals = {
  total_cost: 18,
  billed_cost: 10,
  metered_cost: 5,
  actual_cost: 15,
  estimated_cost: 3,
  unavailable_cost_count: 1,
  span_counts: { total: 5, billed: 1, metered: 1, estimated: 1, unavailable: 1 },
  cost_complete: false,
  currency: "USD",
  currencies: ["USD"],
  by_currency: null,
  cost_state: "MIXED",
  total_tokens: 100,
  trajectories: 4,
  known_cost_trajectories: 3,
  avg_cost_per_trajectory: 5,
};

const PROFILES: Profile[] = [
  {
    role: "FINANCIAL_OFFICER",
    permissions: ["finops:read", "finops:export"],
    heading: "AI economics",
    expectText: ["Known expenditure", "$15.00", "Budget exceptions", "Cost coverage"],
    forbidden: [/\/v1\/reports\//, /\/v1\/incidents/, /\/v1\/risk\//, /\/v1\/governance-/],
    mocks: {
      "/v1/finops/dashboard": {
        period: { start: asOf, end: asOf },
        previous_period: { start: asOf, end: asOf },
        totals: finopsTotals,
        previous_totals: {},
        comparison: {},
        coverage: { span_count: 5, cost_coverage_pct: 80 },
        budget_pressure: {},
      },
      "/v1/finops/timeseries": { points: [] },
      "/v1/finops/breakdown": { items: [], total: 0 },
      "/v1/finops/budgets": {
        as_of: asOf,
        items: [],
        summary: {
          total: 2,
          exceeded: 1,
          warning: 1,
          healthy: 0,
          unavailable: 0,
          no_active_window: 0,
        },
      },
    },
  },
  {
    role: "INFORMATION_SECURITY_OFFICER",
    permissions: ["security:read"],
    heading: "AI security posture",
    expectText: ["Open security incidents", "no verified security category mapping"],
    forbidden: [/\/v1\/incidents/, /\/v1\/risk\//, /\/v1\/reports\//, /\/v1\/finops/],
    mocks: {
      "/v1/dashboard/security/summary": {
        widgets: {
          incidents: ready({
            open_total: 2,
            open_critical_high: 1,
            by_category: { SECURITY: 2 },
            by_severity: { CRITICAL: 1, LOW: 1 },
            top_systems: [],
            categories_counted: [],
          }),
          findings: {
            state: "unavailable",
            reason: "Risk findings have no verified security category mapping",
          },
          identity: ready({ credentials_by_status: { ACTIVE: 3 }, active_past_expiry: 0 }),
          gateway_traffic: { state: "unavailable", reason: "collector not available" },
        },
      },
    },
  },
  {
    role: "COMPLIANCE_OFFICER",
    permissions: ["compliance:read", "control:read", "governance_review:read"],
    heading: "Compliance readiness",
    expectText: ["Applicable control satisfaction", "25.0%", "not a certification"],
    forbidden: [/\/v1\/incidents/, /\/v1\/finops/, /\/v1\/risk\//],
    mocks: {
      "/v1/dashboard/compliance/summary": {
        asOf,
        widgets: {
          controls: ready({
            grain: "g",
            overall: tally(4, 1),
            by_framework: { "NIST AI RMF": tally(2, 1) },
            records_without_framework_mapping: 0,
            note: "n",
          }),
          governance_work: ready({
            horizon_days: 14,
            reviews: { open: 3, overdue: 1, due_within_horizon: 1, open_without_due_date: 0 },
            exceptions: { approved_expiring_within_horizon: 0, approved_past_valid_until: 0 },
          }),
          assurance: { state: "unavailable", reason: "needs a scoped projection" },
          evidence: { state: "unavailable", reason: "linkage not modelled" },
        },
      },
    },
  },
  {
    role: "BUSINESS_OWNER",
    permissions: ["dashboard:business:read", "registry:read", "approvals:read"],
    heading: "My business AI operations",
    expectText: [
      "Scope: AI systems assigned to your business-owner",
      "My pending approvals",
      "Orders Bot",
    ],
    forbidden: [
      /\/v1\/finops/,
      /\/v1\/portfolio/,
      /\/v1\/reports\/snapshots/,
      /\/v1\/ai-systems\//,
    ],
    mocks: {
      "/v1/dashboard/business/summary": {
        profile: "business_owner",
        scope: { mode: "assigned", periodStart: asOf, periodEnd: asOf, systemCount: 1 },
        widgets: {
          systems: ready({ total: 1, by_status: { ACTIVE: 1 } }),
          executions: ready({ trajectories_started: 12 }),
          findings: ready({ open_total: 2, open_critical_high: 1, by_severity: {} }),
          incidents: ready({ open_total: 0, by_severity: {} }),
          cost: ready({
            by_currency: [
              { currency: "USD", measured: 15, estimated: 3, spans: 4, unpriced_spans: 0 },
            ],
          }),
        },
        systems: [
          {
            ai_system_id: "s1",
            name: "Orders Bot",
            status: "ACTIVE",
            executions: 12,
            open_incidents: 0,
            open_critical_high_findings: 1,
            open_findings: 2,
            cost: [],
          },
        ],
      },
      "/v1/approval-requests": [],
    },
  },
  {
    role: "AI_SYSTEM_OWNER",
    permissions: ["dashboard:owner:read", "registry:read", "approvals:read"],
    heading: "My AI systems",
    expectText: ["Scope: AI systems assigned to your AI-system-owner", "Open incidents"],
    forbidden: [/\/v1\/finops/, /\/v1\/portfolio/, /\/v1\/reports\/summary/],
    mocks: {
      "/v1/dashboard/owner/summary": {
        profile: "ai_system_owner",
        scope: { mode: "assigned", periodStart: asOf, periodEnd: asOf, systemCount: 0 },
        widgets: { systems: { state: "no_data", reason: "No AI systems are assigned to you." } },
        systems: [],
      },
      "/v1/approval-requests": [],
    },
  },
  {
    role: "RAI_OFFICER",
    permissions: ["reports:read", "risk:read"],
    heading: "Responsible AI operations",
    expectText: ["Open critical + high", "Policy denial · intervention", "Governed actions"],
    forbidden: [/\/v1\/finops/, /\/v1\/dashboard\//],
    mocks: {
      "/v1/reports/risk": {
        critical_findings: 2,
        high_findings: 3,
        new_findings: 4,
        open_findings: 9,
        severity_distribution: { CRITICAL: 2, HIGH: 3, MEDIUM: 4 },
        category_distribution: { privacy: 9 },
        finding_trends: [],
        risk_by_ai_system: [],
        attention: [],
      },
      "/v1/reports/summary": { governed_actions: { value: 42 }, attention: [] },
      "/v1/reports/policies": {
        intervention_rate: 0.1,
        deny_rate: 0.05,
        evaluations: 200,
        effects: { allow: 180, monitor: 0, require_approval: 10, deny: 10, suspend: 0 },
      },
    },
  },
  {
    role: "AUDITOR",
    permissions: ["reports:read"],
    heading: "Welcome",
    expectText: ["Available to you", "Reports"],
    // The fallback renders navigation only: it must not request any data.
    forbidden: [/\/v1\/(reports|finops|risk|incidents|dashboard|portfolio|governance)/],
    mocks: {},
  },
];

async function openAs(page: Page, profile: Profile, requested: string[]) {
  const me = {
    user: { id: "u-" + profile.role, email: "x@example.com", name: "E2E", email_verified: true },
    roles: [profile.role],
    memberships: [{ id: "m1", role: profile.role }],
    welcome_completed: true,
    platform_roles: [],
  };
  await page.addInitScript(() => {
    window.localStorage.setItem("rai.cp.adminAuthToken", "e2e-test-token");
  });
  // Unmocked API calls fail closed.
  await page.route(/\/v1\//, async (route) => {
    requested.push(new URL(route.request().url()).pathname);
    await route.fulfill({
      status: 403,
      contentType: "application/json",
      body: '{"detail":"denied"}',
    });
  });
  await page.route(/\/v1\/auth\/me(\?|$)/, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(me) }),
  );
  await page.route(/\/v1\/auth\/context(\?|$)/, (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ roles: [profile.role], permissions: profile.permissions }),
    }),
  );
  for (const [path, body] of Object.entries(profile.mocks)) {
    await page.route(new RegExp(`${path.replace(/\//g, "\\/")}(\\?|$)`), async (route) => {
      requested.push(new URL(route.request().url()).pathname);
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    });
  }
  await page.goto("/dashboard");
}

for (const profile of PROFILES) {
  test(`${profile.role} gets its own home dashboard`, async ({ page }) => {
    const requested: string[] = [];
    await openAs(page, profile, requested);
    await expect(page.getByRole("heading", { level: 1, name: profile.heading })).toBeVisible();
    for (const text of profile.expectText) {
      await expect(page.getByText(text, { exact: false }).first()).toBeVisible();
    }
    for (const pattern of profile.forbidden) {
      expect(
        requested.filter((p) => pattern.test(p)),
        `forbidden requests for ${profile.role}`,
      ).toEqual([]);
    }
    // No horizontal overflow at desktop width.
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(1);
    await page.screenshot({
      path: `test-results/dashboards/${profile.role.toLowerCase()}.png`,
      fullPage: true,
    });
  });
}

test("business owner dashboard has no horizontal overflow on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const profile = PROFILES.find((p) => p.role === "BUSINESS_OWNER")!;
  await openAs(page, profile, []);
  await expect(page.getByRole("heading", { level: 1, name: profile.heading })).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(1);
});
