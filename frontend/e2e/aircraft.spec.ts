import { expect, test, type Page } from "@playwright/test";

const frequency = (page: Page) => page.getByLabel("Frequency", { exact: true });
const tab = (page: Page, name: string) => page.getByRole("tab", { name });
const status = (page: Page) => page.getByTestId("tracking-status");
const row = (page: Page, name: string) => page.getByRole("row").filter({ hasText: name });
const symbol = (page: Page, icao: string) => page.locator(`g.aircraft[data-icao="${icao}"]`);
const start = (page: Page) => page.getByRole("button", { name: "Start tracking" });
const stop = (page: Page) => page.getByRole("button", { name: "Stop tracking" });

const problems: string[] = [];

test.beforeEach(async ({ page, baseURL }) => {
  problems.length = 0;
  page.on("pageerror", (e) => problems.push(String(e)));
  page.on("console", (m) => {
    if (m.type() === "error") problems.push(m.text());
  });
  // The page must do with what radiokit serves.
  page.on("request", (r) => {
    const { protocol, origin } = new URL(r.url());
    if (protocol.startsWith("http") && origin !== baseURL) problems.push(r.url());
  });
  await page.goto("/");
  await expect(page.getByRole("status")).toHaveText("Connected");
  await page.getByLabel("Preset").selectOption("fm_broadcast"); // ends tracking, too
  await expect(frequency(page)).toHaveValue("100.100");
});

test.afterEach(() => expect(problems).toEqual([]));

async function track(page: Page) {
  await tab(page, "Aircraft").click();
  await start(page).click();
  await expect(stop(page)).toBeVisible();
  await expect(status(page)).toContainText("Tracking 6 aircraft, 5 with a position", { timeout: 20_000 });
}

test("tracks aircraft, links the table and the map, and goes back", async ({ page }) => {
  await track(page);
  await expect(status(page)).toContainText("Simulated aircraft");
  await expect(row(page, "NOPOS6")).toContainText("no position");
  await expect(page.getByTestId("coast")).toHaveAttribute("data-points", /^\d{3,}$/);
  await expect(page.locator("g.aircraft")).toHaveCount(5);

  // From the table to the map, for longer than a few updates.
  await row(page, "TEST1").hover();
  const highlight = page.getByTestId("highlight");
  await expect(highlight).toHaveAttribute("data-icao", "F00001");
  await expect(highlight).toContainText("TEST1");
  await expect(symbol(page, "F00001")).toHaveClass(/chosen/);
  const gone = await highlight.evaluate(
    (node) =>
      new Promise<boolean>((resolve) => {
        const timer = setInterval(() => !node.isConnected && resolve(true), 20);
        setTimeout(() => (clearInterval(timer), resolve(false)), 3000);
      }),
  );
  expect(gone).toBe(false);

  // And back.
  await symbol(page, "F00002").hover();
  await expect(row(page, "DEMO22")).toHaveClass(/highlighted/);
  await expect(row(page, "TEST1")).not.toHaveClass(/highlighted/);
  await expect(highlight).toHaveAttribute("data-icao", "F00002");

  await stop(page).click();
  await expect(start(page)).toBeVisible();
  await expect(status(page)).toContainText("Not live");
  await expect(page.getByTestId("not-live")).toBeVisible();
  await tab(page, "Receiver").click();
  await expect(frequency(page)).toHaveValue("100.100");
  await expect(page.getByLabel("Mode")).toHaveValue("wbfm");
});

