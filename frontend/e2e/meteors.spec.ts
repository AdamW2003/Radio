import { readFile, rm } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";

const frequency = (page: Page) => page.getByLabel("Frequency", { exact: true });
const tab = (page: Page, name: string) => page.getByRole("tab", { name, exact: true });
const status = (page: Page) => page.getByTestId("echo-status");
const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const rows = (page: Page) => page.getByRole("table", { name: "Echoes" }).locator("tbody tr");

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
  await page.getByLabel("Preset").selectOption("fm_broadcast"); // ends listening, too
  await expect(frequency(page)).toHaveValue("100.100");
});

test.afterEach(async ({ page }) => {
  await setLocation(page, null);
  expect(problems).toEqual([]);
});

/** Through the page's own form. Greenwich, or nowhere. */
async function setLocation(page: Page, place: [string, string] | null) {
  if (page.isClosed()) return;
  await tab(page, "Meteors").click();
  await tab(page, "Setup").click();
  const change = button(page, "Change location");
  if (await change.isVisible()) await change.click();
  if (place) {
    await page.getByLabel("Latitude").fill(place[0]);
    await page.getByLabel("Longitude").fill(place[1]);
    await button(page, "Save location").click();
    await expect(change).toBeVisible();
  } else if (await button(page, "Forget it").isVisible()) {
    await button(page, "Forget it").click();
    await expect(button(page, "Forget it")).toHaveCount(0);
  }
}

test("listens to a transmitter, explains an echo, and gives the radio back", async ({ page }) => {
  test.setTimeout(60_000);
  await tab(page, "Meteors").click();
  await expect(status(page)).toContainText("Not listening");
  await expect(button(page, "Start listening")).toBeDisabled(); // no location, so no suggestion
  await expect(page.getByText("Choose a transmitter in Setup.")).toBeVisible();

  await tab(page, "Setup").click();
  await page.getByRole("radio", { name: /GRAVES/ }).check();
  await expect(page.getByTestId("antenna")).toContainText("50 cm");
  await expect(page.getByText("Retunes the radio.")).toBeVisible();
  await button(page, "Start listening").click();
  await expect(status(page)).toContainText("Listening to GRAVES, 143.050 MHz.");
  await expect(status(page)).toContainText("Simulated radio");
  await expect(tab(page, "Echoes")).toHaveAttribute("aria-selected", "true");

  // The first simulated echoes come after 6 and 11 s.
  await expect(rows(page)).toHaveCount(2, { timeout: 20_000 });
  await expect(rows(page).last()).toContainText("Short trail");
  await expect(status(page)).toContainText(/[23] probable meteors/);

  // From the spectrum to the list, and to the details.
  const id = (await rows(page).last().getAttribute("data-echo"))!;
  await page.locator(`[data-mark="${id}"]`).click();
  await expect(rows(page).last()).toHaveClass(/highlighted/);
  await expect(page.getByTestId("echo-label")).toContainText("Short trail");
  const details = page.getByTestId("echo-details");
  await expect(details).toContainText(/Short trail\s*Inferred/);
  await expect(details).toContainText("It counts as a probable meteor.");
  await expect(details.getByTestId("echo-curve")).toHaveAttribute("points", /\d/);
  await expect(details.getByTestId("echo-picture")).toBeVisible();
  await expect(details).toContainText("can't tell where this was");
  const sound = details.getByLabel("Sound of this echo");
  await sound.evaluate((audio: HTMLAudioElement) => {
    audio.muted = true;
    return audio.play();
  });
  expect(await sound.evaluate((audio: HTMLAudioElement) => audio.duration)).toBeGreaterThan(2);
  const [clip] = await Promise.all([
    page.waitForEvent("download"),
    details.getByRole("link", { name: "Save it" }).click(),
  ]);
  expect(clip.suggestedFilename()).toMatch(/^\d{4}-\d\d-\d\dT[\d-]+\.\d\dZ_143\.050MHz\.wav$/);
  await page.mouse.move(5, 5);
  await page.keyboard.press("Escape");
  await expect(details).toHaveCount(0);

  // The keyboard does the same.
  await rows(page).last().getByRole("button").focus();
  await page.keyboard.press("Enter");
  await expect(details).toBeVisible();
  await button(page, "Close").click();

  // Another tab says what taking the radio ends.
  await tab(page, "Aircraft").click();
  await expect(page.getByText("ends listening for meteors")).toBeVisible();
  await tab(page, "Meteors").click();
  await button(page, "Stop listening").click();
  await expect(status(page)).toContainText("Not listening");
  await expect(rows(page).first()).toBeVisible(); // what was heard stays
  await expect(page.getByTestId("echoes-not-live")).toBeVisible();
  await tab(page, "Receiver").click();
  await expect(frequency(page)).toHaveValue("100.100");
});

