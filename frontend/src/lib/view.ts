import type { ModeInfo } from "./protocol";

/** Mapping between frequencies and horizontal position. All frequencies are absolute, in Hz. */

/** What the radio captures. */
export interface Band {
  center: number;
  rate: number;
}

/** The part of it on screen. */
export interface View {
  center: number;
  span: number;
}

export const fullView = (band: Band): View => ({ center: band.center, span: band.rate });

export const isFull = (view: View, band: Band): boolean => view.span >= band.rate * 0.9999;

export const freqAt = (view: View, x: number, width: number): number =>
  view.center + (x / width - 0.5) * view.span;

export const xAt = (view: View, freq: number, width: number): number =>
  ((freq - view.center) / view.span + 0.5) * width;

/** Keep a view inside the band and no narrower than `minSpan`. */
export function clampView(view: View, band: Band, minSpan: number): View {
  const span = Math.min(band.rate, Math.max(Math.min(minSpan, band.rate), view.span));
  const slack = (band.rate - span) / 2;
  const center = Math.min(band.center + slack, Math.max(band.center - slack, view.center));
  return { center, span };
}

/** Zoom by `factor` (< 1 = in) while `freq` stays where it is on screen. */
export function zoomAt(view: View, band: Band, freq: number, factor: number, minSpan: number): View {
  const span = Math.min(band.rate, Math.max(Math.min(minSpan, band.rate), view.span * factor));
  const center = freq + (view.center - freq) * (span / view.span);
  return clampView({ center, span }, band, minSpan);
}

/** The view after the captured band changed: keep looking at the same frequencies if possible. */
export function follow(view: View, from: Band, to: Band, minSpan: number): View {
  if (isFull(view, from)) return fullView(to);
  const visible = Math.abs(view.center - to.center) < to.rate / 2;
  return visible ? clampView(view, to, minSpan) : fullView(to);
}

/** Round tick frequencies about `targetPx` apart. */
export function ticks(view: View, width: number, targetPx = 110): { step: number; freqs: number[] } {
  const raw = (view.span * targetPx) / Math.max(1, width);
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw)!;
  const freqs: number[] = [];
  const end = view.center + view.span / 2;
  for (let k = Math.ceil((view.center - view.span / 2) / step); k * step <= end; k++) {
    freqs.push(k * step);
  }
  return { step, freqs };
}

/** FFT bins [first, last] drawn at pixel `x`, for a row of `nfft` bins covering `band`. */
export function binsAt(view: View, band: Band, nfft: number, x: number, width: number): [number, number] {
  const pos = (f: number) => ((f - band.center) / band.rate + 0.5) * nfft + 0.5;
  const first = Math.floor(pos(freqAt(view, x, width)));
  const last = Math.ceil(pos(freqAt(view, x + 1, width))) - 1;
  return [first, Math.max(first, last)];
}

/** Edges of the channel relative to the tuned frequency, lower first. */
export function passband(mode: ModeInfo, bandwidth: number): [number, number] {
  const far = bandwidth * mode.far_ratio;
  if (mode.side === 0) return [-far, far];
  return mode.side > 0 ? [mode.near, far] : [-far, -mode.near];
}

/** Bandwidth that puts the far edge `distance` Hz from the tuned frequency, within limits. */
export function bandwidthFor(mode: ModeInfo, distance: number): number {
  const wanted = Math.round(distance / mode.far_ratio / 100) * 100;
  return Math.min(mode.max_bandwidth, Math.max(mode.min_bandwidth, wanted));
}

/** Tuning steps on offer, Hz. */
export const STEPS = [10, 100, 1e3, 5e3, 6.25e3, 25e3 / 3, 10e3, 12.5e3, 25e3, 50e3, 100e3, 200e3, 1e6];

/** Nearest multiple of `step`, as a whole number of Hz. */
export const snap = (freq: number, step: number): number =>
  Math.round(Math.round(freq / step) * step);

/** The next multiple of `step` above (`by` = 1) or below (-1) `freq`. */
export function stepFrom(freq: number, step: number, by: 1 | -1): number {
  const k = freq / step;
  const near = Math.round(k);
  // Already on the grid (to 1 Hz, for steps like 8.33 kHz): move a whole step.
  const base = Math.abs(near * step - freq) <= 1 ? near : by > 0 ? Math.floor(k) : Math.ceil(k);
  return Math.max(0, Math.round((base + by) * step));
}

/** Keep a channel inside the band, as far as it fits. */
export function clampFreq(freq: number, band: Band, bandwidth: number): number {
  const room = Math.max(0, (band.rate - bandwidth) / 2);
  return Math.min(band.center + room, Math.max(band.center - room, freq));
}