test("shows what is received and, apart from that, what is inferred", async ({ page }) => {
  await page.getByRole("tab", { name: "Aircraft" }).click();
  await page.getByRole("button", { name: /^(Enter|Change) location$/ }).click();
  await page.getByLabel("Latitude").fill("51.0 N");
  await page.getByLabel("Longitude").fill("1.9 E");
  await page.getByRole("button", { name: "Save location" }).click();
  await track(page);

  // The map has more on it than coasts, and says how far was received.
  await expect(page.getByTestId("places").locator("[data-airport=EBBR]")).toBeAttached();
  await expect(page.getByTestId("places")).toContainText("BRU");
  await expect(page.getByTestId("reach")).toHaveAttribute("d", /^M/);
  await expect(symbol(page, "F00001").locator("[data-shape=airliner]")).toBeAttached({ timeout: 10_000 });
  await expect(symbol(page, "F00004").locator("[data-shape=light]")).toBeAttached({ timeout: 10_000 });
  await expect(symbol(page, "F00001")).toContainText("360");

  // Without a highlighted one, the traffic as a whole.
  const details = page.getByTestId("details");
  await expect(details).toContainText("Overview");
  await expect(details).toContainText("Highest");
  await expect(details).toContainText("TEST1, 36000 ft");
  const height = (await details.boundingBox())!.height;

  // From the keyboard, too.
  await page.getByRole("button", { name: "TEST1" }).focus();
  await expect(details.getByRole("heading", { name: "TEST1" })).toBeVisible();
  const received = page.getByTestId("received");
  await expect(received).toContainText("Heavy aircraft", { timeout: 10_000 });
  await expect(received).toContainText("2211", { timeout: 10_000 });
  await expect(received).toContainText("36000 ft, by the pilot", { timeout: 10_000 });
  await expect(received).not.toContainText("Level flight");
  const inferred = page.getByTestId("inferred");
  await expect(inferred).toContainText("Level flight");
  await expect(inferred).toContainText("above the horizon");
  await expect(inferred).not.toContainText("Registered"); // no country has such an address
  await expect(page.locator('[data-ahead="F00001"] text')).not.toHaveCount(0);
  expect((await details.boundingBox())!.height).toBe(height);

  await page.locator("summary", { hasText: "What the map shows" }).click();
  await expect(page.getByText("Helicopter", { exact: true })).toBeVisible();
  await expect(page.getByText("above 35 000 ft")).toBeVisible();

  await page.getByRole("button", { name: "Change location" }).click();
  await page.getByRole("button", { name: "Forget it" }).click();
  await expect(page.getByTestId("reach")).toHaveCount(0);
  await stop(page).click();
});

test("a click pins an aircraft, pointing takes precedence, Escape lets go", async ({ page }) => {
  await track(page);
  const highlight = page.getByTestId("highlight");
  await symbol(page, "F00001").click();
  await page.mouse.move(5, 5);
  await expect(highlight).toHaveAttribute("data-icao", "F00001");
  await row(page, "DEMO22").hover();
  await expect(highlight).toHaveAttribute("data-icao", "F00002");
  await page.mouse.move(5, 5);
  await expect(highlight).toHaveAttribute("data-icao", "F00001");
  await page.keyboard.press("Escape");
  await expect(highlight).toHaveCount(0);

  // Twice on the same row does the same, and so does the keyboard.
  const button = page.getByRole("button", { name: "FAKE333" });
  await button.click();
  await expect(button).toHaveAttribute("aria-pressed", "true");
  await button.click();
  await expect(button).toHaveAttribute("aria-pressed", "false");
  await page.mouse.move(5, 5);
  await button.focus();
  await expect(highlight).toHaveAttribute("data-icao", "F00003");
  await page.keyboard.press("Enter");
  await expect(button).toHaveAttribute("aria-pressed", "true");
  await page.keyboard.press("Escape");
  await expect(button).toHaveAttribute("aria-pressed", "false");
});

