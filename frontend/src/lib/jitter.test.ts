import { describe, expect, it } from "vitest";
import { JitterBuffer } from "./jitter";

const RATE = 48000;
const QUANTUM = 128;
const CHUNK = 655; // about one block of the radio

interface Run {
  /** Speed of the radio's clock relative to the sound card's. */
  skew?: number;
  seconds: number;
  hz?: number;
  /** Extra delay of the chunk due at time t, seconds. */
  delay?: (t: number) => number;
  epoch?: (t: number) => number;
}

/** Play a sine through the buffer in simulated time. */
function play({ skew = 1, seconds, hz = 1000, delay = () => 0, epoch = () => 1 }: Run) {
  const buffer = new JitterBuffer(RATE);
  const out = new Float32Array(Math.floor((seconds * RATE) / QUANTUM) * QUANTUM);
  let sent = 0;
  for (let n = 0; n < out.length; n += QUANTUM) {
    const now = n / RATE;
    for (;;) {
      const due = (sent + CHUNK) / (RATE * skew);
      if (due + delay(due) > now) break;
      const chunk = Float32Array.from({ length: CHUNK }, (_, i) =>
        Math.sin((2 * Math.PI * hz * (sent + i)) / RATE),
      );
      buffer.push(chunk, RATE, epoch(due));
      sent += CHUNK;
    }
    buffer.pull(out.subarray(n, n + QUANTUM));
  }
  return { out, stats: buffer.stats };
}

const steepest = (x: Float32Array) => x.reduce((m, v, i) => Math.max(m, i ? Math.abs(v - x[i - 1]!) : 0), 0);
const SLOPE = (2 * Math.PI * 1000) / RATE;

describe("JitterBuffer", () => {
  it("plays evenly timed audio untouched", () => {
    const { out, stats } = play({ seconds: 3 });
    expect(stats.playing).toBe(true);
    expect(stats.underruns).toBe(0);
    const tail = out.subarray(RATE);
    expect(Math.max(...tail)).toBeCloseTo(1, 2);
    expect(steepest(out)).toBeLessThan(SLOPE * 1.02);
  });

  it.each([1 + 200e-6, 1 - 200e-6])("follows a clock that is off (%f)", (skew) => {
    const { out, stats } = play({ seconds: 180, skew });
    expect(stats.underruns).toBe(0);
    expect(stats.drift).toBeCloseTo((skew - 1) * 1e6, -2);
    expect(Math.abs(stats.level - stats.target)).toBeLessThan(0.01);
    expect(steepest(out)).toBeLessThan(SLOPE * 1.02);
  });

  it("keeps treble at full level while correcting", () => {
    const { out } = play({ seconds: 30, skew: 1 + 100e-6, hz: 14000 });
    for (let s = 5; s < 30; s++) {
      const part = out.subarray(s * RATE, s * RATE + 4800);
      const rms = Math.sqrt(part.reduce((a, v) => a + v * v, 0) / part.length);
      expect(20 * Math.log10(rms * Math.SQRT2)).toBeCloseTo(0, 0);
    }
  });

  it("absorbs uneven delivery", () => {
    const { stats } = play({ seconds: 20, delay: (t) => 0.045 * Math.abs(Math.sin(t * 40)) });
    expect(stats.underruns).toBe(0);
  });

  it("recovers from a stall without clicks or lasting delay", () => {
    const stall = (t: number) => (t > 3 && t < 4 ? 4 - t : 0); // nothing for 1 s, then a burst
    const { out, stats } = play({ seconds: 10, delay: stall });
    expect(stats.underruns).toBe(1);
    expect(stats.target).toBeCloseTo(0.11);
    expect(stats.level).toBeLessThan(0.15);
    expect(steepest(out)).toBeLessThan(SLOPE * 2);
  });

  it("doesn't count a restarted radio as a dropout", () => {
    const { stats } = play({
      seconds: 6,
      delay: (t) => (t > 3 && t < 4 ? 4 - t : 0),
      epoch: (t) => (t > 3 ? 2 : 1),
    });
    expect(stats.underruns).toBe(0);
    expect(stats.target).toBeCloseTo(0.08);
  });

  it("doesn't count a pause as long as the buffer as a dropout", () => {
    for (let pause = 0.05; pause < 0.1; pause += 0.002) {
      const { stats } = play({
        seconds: 6,
        delay: (t) => (t > 3 ? pause : 0),
        epoch: (t) => (t > 3 ? 2 : 1),
      });
      expect(stats.underruns, `${pause} s`).toBe(0);
      expect(stats.level).toBeLessThan(0.15);
    }
  });

  it("stays silent before anything arrives", () => {
    const buffer = new JitterBuffer(RATE);
    const out = new Float32Array(QUANTUM).fill(1);
    buffer.pull(out);
    expect([...out].every((v) => v === 0)).toBe(true);
  });
});
