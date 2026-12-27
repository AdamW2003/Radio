import { chmodSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { expect, test, type Page } from "@playwright/test";

// Where playwright.config.ts has the server look for programs.
const own = process.env.E2E_PORT ? `-${process.env.E2E_PORT}` : "";
const path = (relative: string) => fileURLToPath(new URL(`../../${relative}`, import.meta.url));
const bin = path(`out/e2e-home${own}/bin`);

const tab = (page: Page, name: string) => page.getByRole("tab", { name, exact: true });
const status = (page: Page) => page.getByTestId("sensor-status");
const rows = (page: Page) => page.getByRole("table", { name: "Sensors" }).locator("tbody tr");
const row = (page: Page, text: string) => rows(page).filter({ hasText: text });
const start = (page: Page) => page.getByRole("button", { name: "Start listening" });
const stop = (page: Page) => page.getByRole("button", { name: "Stop listening" });
const band = (page: Page) => page.getByRole("combobox", { name: "Band" });
const leg = (page: Page) => page.getByRole("tabpanel", { name: "Sensors" }).getByTestId("dipole-leg");
const details = (page: Page) => page.getByTestId("sensor-details");

const TYRE = {
  model: "Ford", type: "TPMS", id: "f0000001", pressure_PSI: 34.75, temperature_C: 21, moving: 1, learn: 0,
  mic: "CHECKSUM", mod: "FSK", freq1: 433.95, freq2: 433.88, rssi: -8, snr: 25, noise: -33,
}; // prettier-ignore
const THERMOMETER = {
  model: "Nexus-TH", id: 90, channel: 1, battery_ok: 1, temperature_C: 18.5, humidity: 60,
  mod: "ASK", freq: 433.92, rssi: -20, snr: 13, noise: -33,
}; // prettier-ignore
const WEAK = { ...THERMOMETER, id: 195, channel: 2, battery_ok: 0, temperature_C: 4.1 };
/** Something that isn't harmless if it is taken for HTML, as anyone could send it. */
const RUDE = { model: "<img src=x onerror=alert(1)>", id: 1, temperature_C: 1, note: "<script>alert(1)</script>" };

const problems: string[] = [];

/** The stand-in for rtl_433 that the Python tests use, too. `traffic`: seconds until the first, and between two. */
function installRtl433(traffic: [number, number, object][]) {
  mkdirSync(bin, { recursive: true });
  const begin = `#!${path(".venv/bin/python")}\nimport sys\nsys.path.insert(0, ${JSON.stringify(path("tests"))})\n`;
  writeFileSync(`${bin}/rtl_433`, `${begin}import fake_rtl433\nsys.exit(fake_rtl433.main())\n`);
  writeFileSync(`${bin}/rtl_433.json`, JSON.stringify({ traffic }));
  chmodSync(`${bin}/rtl_433`, 0o755);
}

const removeRtl433 = () => {
  for (const name of ["rtl_433", "rtl_433.json", "rtl_433.calls"]) rmSync(`${bin}/${name}`, { force: true });
};

test.beforeEach(({ page, baseURL }) => {
  problems.length = 0;
  removeRtl433();
  page.on("dialog", (d) => problems.push(d.message()));
  page.on("pageerror", (e) => problems.push(String(e)));
  page.on("console", (m) => {
    if (m.type() === "error") problems.push(m.text());
  });
  page.on("request", (r) => {
    const { protocol, origin } = new URL(r.url());
    if (protocol.startsWith("http") && origin !== baseURL) problems.push(r.url());
  });
});

/** Forget all sensors that are named or marked, and stop listening. */
const forget = (page: Page) =>
  page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        const socket = new WebSocket(`ws://${location.host}/ws`);
        let waiting = 0;
        const send = (command: object) => socket.send(JSON.stringify({ id: ++waiting, ...command }));
        socket.onmessage = ({ data }) => {
          if (typeof data !== "string") return;
          const message = JSON.parse(data);
          if (message.type === "reply" && !--waiting) {
            socket.close();
            resolve();
          } else if (message.type === "sensors" && !waiting) {
            for (const { key, name, mine } of message.sensors) {
              if (name || mine) send({ cmd: "sensor", key, name: "", mine: false });
            }
            send({ cmd: "track", what: "sensors", on: false });
          }
        };
      }),
  );

