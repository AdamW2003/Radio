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
