/** What the Meteors tab says about echoes and transmitters. */

import { formatMHz, UNKNOWN } from "./format";
import type { Echo, EchoRow, EchoState, EchoType, ScanState, Transmitter } from "./protocol";
import type { EchoTarget } from "./radio.svelte";

/** A type's name, and a sign for the spectrum, where there is no room for the name. */
export const ECHO_TYPES: Record<EchoType, { name: string; sign: string; explained: string }> = {
  short: { name: "Short trail", sign: "S", explained: "a trail that fades at once" },
  long: { name: "Long trail", sign: "L", explained: "a dense trail that lasts" },
  head: { name: "Head echo", sign: "H", explained: "the meteor itself, rushing by" },
  moving: { name: "Aircraft or satellite", sign: "A", explained: "slides steadily" },
  interference: { name: "Interference", sign: "I", explained: "not an echo" },
  unclear: { name: "Unclear", sign: "?", explained: "could be anything" },
};

const clock = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });
export const formatClock = (time: number): string => clock.format(time * 1000);

/** Seconds with as many digits as mean something. */
export function formatLength(s: number): string {
  return s < 0.995 ? s.toFixed(2) : s < 9.95 ? s.toFixed(1) : s.toFixed(0);
}

/** With a sign, because it can go either way. */
export function formatShift(hz: number | null): string {
  if (hz === null) return UNKNOWN;
  const n = Math.round(hz);
  return n === 0 ? "0" : n > 0 ? `+${n}` : `−${-n}`;
}

export const formatFreq = (hz: number): string => `${formatMHz(hz, 1).replace(/(\.\d{3}\d*?)0+$/, "$1")} MHz`;

/** The latest first; without `all`, only probable meteors. */
export function listEchoes(echoes: readonly Echo[], all: boolean): Echo[] {
  return echoes.filter((e) => all || e.probable).toReversed();
}

/** What the status says: a word, and the rest. */
export function describeListening(state: EchoState): { word: string; text: string } {
  if (state.status === "paused") {
    return {
      word: "Paused",
      text: "The radio is recording a satellite pass. Listening goes on afterwards.",
    };
  }
  if (state.status === "stopped") return { word: "Not listening", text: state.problem ?? "" };
  if (!state.ready) return { word: "Listening", text: "Measuring the noise first. This takes a few seconds." };
  return { word: "Listening", text: state.following ? "An echo is going on now." : "" };
}

/** How many echoes the last hour had, without making less of it than was listened to. */
export function describeHour({ last_hour: h }: EchoState): string {
  const count = `${h.probable} probable ${h.probable === 1 ? "meteor" : "meteors"}`;
  if (h.listened_s >= 3570) return `${count} in the last hour`;
  const minutes = Math.round(h.listened_s / 60);
  if (minutes < 1) return `${count} so far`;
  return `${count} in the last hour (${minutes} min of listening)`;
}

/** The transmitter that a choice means, or null for a typed frequency or one that is gone. */
export function chosenTransmitter(
  target: EchoTarget | null,
  transmitters: readonly Transmitter[],
): Transmitter | null {
  if (typeof target === "string") return transmitters.find((t) => t.id === target) ?? null;
  if (target !== null) return null;
  // Without a location nothing is known about what suits it, so nothing is suggested.
  const best = transmitters[0];
  return best?.prospect && best.prospect.score > 0.02 ? best : null;
}

/** Transmitters by region, for choosing one without a location. */
export function byRegion(transmitters: readonly Transmitter[]): [string, Transmitter[]][] {
  const regions = new Map<string, Transmitter[]>();
  for (const t of transmitters) {
    const region = t.region || (t.own ? "Your own" : "Elsewhere");
    regions.set(region, [...(regions.get(region) ?? []), t]);
  }
  return [...regions].sort(([a], [b]) => a.localeCompare(b));
}

/** Room that a broadcast takes to each side of its frequency. */
const FM_SIDE_HZ = 150e3;

/**
 * The quietest frequencies for broadcasts, by what the scanner heard in the FM band. Only what is a
 * good deal weaker than a station counts, and never two that are next to each other.
 */
