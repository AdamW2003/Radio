/** The scanner's results: order, wording, and what the user has typed in. */

import { parseFreq } from "./format";
import { keepOrder } from "./order";
import type { ScanBand, ScanChannel, ScanMode, ScannerOptions, ScanSettings } from "./protocol";

export type ScanSort = "heard" | "freq";

/** Share of the looks in which it was heard, 0 to 1. */
export const share = (c: ScanChannel): number => (c.looks ? c.heard / c.looks : 0);

/** Most often heard first, or by frequency. */
export function compareChannels(a: ScanChannel, b: ScanChannel, by: ScanSort): number {
  return (by === "heard" ? share(b) - share(a) || b.heard - a.heard : 0) || a.freq - b.freq;
}

/** Frequencies in the order to show; see {@link keepOrder}. */
export function orderChannels(
  previous: readonly number[],
  channels: readonly ScanChannel[],
  by: ScanSort,
  hold: boolean,
): number[] {
  const sorted = [...channels].sort((a, b) => compareChannels(a, b, by)).map((c) => c.freq);
  return keepOrder(previous, sorted, hold);
}

/** The frequency to tune to, in MHz: 118.0083, 446.00625. */
export function formatChannel(hz: number): string {
  // A third of 25 kHz never ends; the other channel plans need five decimals at most.
  const digits = Number.isInteger(hz / 10) ? (hz / 1e6).toFixed(5).replace(/0$/, "") : null;
  return digits ?? (hz / 1e6).toFixed(4);
}

/**
 * What an 8.33 kHz channel is called, if that isn't its frequency: 118.010 for 118.0083 MHz.
 * At multiples of 25 kHz it can't be told: 118.000 and 118.005 are the same frequency.
 */
export function channelName(hz: number): string | null {
  const third = Math.round(hz / (25e3 / 3));
  if (third % 3 === 0 || Math.abs((third * 25e3) / 3 - hz) > 1) return null;
  const base = Math.floor(third / 3) * 25;
  return ((base + (third % 3 === 1 ? 10 : 15)) / 1e3).toFixed(3);
}

export function formatShare(c: ScanChannel): string {
  const percent = 100 * share(c);
  if (percent > 0 && percent < 1) return "< 1%";
  // Not 100% unless it really was heard every time.
  return `${c.heard < c.looks ? Math.min(99, Math.round(percent)) : 100}%`;
}

export const formatLooks = (c: ScanChannel): string =>
  `${c.heard} of ${c.looks} ${c.looks === 1 ? "look" : "looks"}`;

export const formatLevel = (db: number): string => `${Math.round(db)} dB`;

/** How long ago: "4 s ago", "3 min ago", "2 h ago". */
export function formatAgo(seconds: number): string {
  if (seconds < 60) return `${Math.floor(seconds)} s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  return `${Math.floor(seconds / 3600)} h ago`;
}

/** How often each frequency is looked at, as measured. */
export function formatInterval(interval_s: number | null, continuous: boolean): string {
  if (interval_s === null) return "";
  if (continuous) return `Watched without a pause, ${Math.round(1 / interval_s)} looks a second`;
  return `Each frequency is checked every ${interval_s.toFixed(1)} s`;
}

/** What has been typed in for a custom range. */
export interface CustomRange {
  from: string;
  to: string;
  mode: ScanMode;
}

/** Settings for the range, or what is wrong with it. */
export function readRange(
  range: CustomRange,
  limits: ScannerOptions["custom"],
): Pick<ScanSettings, "start_hz" | "stop_hz" | "mode"> | string {
  const [start, stop] = [parseFreq(range.from), parseFreq(range.to)];
  if (start === null || stop === null) return "Type two frequencies, such as 225 and 240";
  const { lowest_hz, highest_hz, min_width_hz, max_width_hz } = limits;
  if (start < lowest_hz || stop > highest_hz) {
    return `The dongle tunes from ${lowest_hz / 1e6} to ${highest_hz / 1e6} MHz`;
  }
  if (stop <= start) return "The second frequency must be the higher one";
  if (stop - start < min_width_hz) return `The range must be at least ${min_width_hz / 1e3} kHz wide`;
  if (stop - start > max_width_hz) return `The range can be up to ${max_width_hz / 1e6} MHz wide`;
  return { start_hz: start, stop_hz: stop, mode: range.mode };
}

/** Whether results from `band` are results for `settings`. */
export function isSameBand(band: ScanBand | null, settings: ScanSettings | null): boolean {
  if (!band || !settings || band.id !== settings.band) return false;
  return (
    band.id !== "custom" ||
    (band.start_hz === settings.start_hz &&
      band.stop_hz === settings.stop_hz &&
      band.mode === settings.mode)
  );
}

/** The channel drawn nearest to `x`, within `reach` pixels. */
export function nearestChannel(
  channels: readonly ScanChannel[],
  x: number,
  xOf: (freq: number) => number,
  reach: number,
): ScanChannel | null {
  let best: ScanChannel | null = null;
  let distance = reach;
  for (const c of channels) {
    const d = Math.abs(xOf(c.freq) - x);
    if (d <= distance) [best, distance] = [c, d];
  }
  return best;
}

/** Range of the level scale: whole tens around everything drawn, and at least 40 dB. */
export function levelRange(now: readonly (number | null)[], peak: readonly (number | null)[]): [number, number] {
  let lo = Infinity;
  let hi = -Infinity;
  for (const db of now) if (db !== null && db < lo) lo = db;
  for (const db of peak) if (db !== null && db > hi) hi = db;
  if (lo === Infinity || hi === -Infinity) return [-90, -30];
  lo = Math.floor((lo - 2) / 10) * 10;
  return [lo, Math.max(lo + 40, Math.ceil((hi + 4) / 10) * 10)];
}
