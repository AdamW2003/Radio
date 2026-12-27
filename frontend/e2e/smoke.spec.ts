import { copyFile, mkdir, readFile, stat } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";

/** Fraction of the waterfall's pixels that are neither background nor near-black. */
async function brightPixels(page: Page): Promise<number> {
  const shot = await page.locator("canvas.waterfall").screenshot();
  return page.evaluate(async (base64) => {
    const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
    const image = await createImageBitmap(new Blob([bytes], { type: "image/png" }));
    const canvas = new OffscreenCanvas(image.width, image.height);
    const ctx = canvas.getContext("2d")!;
    ctx.drawImage(image, 0, 0);
    const { data } = ctx.getImageData(0, 0, image.width, image.height);
    let bright = 0;
    for (let i = 0; i < data.length; i += 4) {
      if (data[i]! + data[i + 1]! + data[i + 2]! > 380) bright++;
    }
    return bright / (data.length / 4);
  }, shot.toString("base64"));
}

/** Let the tests hear what goes to the speakers: tap everything connected to the output. */
function tapAudio() {
  const connect = AudioNode.prototype.connect as (this: AudioNode, ...a: unknown[]) => AudioNode;
  AudioNode.prototype.connect = function (this: AudioNode, ...args: unknown[]) {
    if (args[0] instanceof AudioDestinationNode) {
      const tap = new AnalyserNode(this.context, { fftSize: 8192, smoothingTimeConstant: 0 });
      connect.call(this, tap);
      (window as unknown as { tap: AnalyserNode }).tap = tap;
    }
    return connect.apply(this, args);
  } as typeof AudioNode.prototype.connect;
}

/** Strongest audible frequency in Hz, or 0 if it is (nearly) silent. */
const heard = (page: Page): Promise<number> =>
  page.evaluate(() => {
    const { tap } = window as unknown as { tap?: AnalyserNode };
    if (!tap) return 0;
    const db = new Float32Array(tap.frequencyBinCount);
    tap.getFloatFrequencyData(db);
    const k = db.reduce((best, v, i) => (v > db[best]! ? i : best), 0);
    return db[k]! < -60 ? 0 : (k * tap.context.sampleRate) / tap.fftSize;
  });

/** The simulated stations play chords; these are their notes. */
const isStation = (hz: number, notes: number[]) => notes.some((n) => Math.abs(n - hz) < 7);
const S100_1 = [440, 550, 660];
const S99_5 = [392, 493.9];

const frequency = (page: Page) => page.getByLabel("Frequency", { exact: true });

const problems: string[] = [];

test.beforeEach(async ({ page }) => {
  problems.length = 0;
  page.on("pageerror", (e) => problems.push(String(e)));
  page.on("console", (m) => {
    if (m.type() === "error") problems.push(m.text());
  });
  await page.addInitScript(tapAudio);
  await page.goto("/");
  await expect(page.getByRole("status")).toHaveText("Connected");
  if (await page.getByTestId("playback").isVisible()) {
    await page.getByRole("button", { name: /^Back to/ }).click(); // an earlier test failed
  }
  await page.getByLabel("Preset").selectOption("fm_broadcast");
  await expect(frequency(page)).toHaveValue("100.100");
  // The picture follows when the first rows of the new band arrive: 0.25 MHz left of center.
  await expect
    .poll(async () => {
      const panel = (await page.locator("canvas.waterfall").boundingBox())!;
      const channel = await page.getByTestId("channel").boundingBox();
      if (!channel) return NaN;
      return (channel.x + channel.width / 2 - panel.x) / panel.width;
    })
    .toBeCloseTo(0.5 - 0.25 / 2.4, 2);
});

test.afterEach(() => expect(problems).toEqual([]));

/**
 * Sound that stutters all the time has dozens of dropouts within seconds. A few happen when the
 * computer is busy, as on GitHub, and say nothing about radiokit. The buffer's own tests, with a clock
 * of their own, are exact: see jitter.test.ts, also for pausing.
 */
async function expectFewDropouts(page: Page) {
  const shown = page.getByTestId("underruns");
  const dropouts = (await shown.count()) ? Number(await shown.textContent()) : 0;
  expect(dropouts).toBeLessThan(10);
}

