/** Audio thread: plays what the socket worker sends straight to it. */

import { JitterBuffer, type JitterStats } from "./jitter";
import type { AudioChunk } from "./protocol";

// The DOM typings don't cover the AudioWorklet's global scope.
declare const sampleRate: number;
declare function registerProcessor(name: string, processor: unknown): void;
declare class AudioWorkletProcessor {
  readonly port: MessagePort;
}

export type PlayerStats = JitterStats;

const REPORT_EVERY_S = 0.25;

class Player extends AudioWorkletProcessor {
  private readonly buffer = new JitterBuffer(sampleRate);
  private sinceReport = 0;
  private running = true;

  constructor() {
    super();
    this.port.onmessage = ({ data }: MessageEvent<{ audio?: MessagePort; stop?: true }>) => {
      if (data.stop) this.running = false;
      if (data.audio) {
        data.audio.onmessage = (e: MessageEvent<AudioChunk>) =>
          this.buffer.push(e.data.samples, e.data.rate, e.data.epoch);
      }
    };
  }

  process(_inputs: Float32Array[][], outputs: Float32Array[][]): boolean {
    const channels = outputs[0]!;
    this.buffer.pull(channels[0]!);
    for (let c = 1; c < channels.length; c++) channels[c]!.set(channels[0]!);
    this.sinceReport += channels[0]!.length;
    if (this.sinceReport >= REPORT_EVERY_S * sampleRate) {
      this.sinceReport = 0;
      this.port.postMessage(this.buffer.stats);
    }
    return this.running;
  }
}

registerProcessor("radiokit-player", Player);
