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
const head =
  "OBJECT_NAME,OBJECT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,RA_OF_ASC_NODE," +
  "ARG_OF_PERICENTER,MEAN_ANOMALY,EPHEMERIS_TYPE,CLASSIFICATION_TYPE,NORAD_CAT_ID," +
  "ELEMENT_SET_NO,REV_AT_EPOCH,BSTAR,MEAN_MOTION_DOT,MEAN_MOTION_DDOT";
const epoch = now.slice(0, -1);
const orbits = {
  iss:
    `ISS (ZARYA),1998-067A,${epoch},15.49966089,.0006743,51.6328,82.4039,` +
    "159.3593,200.7669,0,U,25544,999,60112,.84233E-4,.4349E-4,0",
  "meteor-m2-3":
    `METEOR-M2 3,2023-091A,${epoch},14.24059011,.000358,98.5839,49.6075,` +
    "352.4995,7.6130,0,U,57166,999,18164,.19342E-4,.1E-7,0",
  "meteor-m2-4":
    `METEOR-M2 4,2024-039A,${epoch},14.22446726,.00069363,98.7301,314.3654,` +
    "352.2989,7.8081,0,U,59051,999,14613,.5305294E-5,-.32E-6,0",
};
mkdirSync(`${home}/cache/radiokit`, { recursive: true });
for (const [id, line] of Object.entries(orbits)) {
  writeFileSync(
    `${home}/cache/radiokit/${id}-orbit.json`,
    JSON.stringify({ text: `${head}\r\n${line}`, fetched: now, attempted: now, problem: null, refused: false }),
  );
}

export default defineConfig({
  testDir: "e2e",
  outputDir: `../out/playwright${own}`,
  workers: 1, // the tests share one radio
  // GitHub's machines take several times as long, above all to start other programs.
  timeout: process.env.CI ? 120_000 : 30_000,
  expect: { timeout: process.env.CI ? 25_000 : 5_000 },
  forbidOnly: !!process.env.CI,
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    viewport: { width: 1280, height: 720 },
    launchOptions: { args: ["--enable-unsafe-swiftshader"] }, // WebGL without a GPU
  },
  webServer: {
    // (Any dongle that is plugged in stays hidden.)
    command: `uv run python scripts/radio_without_dongle.py ui --simulate --no-open --port ${port} --recordings ${recordings}`,
    cwd: "..",
    env: {
      XDG_CONFIG_HOME: `${home}/config`,
      XDG_CACHE_HOME: `${home}/cache`,
      XDG_DATA_HOME: `${home}/data`,
      PATH: `${home}/bin:${process.env.PATH}`, // where weather.spec.ts puts its SatDump
    },
    url: `http://127.0.0.1:${port}/`,
    stdout: "pipe",
  },
});
