import { expect, test, type Page } from "@playwright/test";
import type { EngineState, SatellitePass, SatelliteState } from "../src/lib/protocol";

const tab = (page: Page, name: string) => page.getByRole("tab", { name });
const row = (page: Page, pass: SatellitePass) => page.locator(`tr[data-pass="${pass.id}"]`);
/** On the map, where stations heard by packet radio have the same kind of symbol. */
const satellites = (page: Page) =>
  page.locator('g.satellite:is([data-satellite="iss"], [data-satellite^="meteor-m2-"])');
const action = (page: Page) => page.getByTestId("pass-action");
const reception = (page: Page) => page.getByTestId("reception");

const problems: string[] = [];
let state: SatelliteState | null = null;
let engine: EngineState | null = null;

test.beforeEach(async ({ page, baseURL }) => {
  problems.length = 0;
  state = engine = null;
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
      const message = JSON.parse(payload) as SatelliteState | EngineState;
      if (message.type === "satellites") state = message;
      if (message.type === "state") engine = message;
    }),
  );
  await page.goto("/");
  await expect(page.getByRole("status")).toHaveText("Connected");
  // The simulated radio, on FM broadcast.
  if (!engine!.running) await page.getByRole("button", { name: "Start radio" }).click();
  await expect.poll(() => engine?.running).toBe(true);
  await tab(page, "Satellites").click();
  await locate(page, "51.4779", "0.0");
});

test.afterEach(async ({ page }) => {
  for (const name of ["ISS", "Meteor-M N2-3", "Meteor-M N2-4"]) {
    await page.getByLabel(`Record passes of ${name}`).uncheck();
  }
  await page.getByRole("button", { name: "Change location" }).click();
  await page.getByRole("button", { name: "Forget it" }).click();
  await expect.poll(() => engine?.recording ?? null).toBeNull();
  expect(problems).toEqual([]);
});

async function locate(page: Page, latitude: string, longitude: string) {
  const change = page.getByRole("button", { name: "Change location" });
  await expect(page.getByLabel("Latitude").or(change)).toBeVisible();
  if (await change.isVisible()) await change.click();
  await page.getByLabel("Latitude").fill(latitude);
  await page.getByLabel("Longitude").fill(longitude);
  await page.getByRole("button", { name: "Save location" }).click();
  await expect(satellites(page)).toHaveCount(3);
}

/** Be where a satellite passes over in `ahead` seconds, and return that pass. */
async function under(page: Page, satellite: string, ahead: number): Promise<SatellitePass> {
  const { track } = state!.satellites.find((s) => s.id === satellite)!;
  const point = track!.points[Math.round((Date.now() / 1000 + ahead - track!.start) / track!.step_s)]!;
  await locate(page, point[0].toFixed(2), point[1].toFixed(2));
  const current = () =>
    state!.passes.find((p) => p.satellite === satellite && Date.parse(p.set) > Date.now())!;
  // (A pass over the place before this one can be as high, but not at this time.)
  const highest = Date.now() + ahead * 1000;
  const there = () => {
    const pass = current();
    return pass.max_elevation > 80 && Math.abs(Date.parse(pass.culmination) - highest) < 90_000;
  };
  await expect.poll(there).toBe(true);
  return current();
}

