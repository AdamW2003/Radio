import { describe, expect, it } from "vitest";
import {
  byRegion, chosenTransmitter, describeHour, describeListening, EchoSpectrum, formatFreq, formatLength,
  formatShift, listEchoes, paint, quietChannels,
} from "./echoes"; // prettier-ignore
import { parseEchoRow, parseEchoRows, type Echo, type EchoRow, type EchoState, type ScanState, type Transmitter } from "./protocol";

const echo = (id: number, probable: boolean): Echo => ({
  id, time: 1000 + id, length_s: 0.3, peak_db: 20, shift_hz: 5, drift_hz_s: null, width_hz: null,
  decay_db_s: null, sweep_hz: null, sweep_s: 0, type: probable ? "short" : "unclear", reason: "", probable, detailed: true, clip: true,
}); // prettier-ignore

const transmitter = (id: string, score: number | null, region = "Europe"): Transmitter => ({
  id, name: id, freq: 50e6, kind: "carrier", latitude: 0, longitude: 0, region, beam: null, coverage: "",
  notes: "", on_air: true, source: "", checked: null, own: false, leg_m: 1.4,
  prospect:
    score === null
      ? null
      : { score, sentence: "", distance_km: 1, bearing_deg: 0, face_deg: null, area: null },
}); // prettier-ignore

const state = (changes: Partial<EchoState>): EchoState => ({
  type: "echoes", status: "live", problem: null, history_problem: null, transmitter: null, source: "rtlsdr", ready: true,
  noise_db: -90, overloaded: false, following: 0, usual_shift_hz: null,
  last_hour: { probable: 0, others: 0, listened_s: 3600 },
  clips: { on: false, limit_mb: 500, count: 0, used_mb: 0, folder: "", problem: null }, echoes: [], ...changes,
}); // prettier-ignore

/** A row as the server packs it. */
function frame(time: number, bins: number[], halfWidth = 100): ArrayBuffer {
  const buffer = new ArrayBuffer(32 + bins.length);
  const v = new DataView(buffer);
  v.setUint8(0, 4);
  v.setUint8(1, 1);
  v.setUint16(2, bins.length, true);
  v.setUint32(4, 7, true);
  v.setFloat64(8, time, true);
  v.setFloat32(16, halfWidth, true);
  v.setFloat32(20, -5, true);
  v.setFloat32(24, 0.5, true);
  new Uint8Array(buffer, 32).set(bins);
  return buffer;
}
const row = (time: number, bins: number[], halfWidth?: number): EchoRow => parseEchoRow(frame(time, bins, halfWidth))!;

describe("rows of the spectrum", () => {
  it("are read one by one or many at once", () => {
    const one = frame(1.8e9, [1, 2, 3]);
    expect(parseEchoRow(one)).toMatchObject({ seq: 7, time: 1.8e9, halfWidth: 100, floorDb: -5, dbPerStep: 0.5 });
    const both = new Uint8Array([...new Uint8Array(one), ...new Uint8Array(frame(1.8e9 + 1, [4, 5, 6]))]);
    const rows = parseEchoRows(both.buffer);
    expect(rows.map((r) => [...r.bins])).toEqual([[1, 2, 3], [4, 5, 6]]); // prettier-ignore
    expect(parseEchoRows(both.buffer.slice(0, 40))).toHaveLength(1); // cut off
    const other = frame(0, [1]);
    new DataView(other).setUint8(0, 3);
    expect(parseEchoRow(other)).toBeNull();
  });

  it("are kept for a while, in order, and only once", () => {
    const s = new EchoSpectrum(10);
    s.add(row(100, [0]));
    s.add(row(101, [0]));
    s.addEarlier([row(98, [0]), row(99, [0]), row(100, [0])]);
    s.add(row(101, [0]));
    expect(s.rows.map((r) => r.time)).toEqual([98, 99, 100, 101]);
    for (let t = 102; t < 300; t++) s.add(row(t, [0]));
    expect(s.rows.length).toBeLessThan(70);
  });

  it("begin again when the clock is set back", () => {
    const s = new EchoSpectrum(100);
    for (const t of [1000, 1001, 1002]) s.add(row(t, [0]));
    s.add(row(400, [0]));
    s.add(row(401, [0]));
    expect(s.rows.map((r) => r.time)).toEqual([400, 401]);
    // The same in what the server has from before.
    s.addEarlier([row(999, [0]), row(1000, [0]), row(398, [0]), row(399, [0]), row(400, [0])]);
    expect(s.rows.map((r) => r.time)).toEqual([398, 399, 400, 401]);
  });

  it("are drawn with time to the right and high frequencies on top, and gaps stay clear", () => {
    const s = new EchoSpectrum(100);
    const table = Uint8Array.from({ length: 1024 }, (_, i) => (i % 4 === 3 ? 255 : i >> 2));
    // The highest of five frequencies is strong, then nothing for 5 s, then the lowest.
    s.add(row(1.25, [0, 0, 0, 0, 255]));
    s.add(row(6.25, [255, 0, 0, 0, 0]));
    const size = { width: 40, height: 5 };
    const rgba = new Uint8ClampedArray(4 * 40 * 5);
    s.draw(rgba, size, { end: 10, seconds: 10, halfWidth: 100, table });
    const at = (x: number, y: number) => [rgba[4 * (y * 40 + x)], rgba[4 * (y * 40 + x) + 3]];
    expect(at(4, 0)).toEqual([255, 255]);
    expect(at(4, 4)).toEqual([0, 255]);
    expect(at(24, 4)).toEqual([255, 255]);
    expect(at(24, 0)).toEqual([0, 255]);
    expect(at(14, 2)).toEqual([0, 0]);
    expect(at(39, 2)).toEqual([0, 0]);
  });

  it("have clear pixels where there is no value", () => {
    const rgba = new Uint8ClampedArray(8);
    paint(rgba, [-1, 200], -5, 0.5, new Uint8Array(1024).fill(9));
    expect([...rgba]).toEqual([0, 0, 0, 0, 9, 9, 9, 9]);
  });
});

