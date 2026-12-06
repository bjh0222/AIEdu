import { defineConfig } from "@playwright/test";

const port = 1420;
const browserExecutable = process.env.AIEDU_BROWSER_EXECUTABLE;

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    headless: true,
    ...(browserExecutable
      ? { launchOptions: { executablePath: browserExecutable } }
      : { channel: "msedge" }),
  },
  webServer: {
    command: "pnpm dev",
    url: `http://127.0.0.1:${port}`,
    reuseExistingServer: true,
    timeout: 120_000,
  },
  projects: [
    { name: "phone", use: { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true } },
    { name: "phone-landscape", use: { viewport: { width: 844, height: 390 }, hasTouch: true, isMobile: true } },
    { name: "tablet-portrait", use: { viewport: { width: 768, height: 1024 } } },
    { name: "tablet-landscape", use: { viewport: { width: 1024, height: 768 } } },
  ],
});