test("shows a live waterfall", async ({ page }) => {
  // (Of 30 rows per second, a machine without a GPU may draw only 20.)
  await expect.poll(async () => Number(await page.getByTestId("rows").textContent())).toBeGreaterThan(process.env.CI ? 10 : 27);
  await expect.poll(() => brightPixels(page)).toBeGreaterThan(0.005);
  await expect(page.getByTestId("dropped")).toHaveText("0");
  await expect(page.getByTestId("span")).toHaveText("Showing 2.40 MHz");
});

test("reads out the strongest station where it belongs", async ({ page }) => {
  await page.getByLabel("Center").fill("100.4");
  await page.keyboard.press("Enter");
  await expect(page.getByLabel("Center")).toHaveValue("100.400");
  await expect(frequency(page)).toHaveValue("100.100"); // still in the band
  // The simulated 100.1 MHz station is now 0.3 MHz left of center.
  const box = (await page.locator("canvas.trace").boundingBox())!;
  const x = box.x + box.width * (0.5 - 0.3 / 2.4);
  await page.mouse.move(x, box.y + 60);
  const readout = page.getByTestId("readout");
  await expect(readout).toContainText(/100\.(09|10)/);
  await expect
    .poll(async () => Number(/(-?\d+) dB/.exec((await readout.textContent())!)?.[1]))
    .toBeGreaterThan(-50);
  await page.mouse.move(box.x + box.width * 0.9, box.y + 60); // empty spectrum
  await expect
    .poll(async () => Number(/(-?\d+) dB/.exec((await readout.textContent())!)?.[1]))
    .toBeLessThan(-60);
});

test("zooms at the pointer, pans and resets", async ({ page }) => {
  const readout = page.getByTestId("readout");
  const box = (await page.locator("canvas.waterfall").boundingBox())!;
  await page.mouse.move(box.x + 700, box.y + 100); // clear of the channel, which would tune
  await expect(readout).toContainText("MHz");
  const before = parseFloat((await readout.textContent())!);
  await page.mouse.wheel(0, -200);
  await page.mouse.wheel(0, -200);
  await expect(page.getByTestId("span")).not.toHaveText("Showing 2.40 MHz");
  expect(Math.abs(parseFloat((await readout.textContent())!) - before)).toBeLessThan(0.003);

  await page.mouse.down();
  await page.mouse.move(box.x + 760, box.y + 100, { steps: 4 });
  await page.mouse.up();
  await expect
    .poll(async () => Math.abs(parseFloat((await readout.textContent())!) - before))
    .toBeLessThan(0.003); // the content moved with the pointer

  await page.getByRole("button", { name: "Show full band" }).click();
  await expect(page.getByTestId("span")).toHaveText("Showing 2.40 MHz");
});

test("changes display settings and keeps them", async ({ page }) => {
  await page.getByLabel("FFT size").selectOption("1024");
  await page.getByLabel("Colors").selectOption("viridis");
  await page.getByLabel("Floor").fill("-100");
  await expect(page.getByLabel("Auto range")).not.toBeChecked();
  await page.reload();
  await expect(page.getByLabel("FFT size")).toHaveValue("1024");
  await expect(page.getByLabel("Colors")).toHaveValue("viridis");
  await expect(page.getByLabel("Auto range")).not.toBeChecked();
});

test("applies a preset, stops and starts from the keyboard", async ({ page }) => {
  await page.getByLabel("Preset").selectOption("airband");
  await expect(frequency(page)).toHaveValue("121.500");
  await expect(page.getByLabel("Center")).toHaveValue("121.700"); // clear of the DC spike
  await expect(page.getByLabel("Mode")).toHaveValue("am");
  await page.locator("header").first().click({ position: { x: 3, y: 3 } }); // leave the select box
  await page.keyboard.press("s");
  await expect(page.getByText("The radio is stopped.")).toBeVisible();
  await page.keyboard.press("s");
  await expect(page.getByRole("button", { name: "Stop radio" })).toBeVisible();
  await page.keyboard.press("?");
  await expect(page.getByRole("dialog")).toBeVisible();
});