// Nothing stays, also if a test fails: neither the program nor sensors marked as one's own.
test.afterEach(async ({ page }) => {
  if (page.url().startsWith("http")) await forget(page);
  removeRtl433();
  expect(problems).toEqual([]);
});

async function open(page: Page) {
  await page.goto("/");
  await expect(page.getByRole("status").first()).toHaveText("Connected");
  await page.getByLabel("Preset").selectOption("fm_broadcast"); // ends what another test began
  await expect(page.getByLabel("Frequency", { exact: true })).toHaveValue("100.100");
  await tab(page, "Sensors").click();
}

async function begin(page: Page) {
  await expect(start(page)).toBeEnabled({ timeout: 10_000 }); // it looks for rtl_433 every few seconds
  await start(page).click();
  await expect(stop(page)).toBeVisible();
}

async function listen(page: Page, traffic: [number, number, object][]) {
  installRtl433(traffic);
  await open(page);
  await begin(page);
}

test("without rtl_433, the tab says what to do, and notices when it is installed", async ({ page }) => {
  await open(page);
  const missing = page.getByTestId("rtl433-missing");
  // (Where the real one is installed, there is nothing to say.)
  await expect(missing.or(start(page).and(page.locator(":enabled")))).toHaveCount(1, { timeout: 10_000 });
  test.skip((await missing.count()) === 0, "rtl_433 is installed");
  await expect(missing).toContainText("sudo apt install rtl-433");
  await expect(start(page)).toBeDisabled();
  await tab(page, "Ships").click(); // the others work
  await page.getByRole("button", { name: "Start tracking ships" }).click();
  await page.getByRole("button", { name: "Stop tracking" }).click();

  await tab(page, "Sensors").click();
  installRtl433([]);
  await expect(missing).toHaveCount(0, { timeout: 10_000 });
  await expect(start(page)).toBeEnabled();
});

test("lists sensors, shows all that one sent, and goes back", async ({ page }) => {
  installRtl433([
    [0.2, 2.5, TYRE],
    [0.4, 60, THERMOMETER],
    [0.6, 60, WEAK],
    [0.8, 60, RUDE],
  ]);
  await open(page);
  await expect(status(page)).toContainText("Stopped"); // opening it changes nothing
  await expect(page.getByText("Retunes the radio.")).toBeVisible();
  await begin(page);
  await expect(status(page)).toContainText(/Listening on 433\.92 MHz 4 sensors in \d+ s\./, { timeout: 15_000 });
  await expect(leg(page)).toHaveText("Each dipole leg: 16 cm");
  await expect(row(page, "f0000001")).toContainText("2.40 bar (34.8 psi), 21.0 °C");
  await expect(row(page, "Nexus-TH").filter({ hasText: "ch 1" })).toContainText("18.5 °C, 60 %");
  await expect(row(page, "ch 2")).toContainText("low");
  await expect(row(page, "<img src=x")).toHaveCount(1); // as text

  // Sorted by a click, and the other way round by another.
  const ids = () => rows(page).locator("td:nth-child(3)").allInnerTexts();
  const by = page.getByRole("button", { name: "ID", exact: true });
  await by.click();
  await page.mouse.move(5, 5);
  await expect.poll(async () => (await ids()).map((t) => t.split(/\s/)[0])).toEqual(["1", "90", "195", "f0000001"]);
  await by.click();
  await expect(page.getByRole("columnheader", { name: "ID" })).toHaveAttribute("aria-sort", "descending");
  await page.mouse.move(5, 5);
  await expect.poll(async () => (await ids()).map((t) => t.split(/\s/)[0])).toEqual(["f0000001", "195", "90", "1"]);

  // Filtered.
  await page.getByLabel("Show", { exact: true }).selectOption("weather");
  await expect(row(page, "f0000001")).toHaveCount(0);
  await page.getByLabel("Find").fill("nexus 195");
  await expect(rows(page)).toHaveCount(1);
  await expect(page.getByText("1 of 4 shown")).toBeVisible();
  await page.getByLabel("Find").fill("nothing like that");
  await expect(page.getByText("None of the sensors in the list are like that.")).toBeVisible();
  await page.getByRole("button", { name: "Show all" }).click();
  await expect(rows(page)).toHaveCount(4);

  // Details, with charts once there is more than one value.
  await row(page, "f0000001").click();
  for (const text of ["2.40 bar (34.8 psi)", "Moving", "433.915 MHz", "learn", "-8 dBFS"]) {
    await expect(details(page)).toContainText(text);
  }
  await expect(page.getByTestId("chart")).toHaveCount(2, { timeout: 15_000 });
  await page.getByTestId("chart").first().locator("svg").hover();
  await expect(page.getByTestId("chart").first()).toContainText(/2\.40 bar \(34\.8 psi\) at /);
  await row(page, "<img src=x").click();
  await expect(details(page)).toContainText("<script>alert(1)</script>");
  await tab(page, "Sensors").focus();
  await page.keyboard.press("Escape");
  await expect(details(page)).toHaveCount(0);

  await stop(page).click();
  await expect(start(page)).toBeVisible();
  await expect(status(page)).toContainText("Not live");
  await tab(page, "Receiver").click();
  await expect(page.getByLabel("Frequency", { exact: true })).toHaveValue("100.100");
  await expect(page.getByLabel("Mode")).toHaveValue("wbfm");
});

