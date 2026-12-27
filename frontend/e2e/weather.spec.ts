import { chmodSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { expect, test, type Page } from "@playwright/test";
import type { MeteorState } from "../src/lib/protocol";

// Where playwright.config.ts has the server look for recordings and programs.
const own = process.env.E2E_PORT ? `-${process.env.E2E_PORT}` : "";
const path = (relative: string) => fileURLToPath(new URL(`../../${relative}`, import.meta.url));
const recordings = path(`out/e2e-recordings${own}`);
const bin = path(`out/e2e-home${own}/bin`);
const NAME = "meteor-m2-4_137.9MHz_20261225T085441Z";

const problems: string[] = [];
let state: MeteorState | null = null;

/** The stand-in for SatDump that the Python tests use, too. */
function installSatDump(behavior: object) {
  mkdirSync(bin, { recursive: true });
  const start = `#!${path(".venv/bin/python")}\nimport sys\nsys.path.insert(0, ${JSON.stringify(path("tests"))})\n`;
  writeFileSync(`${bin}/satdump`, `${start}import fake_satdump\nsys.exit(fake_satdump.main())\n`);
  writeFileSync(`${bin}/satdump.json`, JSON.stringify(behavior));
  chmodSync(`${bin}/satdump`, 0o755);
  // Without the low priority that the real one gets: on a busy machine with few processors, drawing
  // the page without a GPU can keep it from getting any time at all. (Called as: nice -n 19 ...)
  writeFileSync(`${bin}/nice`, '#!/bin/sh\nshift 2\nexec "$@"\n');
  chmodSync(`${bin}/nice`, 0o755);
}

/** A recording of a pass, as radiokit makes it. The stand-in doesn't care what is in it. */
function record(snr: number, start = "2026-12-25T08:54:41Z") {
  mkdirSync(recordings, { recursive: true });
  writeFileSync(`${recordings}/${NAME}.sigmf-data`, new Uint8Array(20_000));
  const pass = {
    satellite: "meteor-m2-4", name: "Meteor-M N2-4", catalog_number: 59051, downlink: "lrpt-137.9",
    type: "lrpt", freq: 137.9e6, bandwidth_hz: 150e3, time: start,
  }; // prettier-ignore
  const orbit =
    "OBJECT_NAME,OBJECT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,RA_OF_ASC_NODE,ARG_OF_PERICENTER," +
    "MEAN_ANOMALY,EPHEMERIS_TYPE,CLASSIFICATION_TYPE,NORAD_CAT_ID,ELEMENT_SET_NO,REV_AT_EPOCH,BSTAR," +
    "MEAN_MOTION_DOT,MEAN_MOTION_DDOT\r\nMETEOR-M2 4,2024-039A,2026-12-24T19:24:11.349600,14.22446726," +
    ".00069363,98.7301,314.3654,352.2989,7.8081,0,U,59051,999,14613,.5305294E-5,-.32E-6,0\r\n";
  const meta = {
    global: {
      "core:datatype": "cu8", "core:sample_rate": 1.024e6, "core:version": "1.0.0", "radiokit:pass": pass,
      "radiokit:orbit": orbit, "radiokit:best_snr_db": snr,
    },
    captures: [{ "core:sample_start": 0, "core:frequency": 138.15e6, "core:datetime": start }],
    annotations: [],
  }; // prettier-ignore
  writeFileSync(`${recordings}/${NAME}.sigmf-meta`, JSON.stringify(meta));
}

test.beforeEach(({ page, baseURL }) => {
  problems.length = 0;
  state = null;
  page.on("pageerror", (e) => problems.push(String(e)));
  page.on("console", (m) => {
    if (m.type() === "error") problems.push(m.text());
  });
  page.on("request", (r) => {
    const { protocol, origin } = new URL(r.url());
    if (protocol.startsWith("http") && origin !== baseURL) problems.push(r.url());
  });
  page.on("websocket", (socket) =>
    socket.on("framereceived", ({ payload }) => {
      if (typeof payload !== "string") return;
      const message = JSON.parse(payload) as MeteorState;
      if (message.type === "meteor") state = message;
    }),
  );
});

test.afterEach(() => {
  rmSync(bin, { recursive: true, force: true });
  rmSync(`${recordings}/${NAME}.sigmf-data`, { force: true });
  rmSync(`${recordings}/${NAME}.sigmf-meta`, { force: true });
  rmSync(`${recordings}/meteor`, { recursive: true, force: true });
  expect(problems).toEqual([]);
});

const list = (page: Page) => page.getByRole("dialog", { name: "Recordings" });
const gallery = (page: Page) => page.getByRole("dialog", { name: "Weather images" });
const make = (page: Page) => list(page).getByRole("button", { name: "Make weather images from" });
const job = (page: Page) => list(page).getByTestId("meteor-job");

async function openRecordings(page: Page, snr = 11.3, start?: string) {
  record(snr, start);
  await page.goto("/");
  await expect(page.getByRole("status").first()).toHaveText("Connected");
  await page.getByRole("button", { name: "Recordings" }).click();
}

async function forgetLocation(page: Page) {
  await page.getByRole("button", { name: "Change location" }).click();
  await page.getByRole("button", { name: "Forget it" }).click();
  await expect(page.getByText("Where is your antenna?")).toBeVisible();
}

/** On the Satellites tab: tell where the antenna is, also if a failed test left a location behind. */
async function saveLocation(page: Page) {
  const latitude = page.getByLabel("Latitude");
  await expect(latitude.or(page.getByRole("button", { name: "Change location" }))).toBeVisible();
  if (!(await latitude.isVisible())) await forgetLocation(page);
  await latitude.fill("51.4779");
  await page.getByLabel("Longitude").fill("0.0");
  await page.getByRole("button", { name: "Save location" }).click();
}

test("says how to get SatDump, and finds it once it is there", async ({ page }) => {
  await openRecordings(page);
  test.skip(state!.satdump, "SatDump is installed on this computer");
  await expect(list(page)).toContainText("Meteor-M N2-4, pass at");
  await make(page).click();
  const hint = list(page).getByTestId("satdump-missing");
  await expect(hint).toContainText("Receiving and recording work without it.");
  await expect(hint.getByRole("link")).toHaveAttribute("href", "https://github.com/SatDump/SatDump/releases");
  installSatDump({});
  await make(page).click();
  await expect(job(page)).toContainText("Images found.");
  await expect(hint).toHaveCount(0);
});

test("makes images from a recording, shows and deletes them", async ({ page }) => {
  installSatDump({ version: 2, pause_s: 0.3 });
  await openRecordings(page);
  await make(page).click();
  await expect(job(page)).toContainText("Demodulating, at 72 kbit/s");
  await expect(job(page).getByRole("button", { name: "Stop" })).toBeVisible();
  await expect(make(page)).toBeDisabled();
  await job(page).getByRole("button", { name: "Show images" }).click();
  await expect(list(page)).toBeHidden();
  await expect(gallery(page)).toContainText("Meteor-M N2-4, pass at");
  await expect(gallery(page)).toContainText("137.900 MHz, channels 1, 2, 4, 320 lines, 3% missing");

  const image = gallery(page).getByRole("img");
  const loaded = () => image.evaluate((i: HTMLImageElement) => i.complete && i.naturalWidth);
  await expect(image).toHaveAttribute("alt", /AVHRR 221 False Color/);
  await expect.poll(loaded).toBe(1568);
  await gallery(page).getByRole("combobox").selectOption("Channel 2: near infrared, 0.7–1.1 µm");
  await expect(image).toHaveAttribute("src", /channel-2\.png$/);
  await expect.poll(loaded).toBe(1568);

  await gallery(page).getByRole("button", { name: "Back to all images" }).click();
  await expect(gallery(page).getByTestId("weather")).toHaveCount(1);
  await gallery(page).getByRole("button", { name: `Delete ${NAME}` }).click();
  await page.getByRole("dialog", { name: "Delete these images?" }).getByRole("button", { name: "Delete" }).click();
  await expect(gallery(page)).toContainText("No images yet.");
});

test("lays an image under the coastlines, and measures how well it fits", async ({ page }) => {
  // The satellite comes over Europe, tilted a little without saying so.
  const start = "2026-12-25T02:42:00Z";
  installSatDump({ strips: 300, start: start.replace("Z", "+00:00"), scene: { roll: 0.5, pitch: -2 } });
  await openRecordings(page, 11.3, start);
  await make(page).click();
  await job(page).getByRole("button", { name: "Show images" }).click();
  const showOnMap = gallery(page).getByRole("button", { name: "Show on the map" });
  await showOnMap.click();
  await expect(gallery(page)).toBeHidden();

  // The map is around the location, so that is asked for first.
  await saveLocation(page);
  const image = page.getByTestId("image-layer");
  const controls = page.getByTestId("image-controls");
  await expect(image).toHaveAttribute("data-loaded", /avhrr-221-false-color\.png$/);
  await expect(controls).toContainText("On the map: Meteor-M N2-4");
  const match = controls.getByTestId("match");
  await expect(match).toContainText("Its place is calculated from the orbit.");
  await expect(match).toContainText(/Its coastlines are (2[5-9]|3[0-5]) km from those of the map/);

  await controls.getByLabel("Opacity").fill("0.5");
  await expect(controls.getByLabel("Opacity")).toHaveAttribute("aria-valuetext", "50%");
  await controls.getByLabel("Move it to fit").check();
  await controls.getByRole("combobox").selectOption("Channel 2: near infrared, 0.7–1.1 µm");
  await expect(image).toHaveAttribute("data-loaded", /channel-2\.png$/);
  await expect(match).toContainText("Its coastlines are");
  await controls.getByRole("checkbox", { name: "Visible" }).uncheck();
  await expect(image).toHaveCount(0);
  await controls.getByRole("checkbox", { name: "Visible" }).check();
  await expect(image).toHaveAttribute("data-loaded", /channel-2\.png$/);
  await controls.getByRole("button", { name: "Remove" }).click();
  await expect(image).toHaveCount(0);
  await expect(controls).toHaveCount(0);

  // Deleting images takes them off the map, too.
  await page.getByRole("button", { name: "Gallery (1)" }).click();
  await gallery(page).getByRole("button", { name: /^Show images from/ }).click();
  await showOnMap.click();
  await expect(controls).toBeVisible();
  await page.getByRole("button", { name: "Gallery (1)" }).click();
  await gallery(page).getByRole("button", { name: `Delete ${NAME}` }).click();
  await page.getByRole("dialog", { name: "Delete these images?" }).getByRole("button", { name: "Delete" }).click();
  await expect(gallery(page)).toContainText("No images yet.");
  await gallery(page).getByRole("button", { name: "Close" }).click();
  await expect(controls).toHaveCount(0);
  await forgetLocation(page);
});

test("finding nothing is a normal result, with likely causes", async ({ page }) => {
  installSatDump({ result: "nothing" });
  await openRecordings(page, 3.2);
  await make(page).click();
  await expect(job(page)).toContainText("No image found. That happens often.");
  await expect(job(page).getByRole("listitem").first()).toHaveText(
    "The signal was weak: at best 3 dB above the noise.",
  );
  await expect(job(page)).toContainText("each leg about 52 cm");
  await expect(make(page)).toBeEnabled();
});

test("can be stopped, and the tab shows it too", async ({ page }) => {
  installSatDump({ result: "hang" });
  await openRecordings(page);
  await make(page).click();
  await expect(job(page)).toContainText("Demodulating");
  await list(page).getByRole("button", { name: "Close" }).click();

  await page.getByRole("tab", { name: "Satellites" }).click();
  await saveLocation(page);
  const section = page.getByRole("region", { name: "Weather images" });
  await expect(section).toContainText("Demodulating");
  await section.getByRole("button", { name: "Stop" }).click();
  await expect(section).toContainText("Stopped.");
  await section.getByRole("button", { name: "Gallery (0)" }).click();
  await expect(gallery(page)).toBeVisible();
  await gallery(page).getByRole("button", { name: "Close" }).click();
  await forgetLocation(page);
});
