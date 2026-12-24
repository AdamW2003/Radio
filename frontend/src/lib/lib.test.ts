import { describe, expect, it } from "vitest";
import { colormapTable, COLORMAPS } from "./colormaps";
import { formatFreqInput, formatMHz, parseFreq } from "./format";
import { parseRow, type Row } from "./protocol";
import { Trace } from "./trace";
import { binsAt, clampView, follow, freqAt, fullView, ticks, xAt, zoomAt } from "./view";

const band = { center: 100e6, rate: 2.4e6 };

function row(values: number[], extra: Partial<Row> = {}): Row {
  return {
    epoch: 1, seq: 0, center: band.center, rate: band.rate, dbMin: -130, dbMax: 10,
    nfft: values.length,
    bins: Uint8Array.from(values, (db) => Math.round(((db + 130) / 140) * 255)),
    ...extra,
  }; // prettier-ignore
}

describe("frequencies", () => {
  it("parses what people type", () => {
    expect(parseFreq("100.1")).toBe(100_100_000);
    expect(parseFreq("433,92 MHz")).toBe(433_920_000);
    expect(parseFreq("7100k")).toBe(7_100_000);
    expect(parseFreq("145800000 Hz")).toBe(145_800_000);
    expect(parseFreq("1.09G")).toBe(1_090_000_000);
  });

  it("rejects everything else", () => {
    for (const bad of ["", "abc", "-5", "1.2.3", "100 M M", "1e9", "NaN"]) {
      expect(parseFreq(bad), bad).toBeNull();
    }
  });

  it("round-trips through the input field", () => {
    for (const hz of [100_100_000, 145_800_000, 121_500_001, 7_100_000, 0]) {
      expect(parseFreq(formatFreqInput(hz))).toBe(hz);
    }
    expect(formatFreqInput(100_100_000)).toBe("100.100");
  });

  it("shows only the decimals a step needs", () => {
    expect(formatMHz(100.5e6, 500e3)).toBe("100.5");
    expect(formatMHz(100e6, 1e6)).toBe("100");
    expect(formatMHz(145.8e6, 25)).toBe("145.80000");
  });
});

describe("view", () => {
  it("maps positions to frequencies and back", () => {
    const v = fullView(band);
    expect(freqAt(v, 0, 1000)).toBe(98.8e6);
    expect(freqAt(v, 1000, 1000)).toBe(101.2e6);
    expect(xAt(v, freqAt(v, 123, 1000), 1000)).toBeCloseTo(123);
  });

  it("keeps the frequency under the pointer in place while zooming", () => {
    const v = fullView(band);
    const f = freqAt(v, 300, 1000);
    const z = zoomAt(v, band, f, 0.25, 1e4);
    expect(z.span).toBe(0.6e6);
    expect(xAt(z, f, 1000)).toBeCloseTo(300);
  });

  it("never leaves the captured band", () => {
    expect(clampView({ center: 120e6, span: 1e6 }, band, 1e4)).toEqual({ center: 100.7e6, span: 1e6 });
    expect(zoomAt(fullView(band), band, 100e6, 5, 1e4)).toEqual(fullView(band));
    expect(zoomAt(fullView(band), band, 100e6, 1e-9, 1e4).span).toBe(1e4);
  });

  it("follows a retune", () => {
    const to = { center: 100.5e6, rate: 2.4e6 };
    const zoomedIn = { center: 100.1e6, span: 1e5 };
    expect(follow(fullView(band), band, to, 1e3)).toEqual(fullView(to));
    expect(follow(zoomedIn, band, to, 1e3)).toEqual(zoomedIn);
    expect(follow(zoomedIn, band, { ...to, center: 433e6 }, 1e3).center).toBe(433e6);
  });

  it("puts ticks on round frequencies", () => {
    const { step, freqs } = ticks(fullView(band), 1000);
    expect(step).toBe(500e3);
    expect(freqs).toEqual([99e6, 99.5e6, 100e6, 100.5e6, 101e6]);
  });

  it("covers every bin exactly once across the screen", () => {
    const seen = new Array<number>(4096).fill(0);
    for (let x = 0; x < 1000; x++) {
      const [a, b] = binsAt(fullView(band), band, 4096, x, 1000);
      for (let k = a; k <= b; k++) if (k >= 0 && k < 4096) seen[k]!++;
    }
    expect(Math.min(...seen)).toBeGreaterThanOrEqual(1);
    expect(Math.max(...seen)).toBeLessThanOrEqual(2); // a bin may straddle two pixels
  });
});

describe("rows", () => {
  it("decodes the documented layout", () => {
    const buffer = new ArrayBuffer(48 + 4);
    const v = new DataView(buffer);
    v.setUint8(0, 1);
    v.setUint8(1, 1);
    v.setUint16(2, 7, true);
    v.setUint32(4, 99, true);
    v.setFloat64(8, 100.1e6, true);
    v.setFloat64(16, 2.4e6, true);
    v.setFloat32(24, -130, true);
    v.setFloat32(28, 10, true);
    v.setUint32(32, 4, true);
    new Uint8Array(buffer, 48).set([1, 2, 3, 255]);
    const r = parseRow(buffer)!;
    expect(r).toMatchObject({ epoch: 7, seq: 99, center: 100.1e6, rate: 2.4e6, nfft: 4 });
    expect([...r.bins]).toEqual([1, 2, 3, 255]);
    v.setUint32(32, 5, true);
    expect(parseRow(buffer)).toBeNull(); // length doesn't match
    expect(parseRow(new ArrayBuffer(3))).toBeNull();
  });
});

describe("trace", () => {
  it("finds a narrow carrier when many bins share a pixel", () => {
    const values = new Array<number>(4096).fill(-90);
    values[3072] = -20; // center + rate/4
    const t = new Trace();
    t.add(row(values), 0);
    const v = fullView(band);
    const x = Math.floor(xAt(v, band.center + band.rate / 4, 500));
    expect(t.levelAt(v, x, 500)).toBeCloseTo(-20, 0);
    expect(t.levelAt(v, x + 20, 500)).toBeCloseTo(-90, 0);
  });

  it("averages power and starts over after a retune", () => {
    const t = new Trace();
    t.add(row([-60, -60]), 0.5);
    t.add(row([-60, -20]), 0.5);
    expect(t.db[1]).toBeCloseTo(-23, 0); // half the power, not the mean of the dB values
    t.add(row([-80, -80], { center: 433e6 }), 0.5);
    expect(t.db[1]).toBeCloseTo(-80, 0);
  });

  it("suggests a range around noise and signals", () => {
    const values = new Array<number>(1000).fill(-80);
    values[500] = -20;
    const t = new Trace();
    t.add(row(values), 0);
    const [lo, hi] = t.suggestRange()!;
    expect(lo).toBeCloseTo(-86, 0);
    expect(hi).toBeCloseTo(-15, 0);
  });
});

it("builds complete colormaps", () => {
  for (const { name } of COLORMAPS) {
    const table = colormapTable(name);
    expect(table.length).toBe(1024);
    expect(table.filter((_, i) => i % 4 === 3).every((a) => a === 255)).toBe(true);
  }
});
