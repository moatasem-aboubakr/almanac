import path from "node:path";

import { defineConfig, devices } from "@playwright/test";

import { OUTBOX, REPO_ROOT } from "./e2e/support/paths";

/*
 * End-to-end tests against a real stack: scripts/e2e_server.py starts a throwaway PostgreSQL, migrates it and
 * serves the API, a worker and the built web app on port 8771. Mail goes to a JSON file (E2E_OUTBOX) that
 * the tests read; see e2e/support/mail.ts.
 *
 *   npx playwright test                       build the web app, start the stack, run every journey
 *   E2E_SKIP_BUILD=1 npx playwright test      reuse frontend/dist
 *   E2E_SCREENSHOTS=1 npx playwright test     also refresh docs/screenshots/
 *   E2E_PYTHON="python" npx playwright test   run the server with this interpreter instead of uv
 */

const PORT = 8771;
const BASE_URL = `http://127.0.0.1:${PORT}`;
const CI = Boolean(process.env.CI);

const python = process.env.E2E_PYTHON ?? "uv run --locked --directory ../backend python";
const build = process.env.E2E_SKIP_BUILD ? "" : "npx vite build --logLevel warn && ";

export default defineConfig({
  testDir: "./e2e",
  outputDir: "./test-results",
  // The suite shares one stack and one organization; a single worker keeps it light and predictable.
  workers: 1,
  fullyParallel: false,
  forbidOnly: CI,
  retries: CI ? 1 : 0,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: CI ? [["list"], ["html", { open: "never" }]] : [["list"]],
  use: {
    baseURL: BASE_URL,
    ...devices["Desktop Chrome"],
    viewport: { width: 1440, height: 900 },
    locale: "en-GB",
    timezoneId: "Europe/London",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "unit", testMatch: /support\/.*\.spec\.ts/ },
    // Journey 1 builds the organization (demo data, a finished forecast) that later journeys reuse.
    { name: "onboarding", testMatch: /onboarding\.spec\.ts/ },
    { name: "two-factor", testMatch: /two-factor\.spec\.ts/ },
    {
      name: "signed-in",
      testMatch: /(team|accessibility|responsive)\.spec\.ts/,
      dependencies: ["onboarding"],
    },
  ],
  webServer: {
    command: `${build}${python} ${path.join(REPO_ROOT, "scripts", "e2e_server.py")}`,
    url: `${BASE_URL}/readyz`,
    timeout: 180_000,
    // Never reuse a server started elsewhere: its mail would go to another outbox file.
    reuseExistingServer: false,
    stdout: "pipe",
    stderr: "pipe",
    gracefulShutdown: { signal: "SIGTERM", timeout: 20_000 },
    env: {
      ALMANAC_ENVIRONMENT: "test",
      E2E_PORT: String(PORT),
      E2E_OUTBOX: OUTBOX,
    },
  },
});
