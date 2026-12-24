/** Sound output: AudioContext → worklet → volume → speakers. */

import type { PlayerStats } from "./player.worklet";
import workletUrl from "./player.worklet.ts?worker&url";

export class AudioOutput {
  private constructor(
    private readonly context: AudioContext,
    private readonly node: AudioWorkletNode,
    private readonly gain: GainNode,
    /** Send {@link AudioChunk}s here. */
    readonly port: MessagePort,
  ) {}

  /** Must be called from a click or key press, or the browser keeps it silent. */
  static async open(volume: number, onStats: (s: PlayerStats) => void): Promise<AudioOutput> {
    const context = new AudioContext({ sampleRate: 48000, latencyHint: "interactive" });
    try {
      const resumed = context.resume(); // before any await: this needs the user's click
      await context.audioWorklet.addModule(workletUrl);
      await resumed;
      const node = new AudioWorkletNode(context, "radiokit-player", {
        numberOfInputs: 0,
        outputChannelCount: [2],
      });
      node.port.onmessage = (e: MessageEvent<PlayerStats>) => onStats(e.data);
      const { port1, port2 } = new MessageChannel();
      node.port.postMessage({ audio: port2 }, [port2]);
      const gain = new GainNode(context, { gain: loudness(volume) });
      node.connect(gain).connect(context.destination);
      return new AudioOutput(context, node, gain, port1);
    } catch (e) {
      void context.close();
      throw e;
    }
  }

  setVolume(volume: number): void {
    this.gain.gain.setTargetAtTime(loudness(volume), this.context.currentTime, 0.015);
  }

  async close(): Promise<void> {
    this.setVolume(0);
    await new Promise((r) => setTimeout(r, 60)); // fade out first
    this.node.port.postMessage({ stop: true });
    await this.context.close();
  }
}

/** Volume 0..1 as heard → gain. Loudness is roughly the cube of the slider. */
const loudness = (volume: number): number => volume ** 3;