test("a sensor can be named, marked and watched, and is forgotten again", async ({ page }) => {
  await listen(page, [[0.2, 3, TYRE], [0.4, 3, THERMOMETER]]);
  await row(page, "f0000001").click();
  // One right after the other, without waiting for the server.
  await page.getByLabel("Name", { exact: true }).fill("Front left");
  await page.keyboard.press("Enter");
  await page.getByLabel(/This one is mine/).check();
  await expect(rows(page).first()).toContainText("Front left");
  await expect(row(page, "Front left")).toContainText("mine");
  const limit = page.getByLabel(/^Warn below/);
  await limit.fill("40");
  await expect(page.getByText("Try a pressure like 2.1")).toBeVisible();
  await limit.fill("2,5");
  await expect(details(page)).toContainText("36 psi");
  await limit.press("Enter");
  await expect(row(page, "Front left")).toContainText("low pressure");
  await limit.fill("2.1");
  await limit.press("Enter");
  await expect(row(page, "Front left")).not.toContainText("low pressure");

  // Known again in another window.
  await page.waitForTimeout(300); // for the preferences to be stored
  await page.reload();
  await expect(row(page, "Front left")).toBeVisible();
  await row(page, "Front left").click();
  await page.getByLabel(/This one is mine/).uncheck();
  await page.getByLabel("Name", { exact: true }).fill("");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("button", { name: "Front left" })).toHaveCount(0);
  await stop(page).click();
});

test("an empty list is explained, and another band can be chosen", async ({ page }) => {
  await listen(page, []);
  const empty = page.getByTestId("sensors-empty");
  await expect(empty).toContainText(/Nothing heard in \d+ s on 433\.92 MHz\. That is normal\./, { timeout: 10_000 });
  await expect(empty).toContainText("some tens of meters");
  await expect(page.getByRole("link", { name: "legal note in the README" })).toHaveAttribute("href", /#legal$/);

  const other = page.getByRole("button", { name: "Listen to this band" });
  await expect(other).toHaveCount(0);
  await band(page).selectOption("868 MHz");
  await expect(leg(page)).toHaveText("Each dipole leg: 8.2 cm");
  await expect(status(page)).toContainText("433.92 MHz"); // still
  await other.click();
  await expect(status(page)).toContainText("Listening on 868 MHz");
  await expect(other).toHaveCount(0);

  await band(page).selectOption("Other frequency");
  const frequency = page.getByLabel("Frequency for sensors");
  await frequency.fill("5");
  await expect(other).toBeDisabled();
  await frequency.fill("434.4");
  await frequency.press("Enter");
  await expect(status(page)).toContainText("Listening on 434.4 MHz");

  // Another task ends it, and says so before.
  await tab(page, "Aircraft").click();
  await expect(page.getByText("Retunes the radio to 1090 MHz and ends listening for sensors.")).toBeVisible();
  await tab(page, "Sensors").click();
  await stop(page).click();
  await expect(start(page)).toBeVisible();
  await band(page).selectOption("433.92 MHz");
});
