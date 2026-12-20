import { defineConfig, devices } from "@playwright/test";

/**
 * Real-account suite: a real backend (own Postgres schema, synthetic data) and a UI build
 * pointed at it, started by the caller. No mocked responses.
 *   REAL_UI_URL    default http://127.0.0.1:3002
 *   REAL_CREDS     path to the credentials JSON written by scripts/e2e/seed_role_dashboards.py
 */
export default defineConfig({
  testDir: "./tests/real",
  fullyParallel: false,
  workers: 1,
  reporter: "list",
  timeout: 60_000,
  use: {
    baseURL: process.env.REAL_UI_URL ?? "http://127.0.0.1:3002",
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