test("tuning elsewhere ends listening, and the tab says so", async ({ page }) => {
  await tab(page, "Meteors").click();
  await tab(page, "Setup").click();
  await page.getByRole("radio", { name: /BRAMS/ }).check();
  await button(page, "Start listening").click();
  await expect(status(page)).toContainText("Listening to BRAMS");
  await tab(page, "Receiver").click();
  await frequency(page).fill("99.5");
  await page.keyboard.press("Enter");
  await tab(page, "Meteors").click();
  await expect(status(page)).toContainText("Listening ended because the radio was tuned elsewhere.");
});

test("sorts transmitters by the location and shows where echoes can come from", async ({ page }) => {
  await tab(page, "Meteors").click();
  await tab(page, "Setup").click();
  await expect(page.getByRole("heading", { name: "Europe" })).toBeVisible();
  await expect(page.getByTestId("echo-area")).toHaveCount(0);

  await setLocation(page, ["51.4779", "0"]);
  await expect(page.getByRole("radio").first()).toBeChecked(); // suggested
  await expect(page.getByTestId("echo-map")).toContainText("Where echoes can come from Calculated");
  await expect(page.getByTestId("echo-area")).toHaveAttribute("d", /^M.+Z$/);
  await expect(page.getByTestId("antenna")).toContainText("Broad side toward");
  await expect(page.getByRole("heading", { name: "Europe" })).toHaveCount(0);

  // Where there is no beacon, none is suggested, but the way out is explained.
  await setLocation(page, ["-33.8568", "151.2153"]);
  await expect(page.getByTestId("echo-area")).toHaveCount(0);
  await expect(page.getByRole("radio", { checked: true })).toHaveCount(0);
  await expect(button(page, "Start listening")).toBeDisabled();
  await expect(page.getByText("less reliable")).toBeVisible();
});

test("shows a history with gaps, and saves it without the location", async ({ page }) => {
  await setLocation(page, ["51.4779", "0"]);
  await page.getByRole("radio", { name: /GRAVES/ }).check();
  await button(page, "Start listening").click();
  await expect(status(page)).toContainText("Listening to GRAVES");
  await tab(page, "History").click();
  await expect(page.getByText("Simulated: none of this was received")).toBeVisible();
  const table = page.getByRole("table", { name: /by day and hour/ });
  await expect.poll(() => table.locator("tbody tr").count()).toBeGreaterThanOrEqual(30);
  // An hour without listening has no number, and says so.
  await expect(table.getByText("not listened").first()).toBeAttached();
  const yesterday = table.locator("tbody tr").nth(1);
  await expect(yesterday.getByRole("cell")).toHaveCount(24);
  await yesterday.getByRole("cell").nth(6).hover();
  await expect(page.getByTestId("history-readout")).toContainText(/06:00 to 07:00: \d+ probable meteors? in/);
  await expect(page.getByTestId("history-readout")).toContainText(/the median of \d+ earlier days/);
  await expect(page.locator("[data-hour]")).toHaveCount(24);

  const [file] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("link", { name: "per hour" }).click(),
  ]);
  expect(file.suggestedFilename()).toBe("simulated-meteors-hours-143.050MHz.csv");
  const text = await readFile(await file.path(), "utf8");
  expect(text).toMatch(/^hour_utc,transmitter_hz,listened_s,probable_meteors,others,per_hour\n/);
  expect(text.split("\n").length).toBeGreaterThan(900);
  expect(text).not.toContain("51.4779");
  await button(page, "Stop listening").click();
});