describe("words", () => {
  it("say what the radio does", () => {
    expect(describeListening(state({}))).toEqual({ word: "Listening", text: "" });
    expect(describeListening(state({ ready: false })).text).toContain("Measuring");
    expect(describeListening(state({ status: "paused" })).word).toBe("Paused");
    const ended = describeListening(state({ status: "stopped", problem: "Ended." }));
    expect(ended).toEqual({ word: "Not listening", text: "Ended." });
  });

  it("never make an hour of what was less", () => {
    const hour = (probable: number, listened_s: number) =>
      describeHour(state({ last_hour: { probable, others: 0, listened_s } }));
    expect(hour(1, 3600)).toBe("1 probable meteor in the last hour");
    expect(hour(4, 600)).toBe("4 probable meteors in the last hour (10 min of listening)");
    expect(hour(0, 10)).toBe("0 probable meteors so far");
  });

  it("give numbers with sensible digits", () => {
    expect([0.123, 0.997, 3.14, 12.7].map(formatLength)).toEqual(["0.12", "1.0", "3.1", "13"]);
    expect([null, 0.2, 15.4, -15.4].map(formatShift)).toEqual(["–", "0", "+15", "−15"]);
    expect([143.05e6, 89.3e6, 49.9701e6].map(formatFreq)).toEqual(["143.050 MHz", "89.300 MHz", "49.9701 MHz"]);
  });
});

it("lists the latest first, and others only if asked for", () => {
  const all = [echo(1, true), echo(2, false), echo(3, true)];
  expect(listEchoes(all, false).map((e) => e.id)).toEqual([3, 1]);
  expect(listEchoes(all, true).map((e) => e.id)).toEqual([3, 2, 1]);
});

describe("choosing a transmitter", () => {
  it("suggests one only if the location is known and it suits", () => {
    expect(chosenTransmitter(null, [transmitter("a", 0.5), transmitter("b", 0.2)])?.id).toBe("a");
    expect(chosenTransmitter(null, [transmitter("a", null)])).toBeNull();
    expect(chosenTransmitter(null, [transmitter("a", 0)])).toBeNull();
    expect(chosenTransmitter(null, [])).toBeNull();
  });

  it("follows the choice", () => {
    const all = [transmitter("a", 0.5), transmitter("b", 0.2)];
    expect(chosenTransmitter("b", all)?.id).toBe("b");
    expect(chosenTransmitter("gone", all)).toBeNull();
    expect(chosenTransmitter({ freq: 89.3e6, kind: "fm" }, all)).toBeNull();
  });

  it("groups by region", () => {
    const all = [transmitter("a", null, "Europe"), transmitter("b", null, "Asia"), transmitter("c", null, "Europe")];
    expect(byRegion(all).map(([r, t]) => [r, t.length])).toEqual([["Asia", 1], ["Europe", 2]]); // prettier-ignore
  });
});

describe("quiet frequencies", () => {
  const scan = (stations: number[], mode = "wbfm"): ScanState => {
    const [low, high, step] = [87.5e6, 108e6, 50e3];
    const max = Array.from({ length: (high - low) / step }, (_, i) => {
      const freq = low + (i + 0.5) * step;
      return stations.some((s) => Math.abs(s - freq) < 100e3) ? -40 : -80 + (i % 3);
    });
    return { band: { mode }, looks: 5, spectrum: { low, high, level: max, max } } as unknown as ScanState;
  };

  it("are free on both sides, too", () => {
    // Stations everywhere but around 95.0 and 101.3 MHz.
    const stations: number[] = [];
    for (let f = 87.6e6; f < 108e6; f += 2e5) {
      if (Math.abs(f - 95e6) > 3e5 && Math.abs(f - 101.3e6) > 3e5) stations.push(f);
    }
    const quiet = quietChannels(scan(stations));
    expect(quiet.length).toBeGreaterThan(1);
    for (const f of quiet) expect(Math.min(...stations.map((s) => Math.abs(s - f)))).toBeGreaterThan(200e3);
  });

  it("aren't invented", () => {
    const everywhere = Array.from({ length: 103 }, (_, i) => 87.6e6 + i * 2e5);
    expect(quietChannels(scan(everywhere.filter((f) => f < 105e6)))).toSatisfy((q: number[]) => q.every((f) => f > 105e6));
    expect(quietChannels(scan([], "am"))).toEqual([]);
    expect(quietChannels(null)).toEqual([]);
  });
});
