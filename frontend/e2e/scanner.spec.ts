import { expect, test, type Page } from "@playwright/test";

const frequency = (page: Page) => page.getByLabel("Frequency", { exact: true });
const tab = (page: Page, name: string) => page.getByRole("tab", { name });
const status = (page: Page) => page.getByTestId("scan-status");
const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const band = (page: Page) => page.getByRole("form", { name: "What to scan" }).getByRole("combobox").first();
const rows = (page: Page) => page.getByRole("table", { name: "Frequencies in use" }).locator("tbody tr");
const row = (page: Page, mhz: string) => rows(page).filter({ hasText: `${mhz} MHz` });
const mark = (page: Page, hz: number) => page.locator(`path.mark[data-freq="${hz}"]`);
const highlight = (page: Page) => page.getByTestId("scan-highlight");
const shownRows = async (page: Page) =>
  (await rows(page).allTextContents()).map((t) => /[\d.]+/.exec(t)![0]);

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
  await page.getByLabel("Preset").selectOption("fm_broadcast"); // ends scanning, too
  await expect(frequency(page)).toHaveValue("100.100");
  await tab(page, "Scanner").click();
  await expect(status(page)).toContainText("Stopped");
  await band(page).selectOption("airband");
  const clear = button(page, "Clear results"); // of an earlier test
  if (await clear.isEnabled()) await clear.click();
  await expect(clear).toBeDisabled();
});

test.afterEach(() => expect(problems).toEqual([]));

async function scan(page: Page) {
  await button(page, "Start scanning").click();
  await expect(button(page, "Stop scanning")).toBeVisible();
  await expect(status(page)).toContainText("Scanning");
}

test("finds stations, links the list and the graph, listens, resumes and goes back", async ({ page }) => {
  await expect(page.getByText("Retunes the radio to 118–137 MHz.")).toBeVisible();
  await scan(page);
  await expect(status(page)).toContainText("Simulated radio");
  await expect(row(page, "121.5000")).toContainText("Active now");

  // A station that only transmits now and then.
  const station = row(page, "119.7000");
  await expect(station).toContainText("Active now", { timeout: 20_000 });
  await expect(station).not.toContainText("Active now", { timeout: 20_000 });
  const [, heard, looks] = /(\d+) of (\d+) looks/.exec((await station.textContent())!)!.map(Number);
  expect(heard).toBeGreaterThan(0);
  expect(heard).toBeLessThan(looks!);
  await expect(station).toContainText(/\d+ s ago/);
  await expect(page.getByTestId("interval")).toHaveText(/^Each frequency is checked every [01]\.\d s$/);

  // From the list to the graph, and back.
  await station.hover();
  await expect(highlight(page)).toHaveAttribute("data-freq", "119700000");
  await expect(highlight(page)).toContainText("119.7000 MHz");
  await expect(station).toHaveClass(/highlighted/);
  const at = (await mark(page, 121500000).boundingBox())!;
  await page.mouse.move(at.x + at.width / 2, at.y + 40);
  await expect(row(page, "121.5000")).toHaveClass(/highlighted/);
  await expect(station).not.toHaveClass(/highlighted/);
  await expect(highlight(page)).toHaveAttribute("data-freq", "121500000");
  await page.mouse.move(5, 5);
  await expect(highlight(page)).toHaveCount(0);

  await page.getByRole("button", { name: "Listen to 119.7000 MHz" }).click();
  await expect(tab(page, "Receiver")).toHaveAttribute("aria-selected", "true");
  await expect(frequency(page)).toHaveValue("119.700");
  await expect(page.getByLabel("Mode")).toHaveValue("am");
  await expect(page.getByTestId("bandwidth")).toHaveText("8 kHz");
  await expect(page.getByTestId("audio-status")).toContainText("Buffer ");
  await expect(page.getByTestId("scanning-note")).toBeHidden();

  // The results are kept, and go on where they were.
  await tab(page, "Scanner").click();
  await expect(status(page)).toContainText("Stopped");
  await expect(status(page)).toContainText("Not live");
  await expect(page.getByTestId("scan-not-live")).toBeVisible();
  await expect(station).toContainText(/ \d+ of \d+ looks/);
  await expect(page.getByText("Active now")).toHaveCount(1); // in the legend only
  await button(page, "Resume scanning").click();
  const count = async () => Number(/of (\d+) looks/.exec((await station.textContent())!)![1]);
  await expect.poll(count).toBeGreaterThan(looks!);
  await button(page, "Stop scanning").click();
  await tab(page, "Receiver").click();
  await expect(frequency(page)).toHaveValue("119.700"); // from before it was resumed
  await button(page, "Stop audio").click();
});

