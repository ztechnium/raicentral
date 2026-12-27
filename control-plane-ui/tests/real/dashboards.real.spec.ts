import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";

/**
 * Role home dashboards with REAL authenticated accounts against a real backend and
 * database schema seeded with synthetic data (scripts/e2e/seed_role_dashboards.py).
 * Nothing is mocked: every sign-in goes through the login form and every widget reads
 * the live projection endpoints.
 */
const creds = JSON.parse(readFileSync(process.env.REAL_CREDS ?? "creds.json", "utf-8")) as {
  accounts: Record<string, { email: string; password: string; role: string }>;
};

type Case = {
  key: string;
  heading: string;
  visible: (string | RegExp)[];
  absent?: (string | RegExp)[];
  /** API paths that must not be requested by this profile's overview. */
  forbidden?: RegExp[];
};

const CASES: Case[] = [
  {
    key: "org-admin",
    heading: "AI Governance Overview",
    visible: ["AI Systems"],
  },
  {
    key: "rai-officer",
    heading: "Responsible AI operations",
    visible: ["Open critical + high findings"],
  },
  {
    key: "financial",
    heading: "AI economics",
    // The seed has spend in USD and EUR: shown one currency at a time, never combined.
    visible: ["Known measured spend", "Cost coverage", "Currencies are never combined"],
    absent: ["Mixed currencies", "Unavailable"],
    forbidden: [/\/v1\/incidents/, /\/v1\/risk\//, /\/v1\/governance-/, /\/v1\/reports\//],
  },
  {
    key: "security",
    heading: "AI security posture",
    visible: ["Open security incidents", "75%", "3 of 4 observed AI connections"],
    absent: ["Prompt injection attempt", "Credential exposure"],
    forbidden: [/\/v1\/incidents/, /\/v1\/risk\//, /\/v1\/finops/],
  },
  {
    key: "compliance",
    heading: "Compliance readiness",
    visible: [
      "Applicable control satisfaction",
      "60.0%",
      "Valid assurance coverage",
      "2 of 3 satisfied controls cite at least one evidence reference",
    ],
    absent: ["Unavailable"],
    forbidden: [/\/v1\/incidents/, /\/v1\/finops/],
  },
  {
    key: "business-owner",
    heading: "My business AI operations",
    visible: ["Claims triage", "Support copilot"],
    absent: ["Fraud scoring", "Contract reviewer", /Bulk system/],
    forbidden: [/\/v1\/finops/, /\/v1\/portfolio/],
  },
  {
    key: "ai-owner",
    heading: "My AI systems",
    visible: ["Claims triage"],
    absent: ["Support copilot", "Fraud scoring", "Contract reviewer"],
    forbidden: [/\/v1\/finops/, /\/v1\/portfolio/],
  },
];

async function signIn(page: Page, key: string) {
  const a = creds.accounts[key];
  await page.goto("/");
  await page.waitForLoadState("networkidle"); // let the form hydrate before submitting
  await page.getByLabel("Email").fill(a.email);
  await page.getByLabel("Password", { exact: true }).fill(a.password);
  const login = page.waitForResponse((r) => r.url().includes("/v1/auth/login"));
  await page.getByRole("button", { name: "Sign In" }).click();
  expect((await login).status()).toBe(200);
  await page.waitForURL((u) => u.pathname !== "/", { timeout: 30_000 });
  // Stay on the page the sign-in navigated to: the shell is still loading the session.
  await page.waitForURL(/\/dashboard/, { timeout: 30_000 });
}

for (const c of CASES) {
  test(`${c.key}: own dashboard, scoped data, no denied calls, accessible`, async ({ page }) => {
    const calls: { path: string; status: number }[] = [];
    page.on("response", (r) => {
      const u = new URL(r.url());
      if (u.port === "8002") calls.push({ path: u.pathname, status: r.status() });
    });
    await signIn(page, c.key);
    await expect(page.getByRole("heading", { level: 1, name: c.heading })).toBeVisible({
      timeout: 30_000,
    });
    await page.waitForLoadState("networkidle");

    for (const text of c.visible) {
      await expect(page.getByText(text, { exact: false }).first()).toBeVisible();
    }
    const body = (await page.locator("main").innerText()).toString();
    for (const text of c.absent ?? []) {
      if (typeof text === "string") expect(body, `must not show ${text}`).not.toContain(text);
      else expect(body).not.toMatch(text);
    }
    // A role's overview must not trip its own authorization.
    // (The app shell makes its own navigation calls; those are reported, not asserted.)
    const denied = calls.filter(
      (r) => (r.status === 401 || r.status === 403) && r.path.startsWith("/v1/dashboard"),
    );
    expect(denied, `denied dashboard calls: ${JSON.stringify(denied)}`).toEqual([]);
    const shellDenied = calls.filter(
      (r) => r.status === 403 && !r.path.startsWith("/v1/dashboard"),
    );
    console.log(
      `${c.key} shell 403s: ${[...new Set(shellDenied.map((r) => r.path))].join(", ") || "none"}`,
    );
    for (const pattern of c.forbidden ?? []) {
      expect(calls.filter((r) => pattern.test(r.path))).toEqual([]);
    }
    const failed = calls.filter((r) => r.status >= 500);
    expect(failed, `server errors: ${JSON.stringify(failed)}`).toEqual([]);

    const axe = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    const blocking = axe.violations.filter(
      (v) => v.impact === "critical" || v.impact === "serious",
    );
    expect(
      blocking.map((v) => `${v.id}: ${v.nodes.length} nodes (${v.nodes[0]?.target.join(" ")})`),
    ).toEqual([]);

    await page.screenshot({
      path: `../docs/screenshots/role-dashboards/${c.key}.png`,
      fullPage: true,
    });
  });
}

test("business owner without assignments sees an empty state, never org-wide data", async ({
  page,
}) => {
  await signIn(page, "business-owner-none");
  await expect(
    page.getByRole("heading", { level: 1, name: "My business AI operations" }),
  ).toBeVisible({ timeout: 30_000 });
  await page.waitForLoadState("networkidle");
  const body = await page.locator("main").innerText();
  for (const name of ["Claims triage", "Fraud scoring", "Support copilot", "Bulk system"]) {
    expect(body).not.toContain(name);
  }
  await page.screenshot({
    path: "../docs/screenshots/role-dashboards/business-owner-none.png",
    fullPage: true,
  });
});

test("a signed-in business owner is refused organization-wide APIs by the real backend", async ({
  page,
}) => {
  await signIn(page, "business-owner");
  const token = await page.evaluate(() => window.localStorage.getItem("rai.cp.adminAuthToken"));
  expect(token).toBeTruthy();
  const api = "http://127.0.0.1:8002";
  const headers = { Authorization: `Bearer ${token}` };
  for (const path of ["/v1/finops/summary", "/v1/portfolio/ai-systems", "/v1/evidence-packages"]) {
    const r = await page.request.get(`${api}${path}`, { headers });
    expect(r.status(), path).toBe(403);
  }
  const r = await page.request.get(`${api}/v1/ai-systems`, { headers });
  const names = ((await r.json()) as { name: string }[]).map((s) => s.name).sort();
  expect(names).toEqual(["Claims triage", "Support copilot"]);
});

test("100+ assigned AI systems: one aggregate call, bounded latency, all systems listed", async ({
  page,
}) => {
  const api = "http://127.0.0.1:8002";
  const calls: string[] = [];
  page.on("request", (r) => {
    const u = new URL(r.url());
    if (u.port === "8002") calls.push(u.pathname);
  });
  const started = Date.now();
  await signIn(page, "bulk-owner");
  await expect(
    page.getByRole("heading", { level: 1, name: "My business AI operations" }),
  ).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("link", { name: "Bulk system 000" })).toBeVisible();
  await page.waitForLoadState("networkidle");
  const renderMs = Date.now() - started;

  // The dashboard never fans out per system.
  const perSystem = calls.filter((p) =>
    /\/v1\/(reports\/ai-systems|ai-systems\/[0-9a-f-]{36})/.test(p),
  );
  expect(perSystem).toEqual([]);
  expect(calls.filter((p) => p === "/v1/dashboard/business/summary")).toHaveLength(1);

  const token = await page.evaluate(() => window.localStorage.getItem("rai.cp.adminAuthToken"));
  const headers = { Authorization: `Bearer ${token}` };
  const samples: number[] = [];
  let systemCount = 0;
  for (let i = 0; i < 7; i++) {
    const t = Date.now();
    const r = await page.request.get(`${api}/v1/dashboard/business/summary?period=30d`, {
      headers,
    });
    samples.push(Date.now() - t);
    expect(r.status()).toBe(200);
    systemCount = ((await r.json()) as { systems: unknown[] }).systems.length;
  }
  samples.sort((a, b) => a - b);
  const p95 = samples[Math.ceil(samples.length * 0.95) - 1];
  console.log(
    `perf: systems=${systemCount} api_ms=${JSON.stringify(samples)} p95=${p95} ` +
      `ui_signin_to_rendered_ms=${renderMs} dashboard_requests=${calls.length}`,
  );
  expect(systemCount).toBeGreaterThanOrEqual(120);
  expect(p95).toBeLessThan(2000);
  const rows = await page.locator("main table tbody tr").count();
  expect(rows).toBeGreaterThanOrEqual(120);
  await page.screenshot({
    path: "../docs/screenshots/role-dashboards/business-owner-120-systems.png",
  });
});

/**
 * Chart/KPI parity: the Organization Admin and RAI Officer dashboards must agree with the
 * existing Reports workspace and with the report APIs they are built from, for the same
 * live data. Seed: 1 critical + 3 high open runtime findings.
 */
for (const key of ["org-admin", "rai-officer"] as const) {
  test(`${key}: risk figures match the Reports workspace and report APIs`, async ({ page }) => {
    const api = "http://127.0.0.1:8002";
    await signIn(page, key);
    const heading = key === "org-admin" ? "AI Governance Overview" : "Responsible AI operations";
    await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible({
      timeout: 30_000,
    });
    await page.waitForLoadState("networkidle");

    const token = await page.evaluate(() => window.localStorage.getItem("rai.cp.adminAuthToken"));
    const headers = { Authorization: `Bearer ${token}` };
    const risk = (await (await page.request.get(`${api}/v1/reports/risk`, { headers })).json()) as {
      critical_findings: number;
      high_findings: number;
    };
    const summary = (await (
      await page.request.get(`${api}/v1/reports/summary`, { headers })
    ).json()) as {
      open_critical_findings: { value: number };
      open_high_findings: { value: number };
    };
    // The two report endpoints agree with each other and with the seed.
    expect(risk.critical_findings).toBe(summary.open_critical_findings.value);
    expect(risk.high_findings).toBe(summary.open_high_findings.value);
    expect([risk.critical_findings, risk.high_findings]).toEqual([1, 3]);

    // The dashboard shows exactly those figures.
    const main = page.locator("main");
    await expect(main).toContainText(
      `${risk.critical_findings} critical · ${risk.high_findings} high`,
    );
    await expect(main).toContainText(String(risk.critical_findings + risk.high_findings));

    // And the Reports workspace (risk view) shows the same breakdown.
    await page.goto("/reports?view=risk");
    await expect(page.locator("main")).toContainText(
      `${risk.critical_findings} critical · ${risk.high_findings} high`,
      { timeout: 30_000 },
    );
  });
}