export function quietChannels(scan: ScanState | null, count = 5): number[] {
  const spectrum = scan?.band?.mode === "wbfm" ? scan.spectrum : null;
  if (!spectrum || !scan?.looks) return [];
  const { low, high, max } = spectrum;
  const step = (high - low) / max.length;
  const levels = max.filter((v) => v !== null).toSorted((a, b) => a - b);
  const noise = levels[Math.floor(levels.length / 10)];
  if (noise === undefined) return [];
  const found: { freq: number; level: number }[] = [];
  for (let k = Math.ceil((low + FM_SIDE_HZ) / 1e5); k * 1e5 <= high - FM_SIDE_HZ; k++) {
    const freq = k * 1e5;
    const from = Math.floor((freq - FM_SIDE_HZ - low) / step);
    const around = max.slice(Math.max(0, from), Math.ceil((freq + FM_SIDE_HZ - low) / step));
    if (around.length === 0 || around.some((v) => v === null)) continue;
    const level = Math.max(...(around as number[]));
    if (level < noise + 6) found.push({ freq, level });
  }
  found.sort((a, b) => a.level - b.level);
  const chosen: number[] = [];
  for (const { freq } of found) {
    if (chosen.length < count && chosen.every((c) => Math.abs(c - freq) >= 2e5)) chosen.push(freq);
  }
  return chosen.sort((a, b) => a - b);
}

/** A row that is so much older than the one before it, in seconds, means that the clock was set back. */
const SET_BACK_S = 5;

/** The last minutes of the spectrum, for drawing. Rows are kept in order of time. */
export class EchoSpectrum {
  rows: EchoRow[] = [];

  constructor(private readonly seconds: number) {}

  add(row: EchoRow): void {
    let last = this.rows.at(-1);
    if (last && row.time < last.time - SET_BACK_S) {
      this.rows = [];
      last = undefined;
    }
    if (last && row.time <= last.time) return; // already here from catching up
    if (last && row.bins.length !== last.bins.length) this.rows = [];
    this.rows.push(row);
    const oldest = row.time - this.seconds;
    let gone = 0;
    while (this.rows[gone]!.time < oldest) gone++;
    if (gone > 50) this.rows.splice(0, gone);
  }

  /** Put rows from before in front of those that came in meanwhile. */
  addEarlier(rows: EchoRow[]): void {
    const first = this.rows[0];
    const setBack = rows.findLastIndex((r, i) => i > 0 && r.time < rows[i - 1]!.time - SET_BACK_S);
    const usable = rows.slice(Math.max(0, setBack));
    this.rows = [...usable.filter((r) => !first || r.time < first.time), ...this.rows];
  }

  /**
   * Draw into `rgba`: time from left to right, ending at `end`, and frequency from bottom to top.
   * Every pixel shows the strongest value that it covers. Where nothing was received it stays clear.
   */
  draw(
    rgba: Uint8ClampedArray,
    { width, height }: { width: number; height: number },
    { end, seconds, halfWidth, table }: { end: number; seconds: number; halfWidth: number; table: Uint8Array },
  ): void {
    rgba.fill(0);
    if (!width || !height) return;
    const values = new Int16Array(width * height).fill(-1);
    let before = -Infinity;
    for (const row of this.rows) {
      const right = Math.floor(((row.time - end) / seconds + 1) * width);
      // A pixel can be shorter or longer than a row. A gap longer than a row stays empty.
      const length = Math.min(row.time - before, 0.3);
      const left = Math.floor(((row.time - length - end) / seconds + 1) * width);
      before = row.time;
      if (right < 0 || left >= width) continue;
      const middle = (row.bins.length - 1) / 2;
      const perPixel = ((2 * halfWidth) / row.halfWidth) * (middle / height);
      for (let y = 0; y < height; y++) {
        const top = middle + (halfWidth / row.halfWidth) * middle - y * perPixel;
        let first = Math.ceil(top - perPixel);
        let last = Math.floor(top);
        if (last < first) first = last = Math.round(top - perPixel / 2); // a value spans many pixels
        first = Math.max(0, first);
        last = Math.min(row.bins.length - 1, last);
        let value = -1;
        for (let k = first; k <= last; k++) if (row.bins[k]! > value) value = row.bins[k]!;
        for (let x = Math.max(0, left); x <= Math.min(width - 1, Math.max(left, right - 1)); x++) {
          const at = y * width + x;
          if (value > values[at]!) values[at] = value;
        }
      }
    }
    const row = this.rows.at(-1);
    if (row) paint(rgba, values, row.floorDb, row.dbPerStep, table);
  }
}

/** Noise looks dark, and 25 dB over it are the brightest. */
const DARK_DB = 1;
const BRIGHT_DB = 25;

/** Color `values`, where -1 means nothing. */
export function paint(
  rgba: Uint8ClampedArray,
  values: ArrayLike<number>,
  floorDb: number,
  dbPerStep: number,
  table: Uint8Array,
): void {
  for (let i = 0; i < values.length; i++) {
    const value = values[i]!;
    if (value < 0) continue;
    const part = (floorDb + value * dbPerStep - DARK_DB) / (BRIGHT_DB - DARK_DB);
    const c = 4 * Math.round(255 * Math.min(1, Math.max(0, part)));
    rgba.set(table.subarray(c, c + 4), 4 * i);
  }
}
