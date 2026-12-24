import { describe, expect, it } from "vitest";
import { holdOrder } from "./order";
import type { ScanBand, ScanChannel } from "./protocol";
import {
  channelAt,
  checkRange,
  decimalsFor,
  formatAgo,
  formatChannel,
  formatLevel,
  formatLooks,
  formatPace,
  formatShare,
  graphRange,
  isSelected,
  orderChannels,
  stepFor,
} from "./scanner";

const channel = (freq: number, heard: number, looks = 80): ScanChannel => ({
  freq,
  looks,
  heard,
  level_db: -60,
  max_db: -40,
  first_heard: 0,
  last_heard: 0,
  active: false,
  always_on: false,
});

const band = (first: number, spacing: number, id = "x"): ScanBand => ({
  id,
  name: "",
  start: first,
  stop: first + 1e6,
  first,
  spacing,
  mode: "nbfm",
  bandwidth_hz: 12.5e3,
});
const AIRBAND = band(118e6, 25e3 / 3);
const PMR = band(446.00625e6, 12.5e3);

describe("order of the channels", () => {
  const a = channel(118e6, 5);
  const b = channel(119e6, 60);
  const c = channel(120e6, 5);

  it("sorts by how often they were heard, then by frequency", () => {
    expect(orderChannels([], [c, a, b], "heard", false)).toEqual([119e6, 118e6, 120e6]);
    // By the share: channels in different slices may have had one look more or less.
    const d = channel(121e6, 6, 10);
    expect(orderChannels([], [a, c, d], "heard", false)).toEqual([121e6, 118e6, 120e6]);
  });

  it("sorts by frequency", () => {
    expect(orderChannels([], [c, b, a], "freq", false)).toEqual([118e6, 119e6, 120e6]);
  });

  it("keeps rows in place while someone points at one", () => {
    const shown = [118e6, 119e6];
    expect(orderChannels(shown, [a, b, c], "heard", true)).toEqual([118e6, 119e6, 120e6]);
    expect(orderChannels(shown, [b, c], "heard", true)).toEqual([119e6, 120e6]);
    expect(orderChannels(shown, [a, b, c], "heard", false)).toEqual([119e6, 118e6, 120e6]);
  });

  it("is the same for anything with an identity", () => {
    expect(holdOrder(["b", "a", "x"], ["a", "b", "c"])).toEqual(["b", "a", "c"]);
    expect(holdOrder([], [2, 1])).toEqual([2, 1]);
  });
});

describe("wording", () => {
  it("shows as many decimals as the channels need", () => {
    expect(formatChannel(118008333, AIRBAND)).toBe("118.0083");
    expect(formatChannel(446.00625e6, PMR)).toBe("446.00625");
    expect(formatChannel(87.6e6, band(87.5e6, 100e3))).toBe("87.6");
    expect(formatChannel(156.05e6, band(156.025e6, 25e3))).toBe("156.050");
    expect(decimalsFor(band(144e6, 12.5e3))).toBe(4);
  });

  it("gives the share of looks without exaggerating", () => {
    expect(formatShare(channel(0, 12))).toBe("15%");
    expect(formatLooks(channel(0, 12))).toBe("12 of 80");
    expect(formatShare(channel(0, 1, 1000))).toBe("<1%");
    expect(formatShare(channel(0, 999, 1000))).toBe(">99%");
    expect(formatShare(channel(0, 80))).toBe("100%");
    expect(formatShare(channel(0, 0, 0))).toBe("0%");
  });

  it("formats levels and times", () => {
    expect(formatLevel(-42.4)).toBe("\u221242");
    expect([-1, 0, 59.4, 60, 3599, 7300].map(formatAgo)).toEqual([
      "0 s ago",
      "0 s ago",
      "59 s ago",
      "1 min ago",
      "59 min ago",
      "2 h ago",
    ]);
  });

  it("says how often a frequency is checked", () => {
    const scan = { continuous: false, look_s: 0.054, revisit_s: 1.23 };
    expect(formatPace(scan)).toBe("Each frequency is checked every 1.2 s, for 0.054 s.");
    expect(formatPace({ ...scan, revisit_s: null })).toBe("");
    expect(formatPace({ ...scan, continuous: true })).toContain("watched all the time");
  });
});

describe("tuning step", () => {
  it("leads from channel to channel", () => {
    expect(stepFor(AIRBAND)).toBeCloseTo(25e3 / 3);
    expect(stepFor(band(156.025e6, 25e3))).toBe(25e3);
    expect(stepFor(PMR)).toBe(6.25e3); // the channels lie between multiples of 12.5 kHz
    expect(stepFor(band(144e6, 15e3))).toBeNull();
  });
});

describe("custom range", () => {
  const limits = { min: 24e6, max: 1766e6, max_width: 60e6 };
  const check = (start: number, stop: number) =>
    checkRange({ start, stop, mode: "am", spacing: null }, limits);

  it("is checked before it is sent", () => {
    expect(check(430e6, 440e6)).toBeNull();
    expect(check(NaN, 440e6)).toContain("MHz");
    expect(check(1e6, 30e6)).toContain("24 to 1766");
    expect(check(440e6, 430e6)).toContain("above");
    expect(check(400e6, 460.1e6)).toContain("60 MHz");
  });

  it("is a new list if anything about it changes", () => {
    const custom = band(430e6, 12.5e3, "custom");
    const same = { start: 430e6, stop: 431e6, mode: "nbfm" as const, spacing: 12.5e3 };
    expect(isSelected(custom, "custom", same)).toBe(true);
    expect(isSelected(custom, "custom", { ...same, spacing: 25e3 })).toBe(false);
    expect(isSelected(custom, "custom", { ...same, stop: 432e6 })).toBe(false);
    expect(isSelected(custom, "fm", same)).toBe(false);
    expect(isSelected(AIRBAND, "x", same)).toBe(true);
  });
});

describe("graph", () => {
  it("has the noise near the bottom and room above the strongest", () => {
    const level = Array.from({ length: 100 }, (_, i) => (i === 50 ? -31 : -76));
    expect(graphRange([null, ...level], [null, ...level])).toEqual([-80, -25]);
    expect(graphRange([-76, -75], [-76, -75])).toEqual([-80, -50]);
    expect(graphRange([null], [null])).toEqual([-90, -30]);
  });

  it("finds the channel that is pointed at", () => {
    const marks = [
      { freq: 1, x: 100, max: -60 },
      { freq: 2, x: 101, max: -40 },
      { freq: 3, x: 140, max: -30 },
    ];
    expect(channelAt(marks, 97)).toBe(2); // two in one place: the stronger one
    expect(channelAt(marks, 135)).toBe(3);
    expect(channelAt(marks, 120)).toBeNull();
    expect(channelAt([], 0)).toBeNull();
  });
});
