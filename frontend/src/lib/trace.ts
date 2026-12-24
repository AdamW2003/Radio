/** Averaged spectrum for the trace, hover readout and auto-range, computed from rows. */

import type { Row } from "./protocol";
import { binsAt, type Band, type View } from "./view";

export class Trace {
  band: Band = { center: 0, rate: 1 };
  dbMin = 0;
  dbMax = 1;
  /** Averaged power per bin, in dB. */
  db = new Float32Array(0);
  private power = new Float64Array(0);
  private epoch = -1;
  private readonly toPower = new Float64Array(256);

  /**
   * Add a row. `averaging` is the weight kept from the past, 0 (none) to just under 1.
   * Averages power, not dB, so noise settles at its true level.
   */
  add(row: Row, averaging: number): void {
    const n = row.nfft;
    if (row.dbMin !== this.dbMin || row.dbMax !== this.dbMax) {
      this.dbMin = row.dbMin;
      this.dbMax = row.dbMax;
      for (let i = 0; i < 256; i++) {
        this.toPower[i] = 10 ** ((row.dbMin + (i / 255) * (row.dbMax - row.dbMin)) / 10);
      }
    }
    const { center, rate } = this.band;
    const fresh =
      n !== this.power.length ||
      row.epoch !== this.epoch ||
      row.center !== center ||
      row.rate !== rate;
    if (fresh) {
      if (n !== this.power.length) {
        this.power = new Float64Array(n);
        this.db = new Float32Array(n);
      }
      this.band = { center: row.center, rate: row.rate };
      this.epoch = row.epoch;
    }
    const keep = fresh ? 0 : averaging;
    for (let i = 0; i < n; i++) {
      const p = keep * this.power[i]! + (1 - keep) * this.toPower[row.bins[i]!]!;
      this.power[i] = p;
      this.db[i] = 10 * Math.log10(p);
    }
  }

  get empty(): boolean {
    return this.db.length === 0;
  }

  /** Strongest level drawn at pixel `x`, or null outside the band. */
  levelAt(view: View, x: number, width: number): number | null {
    const n = this.db.length;
    const [first, last] = binsAt(view, this.band, n, x, width);
    let best = -Infinity;
    for (let k = Math.max(0, first); k <= Math.min(n - 1, last); k++) {
      if (this.db[k]! > best) best = this.db[k]!;
    }
    return best === -Infinity ? null : best;
  }

  /** dB range that puts the noise floor near the bottom and the strongest signal near the top. */
  suggestRange(): [number, number] | null {
    if (this.empty) return null;
    const sorted = this.db.slice().sort();
    const floor = sorted[Math.floor(sorted.length * 0.3)]!;
    const lo = Math.max(this.dbMin, floor - 6);
    const hi = Math.min(this.dbMax, Math.max(sorted[sorted.length - 1]! + 5, lo + 35));
    return [lo, hi];
  }
}
