import { expect, test, type Page } from "@playwright/test";

const frequency = (page: Page) => page.getByLabel("Frequency", { exact: true });
const tab = (page: Page, name: string) => page.getByRole("tab", { name });
const status = (page: Page) => page.getByTestId("scan-status");
const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const row = (page: Page, freq: string) => page.getByRole("row").filter({ hasText: freq });
const mark = (page: Page, hz: number) => page.locator(`path.mark[data-freq="${hz}"]`);
const band = (page: Page) => page.getByRole("combobox", { name: /^Band/ });
const table = (page: Page) => page.getByRole("table", { name: "Frequencies heard" });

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
  await page.getByLabel("Preset").selectOption("fm_broadcast"); // ends scanning, too
  await expect(frequency(page)).toHaveValue("100.100");
});

test.afterEach(() => expect(problems).toEqual([]));

/** Start with an empty list. */
async function scan(page: Page) {
  await tab(page, "Scanner").click();
  await page.getByRole("button", { name: /^(Start|Resume) scanning$/ }).click();
  await expect(button(page, "Stop scanning")).toBeVisible();
  await button(page, "Clear results").click();
  await expect(row(page, "121.5000")).toBeVisible();
}

test("finds an intermittent station, listens to it, resumes and goes back", async ({ page }) => {
  test.setTimeout(60_000);
  await tab(page, "Scanner").click();
  await expect(status(page)).toContainText("Stopped");
  await expect(page.getByText("Retunes the radio.")).toBeVisible();
  await scan(page);
  await expect(status(page)).toContainText(/Scanning .*Each frequency is checked every [\d.]+ s/);
  await expect(status(page)).toContainText("Simulated radio");

  // Heard in some of the looks, and not in others.
  const station = row(page, "119.1000");
  await expect(station).toContainText("active now", { timeout: 15_000 });
  await expect(mark(page, 119.1e6)).toHaveClass(/active/);
  await expect(station).not.toContainText("active now", { timeout: 15_000 });
  await expect(mark(page, 119.1e6)).not.toHaveClass(/active/);
  const text = await station.innerText();
  const [, percent, heard, looks] = /(\d+)%\s*(\d+) of (\d+) looks/.exec(text)!.map(Number);
  expect(heard).toBeGreaterThan(0);
  expect(heard).toBeLessThan(looks!);
  expect(percent).toBe(Math.round((100 * heard!) / looks!));

  // Highlighting, from the table to the graph and back.
  await station.hover();
  await expect(page.getByTestId("scan-label")).toContainText("119.1000 MHz");
  await expect(mark(page, 119.1e6)).toHaveClass(/chosen/);
  await mark(page, 121.5e6).hover();
  await expect(row(page, "121.5000")).toHaveClass(/highlighted/);
  await expect(station).not.toHaveClass(/highlighted/);
  await mark(page, 121.5e6).click();
  await page.mouse.move(5, 5);
  await expect(row(page, "121.5000")).toHaveClass(/highlighted/);
  await page.keyboard.press("Escape");
  await expect(row(page, "121.5000")).not.toHaveClass(/highlighted/);

  // The Receiver tab says what is going on, and still shows what the radio goes back to.
  await tab(page, "Receiver").click();
  await expect(page.getByTestId("scan-strip")).toContainText("The radio is scanning: Airband.");
  await expect(frequency(page)).toHaveValue("100.100");
  await tab(page, "Scanner").click();

  await button(page, "Listen to 119.1000 MHz").click();
  await expect(tab(page, "Receiver")).toHaveAttribute("aria-selected", "true");
  await expect(frequency(page)).toHaveValue("119.100");
  await expect(page.getByLabel("Mode")).toHaveValue("am");
  await expect(button(page, "Stop audio")).toBeVisible();
  await expect(page.getByTestId("audio-status")).toContainText("Buffer");
  await expect(page.getByTestId("scan-strip")).toHaveCount(0);

  // The list is still there, and goes on.
  await tab(page, "Scanner").click();
  await expect(status(page)).toContainText("Not live");
  await expect(page.getByTestId("scan-not-live")).toBeVisible();
  await expect(station).toBeVisible();
  await button(page, "Resume scanning").click();
  await expect(status(page)).toContainText("Scanning");
  const later = async () => Number(/of (\d+) looks/.exec((await station.textContent())!)![1]);
  await expect.poll(later).toBeGreaterThan(looks!);

  // Back to the station listened to.
  await button(page, "Stop scanning").click();
  await expect(status(page)).toContainText("Stopped");
  await tab(page, "Receiver").click();
  await expect(frequency(page)).toHaveValue("119.100");
  await button(page, "Stop audio").click();
});

test("stopping goes back to the frequency from before", async ({ page }) => {
  await scan(page);
  await button(page, "Stop scanning").click();
  await expect(status(page)).toContainText("Stopped");
  await tab(page, "Receiver").click();
  await expect(frequency(page)).toHaveValue("100.100");
  await expect(page.getByLabel("Mode")).toHaveValue("wbfm");
  await expect(page.getByTestId("scan-strip")).toHaveCount(0);
});