test("explains a missing dongle and offers the simulated radio", async ({ page }) => {
  test.skip(process.env.RADIOKIT_HAS_DONGLE === "1", "a dongle is attached");
  await page.getByLabel("Source").selectOption("rtlsdr");
  const error = page.getByTestId("source-error");
  await expect(error).toContainText(/driver is not installed|No dongle found/);
  await expect(page.getByRole("alert")).toHaveCount(1);
  await error.getByRole("button", { name: "Use simulated radio" }).click();
  await expect(error).toBeHidden();
  await expect(page.getByRole("button", { name: "Stop radio" })).toBeVisible();
});

test("plays the station that is clicked, dragged to or typed", async ({ page }) => {
  await page.getByRole("button", { name: "Play" }).click();
  await expect(page.getByTestId("audio-status")).toContainText("Buffer ");
  for (const text of ["104.8", "x"]) {
    await frequency(page).fill(text); // also while the Tune button or a complaint is shown
    if (text === "x") await page.keyboard.press("Enter");
    const last = (await page.getByRole("button", { name: "Shortcuts" }).boundingBox())!;
    expect(last.x + last.width).toBeLessThanOrEqual(1280);
  }
  await page.keyboard.press("Escape");
  await expect.poll(async () => isStation(await heard(page), S100_1)).toBe(true);

  // Center is 100.35 MHz, so 99.5 MHz is 0.85 MHz to the left. Click slightly off: it snaps.
  const box = (await page.locator("canvas.waterfall").boundingBox())!;
  const at = (mhz: number) => box.x + box.width * (0.5 + (mhz - 100.35) / 2.4);
  await page.mouse.click(at(99.53), box.y + 200);
  await expect(frequency(page)).toHaveValue("99.500");
  await expect.poll(async () => isStation(await heard(page), S99_5)).toBe(true);

  await page.mouse.move(at(99.52), box.y + 200);
  await page.mouse.down();
  await page.mouse.move(at(100.12), box.y + 200, { steps: 15 });
  await page.mouse.up();
  await expect(frequency(page)).toHaveValue("100.100");
  await expect(page.getByLabel("Center")).toHaveValue("100.350"); // the hardware didn't move
  await expect.poll(async () => isStation(await heard(page), S100_1)).toBe(true);

  await frequency(page).fill("104.3");
  await page.keyboard.press("Enter");
  await expect(page.getByLabel("Center")).toHaveValue("104.550"); // out of band: it had to
  await expect.poll(async () => isStation(await heard(page), [349.2, 440, 523.3])).toBe(true);
  await expectFewDropouts(page);

  await page.getByRole("button", { name: "Mute" }).click();
  await expect.poll(() => heard(page)).toBe(0);
  await page.getByRole("button", { name: "Stop audio" }).click();
  await expect(page.getByRole("button", { name: "Play" })).toBeVisible();
});

test("changes the bandwidth by dragging a channel edge", async ({ page }) => {
  await page.getByLabel("Mode").selectOption("nbfm");
  await expect(page.getByTestId("bandwidth")).toHaveText("12.5 kHz");
  const panel = page.locator("canvas.waterfall");
  const box = (await panel.boundingBox())!;
  const channel = page.getByTestId("channel");
  // Zoom in on the channel until its edges can be grabbed.
  const middle = (await channel.boundingBox())!;
  await page.mouse.move(middle.x + middle.width / 2, box.y + 100);
  for (let i = 0; i < 8; i++) await page.mouse.wheel(0, -200);
  await expect.poll(async () => (await channel.boundingBox())!.width).toBeGreaterThan(60);
  const c = (await channel.boundingBox())!;
  const edge = c.x + c.width - 1;
  await page.mouse.move(edge, box.y + 100);
  await page.mouse.down();
  await page.mouse.move(edge + c.width / 2, box.y + 100, { steps: 5 });
  await page.mouse.up();
  await expect
    .poll(async () => parseFloat((await page.getByTestId("bandwidth").textContent())!))
    .toBeGreaterThan(24);
  await expect(frequency(page)).toHaveValue("100.100"); // only the width changed
});

