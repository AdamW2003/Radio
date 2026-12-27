import { expect, test, type Page } from "@playwright/test";
import type { SatelliteState } from "../src/lib/protocol";

const tab = (page: Page, name: string) => page.getByRole("tab", { name });
/** On the map, where stations heard by packet radio have the same kind of symbol. */
const satellites = (page: Page) =>
  page.locator('g.satellite:is([data-satellite="iss"], [data-satellite^="meteor-m2-"])');
const symbol = (page: Page, id: string) => page.locator(`g.satellite[data-satellite="${id}"]`);
const rows = (page: Page) => page.locator("tr[data-pass]");
const status = (page: Page) => page.getByTestId("next");
const sky = (page: Page) => page.getByTestId("sky-view");
const highlight = (page: Page) => page.getByTestId("highlight");

const problems: string[] = [];
/** The last message about satellites. */
let state: SatelliteState | null = null;

test.beforeEach(async ({ page, baseURL }) => {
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
      const message = JSON.parse(payload) as SatelliteState;
      if (message.type === "satellites") state = message;
    }),
  );
  await page.goto("/");
  await expect(page.getByRole("status")).toHaveText("Connected");
  await tab(page, "Satellites").click();
  await expect(page.getByLabel("Latitude").or(page.getByRole("button", { name: "Change location" }))).toBeVisible();
  await forget(page); // left by an earlier, failed run
});

test.afterEach(async ({ page }) => {
  await forget(page);
  expect(problems).toEqual([]);
});

async function forget(page: Page) {
  const change = page.getByRole("button", { name: "Change location" });
  if (!(await change.isVisible())) return;
  await change.click();
  await page.getByRole("button", { name: "Forget it" }).click();
  await expect(page.getByText("Where is your antenna?")).toBeVisible();
}

async function locate(page: Page, latitude = "51.4779 N", longitude = "0.0 E") {
  await page.getByLabel("Latitude").fill(latitude);
  await page.getByLabel("Longitude").fill(longitude);
  await page.getByRole("button", { name: "Save location" }).click();
  await expect(symbol(page, "iss")).toHaveCount(1);
}

test("asks for the location first, then shows satellites and passes without the radio", async ({ page }) => {
  await expect(page.getByText("nothing is calculated and nothing is downloaded")).toBeVisible();
  await expect(page.getByTestId("map")).toHaveCount(0);
  await locate(page);
  await expect(page.getByText(/Calculated, not received|Satellites: calculated/)).toBeVisible();
  await expect(page.getByTestId("home")).toBeVisible();
  await expect(satellites(page)).toHaveCount(3);
  await expect(page.locator("[data-coverage]")).toHaveCount(3);
  await expect(page.locator("[data-path]")).toHaveCount(3);
  await expect(status(page)).toContainText(/Next pass: .* in .*, highest\s+\d+° in the|is above your horizon/);

  // In order of time, and those above 30° marked with a word.
  expect(await rows(page).count()).toBeGreaterThan(20);
  const times = state!.passes.map((p) => Date.parse(p.rise));
  expect(times).toEqual(times.toSorted((a, b) => a - b));
  for (const pass of state!.passes.filter((p) => Math.abs(p.max_elevation - 30) > 0.1).slice(0, 12)) {
    const tags = page.locator(`tr[data-pass="${pass.id}"]`).getByText("high", { exact: true });
    await expect(tags).toHaveCount(pass.max_elevation > 30 ? 1 : 0);
  }

  // The map stays quick only as long as the browser has little to paint again when something moves.
  // The coastlines, with a million characters as a path, are therefore on a canvas.
  for (let i = 0; i < 12; i++) await page.getByRole("button", { name: "Zoom in" }).click();
  await expect(page.getByTestId("coast")).toHaveAttribute("data-points", /^\d+$/);
  const drawn = () =>
    page.getByTestId("map").evaluate((svg) =>
      [...svg.querySelectorAll("path")].reduce((sum, p) => sum + p.getAttribute("d")!.length, 0),
    );
  expect(await drawn()).toBeLessThan(20_000);
  await page.getByRole("button", { name: "Reset" }).click();
  expect(await drawn()).toBeLessThan(60_000);

  // They move by themselves, a little at a time.
  const transform = () => symbol(page, "iss").getAttribute("transform");
  const before = await transform();
  await expect.poll(transform, { timeout: 10_000 }).not.toBe(before);
});