test("sorts, keeps rows in place, and hides what is ignored", async ({ page }) => {
  await scan(page);
  await expect(table(page).locator("tbody tr")).not.toHaveCount(1, { timeout: 15_000 });
  const heard = page.getByRole("columnheader", { name: "Heard" }).first();
  await expect(heard).toHaveAttribute("aria-sort", "descending");
  await button(page, "MHz").click();
  await expect(heard).not.toHaveAttribute("aria-sort");
  const shown = () => table(page).locator("tbody th").allTextContents();
  await expect.poll(async () => (await shown()).join() === (await shown()).sort().join()).toBe(true);

  // With the keyboard: the focus stays in the table.
  await button(page, "Ignore 121.5000 MHz").focus();
  await page.keyboard.press("Enter");
  await expect(row(page, "121.5000")).toHaveCount(0);
  await expect(mark(page, 121.5e6)).toHaveCount(0);
  await expect(page.locator(".ignore:focus")).toHaveCount(1);
  await expect(status(page)).toContainText("1 ignored");
  await tab(page, "Receiver").click();
  await tab(page, "Scanner").click();
  await expect(row(page, "121.5000")).toHaveCount(0);
  await button(page, "Show 121.5000 MHz again").click();
  await expect(row(page, "121.5000")).toBeVisible();

  await button(page, "Listen to 121.5000 MHz").focus();
  await page.keyboard.press("Enter");
  await expect(frequency(page)).toHaveValue("121.500");
  await button(page, "Stop audio").click();
});

test("other bands start a new list; a wrong range can't be scanned", async ({ page }) => {
  await scan(page);
  await band(page).selectOption("pmr446");
  await expect(row(page, "121.5000")).toBeVisible(); // nothing has changed yet
  await button(page, "Scan this band").click();
  await expect(row(page, "121.5000")).toHaveCount(0);
  await expect(status(page)).toContainText("Nothing heard yet. The whole band is watched all the time.");
  await button(page, "Stop scanning").click();

  await band(page).selectOption("custom");
  const from = page.getByRole("textbox", { name: /^From/ });
  const to = page.getByRole("textbox", { name: /^To/ });
  await to.fill("500");
  await expect(page.getByRole("alert")).toContainText("at most 60 MHz");
  await expect(button(page, "Start scanning")).toBeDisabled();
  await from.fill("145");
  await to.fill("147");
  await expect(page.getByRole("alert")).toHaveCount(0);
  await button(page, "Start scanning").click();
  await expect(row(page, "146.5250")).toBeVisible({ timeout: 10_000 });
  await button(page, "Stop scanning").click();
  await band(page).selectOption("airband");
});

test("tabs work from the keyboard and are remembered; keys act on the tab shown", async ({ page }) => {
  await tab(page, "Receiver").focus();
  await page.keyboard.press("End");
  await expect(tab(page, "Sensors")).toBeFocused();
  await page.keyboard.press("ArrowLeft");
  await expect(tab(page, "Meteors")).toBeFocused();
  await page.keyboard.press("ArrowLeft");
  await expect(tab(page, "Scanner")).toBeFocused();
  await expect(page.getByRole("tabpanel", { name: "Scanner" })).toBeVisible();
  await expect(page.getByRole("tabpanel", { name: "Receiver" })).toBeHidden();
  await page.locator("header").first().click({ position: { x: 3, y: 3 } });
  for (const key of ["s", "ArrowRight", "+", "0", "p", "f"]) await page.keyboard.press(key);
  await page.waitForTimeout(300); // for the preferences to be stored
  await page.reload();
  await expect(tab(page, "Scanner")).toHaveAttribute("aria-selected", "true");
  await expect(status(page)).toContainText("Stopped"); // opening it changes nothing
  await tab(page, "Receiver").click();
  await expect(frequency(page)).toHaveValue("100.100");
  await expect(button(page, "Stop radio")).toBeVisible();
});

test("the top bar fits into 1280 px, whatever it shows", async ({ page }) => {
  const fits = async () => {
    const last = (await button(page, "Shortcuts").boundingBox())!;
    expect(last.x + last.width).toBeLessThanOrEqual(1280);
    expect(await page.locator("header", { hasText: "radiokit" }).evaluate((h) => h.scrollWidth <= h.clientWidth)).toBe(true);
  };
  await fits();
  await button(page, "Play").click();
  await expect(page.getByTestId("audio-status")).toContainText("Buffer");
  await button(page, "Mute").click();
  await fits();
  await frequency(page).fill("1234.567891");
  await expect(button(page, "Tune")).toBeVisible();
  await fits();
  await frequency(page).fill("12x");
  await frequency(page).press("Enter");
  await expect(page.getByText("Try 100.1 or 7100k")).toBeVisible();
  await fits();
  for (const name of ["Aircraft", "Ships", "Satellites", "Scanner"]) {
    await tab(page, name).click();
    await fits();
  }
  await button(page, "Unmute").click();
  await button(page, "Stop audio").click();
});