test("squelch, meter and tuning steps", async ({ page }) => {
  await page.getByLabel("Preset").selectOption("ham_2m_nbfm");
  const level = page.getByTestId("level");
  await expect.poll(async () => parseFloat((await level.textContent())!)).toBeCloseTo(-30, 0);
  await expect(page.getByRole("checkbox", { name: /Squelch/ })).toBeChecked();
  await page.locator("header").first().click({ position: { x: 3, y: 3 } });
  await page.keyboard.press("ArrowRight");
  await expect(frequency(page)).toHaveValue("146.525"); // next multiple of 12.5 kHz
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowRight");
  await expect(page.getByText("closed")).toBeVisible();
});

test("offers tuner controls only with a dongle", async ({ page }) => {
  await expect(page.getByText("need a dongle")).toBeVisible();
  await expect(page.getByLabel("Automatic gain")).toBeDisabled();
  await expect(page.getByLabel("Correction")).toBeDisabled();
  await expect(page.getByRole("button", { name: "Off", exact: true })).toBeDisabled();
});

/** Remove what an earlier, failed run may have left in the tests' own folder. */
const clearRecordings = (page: Page) =>
  page.evaluate(async () => {
    const { recordings } = await (await fetch("/api/recordings")).json();
    for (const { id } of recordings) {
      await fetch(`/api/recordings/${encodeURIComponent(id)}`, { method: "DELETE" });
    }
  });

/** Record for a moment with the button and wait until it is saved. */
async function record(page: Page, what: "both" | "iq" | "audio", seconds: number) {
  await page.getByLabel("What to record").selectOption(what);
  await page.getByRole("button", { name: "Record", exact: true }).click();
  const time = page.getByTestId("recorded");
  await expect(time).toHaveText(`00:0${seconds}`, { timeout: seconds * 1000 + 4000 });
  await page.getByRole("button", { name: "Stop recording" }).click();
  await expect(page.getByTestId("recording")).toBeHidden();
}

/** Delete everything in the list, confirming each time. */
async function deleteAll(page: Page) {
  const buttons = page.getByRole("dialog", { name: "Recordings" }).getByRole("button", { name: /^Delete/ });
  for (let left = await buttons.count(); left > 0; left--) {
    await buttons.first().click();
    const confirm = page.getByRole("dialog", { name: /Delete this/ });
    await expect(confirm).toContainText("can't be undone");
    await confirm.getByRole("button", { name: "Delete" }).click();
    await expect(buttons).toHaveCount(left - 1);
  }
}

test("locks the hardware while recording IQ, then plays it back", async ({ page }) => {
  await clearRecordings(page);
  await page.getByRole("button", { name: "Record", exact: true }).click();
  const bar = page.getByTestId("recording");
  await expect(bar).toContainText("Recording IQ and audio");
  await expect(bar).toContainText("free on disk");
  await expect(page.getByTestId("lock")).toBeVisible();
  for (const name of ["Source", "Preset", "Sample rate", "Center"]) {
    await expect(page.getByLabel(name)).toBeDisabled();
  }
  await frequency(page).fill("99.5"); // inside the band
  await page.keyboard.press("Enter");
  await expect(frequency(page)).toHaveValue("99.500");
  await frequency(page).fill("104.3"); // outside
  await page.keyboard.press("Enter");
  await expect(page.getByRole("alert")).toContainText("outside the band being recorded");
  await expect(frequency(page)).toHaveValue("99.500");
  await page.getByRole("button", { name: "Dismiss" }).click();
  await page.locator("header").first().click({ position: { x: 3, y: 3 } });
  await page.keyboard.press("s"); // must not cut the recording short
  await expect(page.getByRole("alert")).toContainText("Stop the recording");
  await expect(page.getByTestId("recorded")).toHaveText("00:04", { timeout: 8000 });
  await page.keyboard.press("r");
  await expect(bar).toBeHidden();
  await expect(page.getByLabel("Center")).toBeEnabled();

  await page.getByRole("button", { name: "Recordings" }).click();
  const list = page.getByRole("dialog", { name: "Recordings" });
  await expect(list.getByRole("row")).toHaveCount(3);
  await list.getByRole("button", { name: /^Play .*\(iq\)/ }).click();
  await expect(list).toBeHidden();
  const playback = page.getByTestId("playback");
  await expect(playback).toContainText("100.1MHz_wbfm_");
  await expect(frequency(page)).toHaveValue("100.100"); // as when the recording was started
  await expect(page.getByLabel("Center")).toBeDisabled();
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await expect.poll(async () => isStation(await heard(page), S100_1)).toBe(true);
  await frequency(page).fill("99.5");
  await page.keyboard.press("Enter");
  await expect.poll(async () => isStation(await heard(page), S99_5)).toBe(true);

  await playback.getByRole("button", { name: "Pause" }).click();
  await playback.getByLabel("Position in the recording").fill("2");
  await expect(page.getByTestId("position")).toHaveText(/00:02 \/ 00:0\d/);
  await playback.getByRole("button", { name: "Resume" }).click();
  await expect.poll(() => brightPixels(page)).toBeGreaterThan(0.005);
  await expect(playback.getByRole("button", { name: "Resume" })).toBeVisible(); // the end
  await expectFewDropouts(page);
  await page.getByRole("button", { name: "Stop audio" }).click();

  await playback.getByRole("button", { name: /^Back to/ }).click();
  await expect(playback).toBeHidden();
  await expect(page.getByLabel("Source")).toHaveValue("simulated");
  await expect(frequency(page)).toHaveValue("99.500"); // where the radio was left
  await page.getByRole("button", { name: "Recordings" }).click();
  await deleteAll(page);
  await expect(list).toContainText("Nothing recorded yet");
});