test("links the list, the map and the sky view", async ({ page }) => {
  await locate(page);
  const pass = state!.passes.filter((p) => p.satellite === "meteor-m2-4")[1]!;
  const row = page.locator(`tr[data-pass="${pass.id}"]`);
  await row.hover();
  await expect(row).toHaveClass(/highlighted/);
  await expect(highlight(page)).toHaveAttribute("data-satellite", "meteor-m2-4");
  await expect(highlight(page)).toContainText("km high");
  await expect(sky(page)).toContainText("Meteor-M N2-4");
  await expect(sky(page).getByRole("img")).toHaveAttribute(
    "aria-label",
    new RegExp(`highest at ${pass.max_elevation.toFixed(0)}°`),
  );

  // From the map: the next pass of that satellite.
  await page.keyboard.press("Escape");
  await symbol(page, "iss").dispatchEvent("pointerenter");
  const next = state!.passes.find((p) => p.satellite === "iss" && Date.parse(p.set) > Date.now())!;
  await expect(page.locator(`tr[data-pass="${next.id}"]`)).toHaveClass(/highlighted/);
  await symbol(page, "iss").dispatchEvent("pointerleave");

  // From the keyboard. What was chosen stays, until Esc.
  const button = row.getByRole("button");
  await button.focus();
  await page.keyboard.press("Enter");
  await expect(button).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("group", { name: /^Map of satellites/ }).focus();
  await page.mouse.move(5, 5);
  await expect(row).toHaveClass(/highlighted/);
  const land = page.getByTestId("coast");
  const before = await land.getAttribute("data-view");
  for (const key of ["+", "ArrowRight"]) await page.keyboard.press(key);
  await expect(land).not.toHaveAttribute("data-view", before!);
  await page.keyboard.press("Escape"); // (while something is highlighted, the map stays as it is)
  await expect(button).toHaveAttribute("aria-pressed", "false");
  await page.keyboard.press("0");
  await expect(land).toHaveAttribute("data-view", before!);
});

test("shows where the satellite is during a pass", async ({ page }) => {
  await locate(page);
  // Somewhere on its way, a few minutes ahead.
  const { track } = state!.satellites.find((s) => s.id === "meteor-m2-3")!;
  const ahead = track!.points[Math.round((Date.now() / 1000 + 240 - track!.start) / track!.step_s)]!;
  await page.getByRole("button", { name: "Change location" }).click();
  await locate(page, ahead[0].toFixed(2), ahead[1].toFixed(2));
  const row = rows(page).filter({ hasText: "Meteor-M N2-3" }).first();
  await expect(row).toContainText("now");
  await row.hover();
  await expect(status(page)).toContainText(/is above your horizon for another/);
  await expect(page.getByTestId("sky-now")).toBeVisible();
  await expect(page.getByTestId("now")).toContainText(/° up.*km.*\+\d\.\d kHz.*137\.900 MHz/s);
  await expect(page.locator('[data-coverage="meteor-m2-3"]')).toHaveClass(/visible/);
  await expect(highlight(page)).toContainText("above your horizon");
});

test("satellites can be hidden and their frequency chosen, which is remembered", async ({ page }) => {
  await locate(page);
  const frequency = page.getByLabel("Frequency of Meteor-M N2-4");
  await frequency.selectOption("137.100 MHz, Weather images, alternate");
  await page.getByRole("checkbox", { name: "ISS", exact: true }).uncheck();
  await expect(satellites(page)).toHaveCount(2);
  await expect(rows(page).filter({ hasText: "ISS" })).toHaveCount(0);
  await expect(page.getByLabel("Frequency of ISS")).toBeDisabled();
  await page.waitForTimeout(300); // for the preferences to be stored
  await page.reload();
  await expect(tab(page, "Satellites")).toHaveAttribute("aria-selected", "true");
  await expect(satellites(page)).toHaveCount(2);
  await expect(frequency).toHaveValue("lrpt-137.1");

  await page.getByRole("checkbox", { name: "ISS", exact: true }).check();
  await frequency.selectOption("lrpt-137.9");
  await expect(satellites(page)).toHaveCount(3);
});

test("warns when the orbit data is old", async ({ page }) => {
  await locate(page);
  await expect(page.getByTestId("old-orbit")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Update orbit" })).toBeDisabled(); // too soon
  await page.clock.setSystemTime(Date.now() + 9 * 86400_000);
  await expect(page.getByTestId("old-orbit")).toContainText("may be far off");
  await expect(page.getByTestId("orbit-age")).toContainText("ISS 9 d 0 h");
});
