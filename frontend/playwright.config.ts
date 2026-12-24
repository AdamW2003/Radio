import { mkdirSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { defineConfig } from "@playwright/test";

// To run test files at the same time, start Playwright for each with an E2E_PORT of its own.
const port = Number(process.env.E2E_PORT ?? 8074);
const own = process.env.E2E_PORT ? `-${port}` : "";
const recordings = `out/e2e-recordings${own}`; // git-ignored; the tests delete what they record

// Settings of their own, and orbit data that is new enough for radiokit not to download any.
const home = fileURLToPath(new URL(`../out/e2e-home${own}`, import.meta.url));
const now = new Date().toISOString();
const orbit = [
  "OBJECT_NAME,OBJECT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,RA_OF_ASC_NODE," +
    "ARG_OF_PERICENTER,MEAN_ANOMALY,EPHEMERIS_TYPE,CLASSIFICATION_TYPE,NORAD_CAT_ID," +
    "ELEMENT_SET_NO,REV_AT_EPOCH,BSTAR,MEAN_MOTION_DOT,MEAN_MOTION_DDOT",
  `ISS (ZARYA),1998-067A,${now.slice(0, -1)},15.49966089,.0006743,51.6328,82.4039,` +
    "159.3593,200.7669,0,U,25544,999,60112,.84233E-4,.4349E-4,0",
].join("\r\n");
mkdirSync(`${home}/cache/radiokit`, { recursive: true });
writeFileSync(
  `${home}/cache/radiokit/iss-orbit.json`,
  JSON.stringify({ text: orbit, fetched: now, attempted: now, problem: null, refused: false }),
);

export default defineConfig({
  testDir: "e2e",
  outputDir: `../out/playwright${own}`,
  workers: 1, // the tests share one radio
  forbidOnly: !!process.env.CI,
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    viewport: { width: 1280, height: 720 },
    launchOptions: { args: ["--enable-unsafe-swiftshader"] }, // WebGL without a GPU
  },
  webServer: {
    command: `uv run radio ui --simulate --no-open --port ${port} --recordings ${recordings}`,
    cwd: "..",
    env: { XDG_CONFIG_HOME: `${home}/config`, XDG_CACHE_HOME: `${home}/cache` },
    url: `http://127.0.0.1:${port}/`,
    stdout: "pipe",
  },
});
