import { expect, test } from "vitest";
import { describeImage, describeJob, describePass, mayHaveImages, whyNoImage } from "./meteor";
import type { MeteorImage, MeteorPass, RecordingEntry } from "./protocol";

const recording = (changes: Partial<RecordingEntry>): RecordingEntry => ({
  id: "a.sigmf-meta", name: "a", kind: "iq", started: "2026-12-25T08:54:41Z", bytes: 1, seconds: 1,
  center_freq: 138.15e6, sample_rate: 1.024e6, problem: null, pass: null, ...changes,
}); // prettier-ignore

test("images are looked for where a weather satellite may have been received", () => {
  const pass = { satellite: "x", name: "X", freq: 1, time: "" };
  expect(mayHaveImages(recording({}))).toBe(true);
  expect(mayHaveImages(recording({ center_freq: 100e6 }))).toBe(false);
  expect(mayHaveImages(recording({ center_freq: 138.4e6 }))).toBe(false); // only a part of the signal
  expect(mayHaveImages(recording({ pass: { ...pass, type: "lrpt" } }))).toBe(true);
  expect(mayHaveImages(recording({ pass: { ...pass, type: "sstv" } }))).toBe(false);
  expect(mayHaveImages(recording({ kind: "audio" }))).toBe(false);
  expect(mayHaveImages(recording({ problem: "it is empty" }))).toBe(false);
});

const image = (channel: number | null, height = 800): MeteorImage => ({
  file: "a.png", channel, label: channel ? `Channel ${channel}` : "Natural Color", width: 1568, height,
  on_map: true,
}); // prettier-ignore

test("passes and images are described", () => {
  const pass = { images: [image(1), image(2), image(5), image(null, 792)], missing: 0.043 } as MeteorPass;
  expect(describePass(pass)).toBe("channels 1, 2, 5, 800 lines, 4% missing");
  expect(describePass({ ...pass, images: [image(1)], missing: 0 })).toBe("channel 1, 800 lines");
  expect(describeImage(image(5))).toBe("Channel 5: heat, 10.5–11.5 µm");
  expect(describeImage(image(null))).toBe("Natural Color");
});

test("says what SatDump is doing", () => {
  const job = {
    recording: "a", running: true, step: null, progress: 0, rate: null, found: null, cancelled: false,
    problem: null, snr_db: null,
  }; // prettier-ignore
  expect(describeJob(job)).toBe("Starting SatDump");
  expect(describeJob({ ...job, rate: 72, step: "decoding" })).toBe("Decoding, at 72 kbit/s");
  expect(describeJob({ ...job, rate: 80, step: "images" })).toContain("80 kbit/s (nothing found at 72)");
});

test("the causes of having no image depend on the signal", () => {
  expect(whyNoImage(2)[0]).toBe("The signal was weak: at best 2 dB above the noise.");
  expect(whyNoImage(null)[0]).toContain("low");
  expect(whyNoImage(12)[0]).toContain("12 dB");
  for (const snr of [null, 2]) expect(whyNoImage(snr).join()).toMatch(/low.*52 cm.*gain/s);
});
