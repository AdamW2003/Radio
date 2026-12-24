/** WebSocket messages; the format is documented in src/radiokit/server/protocol.py. */

export const PROTOCOL_VERSION = 1;
const FRAME_ROW = 1;
const FRAME_AUDIO = 2;
const FRAME_SSTV = 3;
const ROW_HEADER_BYTES = 48;
const AUDIO_HEADER_BYTES = 16;
const SSTV_HEADER_BYTES = 16;

export type SourceKind = "simulated" | "rtlsdr" | "recording";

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
  /** Id of the recording being played; null for a live source. */
  recording: string | null;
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
  /** A decoder that belongs with it, e.g. "sstv". */
  decoder: string | null;
}

export type SstvMode = "auto" | "pd120" | "pd180" | "robot36";

export interface SstvSettings {
  on: boolean;
  /** Absolute frequency, independent of what is being listened to. */
  freq: number;
  mode: SstvMode;
}

export interface SstvState extends SstvSettings {
  type: "sstv";
  /** How far from `freq` the signal is expected because of the Doppler shift. */
  shift_hz: number;
  /** The picture being received. */
  image: {
    id: number;
    mode: string;
    width: number;
    height: number;
    lines: number;
    from_vis: boolean;
  } | null;
  /** The newest picture in the gallery that was saved since the start. */
  last: string | null;
  notice: string | null;
  /** Changes when the gallery should be fetched again. */
  gallery_rev: number;
  /** The recording last searched for pictures. */
  job: {
    recording: string;
    running: boolean;
    progress: number;
    found: number;
    problem: string | null;
    /** Frequency searched in an IQ recording. */
    freq: number | null;
  } | null;
}

export interface Location {
  latitude: number;
  longitude: number;
  altitude_m: number;
}

/** One pass of the space station; angles in degrees, azimuth clockwise from north. */
export interface Pass {
  rise: string;
  culmination: string;
  set: string;
  max_elevation: number;
  rise_azimuth: number;
  set_azimuth: number;
  /** Doppler shift when it rises. */
  max_doppler_hz: number;
}

export interface PassState {
  type: "passes";
  /** Stored on the computer that runs radiokit, and nowhere else. */
  location: Location | null;
  auto_record: boolean;
  min_elevation: number;
  /** A pass is being recorded automatically. */
  recording: boolean;
  notice: string | null;
  orbit: {
    epoch: string | null;
    fetched: string | null;
    problem: string | null;
    next_update: string | null;
    updating: boolean;
  };
  passes: Pass[];
  /** Where it is now, during a pass. */
  position: { elevation: number; azimuth: number; range_km: number; doppler_hz: number } | null;
}

/** One aircraft. null means unknown. */
export interface Aircraft {
  /** Address: six hex digits, after "~" if it wasn't assigned by a country. */
  icao: string;
  callsign: string | null;
  latitude: number | null;
  longitude: number | null;
  on_ground: boolean;
  /** Barometric. */
  altitude_ft: number | null;
  speed_kt: number | null;
  speed_type: "ground" | "true" | "indicated" | null;
  /** Clockwise from north. */
  track_deg: number | null;
  /** Movement over the ground, or where the nose points. */
  track_type: "track" | "heading" | null;
  vertical_rate_fpm: number | null;
  signal_db: number;
  messages: number;
  /** Seconds from the last message, and the last position, to the time of the picture. */
  seen_s: number;
  position_s: number | null;
  stale: boolean;
  distance_km: number | null;
  bearing_deg: number | null;
  /** Earlier positions, oldest first. */
  trail: [number, number][];
}

export interface AircraftState {
  type: "aircraft";
  status: "live" | "paused" | "playback" | "stopped";
  /** By the command to track, which can therefore be undone. */
  started_here: boolean;
  /** Where these aircraft were received. */
  source: SourceKind | null;
  messages: number;
  /** When the picture was right, in seconds since 1970. */
  time: number | null;
  aircraft: Aircraft[];
}

export type ScanMode = "am" | "nbfm" | "wbfm";
export type BandId = "airband" | "fm" | "2m" | "marine" | "pmr446" | "custom";

/** What to scan. The range and mode go with the band "custom" only. */
export interface ScanSettings {
  band: BandId;
  /** Signals this far above the noise count. */
  threshold_db: number;
  start_hz?: number;
  stop_hz?: number;
  mode?: ScanMode;
}

/** What the scanner offers. */
export interface ScannerOptions {
  bands: { id: BandId; label: string; start_hz: number; stop_hz: number; mode: ScanMode }[];
  custom: { lowest_hz: number; highest_hz: number; min_width_hz: number; max_width_hz: number };
  /** Lowest and highest. */
  threshold_db: [number, number];
}

export interface ScanBand {
  id: BandId;
  label: string;
  start_hz: number;
  stop_hz: number;
  mode: ScanMode;
  bandwidth_hz: number;
  /** Tuning step that suits it. */
  step_hz: number;
  /** It fits into one look, so it is watched without a pause. */
  continuous: boolean;
}

/** A channel on which something was heard. */
export interface ScanChannel {
  /** What to tune to, Hz. */
  freq: number;
  /** How often it was looked at, and heard. What happened between the looks is unknown. */
  looks: number;
  heard: number;
  level_db: number;
  peak_db: number;
  /** Seconds from when it was first and last heard to the time of the results. */
  first_s: number;
  last_s: number;
  /** Heard in the latest look. */
  active: boolean;
  /** Heard in nearly every look. */
  always: boolean;
}

