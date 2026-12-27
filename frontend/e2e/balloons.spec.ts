import { expect, test, type Page } from "@playwright/test";

const frequency = (page: Page) => page.getByLabel("Frequency", { exact: true });
const tab = (page: Page, name: string) => page.getByRole("tab", { name });
const status = (page: Page) => page.getByTestId("tracking-status");
const row = (page: Page, name: string) => page.getByRole("row").filter({ hasText: name });
const symbol = (page: Page, serial: string) => page.locator(`g.balloon[data-serial="${serial}"]`);
const start = (page: Page) => page.getByRole("button", { name: "Start tracking balloons" });
const stop = (page: Page) => page.getByRole("button", { name: "Stop tracking" });

const RISING = "X0000001";
const BURSTING = "X0000002"; // 50 s after the radio was started, and with instruments
const ENCRYPTED = "X0000003";
const ALONE = "X0000004"; // in another part of the band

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

/** Search the band, until it stays where most of them are. */
async function track(page: Page) {
  await tab(page, "Balloons").click();
  await start(page).click();
  await expect(status(page)).toContainText("Searching");
  await expect(status(page)).toContainText("Receiving 3 balloons on 402.700, 403.310 and 404.200 MHz", {
    timeout: 40_000,
  });
}

test("searches, stays where most are, links the table and the map, and goes back", async ({ page }) => {
  test.slow();
  await tab(page, "Balloons").click();
  await expect(status(page)).toContainText("Stopped"); // opening it changes nothing
  await expect(page.getByText("Retunes the radio to between 400 and 406 MHz.")).toBeVisible();
  await expect(page.getByText("Each dipole leg: 17.7 cm")).toBeVisible();
  await track(page);
  await expect(status(page)).toContainText("Simulated balloons");
  await expect(row(page, ENCRYPTED)).toContainText("encrypted");
  await expect(symbol(page, ENCRYPTED)).toHaveCount(0); // its position isn't known
  await expect(symbol(page, RISING).locator('[data-shape="balloon"]')).toHaveCount(1);
  await expect(symbol(page, RISING)).toContainText(/\d\d\.\d km ↑/);
  await expect(page.getByTestId("legend")).toContainText("20–30");

  // From the table to the map, for longer than a few updates.
  await row(page, RISING).hover();
  const highlight = page.getByTestId("highlight");
  await expect(highlight).toHaveAttribute("data-serial", RISING);
  await expect(highlight).toContainText("m/s");
  const received = page.getByTestId("received");
  const inferred = page.getByTestId("inferred");
  for (const text of [RISING, "402.700 MHz", "GPS time"]) await expect(received).toContainText(text);
  await expect(inferred).toContainText("ascending");
  await expect(received).not.toContainText("ascending");
  await page.waitForTimeout(2500);
  await expect(highlight).toHaveAttribute("data-serial", RISING);

  // And back. This one bursts.
  await symbol(page, BURSTING).hover();
  await expect(row(page, BURSTING)).toHaveClass(/highlighted/);
  await expect(received).toContainText("0501"); // of its instruments, as it is
  await expect(symbol(page, BURSTING).locator('[data-shape="parachute"]')).toHaveCount(1, { timeout: 60_000 });
  await expect(inferred).toContainText("burst, falling now");
  // Where it will land: a cross for each, and for this one also how sure that is.
  const landing = page.locator(`g.landing[data-landing="${BURSTING}"]`);
  await expect(landing).toHaveClass(/chosen/);
  await expect(landing).toContainText(/Landing ±\d+ km/);
  await expect(landing.locator("circle")).toHaveCount(50);
  await expect(page.getByTestId("landing-area")).toHaveCount(1);
  await expect(page.locator(`g.landing[data-landing="${RISING}"]`)).toHaveCount(1);
  await expect(page.locator(`g.landing[data-landing="${ENCRYPTED}"]`)).toHaveCount(0);
  await expect(inferred).toContainText(/Within *\d+ km of that/);
  await expect(received).not.toContainText("Landing");
  await expect(row(page, BURSTING)).toContainText("↓");

  await row(page, ENCRYPTED).hover();
  await expect(page.getByTestId("details")).toContainText("It encrypts its position");
  await expect(received).toContainText(/Latitude *–/);

  // These come with the calibration, a piece in every frame.
  await row(page, RISING).hover();
  await expect(received).toContainText("RS41-SGP", { timeout: 60_000 });
  await expect(received).toContainText(/Temperature *-?\d+\.\d °C/, { timeout: 60_000 });

  // Heard during the sweep. It stays in the list.
  await expect(row(page, ALONE)).toContainText("last position", { timeout: 40_000 });

  await stop(page).click();
  await expect(start(page)).toBeVisible();
  await expect(status(page)).toContainText("Not live");
  await expect(row(page, RISING)).toBeVisible();
  await tab(page, "Receiver").click();
  await expect(frequency(page)).toHaveValue("100.100");
  await expect(page.getByLabel("Mode")).toHaveValue("wbfm");
});