test("plays, downloads and deletes an audio recording", async ({ page }) => {
  await clearRecordings(page);
  await record(page, "audio", 2);
  await expect(page.getByLabel("Center")).toBeEnabled();
  await page.getByRole("button", { name: "Recordings" }).click();
  const list = page.getByRole("dialog", { name: "Recordings" });

  const download = page.waitForEvent("download");
  await list.getByRole("link", { name: /^Download .*\.wav/ }).click();
  const path = await (await download).path();
  expect((await stat(path)).size).toBeGreaterThan(2 * 96000);
  expect((await readFile(path)).subarray(0, 4).toString()).toBe("RIFF");

  await list.getByRole("button", { name: /^Play / }).click();
  const audio = list.locator("audio");
  await expect.poll(() => audio.evaluate((a: HTMLAudioElement) => a.currentTime)).toBeGreaterThan(0.5);
  await audio.evaluate((a: HTMLAudioElement) => (a.currentTime = 0.1)); // needs range requests
  await expect.poll(() => audio.evaluate((a: HTMLAudioElement) => a.seeking)).toBe(false);

  await list.getByRole("button", { name: /^Delete/ }).click();
  await page.keyboard.press("Enter"); // Cancel has the focus
  await expect(list.getByRole("button", { name: /^Delete/ })).toHaveCount(1);
  await deleteAll(page);
  await expect(list).toContainText("Nothing recorded yet");
});

test("draws an SSTV picture while it is being received", async ({ page }) => {
  await page.getByLabel("Preset").selectOption("iss_sstv");
  const panel = page.getByTestId("sstv");
  await expect(panel.getByLabel("Decode pictures")).toBeChecked();
  await expect(panel.getByLabel("SSTV frequency")).toHaveValue("145.800");
  await expect(panel.getByTestId("iss-note")).toContainText("only during occasional events");
  await expect(panel.getByTestId("sstv-status")).toContainText("Receiving PD120", { timeout: 15000 });
  const waterfall = (await page.locator("canvas.waterfall").boundingBox())!;
  const beside = (await panel.boundingBox())!;
  expect(waterfall.width).toBeCloseTo(beside.x, 0); // it fills the space next to the panel
  expect(beside.y + beside.height).toBeCloseTo(720, 0);
  const canvas = panel.getByTestId("live-picture");
  /** Rows of the picture that have been drawn. */
  const drawn = () =>
    canvas.evaluate((c: HTMLCanvasElement) => {
      const { data } = c.getContext("2d")!.getImageData(0, 0, c.width, c.height);
      let rows = 0;
      for (let y = 0; y < c.height; y++) if (data[4 * y * c.width + 3]) rows++;
      return rows;
    });
  await expect.poll(drawn).toBeGreaterThan(4);
  const before = await drawn();
  await expect.poll(drawn).toBeGreaterThan(before);

  await page.reload(); // the lines from before come from the server
  await expect.poll(drawn).toBeGreaterThan(before);
  await page.getByLabel("Center").fill("100");
  await page.keyboard.press("Enter");
  await expect(panel.getByTestId("sstv-status")).toContainText("outside the received band");
  await panel.getByRole("button", { name: "Receive that band" }).click();
  await expect(page.getByLabel("Center")).toHaveValue("145.550");
  await panel.getByLabel("Decode pictures").uncheck();
  await expect(panel.getByTestId("sstv-status")).toHaveText("Off");
});