export interface ScanState {
  type: "scan";
  status: "scanning" | "paused" | "stopped";
  /** Why scanning ended by itself. */
  problem: string | null;
  source: SourceKind | null;
  threshold_db: number;
  /** When the results were right, in seconds since 1970. */
  time: number | null;
  /** Measured seconds from one look at a frequency to the next. */
  interval_s: number | null;
  looks: number;
  band: ScanBand | null;
  channels: ScanChannel[];
  /** Levels in dBFS at equal steps over the band; null where it hasn't been seen yet. */
  spectrum: { now: (number | null)[]; peak: (number | null)[] } | null;
}

/** A picture in the gallery, from GET /api/sstv. */
export interface Picture {
  id: string;
  time: string;
  mode: string | null;
  freq: number | null;
  /** "rtlsdr", "simulated" or the name of a recording. */
  source: string | null;
  width: number;
  height: number;
  lines: number | null;
  complete: boolean;
}

export interface Gallery {
  folder: string;
  pictures: Picture[];
}

export interface Hello {
  type: "hello";
  version: string;
  protocol: number;
  presets: Preset[];
  modes: ModeInfo[];
  sstv_modes: { name: SstvMode; label: string }[];
  sample_rates: { rate: number; reliable: boolean }[];
  fft_sizes: number[];
  scanner: ScannerOptions;
  rows_per_s: [number, number];
}

export interface EngineState {
  type: "state";
  running: boolean;
  /** It scans a band. The settings below are those that it goes back to. */
  scanning: boolean;
  source: SourceConfig;
  receiver: ReceiverSettings & { bandwidth_hz: number };
  tuner: Tuner | null;
  hardware: string | null;
  spectrum: SpectrumSettings;
  error: Problem | null;
  /** The live source to return to after playing a recording. */
  live: SourceConfig;
  /** What is being recorded. */
  recording: { iq: boolean; audio: boolean } | null;
  /** Why the last recording ended by itself; `id` tells two such messages apart. */
  recording_problem: { id: number; message: string } | null;
  /** Changes when the list of recordings should be fetched again. */
  recordings_rev: number;
  /** Set while a recording is open for playback. */
  playback: { paused: boolean; position_s: number; duration_s: number } | null;
}

export interface RecordingProgress {
  seconds: number;
  bytes: number;
  free_bytes: number;
  lost_samples: number;
}

/** One file in the recordings folder, from GET /api/recordings. */
export interface RecordingEntry {
  id: string;
  name: string;
  kind: "iq" | "audio";
  started: string;
  bytes: number;
  seconds: number | null;
  center_freq: number | null;
  sample_rate: number | null;
  /** Why it can't be played. */
  problem: string | null;
}

export interface RecordingList {
  folder: string;
  free_bytes: number;
  recordings: RecordingEntry[];
}

export interface Stats {
  type: "stats";
  uptime_s: number;
  dropped_samples: number;
  skipped_blocks: number;
  skipped_audio_blocks: number;
  rows_per_s: number | null;
  behind_s: number;
  recording: RecordingProgress | null;
  /** Playback position. */
  position_s: number | null;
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

export type ServerMessage =
  | Hello
  | EngineState
  | SstvState
  | PassState
  | AircraftState
  | ScanState
  | Stats
  | Meter
  | Reply;

export type Request =
  | { cmd: "start"; source: SourceConfig; receiver?: ReceiverSettings }
  | { cmd: "stop" }
  | { cmd: "center"; center_freq: number }
  | { cmd: "receiver"; settings: ReceiverSettings }
  | { cmd: "gain"; gain: number | "auto" }
  | { cmd: "ppm"; ppm: number }
  | { cmd: "bias_tee"; on: boolean; confirmed: boolean }
  | { cmd: "audio"; on: boolean }
  | { cmd: "record"; iq: boolean; audio: boolean }
  | { cmd: "stop_recording" }
  | { cmd: "playback"; paused?: boolean; position_s?: number }
  | { cmd: "track"; on: boolean }
  | { cmd: "scan"; settings: ScanSettings | null }
  | { cmd: "scan_listen"; freq: number }
  | { cmd: "scan_clear" }
  | { cmd: "sstv"; settings: SstvSettings }
  | { cmd: "sstv_file"; recording: string }
  | { cmd: "sstv_cancel" }
  | { cmd: "location"; location: Location | null }
  | { cmd: "auto_record"; on: boolean; min_elevation: number }
  | { cmd: "update_orbit" }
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

/** Some lines of the picture being received. */
export interface PictureLines {
  /** Which picture: {@link SstvState.image}'s id. */
  picture: number;
  width: number;
  first: number;
  count: number;
  /** R, G, B, ... */
  rgb: Uint8Array;
}

/** Decode a binary frame if it holds picture lines. */
export function parsePictureLines(buffer: ArrayBuffer): PictureLines | null {
  const v = new DataView(buffer);
  if (buffer.byteLength < SSTV_HEADER_BYTES || v.getUint8(0) !== FRAME_SSTV) return null;
  const width = v.getUint16(2, true);
  const count = v.getUint16(10, true);
  const bytes = 3 * width * count;
  if (v.getUint8(1) !== PROTOCOL_VERSION || buffer.byteLength !== SSTV_HEADER_BYTES + bytes) {
    return null;
  }
  return {
    picture: v.getUint32(4, true),
    width,
    first: v.getUint16(8, true),
    count,
    rgb: new Uint8Array(buffer, SSTV_HEADER_BYTES, bytes),
  };
}
