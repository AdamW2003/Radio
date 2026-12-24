// Endurance test: listen to broadcast FM and record IQ at 2.4 MS/s with a 4096-point waterfall,
// and print every half minute what a user would notice.
//
//   node frontend/e2e/endurance.mjs MINUTES [--dongle] [--freq 100.1] [--sstv] [--keep]
//
// Run it from the repository root, after `make ui`. Uses 0.29 GB of disk per minute in
// out/endurance, deleted at the end unless --keep is given. Leave the computer alone meanwhile.
import { spawn } from "node:child_process";
import { readFileSync, rmSync } from "node:fs";
import { chromium } from "@playwright/test";

const args = process.argv.slice(2);
const has = (name) => args.includes(name);
const freq = args.includes("--freq") ? args[args.indexOf("--freq") + 1] : "100.1";
const minutes = Number(args[0]);
if (!(minutes > 0)) throw new Error("usage: endurance.mjs MINUTES [--dongle] [--freq MHZ] [--sstv] [--keep]");

const port = "8196";
const folder = "out/endurance";
const server = spawn(
  ".venv/bin/radio",
  ["ui", "--no-open", "--port", port, "--recordings", folder, ...(has("--dongle") ? [] : ["--simulate"])],
  { stdio: "ignore", env: { ...process.env, XDG_CONFIG_HOME: `${folder}/config` } }, // no location
);
const seconds = () => {
  const f = readFileSync(`/proc/${server.pid}/stat`, "utf8").split(") ")[1].split(" ");
  return (Number(f[11]) + Number(f[12])) / 100;
};
const memory = () =>
  Number(/VmRSS:\s+(\d+)/.exec(readFileSync(`/proc/${server.pid}/status`, "utf8"))[1]) / 1024;

await new Promise((r) => setTimeout(r, 2500));
const browser = await chromium.launch({
  args: ["--use-angle=gl", "--ignore-gpu-blocklist", "--enable-gpu", "--js-flags=--expose-gc"],
});
let failed = true;
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  const text = async (id) => {
    const l = page.getByTestId(id);
    return (await l.count()) ? (await l.textContent()).trim() : "0";
  };
  const tune = async (mhz) => {
    await page.getByLabel("Frequency", { exact: true }).fill(String(mhz));
    await page.keyboard.press("Enter");
  };
  await page.goto(`http://127.0.0.1:${port}/`);
  if (has("--dongle")) {
    await page.getByLabel("Source").selectOption("rtlsdr");
    await page.waitForTimeout(3000);
  }
  await page.getByLabel("Preset").selectOption("fm_broadcast");
  await page.waitForTimeout(1500);
  await tune(freq);
  await page.getByLabel("FFT size").selectOption("4096");
  if (has("--sstv")) {
    await page.getByRole("button", { name: "SSTV", exact: true }).click();
    await page.getByLabel("SSTV frequency").fill(String(Number(freq) + 0.3));
    await page.keyboard.press("Enter");
    await page.getByLabel("Decode pictures").check();
  }
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await page.waitForTimeout(3000);
  await page.getByRole("button", { name: "Record", exact: true }).click();
  await page.waitForTimeout(1000);

  const start = Date.now();
  let [cpu, at] = [seconds(), start];
  const seen = { fps: Infinity, rows: Infinity, memory: [] };
  for (let i = 1; i <= minutes * 2; i++) {
    await page.waitForTimeout(start + i * 30000 - Date.now());
    const [now, used] = [Date.now(), seconds()];
    const [fps, rows] = [Number(await text("fps")), Number(await text("rows"))];
    const heap = await page.evaluate(() => (globalThis.gc?.(), performance.memory.usedJSHeapSize / 1e6));
    seen.fps = Math.min(seen.fps, fps);
    seen.rows = Math.min(seen.rows, rows);
    seen.memory.push(memory());
    console.log(
      `${((now - start) / 60000).toFixed(1)} min  CPU ${(((used - cpu) / (now - at)) * 1e5).toFixed(0)}%` +
        `  memory ${memory().toFixed(0)} MB, page ${heap.toFixed(1)} MB  ${fps} fps  ${rows} rows/s` +
        `  dropped ${await text("dropped")}  dropouts ${await text("underruns")}` +
        `  ${(await page.getByTestId("recording").innerText()).replace(/\n/g, " ")}`,
    );
    [cpu, at] = [used, now];
    // Every 5 minutes, listen to something else in the band.
    if (i % 10 === 0) await tune(i % 20 ? Number(freq) - 0.6 : freq);
  }
  const [dropped, dropouts] = [await text("dropped"), await text("underruns")];
  const [first, last] = [seen.memory[Math.min(3, seen.memory.length - 1)], seen.memory.at(-1)];
  failed = dropped !== "0" || dropouts !== "0" || seen.rows < 27 || errors.length > 0;
  console.log(
    `${failed ? "FAILED" : "passed"}: dropped samples ${dropped}, audio dropouts ${dropouts}, at least ` +
      `${seen.fps} fps and ${seen.rows} rows/s, memory ${first.toFixed(0)} -> ${last.toFixed(0)} MB, ` +
      `page errors ${errors.length ? errors.join("; ") : "none"}`,
  );
  await page.getByRole("button", { name: "Stop recording" }).click();
  await page.waitForTimeout(1500);
} finally {
  await browser.close();
  server.kill("SIGTERM");
  await new Promise((r) => (server.exitCode === null ? server.on("exit", r) : r()));
  if (!has("--keep")) rmSync(folder, { recursive: true, force: true });
}
process.exitCode = failed ? 1 : 0;