test("the map zooms, moves and resets, and points to what is outside", async ({ page }) => {
  await track(page);
  const map = page.getByRole("group", { name: /^Map of aircraft/ });
  const land = page.getByTestId("coast");
  // What the coastlines show, once they have been drawn: that is done with the next picture.
  const shown = async () => {
    await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
    return land.getAttribute("data-view");
  };
  const before = await shown();
  await map.focus();
  for (let i = 0; i < 8; i++) await page.keyboard.press("+");
  for (let i = 0; i < 12; i++) await page.keyboard.press("ArrowRight");
  const moved = await shown();
  expect(moved).not.toBe(before);
  await row(page, "TEST1").hover();
  await expect(page.getByTestId("edge-arrow")).toContainText("TEST1");
  expect(await shown()).toBe(moved); // pointing doesn't move the map
  await page.mouse.move(5, 5);

  // Dragging doesn't pin what it ends on.
  await page.getByRole("button", { name: "Reset" }).click();
  await expect(land).not.toHaveAttribute("data-view", moved!);
  const at = (await symbol(page, "F00001").locator(".hit").boundingBox())!;
  await page.mouse.move(at.x + 14, at.y + 14);
  await page.mouse.down();
  await page.mouse.move(at.x + 74, at.y + 44, { steps: 5 });
  await page.mouse.up();
  await page.mouse.move(5, 5);
  await expect(page.getByTestId("highlight")).toHaveCount(0);

  // The radio wasn't tuned by any of these keys.
  await expect(status(page)).toContainText("Tracking");
});

test("changing tabs leaves the radio alone, and is remembered", async ({ page }) => {
  await tab(page, "Receiver").focus();
  await page.keyboard.press("ArrowRight");
  await expect(tab(page, "Aircraft")).toBeFocused();
  await expect(tab(page, "Aircraft")).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("tabpanel", { name: "Aircraft" })).toBeVisible();
  await expect(page.getByRole("tabpanel", { name: "Receiver" })).toBeHidden();
  await expect(start(page)).toBeVisible();
  for (const key of ["s", "p", "]", "f"]) await page.keyboard.press(key); // not in this tab
  const help = await page.getByRole("button", { name: "Shortcuts" }).boundingBox();
  expect(help!.x + help!.width).toBeLessThanOrEqual(1280);
  await page.waitForTimeout(300); // for the preferences to be stored
  await page.reload();
  await expect(tab(page, "Aircraft")).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("Tab");
  await tab(page, "Aircraft").focus();
  await page.keyboard.press("Home");
  await expect(frequency(page)).toHaveValue("100.100");
  // The waterfall goes on as before.
  await expect.poll(async () => Number(await page.getByTestId("rows").textContent())).toBeGreaterThan(process.env.CI ? 10 : 27);
  await expect(page.getByTestId("channel")).toBeVisible();
});

test("listening to airband ends tracking and opens the receiver", async ({ page }) => {
  await track(page);
  await expect(page.getByText("the map stops updating")).toBeVisible();
  await page.getByRole("button", { name: "Listen to airband" }).click();
  await expect(tab(page, "Receiver")).toHaveAttribute("aria-selected", "true");
  await expect(frequency(page)).toHaveValue("121.500");
  await expect(page.getByLabel("Mode")).toHaveValue("am");
  await tab(page, "Aircraft").click();
  await expect(start(page)).toBeVisible();
});

test("shows the user and distances once the location is known", async ({ page }) => {
  await tab(page, "Aircraft").click();
  await page.getByRole("button", { name: "Enter location" }).click();
  await page.getByLabel("Latitude").fill("51.0 N");
  await page.getByLabel("Longitude").fill("1.9 E");
  await page.getByRole("button", { name: "Save location" }).click();
  await expect(page.getByTestId("home")).toBeVisible();
  await expect(page.locator(".ring").first()).toBeAttached();
  await page.waitForTimeout(300); // for the preferences to be stored
  await page.reload(); // now it is known from the start
  await expect(page.locator(".ring").first()).toBeAttached();
  await start(page).click();
  await expect(row(page, "TEST1").getByRole("cell").nth(4)).toHaveText(/^\d+(\.\d)?$/, { timeout: 20_000 });
  await page.getByRole("button", { name: "Change location" }).click();
  await page.getByRole("button", { name: "Forget it" }).click();
  await expect(page.getByTestId("home")).toHaveCount(0);
  await stop(page).click();
  await expect(start(page)).toBeVisible();
});
