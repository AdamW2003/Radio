/** WebSocket messages; the format is documented in src/radiokit/server/protocol.py. */

export const PROTOCOL_VERSION = 1;
const FRAME_ROW = 1;
const ROW_HEADER_BYTES = 48;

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
}

export interface Hello {
  type: "hello";
  version: string;
  protocol: number;
  presets: Preset[];
  sample_rates: { rate: number; reliable: boolean }[];
  fft_sizes: number[];
  rows_per_s: [number, number];
}

export interface EngineState {
  type: "state";
  running: boolean;
  source: SourceConfig;
  hardware: string | null;
  spectrum: SpectrumSettings;
  error: Problem | null;
}

export interface Stats {
  type: "stats";
  uptime_s: number;
  dropped_samples: number;
  skipped_blocks: number;
  rows_per_s: number | null;
  behind_s: number;
}

export interface Reply {
  type: "reply";
  id: number | null;
  ok: boolean;
  error?: Problem;
}

export type ServerMessage = Hello | EngineState | Stats | Reply;

export type Request =
  | { cmd: "start"; source: SourceConfig }
  | { cmd: "stop" }
  | { cmd: "tune"; center_freq: number }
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
