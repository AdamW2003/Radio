/** Application state shared by the components. */

import { AudioOutput } from "./audio";
import { COLORMAPS, type ColormapName } from "./colormaps";
import { Connection, RequestError } from "./connection";
import type { PlayerStats } from "./player.worklet";
import {
  PROTOCOL_VERSION,
  SOURCE_PROBLEMS,
  type EngineState,
  type Hello,
  type Meter,
  type ModeInfo,
  type Preset,
  type ReceiverSettings,
  type Request,
  type Row,
  type SourceConfig,
  type SpectrumSettings,
  type Stats,
} from "./protocol";
import type { LinkStatus } from "./socket.worker";

/** Display and volume settings, kept in this browser. */
export interface DisplayPrefs {
  colormap: ColormapName;
  autoRange: boolean;
  floor: number;
  ceiling: number;
  averaging: number;
  volume: number;
}

const PREFS_KEY = "radiokit.display";
const DEFAULTS: DisplayPrefs = {
  colormap: "classic",
  autoRange: true,
  floor: -90,
  ceiling: -20,
  averaging: 0.6,
  volume: 0.6,
};

function loadPrefs(): DisplayPrefs {
  const prefs = { ...DEFAULTS };
  try {
    const saved = JSON.parse(localStorage.getItem(PREFS_KEY) ?? "{}") as Partial<DisplayPrefs>;
    if (COLORMAPS.some((c) => c.name === saved.colormap)) prefs.colormap = saved.colormap!;
    if (typeof saved.autoRange === "boolean") prefs.autoRange = saved.autoRange;
    for (const key of ["floor", "ceiling", "averaging", "volume"] as const) {
      if (Number.isFinite(saved[key])) prefs[key] = saved[key]!;
    }
  } catch {
    // Unreadable or blocked storage: use the defaults.
  }
  return prefs;
}

/**
 * Sends only the latest of a rapid series of values (a slider or marker being dragged): the
 * next one goes out when the previous one has been answered.
 */
class Latest<T> {
  private next: { value: T } | null = null;
  private busy = false;

  constructor(
    private readonly send: (value: T) => Promise<unknown>,
    private readonly idle: () => void = () => {},
  ) {}

  async push(value: T): Promise<void> {
    this.next = { value };
    if (this.busy) return;
    this.busy = true;
    while (this.next) {
      const { value } = this.next;
      this.next = null;
      await this.send(value);
    }
    this.busy = false;
    this.idle();
  }
}

/** Clipping above this fraction of samples is worth a warning. */
const CLIP_WARNING = 1e-4;

class Radio {
  link = $state<LinkStatus>("connecting");
  hello = $state.raw<Hello | null>(null);
  engine = $state.raw<EngineState | null>(null);
  stats = $state.raw<Stats | null>(null);
  meter = $state.raw<Meter | null>(null);
  clipping = $state(false);
  audio = $state<"off" | "starting" | "on">("off");
  player = $state.raw<PlayerStats | null>(null);
  muted = $state(false);
  /** Tuning step chosen by the user; null = the mode's usual one. */
  chosenStep = $state<number | null>(null);
  /** Receiver settings asked for but not confirmed yet, so controls respond at once. */
  private wanted = $state.raw<ReceiverSettings | null>(null);
  /** Message about the last refused command, until dismissed or superseded. */
  notice = $state<string | null>(null);
  /** The page was loaded from a different version than the server now runs. */
  outdated = $state(false);
  prefs = $state<DisplayPrefs>(loadPrefs());

  /** Receives waterfall rows; set by the waterfall. Kept out of reactivity for speed. */
  onRow: ((row: Row) => void) | null = null;

  private connection: Connection | null = null;
  private output: AudioOutput | null = null;
  private clipTimer: ReturnType<typeof setTimeout> | undefined;

  private readonly receiverQueue = new Latest<ReceiverSettings>(
    (settings) => this.send({ cmd: "receiver", settings }),
    () => (this.wanted = null),
  );
  private readonly gainQueue = new Latest<number | "auto">((gain) =>
    this.send({ cmd: "gain", gain }),
  );

  connect(): void {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    this.connection = new Connection(`${scheme}://${location.host}/ws`, {
      row: (row) => this.onRow?.(row),
      status: (status) => {
        this.link = status;
        if (status !== "open") this.stats = this.meter = null;
        else if (this.output) void this.send({ cmd: "audio", on: true }); // reconnected
      },
      message: (m) => {
        if (m.type === "hello") {
          this.hello = m;
          this.outdated = m.protocol !== PROTOCOL_VERSION;
        } else if (m.type === "state") {
          this.engine = m;
          if (!m.running) this.stats = this.meter = null;
        } else if (m.type === "meter") {
          this.meter = m;
          if (m.clipped > CLIP_WARNING) this.showClipping();
        } else {
          this.stats = m;
        }
      },
    });
  }

