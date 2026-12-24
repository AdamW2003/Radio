import { describe, expect, it } from "vitest";
import { colormapTable, COLORMAPS } from "./colormaps";
import {
  compass, formatBytes, formatCountdown, formatDuration, formatFreqInput, formatMHz, parseDegrees, parseFreq,
} from "./format"; // prettier-ignore
import { PictureBuffer } from "./picture";
import { parseAudio, parsePictureLines, parseRow, type ModeInfo, type Row } from "./protocol";
import { Trace } from "./trace";
import {
  bandwidthFor, binsAt, clampFreq, clampView, follow, freqAt, fullView, passband, snap, stepFrom,
  ticks, xAt, zoomAt,
} from "./view"; // prettier-ignore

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

describe("tuning", () => {
  const nbfm: ModeInfo = {
    name: "nbfm", default_bandwidth: 12500, min_bandwidth: 3000, max_bandwidth: 50000,
    step: 12500, side: 0, near: 0, far_ratio: 0.5,
  }; // prettier-ignore
  const lsb: ModeInfo = { ...nbfm, name: "lsb", side: -1, near: 300, far_ratio: 0.45 };

  it("steps along the grid from anywhere", () => {
    expect(stepFrom(145_800_000, 12_500, 1)).toBe(145_812_500);
    expect(stepFrom(145_803_000, 12_500, 1)).toBe(145_812_500);
    expect(stepFrom(145_803_000, 12_500, -1)).toBe(145_800_000);
    expect(stepFrom(5, 1000, -1)).toBe(0);
  });

  it("never gets stuck on 8.33 kHz steps", () => {
    let f = 118_000_000;
    for (let i = 0; i < 300; i++) f = stepFrom(f, 25000 / 3, 1);
    expect(f).toBe(120_500_000);
    for (let i = 0; i < 300; i++) f = stepFrom(f, 25000 / 3, -1);
    expect(f).toBe(118_000_000);
  });

  it("snaps to whole hertz", () => {
    expect(snap(121_508_000, 25000 / 3)).toBe(121_508_333);
    expect(snap(100_140_000, 100_000)).toBe(100_100_000);
  });

  it("places and measures the channel", () => {
    expect(passband(nbfm, 12_500)).toEqual([-6250, 6250]);
    expect(passband(lsb, 6000)).toEqual([-2700, -300]);
    expect(bandwidthFor(lsb, 2700)).toBe(6000);
    expect(bandwidthFor(nbfm, 1e6)).toBe(50_000);
    expect(clampFreq(200e6, band, 200e3)).toBe(101.1e6);
  });
});

it("decodes audio frames", () => {
  const buffer = new ArrayBuffer(16 + 8);
  const v = new DataView(buffer);
  v.setUint8(0, 2);
  v.setUint8(1, 1);
  v.setUint16(2, 3, true);
  v.setUint32(4, 9, true);
  v.setFloat32(8, 48000, true);
  v.setUint32(12, 2, true);
  v.setFloat32(20, 0.5, true);
  expect(parseAudio(buffer)).toMatchObject({ epoch: 3, seq: 9, rate: 48000 });
  expect([...parseAudio(buffer)!.samples]).toEqual([0, 0.5]);
  expect(parseRow(buffer)).toBeNull();
});

it("formats durations and sizes", () => {
  expect([0, 59.9, 61, 3599, 3600, 36_061].map(formatDuration)).toEqual([
    "00:00",
    "00:59",
    "01:01",
    "59:59",
    "1:00:00",
    "10:01:01",
  ]);
  expect([0, 44, 96_000, 999_600, 4.8e6, 999.6e6, 12.3e9].map(formatBytes)).toEqual([
    "0 kB",
    "1 kB",
    "96 kB",
    "1.0 MB",
    "4.8 MB",
    "1.0 GB",
    "12 GB",
  ]);
});

describe("SSTV pictures", () => {
  function frame(picture: number, first: number, lines: number[][]): ArrayBuffer {
    const width = lines[0]!.length / 3;
    const data = new Uint8Array(16 + 3 * width * lines.length);
    const v = new DataView(data.buffer);
    v.setUint8(0, 3);
    v.setUint8(1, 1);
    v.setUint16(2, width, true);
    v.setUint32(4, picture, true);
    v.setUint16(8, first, true);
    v.setUint16(10, lines.length, true);
    data.set(lines.flat(), 16);
    return data.buffer;
  }

  it("are put together from lines", () => {
    const p = new PictureBuffer(7, 2, 3);
    expect(p.add(parsePictureLines(frame(7, 1, [[1, 2, 3, 4, 5, 6]]))!)).toBe(true);
    expect([...p.rgba.slice(8, 16)]).toEqual([1, 2, 3, 255, 4, 5, 6, 255]);
    expect(p.add(parsePictureLines(frame(6, 0, [[9, 9, 9, 9, 9, 9]]))!)).toBe(false);
    expect(p.add(parsePictureLines(frame(7, 3, [[9, 9, 9, 9, 9, 9]]))!)).toBe(false);
  });

  it("keep newer lines when the earlier ones are fetched", () => {
    const p = new PictureBuffer(7, 1, 3);
    p.add(parsePictureLines(frame(7, 1, [[1, 1, 1]]))!);
    p.fill(new Uint8ClampedArray(12).fill(200), 2);
    expect([...p.rgba]).toEqual([200, 200, 200, 200, 1, 1, 1, 255, 0, 0, 0, 0]);
  });

  it("rejects frames of the wrong size or type", () => {
    const good = frame(1, 0, [[1, 2, 3]]);
    expect(parsePictureLines(good.slice(0, -1))).toBeNull();
    expect(parsePictureLines(new ArrayBuffer(4))).toBeNull();
    expect(parseRow(good)).toBeNull();
    expect(parseAudio(good)).toBeNull();
  });
});

describe("passes", () => {
  it("reads coordinates as people type them", () => {
    expect(parseDegrees("51.4779", 90)).toBe(51.4779);
    expect(parseDegrees(" -0,13 ", 180)).toBe(-0.13);
    expect(parseDegrees("0.13 W", 180)).toBe(-0.13);
    expect(parseDegrees("33.9\u00b0S", 90)).toBe(-33.9);
    for (const bad of ["", "abc", "91", "10 E", "-10 S", "1.2.3", "1e1"]) {
      expect(parseDegrees(bad, 90), bad).toBeNull();
    }
  });

  it("formats directions and countdowns", () => {
    expect([0, 44, 91, 225, 338, 359].map(compass)).toEqual(["N", "NE", "E", "SW", "N", "N"]);
    expect([5, 249, 3900, 93600, -3].map(formatCountdown)).toEqual([
      "5 s", "4 min 09 s", "1 h 05 min", "1 d 2 h", "0 s",
    ]); // prettier-ignore
  });
});
