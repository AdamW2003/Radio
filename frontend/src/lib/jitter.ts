/**
 * The buffer between network and sound card.
 *
 * Audio arrives in uneven chunks timed by the radio's clock and leaves in even ones timed by
 * the sound card's. The buffer absorbs the unevenness. The two clocks also differ by up to
 * a few hundred parts per million, which would slowly drain or fill any buffer, so playback
 * speed is adjusted by a tiny, slowly changing amount that keeps the fill level constant.
 *
 * Runs inside the AudioWorklet; kept free of browser APIs so it can be tested.
 */

const CAPACITY = 1 << 17; // 2.7 s at 48 kHz
const MASK = CAPACITY - 1;

/** Fill level aimed for, seconds. Raised after each dropout. */
const TARGET_S = 0.08;
const TARGET_STEP_S = 0.03;
const TARGET_MAX_S = 0.3;
/** More than this above the target (after a stall) is skipped instead of played late. */
const EXCESS_S = 0.25;

/** Running dry this soon after a restart is the end of the pause before it, not a dropout. */
const RESTART_S = 0.5;

/** Speed control: proportional and integral gain per second, and limits. */
const KP = 0.1;
const KI = KP ** 2 / 4;
const SMOOTHING_S = 1;
const MAX_ADJUST = 0.005; // 0.5 % ≈ 9 cents: inaudible at the rate it changes
const MAX_DRIFT = 0.002;

/** Windowed-sinc interpolation, flat to beyond 16 kHz. */
const TAPS = 24;
const PHASES = 256;

function sincTable(cutoff: number): Float32Array {
  const table = new Float32Array((PHASES + 1) * TAPS);
  for (let p = 0; p <= PHASES; p++) {
    let sum = 0;
    for (let i = 0; i < TAPS; i++) {
      const t = i - (TAPS / 2 - 1) - p / PHASES;
      const x = Math.PI * t * cutoff;
      const w = Math.cos((Math.PI * t) / TAPS) ** 2;
      const v = (Math.abs(x) < 1e-9 ? 1 : Math.sin(x) / x) * w;
      table[p * TAPS + i] = v;
      sum += v;
    }
    for (let i = 0; i < TAPS; i++) table[p * TAPS + i]! /= sum;
  }
  return table;
}

export interface JitterStats {
  playing: boolean;
  /** Average audio waiting, seconds. */
  level: number;
  target: number;
  /** Times the buffer ran dry while the radio kept running. */
  underruns: number;
  /** Measured clock difference, parts per million. */
  drift: number;
}

export class JitterBuffer {
  private readonly data = new Float32Array(CAPACITY);
  private write = 0; // absolute sample positions; `read` is fractional
  private read = 0;
  private inRate = 48000;
  private table = sincTable(1);
  private playing = false;
  private level = 0; // smoothed, input samples
  private target = TARGET_S;
  private drift = 0;
  private underruns = 0;
  private starvedIn = -1; // epoch in which the buffer ran dry, or -1
  private epoch = -1;
  private epochStart = 0; // position of the first sample of this epoch
  private last = 0;
  private fade = 0;

  constructor(private readonly outRate: number) {}

  push(samples: Float32Array, rate: number, epoch: number): void {
    if (rate !== this.inRate) {
      this.inRate = rate;
      this.table = sincTable(Math.min(1, this.outRate / rate));
    }
    if (this.starvedIn >= 0) {
      // Running dry because the radio was restarted or stopped is not a dropout.
      if (this.starvedIn === epoch) {
        this.underruns++;
        this.target = Math.min(TARGET_MAX_S, this.target + TARGET_STEP_S);
      }
      this.starvedIn = -1;
    }
    if (epoch !== this.epoch) {
      this.epoch = epoch;
      this.epochStart = this.write;
    }
    for (let i = 0; i < samples.length; i++) this.data[(this.write + i) & MASK] = samples[i]!;
    this.write += samples.length;
    // Never let unread audio be overwritten.
    this.read = Math.max(this.read, this.write - CAPACITY + 2 * TAPS);
  }

  /** Fill `out` with the next samples. */
  pull(out: Float32Array): void {
    const goal = this.target * this.inRate;
    let available = this.write - this.read;
    if (!this.playing) {
      if (available < goal) {
        this.decay(out, 0);
        return;
      }
      this.playing = true;
      this.fade = 0;
      this.read = this.write - goal;
      this.level = available = goal;
    }

    const dt = out.length / this.outRate;
    this.level += (available - this.level) * Math.min(1, dt / SMOOTHING_S);
    const error = (this.level - goal) / this.inRate;
    this.drift = clamp(this.drift + KI * error * dt, MAX_DRIFT);
    const speed = 1 + clamp(KP * error + this.drift, MAX_ADJUST);
    const step = (this.inRate / this.outRate) * speed;

    let skipFrom = -1;
    if (available > goal + EXCESS_S * this.inRate) {
      skipFrom = this.read;
      this.read = this.write - goal;
      this.level = goal;
    }

    const ready = Math.floor((this.write - TAPS / 2 - 1 - this.read) / step);
    const n = Math.min(out.length, Math.max(0, ready));
    const ramp = 1 / (0.005 * this.outRate);
    for (let i = 0; i < n; i++) {
      let v = this.at(this.read);
      if (skipFrom >= 0) {
        const t = i / n; // cross-fade over the skip
        v = v * t + this.at(skipFrom + i * step) * (1 - t);
      }
      if (this.fade < 1) v *= this.fade = Math.min(1, this.fade + ramp);
      out[i] = v;
      this.read += step;
    }
    if (n > 0) this.last = out[n - 1]!;
    if (n < out.length) {
      this.decay(out, n);
      this.playing = false;
      // After a short pause the new audio may arrive just before the old runs out. Too little is
      // buffered then, and filling up again is part of the restart.
      const restarting = this.write - this.epochStart < RESTART_S * this.inRate;
      this.starvedIn = restarting ? -1 : this.epoch;
    }
  }

  /** Let the output die away from its last value: stopping dead would click. */
  private decay(out: Float32Array, from: number): void {
    const factor = Math.exp(-1 / (0.002 * this.outRate));
    for (let i = from; i < out.length; i++) {
      this.last *= factor;
      out[i] = this.last;
    }
    if (Math.abs(this.last) < 1e-5) this.last = 0;
  }

  private at(position: number): number {
    const whole = Math.floor(position);
    const phase = (position - whole) * PHASES;
    const p = Math.floor(phase);
    const f = phase - p;
    const a = p * TAPS;
    const start = whole - (TAPS / 2 - 1);
    let v = 0;
    for (let i = 0; i < TAPS; i++) {
      const h = this.table[a + i]! * (1 - f) + this.table[a + TAPS + i]! * f;
      v += h * this.data[(start + i) & MASK]!;
    }
    return v;
  }

  get stats(): JitterStats {
    return {
      playing: this.playing,
      level: (this.playing ? this.level : this.write - this.read) / this.inRate,
      target: this.target,
      underruns: this.underruns,
      drift: this.drift * 1e6,
    };
  }
}

const clamp = (v: number, limit: number): number => Math.min(limit, Math.max(-limit, v));
