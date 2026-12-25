import { expect, test, type Page } from "@playwright/test";
import type { EngineState, PacketState, SatelliteState } from "../src/lib/protocol";

test.use({ actionTimeout: 10_000 });

const problems: string[] = [];
let sky: SatelliteState | null = null;
let engine: EngineState | null = null;
let heard: PacketState | null = null;

test.beforeEach(async ({ page, baseURL }) => {
  problems.length = 0;
  sky = engine = heard = null;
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
      const message = JSON.parse(payload) as SatelliteState | EngineState | PacketState;
      if (message.type === "satellites") sky = message;
      if (message.type === "state") engine = message;
      if (message.type === "packets") heard = message;
    }),
  );
  await page.goto("/");
  await expect(page.getByRole("status").first()).toHaveText("Connected");
  if (!engine!.running) await page.getByRole("button", { name: "Start radio" }).click(); // simulated
  await expect.poll(() => engine?.running).toBe(true);
  await page.getByRole("tab", { name: "Satellites" }).click();
});

test.afterEach(async ({ page }) => {
  await page.getByLabel("Frequency of ISS").selectOption({ index: 0 });
  await page.getByRole("button", { name: "Change location" }).click();
  await page.getByRole("button", { name: "Forget it" }).click();
  expect(problems).toEqual([]);
});

async function locate(page: Page, latitude: string, longitude: string) {
  const change = page.getByRole("button", { name: "Change location" });
  await expect(page.getByLabel("Latitude").or(change)).toBeVisible();
  if (await change.isVisible()) await change.click();
  await page.getByLabel("Latitude").fill(latitude);
  await page.getByLabel("Longitude").fill(longitude);
  await page.getByRole("button", { name: "Save location" }).click();
  await expect(page.locator('g.satellite[data-satellite="iss"]')).toHaveCount(1);
}

test("reads packets during a pass, shows who sent them, and reads the recording again", async ({ page }) => {
  test.setTimeout(90_000);
  await locate(page, "51.4779", "0.0");
  const panel = page.getByTestId("packets");
  await expect(panel).toHaveCount(0);
  await page.getByLabel("Frequency of ISS").selectOption("437.825 MHz, Packet radio, 70 cm");
  await expect(page.getByRole("region", { name: "Packet radio" })).toContainText("choose its other frequency");

  // Be where the space station passes over in two minutes.
  const { track } = sky!.satellites.find((s) => s.id === "iss")!;
  const point = track!.points[Math.round((Date.now() / 1000 + 120 - track!.start) / track!.step_s)]!;
  await locate(page, point[0].toFixed(2), point[1].toFixed(2));
  const pass = () => sky!.passes.find((p) => p.satellite === "iss" && Date.parse(p.set) > Date.now())!;
  // (A pass over the place before this one can be as high, but not at this time.)
  const highest = Date.now() + 120_000;
  const there = () =>
    pass().max_elevation > 80 && Math.abs(Date.parse(pass().culmination) - highest) < 90_000;
  await expect.poll(there).toBe(true);
  await page.locator(`tr[data-pass="${pass().id}"]`).getByRole("button").click();
  await page.getByTestId("pass-action").getByRole("button", { name: "Receive this pass" }).click();
  await expect(panel).toContainText("Listening on 437.825 MHz");

  // Two of the invented stations. One packet comes every 3 s.
  const table = panel.getByRole("table", { name: "Stations heard" });
  await expect.poll(() => heard!.stations.filter((s) => s.latitude !== null).length, { timeout: 40_000 }).toBeGreaterThan(1);
  await expect(panel).toContainText("Simulated, not real.");
  await expect(panel).toContainText("Nothing here has been checked.");
  await expect(panel.getByRole("list", { name: "Latest packets" })).toContainText("via SIMSAT*");
  const station = heard!.stations.find((s) => s.latitude !== null)!;
  await expect(page.locator(`g[data-satellite="${station.id}"]`).first()).toBeVisible();
  await expect(page.getByText("◇ Stations: received")).toBeVisible();

  // The table and the map highlight the same one, also from the keyboard.
  await table.getByRole("button", { name: station.name, exact: true }).focus();
  await expect(page.getByTestId("highlight")).toContainText(station.name);
  await table.getByRole("button", { name: station.name, exact: true }).blur();

  // Leaving a station highlights the chosen pass again. The page doesn't jump there.
  const side = page.locator("aside.satellites");
  await table.getByRole("row").last().hover();
  const scrolled = await side.evaluate((e) => e.scrollTop);
  expect(scrolled).toBeGreaterThan(0);
  await panel.getByText("Nothing here has been checked.").hover();
  await expect(page.locator(`tr[data-pass="${pass().id}"]`)).toHaveClass(/highlighted/);
  expect(await side.evaluate((e) => e.scrollTop)).toBeGreaterThanOrEqual(scrolled);

  await page.getByTestId("reception").getByRole("button", { name: "Stop and go back" }).click();
  await expect(panel).toContainText("From the pass at");
  const count = heard!.count;

  await page.getByRole("button", { name: "Recordings" }).click();
  const list = page.getByRole("dialog", { name: "Recordings" });
  await list.getByRole("button", { name: /^Read packets in iss_437\.825MHz_/ }).first().click();
  const job = list.getByTestId("packet-job");
  await expect(job).toContainText(/Found \d+ packets?\./, { timeout: 40_000 });
  expect(heard!.job!.found).toBeGreaterThanOrEqual(count - 1); // (the last one may be cut off)
  await job.getByRole("button", { name: "Show who was heard" }).click();
  await expect(list).toBeHidden();
  await expect(panel).toContainText("From the recording of");

  await page.getByRole("button", { name: "Recordings" }).click();
  const entries = list.getByRole("button", { name: /^Delete iss_437\.825MHz_/ });
  const before = await entries.count(); // (an earlier, failed run may have left some)
  await entries.first().click();
  await page.getByRole("dialog", { name: /Delete this/ }).getByRole("button", { name: "Delete" }).click();
  await expect(entries).toHaveCount(before - 1);
  await list.getByRole("button", { name: "Close" }).click();
});
