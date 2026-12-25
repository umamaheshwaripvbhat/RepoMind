import { existsSync } from "node:fs";
import { defineConfig, devices } from "@playwright/test";

const MACOS_CHROME_PATH =
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";

const executablePath =
  process.env.PLAYWRIGHT_CHROME_PATH ||
  (process.platform === "darwin" && existsSync(MACOS_CHROME_PATH)
    ? MACOS_CHROME_PATH
    : undefined);

const PORT = Number(process.env.PLAYWRIGHT_PORT || 3100);
const BASE_URL = `http://127.0.0.1:${PORT}`;

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  retries: 0,
  workers: 1,
  timeout: 45_000,
  expect: {
    timeout: 10_000,
  },
  reporter: [["list"]],
  use: {
    baseURL: BASE_URL,
    trace: "retain-on-failure",
    viewport: { width: 1440, height: 900 },
    launchOptions: executablePath ? { executablePath } : undefined,
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
      },
    },
  ],
  webServer: {
    // Note: NEXT_PUBLIC_API_URL is inlined at `next build` time (not runtime).
    // e2e/repomind.spec.ts intercepts `**/api/v1/**` consistently for both relative
    // standalone production builds (NEXT_PUBLIC_API_URL="") and localhost builds.
    command: existsSync(".next/standalone/server.js")
      ? `mkdir -p .next/standalone/.next && cp -R .next/static .next/standalone/.next/ && HOSTNAME=127.0.0.1 PORT=${PORT} node .next/standalone/server.js`
      : `npx next start -H 127.0.0.1 -p ${PORT}`,
    url: BASE_URL,
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
  },
});