  disconnect(): void {
    this.connection?.close();
  }

  savePrefs(): void {
    try {
      localStorage.setItem(PREFS_KEY, JSON.stringify(this.prefs));
    } catch {
      // Storage may be blocked; the settings then last until the page is closed.
    }
  }

  private async send(command: Request): Promise<boolean> {
    this.notice = null;
    try {
      await this.connection?.request(command);
      return true;
    } catch (e) {
      // Problems with the source are part of the engine state and shown from there.
      if (e instanceof RequestError && !(e.code in SOURCE_PROBLEMS)) this.notice = e.message;
      return false;
    }
  }

  start(changes: Partial<SourceConfig> = {}): Promise<boolean> {
    if (!this.engine) return Promise.resolve(false);
    return this.send({ cmd: "start", source: { ...this.engine.source, ...changes } });
  }

  stop(): Promise<boolean> {
    return this.send({ cmd: "stop" });
  }

  /** Apply a preset's radio and receiver settings, keeping the current kind of source. */
  applyPreset(preset: Preset): Promise<boolean> {
    if (!this.engine) return Promise.resolve(false);
    this.chosenStep = null;
    return this.send({
      cmd: "start",
      source: { ...this.engine.source, ...preset.source },
      receiver: preset.receiver ?? { ...this.engine.receiver, freq: preset.freq },
    });
  }

  setCenter(center_freq: number): Promise<boolean> {
    return this.send({ cmd: "center", center_freq });
  }

  /** What is being received, including changes still on their way. */
  get receiver(): ReceiverSettings | null {
    return this.wanted ?? this.engine?.receiver ?? null;
  }

  get mode(): ModeInfo | null {
    return this.hello?.modes.find((m) => m.name === this.receiver?.mode) ?? null;
  }

  get bandwidth(): number {
    return this.receiver?.bandwidth_hz ?? this.mode?.default_bandwidth ?? 0;
  }

  get step(): number {
    return this.chosenStep ?? this.mode?.step ?? 1000;
  }

  /** Change receiver settings. Rapid calls are fine: only the latest values are sent. */
  receive(changes: Partial<ReceiverSettings>): void {
    if (!this.receiver) return;
    if (changes.mode && changes.mode !== this.receiver.mode) {
      changes = { bandwidth_hz: null, ...changes };
      this.chosenStep = null;
    }
    this.wanted = { ...this.receiver, ...changes };
    void this.receiverQueue.push(this.wanted);
  }

  setGain(gain: number | "auto"): void {
    void this.gainQueue.push(gain);
  }

  setPpm(ppm: number): Promise<boolean> {
    return this.send({ cmd: "ppm", ppm });
  }

  /** Switch the bias tee. Only pass `confirmed` after the user has seen the warning. */
  setBiasTee(on: boolean, confirmed = false): Promise<boolean> {
    return this.send({ cmd: "bias_tee", on, confirmed });
  }

  private showClipping(): void {
    this.clipping = true;
    clearTimeout(this.clipTimer);
    this.clipTimer = setTimeout(() => (this.clipping = false), 2000);
  }

  /** Start listening. Has to be called from a click or key press. */
  async play(): Promise<void> {
    if (this.audio !== "off") return;
    this.audio = "starting";
    this.player = null;
    try {
      const output = await AudioOutput.open(this.loudness, (s) => (this.player = s));
      this.output = output;
      this.connection?.sendAudioTo(output.port);
      this.audio = "on";
      await this.send({ cmd: "audio", on: true });
    } catch (e) {
      this.audio = "off";
      this.notice = `Sound could not be started: ${e instanceof Error ? e.message : String(e)}`;
    }
  }

  /** Stop listening. The radio keeps running. */
  async silence(): Promise<void> {
    const output = this.output;
    if (!output) return;
    this.output = null;
    this.audio = "off";
    this.player = null;
    void this.send({ cmd: "audio", on: false });
    await output.close();
    if (!this.output) this.connection?.sendAudioTo(null);
  }

  private get loudness(): number {
    return this.muted ? 0 : this.prefs.volume;
  }

  setVolume(volume: number): void {
    this.prefs.volume = Math.min(1, Math.max(0, volume));
    this.muted = false;
    this.output?.setVolume(this.loudness);
  }

  toggleMute(): void {
    this.muted = !this.muted;
    this.output?.setVolume(this.loudness);
  }

  setSpectrum(changes: Partial<SpectrumSettings>): Promise<boolean> {
    if (!this.engine) return Promise.resolve(false);
    return this.send({ cmd: "spectrum", settings: { ...this.engine.spectrum, ...changes } });
  }
}

export const radio = new Radio();