test("finds a picture in a recording and shows it in the gallery", async ({ page }) => {
  const own = process.env.E2E_PORT ? `-${process.env.E2E_PORT}` : "";
  const folder = `../out/e2e-recordings${own}`;
  await page.evaluate(async () => {
    const { pictures } = await (await fetch("/api/sstv")).json();
    for (const { id } of pictures) await fetch(`/api/sstv/pictures/${id}`, { method: "DELETE" });
  });
  await clearRecordings(page);
  await mkdir(folder, { recursive: true });
  await copyFile("../data/samples/sstv_robot36_wikipedia.wav", `${folder}/sample.wav`);
  await page.reload();
  await page.getByRole("button", { name: "Recordings" }).click();
  const list = page.getByRole("dialog", { name: "Recordings" });
  await list.getByRole("button", { name: /^Find SSTV pictures in sample/ }).click();
  await expect(list.getByTestId("search")).toContainText("Found 1 picture", { timeout: 20000 });
  await list.getByRole("button", { name: "Show pictures" }).click();

  const gallery = page.getByRole("dialog", { name: "SSTV gallery" });
  const picture = gallery.getByTestId("picture");
  await expect(picture).toHaveCount(1);
  await expect(picture).toContainText("Robot 36, sample.wav");
  const download = page.waitForEvent("download");
  await picture.getByRole("link", { name: /^Download/ }).click();
  const file = await readFile(await (await download).path());
  expect(file.subarray(1, 4).toString()).toBe("PNG");
  await picture.getByRole("button", { name: /^Show picture/ }).click();
  await expect
    .poll(() => gallery.locator("figure img").evaluate((i: HTMLImageElement) => i.naturalWidth))
    .toBe(320);
  await gallery.getByRole("button", { name: "Back to all pictures" }).click();
  await picture.getByRole("button", { name: /^Delete/ }).click();
  await page
    .getByRole("dialog", { name: "Delete this picture?" })
    .getByRole("button", { name: "Delete" })
    .click();
  await expect(gallery).toContainText("No pictures yet");
  await page.keyboard.press("Escape");
  await clearRecordings(page);
});

test("predicts passes for a typed location", async ({ page }) => {
  await page.getByRole("button", { name: "SSTV", exact: true }).click();
  const passes = page.getByTestId("passes");
  const saved = passes.getByRole("button", { name: "Change location" });
  const latitude = passes.getByLabel("Latitude");
  await expect(latitude.or(saved)).toBeVisible();
  if (await saved.isVisible()) {
    await saved.click(); // left by an earlier, failed run
    await passes.getByRole("button", { name: "Forget it" }).click();
  }
  await expect(passes).toContainText("never sent anywhere");
  await latitude.fill("95");
  await passes.getByLabel("Longitude").fill("0.0 E");
  await passes.getByRole("button", { name: "Save location" }).click();
  await expect(passes.getByRole("alert")).toContainText("Latitude goes from");
  await latitude.fill("51.4779 N"); // Greenwich
  await passes.getByLabel("Longitude").press("Enter");

  await expect(passes.getByTestId("next-pass")).toContainText(/Next in|Above the horizon/);
  expect(await passes.getByRole("row").count()).toBeGreaterThan(8);
  await expect(passes.getByRole("row").nth(1)).toContainText(/\d+°.*±\d\.\d kHz/);
  await expect(passes.getByTestId("orbit-age")).toContainText(/Orbit data is .* old/);
  await expect(passes.getByRole("button", { name: "Update orbit" })).toBeDisabled(); // too soon
  await expect(page.getByTestId("iss-note")).toContainText("Most of the time there is nothing");

  await passes.getByLabel("Record passes automatically").check();
  await expect(passes.getByTestId("auto-note")).toContainText("only if there was an event");
  await passes.getByLabel("Lowest pass to record").selectOption("60");
  await page.reload();
  await expect(passes.getByLabel("Lowest pass to record")).toHaveValue("60");
  await passes.getByRole("button", { name: "Change location" }).click();
  await expect(latitude).toHaveValue("51.4779");
  await passes.getByRole("button", { name: "Forget it" }).click();
  await expect(passes.getByTestId("next-pass")).toBeHidden();
});