test("receives a pass that is under way, and goes back when it is stopped", async ({ page }) => {
  const before = engine!.source.center_freq;
  const pass = await under(page, "meteor-m2-4", 240);
  await row(page, pass).getByRole("button").click();
  await expect(action(page)).toContainText(/About (1\.\d|2\.0) GB/);
  await action(page).getByRole("button", { name: "Receive this pass" }).click();

  await expect(reception(page)).toContainText("Recording Meteor-M N2-4");
  await expect(reception(page)).toContainText(/137\.900 MHz.*[+-]\d\.\d kHz/s);
  await expect(page.getByTestId("signal")).toContainText(/\d+ dB above the noise/);
  await expect(page.getByTestId("time-left")).toContainText(/min/);
  await expect(page.getByTestId("size")).toContainText(/[1-9]\S* MB\s+of at most (1\.\d|2\.0) GB/);
  await expect(row(page, pass)).toContainText("recording");
  await expect(page.getByTestId("recording")).toContainText("Recording Meteor-M N2-4: IQ");
  expect(engine!.receiver.freq).toBe(137.9e6);

  await reception(page).getByRole("button", { name: "Stop and go back" }).click();
  await expect(reception(page)).toHaveCount(0);
  await expect.poll(() => engine!.source.center_freq).toBe(before);

  // Labeled with satellite and pass, and nothing else.
  await page.getByRole("button", { name: "Recordings" }).click();
  const list = page.getByRole("dialog", { name: "Recordings" });
  const entries = list.locator("tr").filter({ hasText: "Meteor-M N2-4, pass at" });
  await expect(entries.first()).toContainText(/^\s*meteor-m2-4_137\.9MHz_\d{8}T\d{6}Z/);
  const count = await entries.count(); // (an earlier, failed run may have left some)
  await entries.first().getByRole("button", { name: /^Delete/ }).click();
  await page.getByRole("dialog", { name: /Delete this/ }).getByRole("button", { name: "Delete" }).click();
  await expect(entries).toHaveCount(count - 1);
  await list.getByRole("button", { name: "Close" }).click();
});

test("a later pass is waited for, and can be left out again with the keyboard", async ({ page }) => {
  const pass = state!.passes.find((p) => p.satellite === "meteor-m2-3" && Date.parse(p.rise) > Date.now() + 6e5)!;
  await row(page, pass).getByRole("button").focus();
  await page.keyboard.press("Enter");
  await action(page).getByRole("button", { name: "Receive this pass" }).focus();
  await page.keyboard.press("Enter");
  await expect(row(page, pass)).toContainText("planned");
  await expect(action(page)).toContainText("because you asked for it");
  await expect(reception(page)).toHaveCount(0);
  await action(page).getByRole("button", { name: "Don't receive it" }).focus();
  await page.keyboard.press("Enter");
  await expect(row(page, pass)).not.toContainText("planned");
});

test("automatic recording, and which of two passes is skipped", async ({ page }) => {
  // On Svalbard, both Meteors pass at the same time in every orbit, whenever this test runs.
  await locate(page, "78.22", "15.65");
  const names = { "meteor-m2-3": "Meteor-M N2-3", "meteor-m2-4": "Meteor-M N2-4", iss: "ISS" };
  for (const name of Object.values(names)) {
    await page.getByLabel(`Record passes of ${name}`).check();
    await page.getByLabel(`Lowest pass of ${name} to record`).selectOption("0");
  }
  await expect(page.getByTestId("plan-summary")).toContainText(/\d+ recordings, about\s+\d+ GB\sof .* free/);
  await expect(page.getByTestId("plan-summary")).toContainText("never deletes");
  const skipped = () =>
    state!.passes.find((p) => p.plan?.status === "skipped" && p.plan.reason === "overlap");
  await expect.poll(skipped).toBeTruthy();
  const pass = skipped()!;
  const blocker = state!.passes.find((p) => p.plan && "by" in p.plan === false && p.id === (pass.plan as { by: string }).by)!;
  const [name, other] = [names[pass.satellite as "iss"], names[blocker.satellite as "iss"]];
  await expect(row(page, pass)).toContainText(`skipped: ${other}`);
  await row(page, pass).getByRole("button").click();
  await expect(action(page)).toContainText(`the radio will be receiving ${other}`);

  // Move it to the top, and it is the other way around.
  const up = page.getByRole("button", { name: `Move ${name} up` });
  while (await up.isEnabled()) {
    const place = () => state!.satellites.findIndex((s) => s.id === pass.satellite);
    const from = place();
    await up.click();
    await expect.poll(place).toBe(from - 1);
  }
  await expect(row(page, pass)).toContainText("planned");
  await expect(row(page, blocker)).toContainText("skipped");

  // Too low is a reason, too.
  await page.getByLabel(`Lowest pass of ${name} to record`).selectOption("60");
  const low = state!.passes.find((p) => p.satellite === pass.satellite && p.max_elevation < 55)!;
  await expect(row(page, low)).toContainText("skipped: low");
});
