import { expect, test, type Page } from "@playwright/test";

const frequency = (page: Page) => page.getByLabel("Frequency", { exact: true });
const tab = (page: Page, name: string) => page.getByRole("tab", { name });
const status = (page: Page) => page.getByTestId("tracking-status");
const row = (page: Page, name: string) => page.getByRole("row").filter({ hasText: name });
const symbol = (page: Page, mmsi: string) => page.locator(`g.ship[data-mmsi="${mmsi}"]`);
const start = (page: Page) => page.getByRole("button", { name: "Start tracking ships" });
const stop = (page: Page) => page.getByRole("button", { name: "Stop tracking" });

const FERRY = "900000001";
const TANKER = "900000002";
const NAMELESS = "900000005"; // for the first two minutes

const problems: string[] = [];

test.beforeEach(async ({ page, baseURL }) => {
  problems.length = 0;
  page.on("pageerror", (e) => problems.push(String(e)));
  page.on("console", (m) => {
    if (m.type() === "error") problems.push(m.text());
  });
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
  await tab(page, "Ships").click();
  await start(page).click();
  await expect(stop(page)).toBeVisible();
  await expect(status(page)).toContainText("Tracking 5 ships and 4 others, 8 with a position", {
    timeout: 20_000,
  });
}

test("tracks ships, links the table and the map, and goes back", async ({ page }) => {
  await tab(page, "Ships").click();
  await expect(status(page)).toContainText("Stopped"); // opening it changes nothing
  await expect(page.getByText("Retunes the radio to 162 MHz.")).toBeVisible();
  await track(page);
  await expect(status(page)).toContainText("Simulated ships");
  await expect(page.locator("g.ship")).toHaveCount(8);
  await expect(row(page, "TEST FERRY")).toContainText("passenger ship");
  await expect(row(page, "NO POSITION")).toContainText("no position");
  await expect(row(page, NAMELESS)).toContainText("name not known yet");
  await expect(page.getByText("a ship missing here doesn't mean the water is empty")).toBeVisible();

  // Told apart by shape.
  const shapes = { [FERRY]: "ship", [TANKER]: "still", "999000001": "aid", "999000002": "virtual",
    "009000001": "base", "111900001": "sar" }; // prettier-ignore
  for (const [mmsi, shape] of Object.entries(shapes)) {
    await expect(symbol(page, mmsi).locator(`[data-shape="${shape}"]`)).toHaveCount(1);
  }

  // From the table to the map, for longer than a few updates.
  await row(page, "TEST FERRY").hover();
  const highlight = page.getByTestId("highlight");
  await expect(highlight).toHaveAttribute("data-mmsi", FERRY);
  await expect(highlight).toContainText("16.0 kn");
  await expect(page.locator(".trail.full")).toHaveCount(1);
  const details = page.getByTestId("details");
  for (const text of ["TEST1", "NOWHERE", "under way using engine", "120 × 20 m", "5.4 m"]) {
    await expect(details).toContainText(text);
  }
  await page.waitForTimeout(2500);
  await expect(highlight).toHaveAttribute("data-mmsi", FERRY);

  // And back.
  await symbol(page, TANKER).hover();
  await expect(row(page, "DEMO TANKER")).toHaveClass(/highlighted/);
  await expect(row(page, "TEST FERRY")).not.toHaveClass(/highlighted/);
  await expect(details).toContainText("at anchor");
  await symbol(page, NAMELESS).hover();
  await expect(details).toContainText("name not known yet");
  await expect(highlight).toContainText("name not known yet");

  await stop(page).click();
  await expect(start(page)).toBeVisible();
  await expect(status(page)).toContainText("Not live");
  await expect(page.getByTestId("not-live")).toBeVisible();
  await expect(row(page, "TEST FERRY")).toBeVisible();
  await tab(page, "Receiver").click();
  await expect(frequency(page)).toHaveValue("100.100");
  await expect(page.getByLabel("Mode")).toHaveValue("wbfm");
});

test("the keyboard works in this tab only, which is remembered", async ({ page }) => {
  await track(page);
  const highlight = page.getByTestId("highlight");
  const button = page.getByRole("button", { name: "MOCK SAILOR" });
  await button.focus();
  await expect(highlight).toHaveAttribute("data-mmsi", "900000003");
  await page.keyboard.press("Enter");
  await expect(button).toHaveAttribute("aria-pressed", "true");
  await page.keyboard.press("Escape");
  await expect(button).toHaveAttribute("aria-pressed", "false");

  const land = page.getByTestId("coast");
  const before = await land.getAttribute("data-view");
  await page.getByRole("group", { name: /^Map of ships/ }).focus();
  for (const key of ["+", "ArrowRight"]) await page.keyboard.press(key);
  await expect(land).not.toHaveAttribute("data-view", before!);
  for (const key of ["s", "p", "f"]) await page.keyboard.press(key); // not in this tab
  await expect(status(page)).toContainText("Tracking");

  // Neither of the maps reacts to the other's keys or clicks.
  await symbol(page, TANKER).click();
  await tab(page, "Aircraft").click();
  await page.keyboard.press("Escape");
  await tab(page, "Ships").click();
  await page.mouse.move(5, 5);
  await expect(highlight).toHaveAttribute("data-mmsi", TANKER);

  await tab(page, "Ships").focus();
  await page.keyboard.press("ArrowRight");
  await expect(tab(page, "Satellites")).toBeFocused();
  await page.keyboard.press("ArrowLeft");
  await expect(page.getByRole("tabpanel", { name: "Ships" })).toBeVisible();
  await page.waitForTimeout(300); // for the preferences to be stored
  await page.reload();
  await expect(tab(page, "Ships")).toHaveAttribute("aria-selected", "true");
  await expect(status(page)).toContainText("Tracking");
});

test("changing from one task to another keeps what to go back to", async ({ page }) => {
  await track(page);
  await tab(page, "Aircraft").click();
  await expect(page.getByText("Retunes the radio to 1090 MHz and ends ship tracking.")).toBeVisible();
  await page.getByRole("button", { name: "Start tracking" }).click();
  await expect(status(page)).toContainText("Tracking", { timeout: 10_000 });
  await tab(page, "Scanner").click();
  await expect(page.getByText("Retunes the radio and ends aircraft tracking.")).toBeVisible();
  await page.getByRole("button", { name: /^(Start|Resume) scanning$/ }).click();
  await expect(page.getByRole("button", { name: "Stop scanning" })).toBeVisible();
  await tab(page, "Ships").click();
  await expect(page.getByText("Retunes the radio to 162 MHz and ends scanning.")).toBeVisible();
  await start(page).click();
  await stop(page).click();
  await expect(start(page)).toBeVisible();
  await tab(page, "Receiver").click();
  await expect(frequency(page)).toHaveValue("100.100");
  await expect(page.getByLabel("Mode")).toHaveValue("wbfm");
});

test("sorts by distance once the location is known, and rows stay under the pointer", async ({ page }) => {
  await tab(page, "Ships").click();
  await page.getByRole("button", { name: "Enter location" }).click();
  await page.getByLabel("Latitude").fill("51.35 N");
  await page.getByLabel("Longitude").fill("3.2 E");
  await page.getByRole("button", { name: "Save location" }).click();
  await expect(page.getByTestId("home")).toBeVisible();
  await track(page);
  const names = page.locator("tbody th button");
  await expect(names.first()).toHaveText("009000001"); // right there
  await expect(names.last()).toHaveText("NO POSITION");

  await row(page, "MOCK SAILOR").hover();
  await page.evaluate(() => {
    const body = document.querySelector("tbody")!;
    const order = () => [...body.querySelectorAll("tr")].map((r) => r.dataset.mmsi).join();
    const first = order();
    (window as unknown as { moved: boolean }).moved = false;
    new MutationObserver(() => {
      if (order() !== first) (window as unknown as { moved: boolean }).moved = true;
    }).observe(body, { childList: true });
  });
  await page.waitForTimeout(3000);
  expect(await page.evaluate(() => (window as unknown as { moved: boolean }).moved)).toBe(false);

  await page.getByRole("button", { name: "Change location" }).click();
  await page.getByRole("button", { name: "Forget it" }).click();
  await expect(page.getByTestId("home")).toHaveCount(0);
  await stop(page).click();
});

test("the table has room for several rows in a small window", async ({ page }) => {
  await track(page);
  const table = (await page.locator(".scroll").boundingBox())!;
  expect(table.height).toBeGreaterThan(43 + 5 * 26); // the heading and five rows
  const overflow = await page.locator(".scroll").evaluate((n) => n.scrollWidth - n.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  await stop(page).click();
});
