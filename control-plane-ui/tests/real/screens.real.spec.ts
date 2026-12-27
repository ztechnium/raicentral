import { test, type Page } from "@playwright/test";
import { mkdirSync, readFileSync } from "node:fs";

/**
 * Screenshots of each role dashboard from real authenticated sessions, in desktop/tablet/mobile
 * and light/dark. Set SHOT_ROLES=org-admin,financial to limit; SHOT_OUT to change the folder.
 */
const creds = JSON.parse(readFileSync(process.env.REAL_CREDS ?? "creds.json", "utf-8")) as {
  accounts: Record<string, { email: string; password: string }>;
};
const roles = (process.env.SHOT_ROLES ?? "org-admin,financial").split(",");
const out = process.env.SHOT_OUT ?? "docs/screenshots/role-dashboards-v2";
const sizes = [
  { name: "desktop", width: 1440, height: 2000 },
  { name: "tablet", width: 820, height: 1100 },
  { name: "mobile", width: 390, height: 844 },
];

async function login(page: Page, key: string) {
  const a = creds.accounts[key];
  await page.goto("/");
  await page.waitForLoadState("networkidle");
  await page.getByLabel("Email").fill(a.email);
  await page.getByLabel("Password", { exact: true }).fill(a.password);
  const res = page.waitForResponse((r) => r.url().includes("/v1/auth/login"));
  await page.getByRole("button", { name: "Sign In" }).click();
  await res;
  await page.waitForURL(/\/dashboard/, { timeout: 30_000 });
}

for (const role of roles) {
  test(`screens ${role}`, async ({ page }) => {
    mkdirSync(out, { recursive: true });
    await login(page, role);
    // Wait for every widget to settle (dev servers compile lazily).
    await page.waitForLoadState("networkidle");
    await page.waitForSelector('[aria-label="Key metrics"]', { timeout: 45_000 }).catch(() => {});
    await page
      .waitForFunction(() => !/Loading|Checking setup|…/.test(document.body.innerText), undefined, {
        timeout: 45_000,
      })
      .catch(() => {});
    for (const theme of ["light", "dark"]) {
      for (const s of sizes) {
        await page.setViewportSize({ width: s.width, height: s.height });
        await page.evaluate((t) => {
          document
            .querySelectorAll(".console")
            .forEach((el) => el.classList.toggle("console-dark", t === "dark"));
        }, theme);
        await page.waitForLoadState("networkidle");
        await page.waitForTimeout(800);
        await page.screenshot({
          path: `${out}/${role}-${s.name}-${theme}.png`,
          fullPage: s.name !== "desktop",
        });
      }
    }
  });
}
