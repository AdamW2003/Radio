/** WebSocket messages; the format is documented in src/radiokit/server/protocol.py. */

export const PROTOCOL_VERSION = 1;
const FRAME_ROW = 1;
const FRAME_AUDIO = 2;
const ROW_HEADER_BYTES = 48;
const AUDIO_HEADER_BYTES = 16;

export type SourceKind = "simulated" | "rtlsdr";

export interface SourceSettings {
  center_freq: number;
  sample_rate: number;
  gain: number | "auto";
  ppm: number;
  direct_sampling: 0 | 1 | 2;
  device_index: number;
}

export interface SourceConfig extends SourceSettings {
  kind: SourceKind;
}

export type Mode = "wbfm" | "nbfm" | "am" | "usb" | "lsb";

export interface ReceiverSettings {
  freq: number;
  mode: Mode;
  /** null = the mode's default; the server always reports the actual value. */
  bandwidth_hz: number | null;
  squelch_db: number | null;
  deemphasis_us: 0 | 50 | 75;
}

export interface ModeInfo {
  name: Mode;
  default_bandwidth: number;
  min_bandwidth: number;
  max_bandwidth: number;
  step: number;
  /** 0 = both sides of the carrier, 1 = above only, -1 = below only. */
  side: -1 | 0 | 1;
  near: number;
  far_ratio: number;
}

/** Controls of an open dongle. */
export interface Tuner {
  name: string;
  gains_db: number[];
  /** null while the tuner sets it automatically. */
  gain_db: number | null;
  gain_works: boolean;
  bias_tee: boolean;
}

export interface SpectrumSettings {
  nfft: number;
  rows_per_s: number;
}

export interface Problem {
  code: string;
  message: string;
}

/** Why a source can't be used. Reported in {@link EngineState.error}, with a title to show. */
export const SOURCE_PROBLEMS: Record<string, string> = {
  no_driver: "The dongle driver is not installed",
  no_device: "No dongle found",
  device_busy: "Another program is using the dongle",
  no_permission: "No permission to use the dongle",
  device_lost: "The dongle was disconnected",
  open_failed: "The dongle could not be opened",
};

export interface Preset {
  name: string;
  description: string;
  freq: number;
  source: SourceSettings;
  receiver: ReceiverSettings | null;
}

export interface Hello {
  type: "hello";
  version: string;
  protocol: number;
  presets: Preset[];
  modes: ModeInfo[];
  sample_rates: { rate: number; reliable: boolean }[];
  fft_sizes: number[];
  rows_per_s: [number, number];
}

export interface EngineState {
  type: "state";
  running: boolean;
  source: SourceConfig;
  receiver: ReceiverSettings & { bandwidth_hz: number };
  tuner: Tuner | null;
  hardware: string | null;
  spectrum: SpectrumSettings;
  error: Problem | null;
}

export interface Stats {
  type: "stats";
  uptime_s: number;
  dropped_samples: number;
  skipped_blocks: number;
  skipped_audio_blocks: number;
  rows_per_s: number | null;
  behind_s: number;
}

export interface Meter {
  type: "meter";
  /** Power in the channel, dBFS; null while it is outside the captured band. */
  level_db: number | null;
  squelched: boolean;
  /** Fraction of samples at full scale. */
  clipped: number;
}

export interface Reply {
  type: "reply";
  id: number | null;
  ok: boolean;
  error?: Problem;
}

export type ServerMessage = Hello | EngineState | Stats | Meter | Reply;

export type Request =
  | { cmd: "start"; source: SourceConfig; receiver?: ReceiverSettings }
  | { cmd: "stop" }
  | { cmd: "center"; center_freq: number }
  | { cmd: "receiver"; settings: ReceiverSettings }
  | { cmd: "gain"; gain: number | "auto" }
  | { cmd: "ppm"; ppm: number }
  | { cmd: "bias_tee"; on: boolean; confirmed: boolean }
  | { cmd: "audio"; on: boolean }
  | { cmd: "spectrum"; settings: SpectrumSettings };

/** One waterfall row and everything needed to place it. */
export interface Row {
  epoch: number;
  seq: number;
  center: number;
  rate: number;
  dbMin: number;
  dbMax: number;
  nfft: number;
  /** Power per bin, ascending frequency; 0..255 spans dbMin..dbMax. */
  bins: Uint8Array;
}

/** Decode a binary frame, or return null for a type this version doesn't know. */
export function parseRow(buffer: ArrayBuffer): Row | null {
  const v = new DataView(buffer);
  if (buffer.byteLength < ROW_HEADER_BYTES || v.getUint8(0) !== FRAME_ROW) return null;
  if (v.getUint8(1) !== PROTOCOL_VERSION) return null;
  const nfft = v.getUint32(32, true);
  if (buffer.byteLength !== ROW_HEADER_BYTES + nfft) return null;
  return {
    epoch: v.getUint16(2, true),
    seq: v.getUint32(4, true),
    center: v.getFloat64(8, true),
    rate: v.getFloat64(16, true),
    dbMin: v.getFloat32(24, true),
    dbMax: v.getFloat32(28, true),
    nfft,
    bins: new Uint8Array(buffer, ROW_HEADER_BYTES, nfft),
  };
}

export interface AudioChunk {
  epoch: number;
  seq: number;
  rate: number;
  samples: Float32Array;
}

/** Decode a binary frame if it is audio. */
export function parseAudio(buffer: ArrayBuffer): AudioChunk | null {
  const v = new DataView(buffer);
  if (buffer.byteLength < AUDIO_HEADER_BYTES || v.getUint8(0) !== FRAME_AUDIO) return null;
  const count = v.getUint32(12, true);
  if (v.getUint8(1) !== PROTOCOL_VERSION || buffer.byteLength !== AUDIO_HEADER_BYTES + 4 * count) {
    return null;
  }
  return {
    epoch: v.getUint16(2, true),
    seq: v.getUint32(4, true),
    rate: v.getFloat32(8, true),
    samples: new Float32Array(buffer, AUDIO_HEADER_BYTES, count),
  };
}
