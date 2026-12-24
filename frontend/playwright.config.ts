import { defineConfig } from "@playwright/test";

const port = 8074;

export default defineConfig({
  testDir: "e2e",
  outputDir: "../out/playwright",
  workers: 1, // the tests share one radio
  forbidOnly: !!process.env.CI,
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    viewport: { width: 1280, height: 720 },
    launchOptions: { args: ["--enable-unsafe-swiftshader"] }, // WebGL without a GPU
  },
  webServer: {
    command: `uv run radio ui --simulate --no-open --port ${port}`,
    cwd: "..",
    url: `http://127.0.0.1:${port}/`,
    stdout: "pipe",
  },
});
