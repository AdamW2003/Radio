import { expect, test, type Page } from "@playwright/test";

/** Fraction of the waterfall's pixels that are neither background nor near-black. */
async function brightPixels(page: Page): Promise<number> {
  const shot = await page.locator("canvas.waterfall").screenshot();
  return page.evaluate(async (base64) => {
    const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
    const image = await createImageBitmap(new Blob([bytes], { type: "image/png" }));
    const canvas = new OffscreenCanvas(image.width, image.height);
    const ctx = canvas.getContext("2d")!;
    ctx.drawImage(image, 0, 0);
    const { data } = ctx.getImageData(0, 0, image.width, image.height);
    let bright = 0;
    for (let i = 0; i < data.length; i += 4) {
      if (data[i]! + data[i + 1]! + data[i + 2]! > 380) bright++;
    }
    return bright / (data.length / 4);
  }, shot.toString("base64"));
}

const problems: string[] = [];

test.beforeEach(async ({ page }) => {
  problems.length = 0;
  page.on("pageerror", (e) => problems.push(String(e)));
  page.on("console", (m) => {
    if (m.type() === "error") problems.push(m.text());
  });
  await page.goto("/");
  await expect(page.getByRole("status")).toHaveText("Connected");
});

test.afterEach(() => expect(problems).toEqual([]));

test("shows a live waterfall", async ({ page }) => {
  await expect.poll(async () => Number(await page.getByTestId("rows").textContent())).toBeGreaterThan(27);
  await expect.poll(() => brightPixels(page)).toBeGreaterThan(0.005);
  await expect(page.getByTestId("dropped")).toHaveText("0");
  await expect(page.getByTestId("span")).toHaveText("Showing 2.40 MHz");
});

test("reads out the strongest station where it belongs", async ({ page }) => {
  await page.getByLabel("Center", { exact: true }).fill("100.4");
  await page.keyboard.press("Enter");
  await expect(page.getByLabel("Center", { exact: true })).toHaveValue("100.400");
  // The simulated 100.1 MHz station is now 0.3 MHz left of center.
  const box = (await page.locator("canvas.trace").boundingBox())!;
  const x = box.x + box.width * (0.5 - 0.3 / 2.4);
  await page.mouse.move(x, box.y + 60);
  const readout = page.getByTestId("readout");
  await expect(readout).toContainText(/100\.(09|10)/);
  await expect
    .poll(async () => Number(/(-?\d+) dB/.exec((await readout.textContent())!)?.[1]))
    .toBeGreaterThan(-50);
  await page.mouse.move(box.x + box.width * 0.9, box.y + 60); // empty spectrum
  await expect
    .poll(async () => Number(/(-?\d+) dB/.exec((await readout.textContent())!)?.[1]))
    .toBeLessThan(-60);
});

test("zooms at the pointer, pans and resets", async ({ page }) => {
  const readout = page.getByTestId("readout");
  const box = (await page.locator("canvas.waterfall").boundingBox())!;
  await page.mouse.move(box.x + 300, box.y + 100);
  await expect(readout).toContainText("MHz");
  const before = parseFloat((await readout.textContent())!);
  await page.mouse.wheel(0, -200);
  await page.mouse.wheel(0, -200);
  await expect(page.getByTestId("span")).not.toHaveText("Showing 2.40 MHz");
  expect(Math.abs(parseFloat((await readout.textContent())!) - before)).toBeLessThan(0.003);

  await page.mouse.down();
  await page.mouse.move(box.x + 400, box.y + 100, { steps: 4 });
  await page.mouse.up();
  await expect
    .poll(async () => Math.abs(parseFloat((await readout.textContent())!) - before))
    .toBeLessThan(0.003); // the content moved with the pointer

  await page.getByRole("button", { name: "Show full band" }).click();
  await expect(page.getByTestId("span")).toHaveText("Showing 2.40 MHz");
});

test("changes display settings and keeps them", async ({ page }) => {
  await page.getByLabel("FFT size").selectOption("1024");
  await page.getByLabel("Colors").selectOption("viridis");
  await page.getByLabel("Floor").fill("-100");
  await expect(page.getByLabel("Auto range")).not.toBeChecked();
  await page.reload();
  await expect(page.getByLabel("FFT size")).toHaveValue("1024");
  await expect(page.getByLabel("Colors")).toHaveValue("viridis");
  await expect(page.getByLabel("Auto range")).not.toBeChecked();
});

test("applies a preset, stops and starts from the keyboard", async ({ page }) => {
  await page.getByLabel("Preset").selectOption("airband");
  await expect(page.getByLabel("Center", { exact: true })).toHaveValue("121.700");
  await expect(page.getByText("200 kHz above")).toBeVisible();
  await page.locator("header strong").click(); // leave the select box
  await page.keyboard.press("s");
  await expect(page.getByText("The radio is stopped.")).toBeVisible();
  await page.keyboard.press("s");
  await expect(page.getByRole("button", { name: "Stop" })).toBeVisible();
  await page.keyboard.press("?");
  await expect(page.getByRole("dialog")).toBeVisible();
});

test("explains a missing dongle and offers the simulated radio", async ({ page }) => {
  test.skip(process.env.RADIOKIT_HAS_DONGLE === "1", "a dongle is attached");
  await page.getByLabel("Source").selectOption("rtlsdr");
  const error = page.getByTestId("source-error");
  await expect(error).toContainText(/driver is not installed|No dongle found/);
  await expect(page.getByRole("alert")).toHaveCount(1);
  await error.getByRole("button", { name: "Use simulated radio" }).click();
  await expect(error).toBeHidden();
  await expect(page.getByRole("button", { name: "Stop" })).toBeVisible();
});
