/** The scanner's table: order and wording. */

import { formatKHz } from "./format";
import { holdOrder } from "./order";
import type { ScanBand, ScanChannel, ScanMode, ScanRange } from "./protocol";
import { STEPS } from "./view";

export type SortBy = "heard" | "freq";

export const MODE_LABELS: Record<ScanMode, string> = {
  am: "AM",
  nbfm: "Narrow FM (NBFM)",
  wbfm: "Broadcast FM (WBFM)",
};

const share = (c: ScanChannel): number => (c.looks ? c.heard / c.looks : 0);

/** Most often heard first, then by frequency; or by frequency alone. */
export function compareChannels(a: ScanChannel, b: ScanChannel, by: SortBy): number {
  return (by === "heard" ? share(b) - share(a) : 0) || a.freq - b.freq;
}

/**
 * Frequencies in the order to show. While `hold` is set, because someone is pointing at a row,
 * rows stay where they are; new ones are added below.
 */
export function orderChannels(
  previous: readonly number[],
  channels: readonly ScanChannel[],
  by: SortBy,
  hold: boolean,
): number[] {
  const sorted = [...channels].sort((a, b) => compareChannels(a, b, by)).map((c) => c.freq);
  return hold ? holdOrder(previous, sorted) : sorted;
}

const isMultiple = (value: number, of: number): boolean => {
  const k = value / of;
  return Math.abs(k - Math.round(k)) * of < 1;
};

/** Decimals (of MHz) that tell the channels of a band apart: 1 for 100 kHz, 5 for 446.00625. */
export function decimalsFor(band: ScanBand): number {
  for (let d = 1; d < 6; d++) {
    const unit = 10 ** (6 - d);
    if (isMultiple(band.first, unit) && isMultiple(band.spacing, unit)) return d;
  }
  return 4; // 8.33 kHz: 118.0083
}

/** MHz, with as many decimals as the band needs. */
export const formatChannel = (hz: number, band: ScanBand): string =>
  (hz / 1e6).toFixed(decimalsFor(band));

/** Tuning step that leads from channel to channel, or null if there is none. */
export function stepFor(band: ScanBand): number | null {
  // Steps count from 0 Hz. PMR446, for example, lies halfway between multiples of its spacing.
  const step = [band.spacing, band.spacing / 2].find((s) => isMultiple(band.first, s));
  return STEPS.find((s) => step !== undefined && Math.abs(s - step) < 1) ?? null;
}

/** Percentage of the looks. Never rounded to 0% or 100% if it isn't. */
export function formatShare(c: ScanChannel): string {
  const percent = 100 * share(c);
  if (c.heard > 0 && percent < 1) return "<1%";
  if (c.heard < c.looks && percent > 99) return ">99%";
  return `${Math.round(percent)}%`;
}

export const formatLooks = (c: ScanChannel): string => `${c.heard} of ${c.looks}`;

export const formatLevel = (db: number): string => `${Math.round(db)}`.replace("-", "\u2212");

/** How long ago, e.g. "3 s ago", "2 min ago". */
export function formatAgo(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s ago`;
  return s < 3600 ? `${Math.floor(s / 60)} min ago` : `${Math.floor(s / 3600)} h ago`;
}

/** Seconds with two significant digits: 1.2, 0.05. */
export const formatSeconds = (s: number): string => `${Number(s.toPrecision(2))} s`;

/** How often each frequency is checked, as measured. */
export function formatPace(scan: {
  continuous: boolean;
  look_s: number | null;
  revisit_s: number | null;
}): string {
  if (scan.continuous) return "The whole band is watched all the time.";
  if (scan.revisit_s === null || scan.look_s === null) return "";
  const every = formatSeconds(scan.revisit_s);
  return `Each frequency is checked every ${every}, for ${formatSeconds(scan.look_s)}.`;
}

export const describeBand = (b: ScanBand): string =>
  `${b.name}, ${b.start / 1e6}\u2013${b.stop / 1e6} MHz, channels every ${formatKHz(b.spacing).replace(" ", "\u00a0")}`;

/** What is wrong with a custom range, or null. The same rules as in radiokit itself. */
export function checkRange(
  range: ScanRange,
  limits: { min: number; max: number; max_width: number },
): string | null {
  const { start, stop } = range;
  if (Number.isNaN(start) || Number.isNaN(stop)) return "Type frequencies in MHz, such as 430.5.";
  if (start < limits.min || stop > limits.max) {
    return `The dongle tunes from ${limits.min / 1e6} to ${limits.max / 1e6} MHz.`;
  }
  if (start >= stop) return "The range has to end above its start.";
  if (stop - start > limits.max_width) {
    return `The range can be at most ${limits.max_width / 1e6} MHz wide.`;
  }
  return null;
}

/** Whether the results of `band` are those of what is selected. */
export function isSelected(band: ScanBand, id: string, range: ScanRange): boolean {
  if (band.id !== id) return false;
  return (
    id !== "custom" ||
    (band.start === range.start &&
      band.stop === range.stop &&
      band.mode === range.mode &&
      Math.abs(band.spacing - (range.spacing ?? NaN)) < 1)
  );
}

/** Range of the graph in dB: the noise near the bottom, in steps so that it seldom changes. */
export function graphRange(
  level: readonly (number | null)[],
  max: readonly (number | null)[],
): [number, number] {
  const known = level.filter((v) => v !== null).sort((a, b) => a - b);
  if (!known.length) return [-90, -30];
  const top = max.reduce<number>((best, v) => Math.max(best, v ?? -Infinity), -Infinity);
  const low = Math.floor((known[Math.floor(known.length * 0.1)]! - 3) / 5) * 5;
  return [low, Math.max(low + 30, Math.ceil((top + 6) / 5) * 5)];
}

/** The channel that is meant by pointing at `x`: the nearest, or the strongest of several there. */
export function channelAt(
  marks: readonly { freq: number; x: number; max: number }[],
  x: number,
  reach = 10,
): number | null {
  const distance = (m: { x: number }) => Math.abs(m.x - x);
  const nearest = Math.min(...marks.map(distance));
  if (nearest > reach) return null;
  const candidates = marks.filter((m) => distance(m) <= nearest + 2);
  return candidates.reduce((a, b) => (b.max > a.max ? b : a)).freq;
}
