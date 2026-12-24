import { expect, test } from "vitest";
import type { ScanBand, ScanChannel } from "./protocol";
import {
  channelName, compareChannels, formatAgo, formatChannel, formatInterval, formatLevel, formatLooks,
  formatShare, isSameBand, levelRange, nearestChannel, orderChannels, readRange,
} from "./scanner"; // prettier-ignore

const make = (mhz: number, heard = 1, looks = 10): ScanChannel => ({
  freq: Math.round(mhz * 1e6),
  looks,
  heard,
  level_db: -60,
  peak_db: -40,
  first_s: 9,
  last_s: 3,
  active: false,
  always: false,
});

test("channels are sorted by how often they were heard, or by frequency", () => {
  const list = [make(120, 3), make(119, 3), make(118, 1), make(130, 9), make(125, 3, 5), make(126, 6, 20)];
  const by = (sort: "heard" | "freq") =>
    [...list].sort((a, b) => compareChannels(a, b, sort)).map((c) => c.freq / 1e6);
  // 125 was heard in 3 of 5 looks, which is more often than 6 of 20.
  expect(by("heard")).toEqual([130, 125, 126, 119, 120, 118]);
  expect(by("freq")).toEqual([118, 119, 120, 125, 126, 130]);
});

test("rows stay in place while someone points at them", () => {
  const first = orderChannels([], [make(118, 5), make(119, 2)], "heard", false);
  expect(first).toEqual([118e6, 119e6]);
  const later = [make(118, 5), make(119, 8), make(117, 9)];
  expect(orderChannels(first, later, "heard", true)).toEqual([118e6, 119e6, 117e6]);
  expect(orderChannels(first, later.slice(1), "heard", true)).toEqual([119e6, 117e6]);
  expect(orderChannels(first, later, "heard", false)).toEqual([117e6, 119e6, 118e6]);
});

test("frequencies are those to tune to, with the names of 8.33 kHz channels beside them", () => {
  expect(formatChannel(118_008_333)).toBe("118.0083");
  expect(formatChannel(118_016_667)).toBe("118.0167");
  expect(formatChannel(121_500_000)).toBe("121.5000");
  expect(formatChannel(446_006_250)).toBe("446.00625");
  expect(formatChannel(145_212_500)).toBe("145.2125");
  expect(channelName(118_008_333)).toBe("118.010");
  expect(channelName(118_016_667)).toBe("118.015");
  expect(channelName(118_033_333)).toBe("118.035");
  expect(channelName(136_991_667)).toBe("136.990");
  expect(channelName(118_025_000)).toBeNull();
  expect(channelName(145_212_500)).toBeNull();
});

test("how often a channel was heard is given in looks", () => {
  expect(formatShare(make(118, 12, 80))).toBe("15%");
  expect(formatLooks(make(118, 12, 80))).toBe("12 of 80 looks");
  expect(formatLooks(make(118, 1, 1))).toBe("1 of 1 look");
  expect(formatShare(make(118, 1, 900))).toBe("< 1%");
  expect(formatShare(make(118, 999, 1000))).toBe("99%");
  expect(formatShare(make(118, 1000, 1000))).toBe("100%");
  expect(formatLevel(-37.6)).toBe("-38 dB");
  expect([4.7, 60, 3599, 7300].map(formatAgo)).toEqual(["4 s ago", "1 min ago", "59 min ago", "2 h ago"]);
  expect(formatInterval(null, false)).toBe("");
  expect(formatInterval(1.234, false)).toBe("Each frequency is checked every 1.2 s");
  expect(formatInterval(0.11, true)).toBe("Watched without a pause, 9 looks a second");
});

test("a custom range is checked", () => {
  const limits = { lowest_hz: 24e6, highest_hz: 1766e6, min_width_hz: 25e3, max_width_hz: 60e6 };
  const read = (from: string, to: string) => readRange({ from, to, mode: "am" }, limits);
  expect(read("225", "240.5M")).toEqual({ start_hz: 225e6, stop_hz: 240.5e6, mode: "am" });
  expect(read("", "240")).toContain("two frequencies");
  expect(read("20", "30")).toContain("24 to 1766 MHz");
  expect(read("240", "225")).toContain("higher");
  expect(read("240", "240.01")).toContain("25 kHz");
  expect(read("240", "301")).toContain("60 MHz");
});

test("results belong to a band", () => {
  const band = { id: "airband", start_hz: 118e6, stop_hz: 137e6, mode: "am" } as ScanBand;
  expect(isSameBand(band, { band: "airband", threshold_db: 8 })).toBe(true);
  expect(isSameBand(band, { band: "fm", threshold_db: 8 })).toBe(false);
  expect(isSameBand(null, { band: "fm", threshold_db: 8 })).toBe(false);
  expect(isSameBand(band, null)).toBe(false);
  const custom = { ...band, id: "custom" as const };
  const range = { band: "custom", threshold_db: 8, start_hz: 118e6, stop_hz: 137e6 } as const;
  expect(isSameBand(custom, { ...range, mode: "am" })).toBe(true);
  expect(isSameBand(custom, { ...range, mode: "nbfm" })).toBe(false);
});

test("the graph finds what is pointed at, and its scale", () => {
  const list = [make(118), make(119), make(119.1)];
  const x = (f: number) => (f - 118e6) / 1e5; // ten pixels per MHz
  expect(nearestChannel(list, 10.4, x, 5)?.freq).toBe(119e6);
  expect(nearestChannel(list, 10.7, x, 5)?.freq).toBe(119.1e6);
  expect(nearestChannel(list, 30, x, 5)).toBeNull();
  expect(levelRange([-71, null, -30], [-60, null, -21])).toEqual([-80, -10]);
  expect(levelRange([-71], [-70])).toEqual([-80, -40]);
  expect(levelRange([null], [null])).toEqual([-90, -30]);
});