test("shows the showers of a place, north or south, and none of it as received", async ({ page }) => {
  await tab(page, "Meteors").click();
  await tab(page, "Showers").click();
  const table = page.getByRole("table", { name: "Showers" });
  const shower = page.getByTestId("shower");
  await page.getByLabel("Show the whole year").check();
  await expect(table.locator("tbody tr")).toHaveCount(34);
  await expect(page.getByText("Store your location in Setup")).toBeVisible();
  await expect(page.getByTestId("radiant")).toHaveCount(0);
  await expect(page.getByRole("link", { name: /International Meteor Organization/ })).toBeVisible();

  await setLocation(page, ["51.4779", "0"]);
  await tab(page, "Showers").click();
  await page.getByLabel("Show the whole year").check();
  await button(page, "Ursids").focus();
  await page.keyboard.press("Enter");
  await expect(shower).toContainText(/Ursids\s*Calculated/);
  await expect(shower).toContainText("It never sets.");
  await expect(page.getByTestId("radiant").locator("polyline.best").first()).toHaveAttribute("points", /\d/);
  await expect(page.getByTestId("rhythm")).toContainText("no sign of a shower");

  await setLocation(page, ["-33.8568", "151.2153"]);
  await tab(page, "Showers").click();
  await page.getByLabel("Show the whole year").check();
  await button(page, "Ursids").click();
  await expect(shower).toContainText("never rises here");
  await button(page, "Alpha Centaurids").click();
  await expect(shower).toContainText("Best from");
});

test("saves clips only when that is switched on, and says how many", async ({ page }) => {
  await tab(page, "Meteors").click();
  await tab(page, "Setup").click();
  const box = page.getByLabel("Save a clip of every probable meteor");
  const saved = async () => parseInt((await page.getByTestId("clips").textContent())!);
  await expect(page.getByTestId("clips")).toContainText("saved");
  await box.setChecked(false); // (a run that was interrupted may have left it on)
  const before = await saved();
  await box.check();
  await page.getByLabel("Keep at most").selectOption("100 MB");
  await page.getByRole("radio", { name: /GRAVES/ }).check();
  await button(page, "Start listening").click();
  await expect(rows(page).first()).toBeVisible({ timeout: 20_000 });
  await tab(page, "Setup").click();
  await expect.poll(saved, { timeout: 20_000 }).toBeGreaterThan(before);
  await page.reload();
  await expect(box).toBeChecked();
  await expect(page.getByLabel("Keep at most")).toHaveValue("100");
  await box.uncheck();
  await expect(box).not.toBeChecked();
  await button(page, "Stop listening").click();
  // Where playwright.config.ts has the recordings of this run.
  const own = process.env.E2E_PORT ? `-${process.env.E2E_PORT}` : "";
  await rm(`../out/e2e-recordings${own}/echoes`, { recursive: true });
});

test("listens to an FM station on a frequency of one's own", async ({ page }) => {
  await tab(page, "Meteors").click();
  await tab(page, "Setup").click();
  await page.getByRole("textbox", { name: "Frequency" }).fill("5");
  await button(page, "Use this frequency").click();
  await expect(page.getByRole("alert")).toContainText("Type a frequency");
  await page.getByRole("textbox", { name: "Frequency" }).fill("76.5");
  await button(page, "Use this frequency").click();
  await expect(page.getByTestId("own-chosen")).toContainText("76.500 MHz");
  await button(page, "Start listening").click();
  await expect(status(page)).toContainText("Listening to 76.500 MHz");
  await expect(rows(page).first()).toBeVisible({ timeout: 20_000 });
  await button(page, "Stop listening").click();
});
