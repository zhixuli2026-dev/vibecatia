import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000,
  expect: { timeout: 12_000 },
  workers: 1,
  reporter: "list",
  use: {
    baseURL: process.env.VIBE_TEST_URL,
    viewport: { width: 1440, height: 900 },
    browserName: "chromium",
  },
  projects: [
    { name: "chromium", use: { browserName: "chromium", launchOptions: {
      args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
    } } },
    { name: "firefox", use: { browserName: "firefox", launchOptions: {
      firefoxUserPrefs: { "webgl.force-enabled": true, "webgl.disabled": false },
    } } },
  ],
});