test("stopping goes back to the station from before, and the receiver says what goes on", async ({ page }) => {
  await tab(page, "Receiver").click();
  await button(page, "Play").click();
  await expect(page.getByTestId("audio-status")).toContainText("Buffer ");
  await tab(page, "Scanner").click();
  await scan(page);
  await expect(page.getByTestId("audio-status")).toHaveText("Scanning");
  await tab(page, "Receiver").click();
  await expect(page.getByTestId("scanning-note")).toContainText("The radio is scanning: Airband");
  await expect(page.getByTestId("channel")).toBeHidden();
  await expect(page.getByTestId("rows")).toHaveText("0");
  await expect(frequency(page)).toHaveValue("100.100"); // hops are not tuning
  await button(page, "Record").click();
  await expect(page.getByRole("alert")).toContainText("Stop scanning to record");
  await page.getByRole("button", { name: "Dismiss" }).click();
  await page.getByTestId("scanning-note").getByRole("button").click();
  await expect(page.getByTestId("scanning-note")).toBeHidden();
  await expect(frequency(page)).toHaveValue("100.100");
  await expect(page.getByLabel("Center")).toHaveValue("100.350");
  await expect(page.getByLabel("Mode")).toHaveValue("wbfm");
  await expect(page.getByTestId("channel")).toBeVisible();
  await expect(page.getByTestId("rows")).not.toHaveText("0"); // the waterfall goes on
  await button(page, "Stop audio").click();

  // Tuning ends it as well.
  await tab(page, "Scanner").click();
  await button(page, "Resume scanning").click();
  await expect(button(page, "Stop scanning")).toBeVisible();
  await tab(page, "Receiver").click();
  await page.keyboard.press("Tab"); // out of the tabs, whose keys these also are
  await page.getByRole("tabpanel", { name: "Receiver" }).getByLabel("Colors").focus();
  await frequency(page).fill("99.5");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("scanning-note")).toBeHidden();
  await expect(frequency(page)).toHaveValue("99.500");
});

test("everything in the list works from the keyboard, and rows wait meanwhile", async ({ page }) => {
  await scan(page);
  await expect(rows(page)).toHaveCount(6, { timeout: 30_000 });
  const freq = button(page, "Frequency");
  await freq.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("columnheader", { name: "Frequency" })).toHaveAttribute("aria-sort", "ascending");
  const sorted = ["119.7000", "121.5000", "124.3500", "124.3583", "128.0167", "132.9750"];
  await expect.poll(() => shownRows(page)).toEqual(sorted);
  await expect(row(page, "124.3583")).toContainText("channel 124.360");

  // With the focus in a row, clearing and finding them again doesn't change the order.
  const heard = page.getByRole("columnheader", { name: "Heard" }).getByRole("button");
  await heard.click();
  await expect.poll(async () => (await shownRows(page))[0]).toBe("121.5000");
  const name = row(page, "128.0167").getByRole("button", { name: "128.0167 MHz", exact: true });
  await name.focus();
  await expect(highlight(page)).toHaveAttribute("data-freq", "128016667");
  const before = await shownRows(page);
  const texts = await rows(page).allTextContents();
  await page.waitForTimeout(6000);
  expect(await rows(page).allTextContents()).not.toEqual(texts); // it is still scanning
  expect(await shownRows(page)).toEqual(before);
  await expect(name).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(name).toHaveAttribute("aria-pressed", "true");
  await page.keyboard.press("Escape");
  await expect(name).toHaveAttribute("aria-pressed", "false");

  // Ignoring one moves the focus to the next.
  await freq.click();
  await page.getByRole("button", { name: "Ignore 121.5000 MHz" }).focus();
  await page.keyboard.press("Enter");
  await expect(row(page, "121.5000")).toHaveCount(0);
  await expect(mark(page, 121500000)).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Ignore 124.3500 MHz" })).toBeFocused();
  await page.getByRole("button", { name: "Show 121.5000 MHz again" }).click();
  await expect(row(page, "121.5000")).toHaveCount(1);

  await page.getByRole("button", { name: "Listen to 124.3583 MHz" }).focus();
  await page.keyboard.press("Enter");
  await expect(tab(page, "Receiver")).toHaveAttribute("aria-selected", "true");
  await expect(frequency(page)).toHaveValue("124.358333");
  await expect(page.getByTestId("audio-status")).toContainText("Buffer ");
});