test("a frequency that is typed in skips the search", async ({ page }) => {
  await tab(page, "Balloons").click();
  const only = page.getByLabel("Only at");
  await only.fill("300");
  await start(page).click();
  await expect(page.getByRole("alert")).toContainText("Balloons are between 400.15 and 406 MHz");
  await expect(status(page)).toContainText("Stopped");
  await only.fill("405.5");
  await only.press("Enter");
  await expect(status(page)).toContainText("Receiving 1 balloon on 405.500 MHz", { timeout: 15_000 });
  // Somewhere else, without stopping first; and where there is nothing.
  await only.fill("401");
  await page.getByRole("button", { name: "Listen there" }).click();
  await expect(status(page)).toContainText("Listening around 401.000 MHz", { timeout: 10_000 });
  await only.fill("");
  await page.getByRole("button", { name: "Search again" }).click();
  await expect(status(page)).toContainText("Searching", { timeout: 10_000 });
  await stop(page).click();
  await tab(page, "Receiver").click();
  await expect(frequency(page)).toHaveValue("100.100");
});

test("changing from one task to another says so, and keeps what to go back to", async ({ page }) => {
  await tab(page, "Balloons").click();
  await start(page).click();
  await expect(stop(page)).toBeVisible();
  for (const [name, text] of [
    ["Aircraft", "Retunes the radio to 1090 MHz and ends balloon tracking."],
    ["Scanner", "Retunes the radio and ends balloon tracking."],
    ["Ships", "Retunes the radio to 162 MHz and ends balloon tracking."],
  ] as const) {
    await tab(page, name).click();
    await expect(page.getByText(text)).toBeVisible();
  }
  await page.getByRole("button", { name: "Start tracking ships" }).click();
  await expect(stop(page)).toBeVisible();
  await tab(page, "Balloons").click();
  await expect(page.getByText("between 400 and 406 MHz and ends ship tracking.")).toBeVisible();
  await start(page).click();
  await expect(status(page)).toContainText("Searching");
  await stop(page).click();
  await tab(page, "Receiver").click();
  await expect(frequency(page)).toHaveValue("100.100");
  await expect(page.getByLabel("Mode")).toHaveValue("wbfm");
});

test("says how far away and how high up they are, once the location is known", async ({ page }) => {
  await tab(page, "Balloons").click();
  await page.getByRole("button", { name: "Enter location" }).click();
  await page.getByLabel("Latitude").fill("51.35 N");
  await page.getByLabel("Longitude").fill("3.2 E");
  await page.getByRole("button", { name: "Save location" }).click();
  await expect(page.getByTestId("home")).toBeVisible();
  await page.getByLabel("Only at").fill("402.7");
  await start(page).click();
  await expect(symbol(page, RISING)).toBeVisible({ timeout: 15_000 });
  await row(page, RISING).getByRole("button").click();
  await expect(page.getByTestId("inferred")).toContainText(/Distance *\d+ km/);
  await expect(page.getByTestId("inferred")).toContainText(/Elevation *\d+° up/);
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Change location" }).click();
  await page.getByRole("button", { name: "Forget it" }).click();
  await expect(page.getByTestId("home")).toHaveCount(0);
  await stop(page).click();
});

test("everything can be reached in a narrow window", async ({ page }) => {
  await tab(page, "Balloons").click();
  await page.setViewportSize({ width: 420, height: 800 });
  const begin = (await start(page).boundingBox())!;
  expect(begin.x + begin.width).toBeLessThanOrEqual(420);
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.getByLabel("Only at").fill("402.7");
  await start(page).click();
  await expect(symbol(page, RISING)).toBeVisible({ timeout: 15_000 });
  for (const [width, height] of [[1280, 720], [800, 600], [420, 800]] as const) {
    await page.setViewportSize({ width, height });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
    for (const button of [stop(page), page.getByRole("button", { name: "Search again" }).or(page.getByRole("button", { name: "Listen there" }))]) {
      const box = (await button.boundingBox())!;
      expect(box.x + box.width).toBeLessThanOrEqual(width);
    }
    const map = (await page.getByRole("group", { name: /^Map of balloons/ }).boundingBox())!;
    expect(Math.min(map.width, map.height)).toBeGreaterThan(200);
    const table = page.locator(".scroll");
    expect(await table.evaluate((n) => n.scrollWidth - n.clientWidth)).toBeLessThanOrEqual(0);
    await row(page, RISING).scrollIntoViewIfNeeded();
    await expect(row(page, RISING)).toBeInViewport();
  } // prettier-ignore
  await stop(page).click();
});