test("every page says how long the legs of the dipole should be", async ({ page }) => {
  const leg = page.getByTestId("dipole-leg").filter({ visible: true });
  const open = (name: string) => page.getByRole("tab", { name, exact: true }).click();
  await expect(leg).toHaveText("Each dipole leg: 71 cm"); // 100.1 MHz
  await frequency(page).fill("433.92");
  await frequency(page).press("Enter");
  await expect(leg).toHaveText("Each dipole leg: 16 cm");
  await frequency(page).fill("100.1");
  await frequency(page).press("Enter");
  await expect(leg).toHaveText("Each dipole leg: 71 cm");

  await open("Aircraft");
  await expect(leg).toHaveText("Each dipole leg: 6.5 cm");
  await open("Ships");
  await expect(leg).toHaveText("Each dipole leg: 44 cm");

  await open("Scanner");
  await page.getByRole("combobox", { name: /^Band/ }).selectOption("airband");
  await expect(leg).toHaveText("Each dipole leg: 56 cm");
  await page.getByRole("combobox", { name: /^Band/ }).selectOption("custom");
  await page.getByRole("textbox", { name: /^From/ }).fill("nonsense");
  await expect(leg).toHaveCount(0); // it isn't known

  await open("Meteors");
  await page.getByRole("tab", { name: "Setup" }).click();
  await page.getByRole("radio", { name: /GRAVES/ }).check();
  await expect(leg).toHaveText("Each dipole leg: 50 cm");

  await open("Satellites");
  await page.getByLabel("Latitude").fill("51.4779"); // Greenwich
  await page.getByLabel("Longitude").fill("0.0");
  await page.getByRole("button", { name: "Save location" }).click();
  await expect(leg).toHaveText(/^Each dipole leg: (52 cm for Meteor-M N2-[34]|49 cm for ISS)$/);
  await expect(page.getByTestId("sky-view")).toContainText(/each leg (52|49) cm/);
  await page.getByRole("button", { name: "Change location" }).click();
  await page.getByRole("button", { name: "Forget it" }).click();
});

test("no tab is wider than a narrow window, whatever the font", async ({ page }) => {
  // Fonts differ between computers. This makes any of them as wide as the widest usual ones.
  await page.addStyleTag({ content: "* { letter-spacing: 0.6px !important; }" });
  const tooWide = () => page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  // (The scanner resumes if another test has already scanned this band.)
  const start = { Aircraft: /^Start tracking$/, Ships: /^Start tracking ships$/, Scanner: /^(Start|Resume) scanning$/ };
  for (const name of ["Receiver", "Aircraft", "Balloons", "Ships", "Satellites", "Scanner", "Meteors", "Sensors"]) {
    await page.setViewportSize({ width: 1280, height: 720 });
    await page.getByRole("tab", { name, exact: true }).click();
    if (name === "Receiver") {
      // With what the station says, in the details, too
      await expect(page.getByTestId("station-name")).toHaveText("SIM ONE", { timeout: process.env.CI ? 60_000 : 15_000 });
      await page.getByRole("button", { name: "Details" }).click();
      await expect(page.getByTestId("station-details")).toBeVisible();
    }
    for (const width of [800, 420]) {
      await page.setViewportSize({ width, height: 800 });
      await expect.poll(tooWide, `${name}, ${width} px`).toBeLessThanOrEqual(0);
    }
    if (!(name in start)) continue;
    await page.getByRole("button", { name: start[name as keyof typeof start] }).click();
    const stop = page.getByRole("button", { name: name === "Scanner" ? "Stop scanning" : "Stop tracking" });
    await expect(stop).toBeVisible();
    await expect.poll(tooWide, `${name} running`).toBeLessThanOrEqual(0);
    await stop.click();
    await expect(stop).toHaveCount(0);
  }
});
