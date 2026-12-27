import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";

/**
 * Rollback rehearsal (run only against a backend started with ROLE_DASHBOARDS_ENABLED=false):
 *   REAL_FLAG_OFF=1 pnpm exec playwright test -c playwright.real.config.ts rollback
 * Presentation reverts to the pre-feature behaviour; authorization is unchanged.
 */
test.skip(!process.env.REAL_FLAG_OFF, "needs a backend with the feature flag off");

const creds = JSON.parse(readFileSync(process.env.REAL_CREDS ?? "creds.json", "utf-8")) as {
  accounts: Record<string, { email: string; password: string }>;
};

async function signIn(page: Page, key: string) {
  await page.goto("/");
  await page.waitForLoadState("networkidle");
  await page.getByLabel("Email").fill(creds.accounts[key].email);
  await page.getByLabel("Password", { exact: true }).fill(creds.accounts[key].password);
  await page.getByRole("button", { name: "Sign In" }).click();
  await page.waitForURL(/\/dashboard/, { timeout: 30_000 });
}

test("flag off: administrators keep the pre-existing overview", async ({ page }) => {
  await signIn(page, "org-admin");
  await expect(page.getByRole("heading", { level: 1, name: "AI Governance Overview" })).toBeVisible(
    {
      timeout: 30_000,
    },
  );
  await page.screenshot({
    path: "../docs/screenshots/role-dashboards/rollback-org-admin.png",
    fullPage: true,
  });
});

for (const key of ["financial", "business-owner", "security", "compliance"]) {
  test(`flag off: ${key} gets the permission-based welcome and no projection calls`, async ({
    page,
  }) => {
    const projections: string[] = [];
    page.on("request", (r) => {
      const u = new URL(r.url());
      if (u.port === "8002" && u.pathname.startsWith("/v1/dashboard")) projections.push(u.pathname);
    });
    await signIn(page, key);
    await expect(page.getByRole("heading", { level: 1, name: "Welcome" })).toBeVisible({
      timeout: 30_000,
    });
    await page.waitForLoadState("networkidle");
    expect(projections).toEqual([]);
    if (key === "financial") {
      await page.screenshot({
        path: "../docs/screenshots/role-dashboards/rollback-financial.png",
        fullPage: true,
      });
    }
  });
}

test("flag off: the projection endpoints are gone but authorization is unchanged", async ({
  page,
}) => {
  await signIn(page, "financial");
  const token = await page.evaluate(() => window.localStorage.getItem("rai.cp.adminAuthToken"));
  const headers = { Authorization: `Bearer ${token}` };
  const api = "http://127.0.0.1:8002";
  expect(
    (await page.request.get(`${api}/v1/dashboard/security/summary`, { headers })).status(),
  ).toBe(404);
  expect((await page.request.get(`${api}/v1/incidents`, { headers })).status()).toBe(403);
  expect((await page.request.get(`${api}/v1/finops/summary`, { headers })).status()).not.toBe(403);
});
