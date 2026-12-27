import { expect, test, type Page } from "@playwright/test";

const frequency = (page: Page) => page.getByLabel("Frequency", { exact: true });
const name = (page: Page) => page.getByTestId("station-name");
const text = (page: Page) => page.getByTestId("station-text");
/** Receiving a name takes about two seconds of signal, more if the computer is busy. */
const SOON = { timeout: process.env.CI ? 60_000 : 15_000 };

const problems: string[] = [];

async function tune(page: Page, mhz: string) {
  await frequency(page).fill(mhz);
  await page.keyboard.press("Enter");
}

test.beforeEach(async ({ page }) => {
  problems.length = 0;
  page.on("pageerror", (e) => problems.push(String(e)));
  page.on("console", (m) => {
    if (m.type() === "error") problems.push(m.text());
  });
  await page.goto("/");
  await expect(page.getByRole("status")).toHaveText("Connected");
  if (await page.getByTestId("playback").isVisible()) {
    await page.getByRole("button", { name: /^Back to/ }).click(); // an earlier test failed
  }
  await page.getByLabel("Preset").selectOption("fm_broadcast");
  await expect(frequency(page)).toHaveValue("100.100");
});

test.afterEach(() => expect(problems).toEqual([]));

test("shows what the station says, and nothing of it for the next one", async ({ page }) => {
  await expect(name(page)).toHaveText("SIM ONE", SOON);
  await expect(page.getByTestId("station-type")).toHaveText("Pop music");
  await expect(text(page)).toHaveText(/^(This station is simulated|Now: Sample Song - The Test Tones)$/, SOON);

  // 99.5 MHz sends none. Nothing may be left of the other one, not even for a moment.
  await tune(page, "99.5");
  await expect(frequency(page)).toHaveValue("99.500");
  expect(await name(page).count()).toBe(0);
  await expect(text(page)).toHaveText(/^Looking for/);
  await expect(page.getByRole("button", { name: "Details" })).toBeDisabled();
  await expect(text(page)).toHaveText(/^No station name received/, SOON);

  await tune(page, "94.9");
  await expect(name(page)).toHaveText("CAFÉ SIM", SOON);
  await expect(text(page)).toHaveText("Déjà vu, señor? Größe, čaj, Øresund", SOON);
});

test("the details follow the setting for de-emphasis", async ({ page }) => {
  await expect(name(page)).toHaveText("SIM ONE", SOON);
  const button = page.getByRole("button", { name: "Details" });
  const details = page.getByTestId("station-details");
  await button.click();
  await expect(button).toHaveAttribute("aria-expanded", "true");
  await expect(details).toContainText("0F01");
  await expect(details).toContainText(/\d+% good/);
  await expect(details).toContainText("Europe (RDS)");
  const setting = page.getByLabel("De-emphasis");
  await setting.selectOption({ label: "75 µs (Americas)" });
  await expect(details).toContainText("North America (RBDS)");
  await expect(page.getByTestId("station-type")).toHaveText("Country");
  await expect(name(page)).toHaveText("SIM ONE"); // the same station
  await setting.selectOption({ label: "50 µs" });
  await expect(page.getByTestId("station-type")).toHaveText("Pop music");
  await page.keyboard.press("Escape");
  await expect(details).toHaveCount(0);
});

test("nothing moves when a text arrives", async ({ page }) => {
  for (const width of [1280, 420]) {
    await page.setViewportSize({ width, height: 800 });
    const place = async () => [
      await page.getByTestId("station").boundingBox(),
      await page.locator("canvas.waterfall").boundingBox(),
    ];
    await tune(page, "99.5");
    await expect(text(page)).toHaveText(/^Looking for/);
    const before = await place();
    await tune(page, "94.9");
    await expect(name(page)).toHaveText("CAFÉ SIM", SOON);
    await expect(text(page)).toHaveText(/^Déjà vu/, SOON);
    expect(await place()).toEqual(before);
    // The details lie over the rest, and within the window.
    await page.getByRole("button", { name: "Details" }).click();
    const box = (await page.getByTestId("station-details").boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(width);
    expect(await place()).toEqual(before);
    await page.keyboard.press("Escape");
  }
});

test("only WBFM has stations with names", async ({ page }) => {
  await expect(name(page)).toHaveText("SIM ONE", SOON);
  await page.getByLabel("Mode").selectOption("nbfm");
  await expect(page.getByTestId("station")).toHaveCount(0);
  await page.getByLabel("Mode").selectOption("wbfm");
  await expect(page.getByTestId("station")).toBeVisible();
  await page.getByRole("tab", { name: "Ships" }).click();
  await expect(page.getByTestId("station")).toHaveCount(0);
});