test("bands, a custom range and the sensitivity", async ({ page }) => {
  await band(page).selectOption("custom");
  await page.getByLabel("From, MHz").fill("145");
  await page.getByLabel("To, MHz").fill("14");
  await button(page, "Start scanning").click();
  await expect(page.getByRole("alert")).toContainText("must be the higher one");
  await page.getByLabel("From, MHz").fill("10");
  await button(page, "Start scanning").click();
  await expect(page.getByRole("alert")).toContainText("24 to 1766 MHz");
  await page.getByLabel("From, MHz").fill("145");
  await page.getByLabel("To, MHz").fill("146.8");
  await expect(page.getByRole("alert")).toHaveCount(0);
  await page.getByLabel("Mode of the custom range").selectOption("nbfm");
  await page.keyboard.press("Tab");
  await page.getByLabel("To, MHz").press("Enter");
  await expect(row(page, "146.5200")).toContainText("Active now");
  await expect(row(page, "145.8000")).toContainText("always on", { timeout: 15_000 });
  await expect(page.getByTestId("interval")).toContainText("Watched without a pause");
  const clear = (await button(page, "Clear results").boundingBox())!;
  expect(clear.x + clear.width).toBeLessThanOrEqual(1280 - 8);

  const slider = page.getByRole("slider", { name: /Sensitivity/ });
  await slider.focus();
  for (let i = 0; i < 5; i++) await page.keyboard.press("ArrowRight");
  await expect(page.getByTestId("threshold")).toHaveText("15 dB");
  await page.waitForTimeout(1200); // for the radio's own value to arrive
  await expect(page.getByTestId("threshold")).toHaveText("15 dB");
  await expect(status(page)).toContainText("Scanning");

  // Another band is another list.
  await band(page).selectOption("pmr446");
  await expect(status(page)).toContainText("Nothing heard yet");
  await expect(rows(page)).toHaveCount(0);
  await expect(page.getByTestId("interval")).toContainText("Watched"); // it has looked at least once
  await expect(button(page, "Stop scanning")).toBeVisible();
  await button(page, "Stop scanning").click();
  await expect(button(page, "Resume scanning")).toBeVisible();
  await band(page).selectOption("airband");
  await expect(button(page, "Start scanning")).toBeVisible();
  await slider.fill("10");
});

test("the tab is remembered, changes nothing by itself, and the top bar fits", async ({ page }) => {
  const fits = async () => {
    const last = (await button(page, "Shortcuts").boundingBox())!;
    expect(last.x + last.width).toBeLessThanOrEqual(1280 - 8);
  };
  await expect(button(page, "Start scanning")).toBeVisible();
  await fits();
  for (const key of ["s", "p", "f", "a", "+", "0"]) await page.keyboard.press(key); // not in this tab
  await tab(page, "Scanner").focus();
  await page.keyboard.press("Home");
  await expect(tab(page, "Receiver")).toBeFocused();
  await expect(page.getByTestId("rows")).toBeVisible();
  await expect(frequency(page)).toHaveValue("100.100");
  await button(page, "Play").click();
  await expect(page.getByTestId("audio-status")).toContainText("Buffer ");
  await fits();
  for (const text of ["118.008333", "x"]) {
    await frequency(page).fill(text);
    if (text === "x") await page.keyboard.press("Enter");
    await fits();
  }
  await page.keyboard.press("Escape");
  await button(page, "Stop audio").click();
  await tab(page, "Receiver").focus();
  await page.keyboard.press("End");
  await expect(tab(page, "Scanner")).toBeFocused();
  await expect(page.getByRole("tabpanel", { name: "Scanner" })).toBeVisible();
  await expect(page.getByRole("tabpanel", { name: "Aircraft" })).toBeHidden();
  await page.waitForTimeout(300); // for the preferences to be stored
  await page.reload();
  await expect(tab(page, "Scanner")).toHaveAttribute("aria-selected", "true");
  await expect(status(page)).toContainText("Stopped");
});

test("tracking aircraft and scanning take turns", async ({ page }) => {
  await scan(page);
  await tab(page, "Aircraft").click();
  await page.getByRole("button", { name: "Start tracking" }).click();
  await expect(page.getByTestId("tracking-status")).toContainText("Tracking");
  await tab(page, "Scanner").click();
  await expect(status(page)).toContainText("Stopped");
  await button(page, "Resume scanning").or(button(page, "Start scanning")).click();
  await expect(button(page, "Stop scanning")).toBeVisible();
  await button(page, "Stop scanning").click();
  await tab(page, "Receiver").click();
  await expect(frequency(page)).toHaveValue("100.100");
});
