/** WebSocket messages; the format is documented in src/radiokit/server/protocol.py. */

export const PROTOCOL_VERSION = 1;
const FRAME_ROW = 1;
const FRAME_AUDIO = 2;
const FRAME_SSTV = 3;
const FRAME_ECHO_ROW = 4;
const ROW_HEADER_BYTES = 48;
const AUDIO_HEADER_BYTES = 16;
const SSTV_HEADER_BYTES = 16;
const ECHO_HEADER_BYTES = 32;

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
  job: FileJob | null;
}

/** A recording that is being decoded, or was. */
export interface FileJob {
  recording: string;
  running: boolean;
  /** 0 to 1. */
  progress: number;
  found: number;
  problem: string | null;
  /** Frequency searched in an IQ recording. */
  freq: number | null;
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
  /** What is recorded: the frequency chosen in the Satellites tab. */
  freq: number;
  /** A pass is being recorded. */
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

export interface Downlink {
  id: string;
  name: string;
  type: "sstv" | "packet" | "lrpt";
  freq: number;
  bandwidth_hz: number;
}

/** Calculated positions of a satellite, evenly spaced in time. */
export interface SatelliteTrack {
  /** Of the first point, in seconds since 1970. */
  start: number;
  step_s: number;
  /** Length of one orbit. */
  period_s: number;
  /** Place below it, height, radius of the area it covers, and km from the user. */
  points: [
    latitude: number,
    longitude: number,
    altitude_km: number,
    coverage_km: number,
    east: number,
    north: number,
    up: number,
  ][];
}

export interface Satellite {
  id: string;
  name: string;
  catalog_number: number;
  notes: string;
  downlinks: Downlink[];
  /** Chosen by the user, as are the next three; `downlink` is an id. */
  shown: boolean;
  downlink: string;
  /** Record passes that get at least this high by themselves. */
  auto_record: boolean;
  min_elevation: number;
  /** Time for which the orbit data is right. */
  epoch: string | null;
  /** Why the last download of it failed. */
  problem: string | null;
  track: SatelliteTrack | null;
}

/** What will become of a pass. Reasons other than "overlap" and "low" are of this pass alone. */
export type PassPlan =
  | { status: "receiving" | "stopped" }
  | { status: "planned"; requested: boolean }
  /** `by` is the pass in the way. */
  | { status: "skipped"; reason: "overlap"; by: string; requested: boolean }
  | { status: "skipped"; reason: "low" | "declined" | "failed" | "stopped" };

/** The pass that has the radio. */
export interface Receiving {
  pass: string;
  satellite: string;
  downlink: string;
  /** When the radio goes back to what it received before. */
  until: string;
  /** False if the user has stopped the recording. */
  recording: boolean;
}

/** One pass of any satellite; angles in degrees, azimuth clockwise from north. */
export interface SatellitePass {
  id: string;
  satellite: string;
  rise: string;
  culmination: string;
  set: string;
  max_elevation: number;
  rise_azimuth: number;
  culmination_azimuth: number;
  set_azimuth: number;
  /** Evenly spaced in time from rise to set. */
  path: [azimuth: number, elevation: number][];
  /** null: nobody wants to receive it. */
  plan: PassPlan | null;
}

/** Positions and passes are calculated from orbit data and don't say that anything was received. */
export interface SatelliteState {
  type: "satellites";
  /** In the user's order: the first is received if two pass at the same time. */
  satellites: Satellite[];
  passes: SatellitePass[];
  orbit: { next_update: string | null; updating: boolean };
  receiving: Receiving | null;
  /** Why a pass of this satellite is not received. */
  notice: { satellite: string; message: string } | null;
  /** Size of a recording. It begins and ends this many seconds before and after the pass. */
  bytes_per_s: number;
  margin_s: number;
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
  /** Kind of aircraft, e.g. "A3"; see `CATEGORIES` in lib/flight.ts. */
  category: string | null;
  /** Height above the WGS84 ellipsoid less barometric altitude. */
  gnss_minus_baro_ft: number | null;
  /** Four digits assigned by air traffic control. */
  squawk: string | null;
  emergency: "none" | "general" | "medical" | "fuel" | "radio" | "unlawful" | "downed" | null;
  /** What the autopilot and the altimeter are set to. */
  selected_altitude_ft: number | null;
  selected_by: "pilot" | "computer" | null;
  selected_heading_deg: number | null;
  pressure_hpa: number | null;
  /** What is switched on, e.g. "autopilot", "approach". */
  modes: string[] | null;
  /** Edition of the standard: 0, 1 or 2. */
  adsb_version: number | null;
  accuracy_m: number | null;
  signal_db: number;
  messages: number;
  /** Seconds from the last message, and the last position, to the time of the picture. */
  seen_s: number;
  position_s: number | null;
  stale: boolean;
  distance_km: number | null;
  bearing_deg: number | null;
  /** Earlier positions, oldest first, with the altitude there. */
  trail: [latitude: number, longitude: number, altitude_ft: number | null][];
}

export type Tracked = "aircraft" | "ships" | "balloons" | "sensors";

/** What tracking aircraft, ships and balloons, and listening for sensors, has in common. */
export interface TrackingState {
  status: "live" | "paused" | "playback" | "stopped";
  /** By the command to track, which can therefore be undone. */
  started_here: boolean;
  /** Where what is in the list was received. */
  source: SourceKind | null;
  messages: number;
  /** When the picture was right, in seconds since 1970. */
  time: number | null;
}

export interface AircraftState extends TrackingState {
  type: "aircraft";
  /** Farthest received in each of 36 directions, from north clockwise, km. */
  reach_km: (number | null)[] | null;
  aircraft: Aircraft[];
}

/** Where to listen for sensors. */
export interface SensorBand {
  /** "433", "868", "315", "915", or "custom". */
  id: string;
  /** Hz. */
  freq: number;
  name: string;
  /** Where it is used. */
  where: string;
}

export type SensorType = "tyre" | "weather" | "home" | "energy" | "other";

export interface SensorReading {
  name: string;
  label: string;
  value: number;
  /** Pressure is in bar for tyres, otherwise in hPa. Empty if the unit isn't known. */
  unit: string;
  seen_s: number;
  /** How many values there are for a chart. */
  points: number;
}

/** What the user has set for a sensor. Without a name and not `mine`, nothing is stored. */
export interface SensorSettings {
  name: string;
  mine: boolean;
  warn_battery: boolean;
  /** Warn if a tyre has less. */
  min_pressure_bar: number | null;
}

/** A wireless sensor. Texts come from strangers' transmitters: never show them as HTML. */
export interface Sensor extends SensorSettings {
  key: string;
  /** As sent. Others can have the same, and they can change with the battery. */
  model: string;
  id: string | null;
  channel: string | null;
  type: SensorType;
  /** Only for the user's own. */
  warnings: ("battery" | "pressure")[];
  readings: SensorReading[];
  /** `matters`: being on is a reason to look. */
  flags: { label: string; on: boolean; matters: boolean }[];
  /** What isn't understood, as it came. */
  others: Record<string, string>;
  /** 1 is good and 0 is low; some send values between. */
  battery: number | null;
  battery_low: boolean | null;
  /** How rtl_433 knows that it was received as sent. null: it can't tell. */
  checked: string | null;
  freq: number | null;
  signal_db: number | null;
  snr_db: number | null;
  transmissions: number;
  /** Usually between two transmissions. null: too few to tell. */
  interval_s: number | null;
  /** null: not heard since listening was started. */
  seen_s: number | null;
  stale: boolean;
}

export interface SensorState extends TrackingState {
  type: "sensors";
  /** What is received, or was last. */
  band: SensorBand;
  /** rtl_433 is there. */
  installed: boolean;
  version: string | null;
  /** Why nothing is decoded at the moment. */
  problem: string | null;
  /** It has to be started anew. */
  gave_up: boolean;
  listened_s: number;
  lost_s: number;
  malformed: number;
  sensors: Sensor[];
}

/** For a chart, oldest first. */
export interface SensorHistory {
  name: string;
  label: string;
  unit: string;
  points: [time: number, value: number][];
}

/**
 * A ship or another sender of AIS messages. null means unknown. All of it is what the sender
 * claims, and texts can contain anything.
 */
export interface Ship {
  /** Nine digits. */
  mmsi: string;
  kind: "ship" | "base" | "aid" | "sar" | "beacon";
  /** Class of its equipment. */
  station: "A" | "B" | null;
  name: string | null;
  callsign: string | null;
  imo: number | null;
  /** In words, also of an aid to navigation. */
  ship_type: string | null;
  length_m: number | null;
  beam_m: number | null;
  draught_m: number | null;
  destination: string | null;
  /** UTC, e.g. "12-31 23:59" or a part of it. */
  eta: string | null;
  /** Only of an aid to navigation: it exists only as a message; it has drifted away. */
  virtual: boolean | null;
  off_position: boolean | null;
  latitude: number | null;
  longitude: number | null;
  /** Over ground. */
  speed_kn: number | null;
  course: number | null;
  /** Where the bow points. */
  heading: number | null;
  turning: "left" | "right" | null;
  /** In words. */
  status: string | null;
  altitude_m: number | null;
  signal_db: number;
  messages: number;
  seen_s: number;
  position_s: number | null;
  stale: boolean;
  distance_km: number | null;
  bearing_deg: number | null;
  trail: [number, number][];
}

export interface ShipState extends TrackingState {
  type: "ships";
  /** How many messages of each type were received. */
  types: Record<string, number>;
  ships: Ship[];
}

/**
 * Where a balloon will probably land: the rest of its flight, simulated a thousand times with the
 * winds that it has measured itself. Places are [latitude, longitude].
 */
export interface Landing {
  /** The middle of the simulated landings. */
  latitude: number;
  longitude: number;
  /** 9 of 10 of them are this close to it. */
  radius_km: number;
  /** Seconds until then. Negative if that has passed. */
  in_s: number;
  /** 8 of 10 are between these. */
  between_s: [earliest: number, latest: number];
  /** At which altitude it was taken to burst, in the middle. null once it has. */
  burst_m: number | null;
  /** Part of the time until then with a wind that was measured, 0 to 1. */
  wind_known: number;
  distance_km: number | null;
  bearing_deg: number | null;
  /** Outlines with 50% and 90% of the landings inside, and some of these. */
  half: [number, number][];
  most: [number, number][];
  points: [number, number][];
}

/**
 * A weather balloon (RS41 radiosonde). null means that it wasn't received. Texts can contain any
 * printable character.
 */
export interface Balloon {
  serial: string;
  /** Such as "RS41-SGP". "RS41" until the exact type is known. */
  kind: string;
  /** A military one. Only the serial number, frame, battery and signal are known. */
  encrypted: boolean;
  /** Hz, as measured with the dongle, and what the transmitter is set to. */
  freq: number;
  set_freq: number | null;
  /** Seconds since it was switched on. */
  frame: number;
  /** ISO 8601 without a time zone. GPS time is 18 s ahead of UTC. */
  time: string | null;
  time_scale: "GPS" | "UTC" | null;
  latitude: number | null;
  longitude: number | null;
  /** Above the WGS84 ellipsoid. */
  altitude_m: number | null;
  speed_ms: number | null;
  /** Direction of flight, degrees. */
  track: number | null;
  climb_ms: number | null;
  satellites: number | null;
  battery_v: number | null;
  temperature_c: number | null;
  humidity: number | null;
  /** Only with a pressure sensor. */
  pressure_hpa: number | null;
  /** Parts of the calibration that have been received, of 51. */
  calibration: number;
  noticed_descent: boolean;
  /** Until the transmitter switches off, while that timer runs, and what it is set to. */
  kill_countdown_s: number | null;
  kill_after_s: number | null;
  /** From attached instruments, not interpreted. */
  xdata: string[];
  signal_db: number;
  snr_db: number | null;
  frames: number;
  /** Bytes that were wrong and have been repaired. */
  corrected: number;
  seen_s: number;
  position_s: number | null;
  stale: boolean;
  // What radiokit infers.
  flight: "ascending" | "burst" | "descending" | "level" | "landed" | null;
  /** It was seen rising, and now falls. */
  burst: boolean;
  highest_m: number | null;
  /** null if it can't be said (yet), or on the ground. */
  landing: Landing | null;
  estimated_pressure_hpa: number | null;
  distance_km: number | null;
  bearing_deg: number | null;
  elevation_deg: number | null;
  /** The whole flight, oldest first. */
  trail: [latitude: number, longitude: number, altitude_m: number][];
}

/** Where the radio listens for balloons. Frequencies in Hz. */
export interface BalloonSearch {
  /**
   * "staying": where something was found. "manual": at `freq`, which was typed in. "fixed": the
   * radio was not tuned for balloons, but receives some of their band.
   */
  phase: "searching" | "staying" | "manual" | "fixed" | null;
  freq: number | null;
  /** What is received or searched now. */
  window: [from: number, to: number] | null;
  part: number | null;
  parts: number | null;
  /** Sweeps in which no sonde was found. */
  sweeps: number;
  /** Until it searches again, if nothing is received. */
  patience_s: number | null;
}

export interface BalloonState extends TrackingState {
  type: "balloons";
  search: BalloonSearch;
  /** As wide as a sonde, but can't be read. */
  signals: { freq: number; snr_db: number }[];
  /** Why tracking ended by itself. */
  problem: string | null;
  balloons: Balloon[];
}

export type ScanMode = "am" | "nbfm" | "wbfm";

/** A band to scan. Frequencies in Hz. */
export interface ScanBand {
  /** "custom" for a range of the user's choice. */
  id: string;
  name: string;
  start: number;
  stop: number;
  /** The first channel; the others follow every `spacing`. */
  first: number;
  spacing: number;
  /** How to listen to it. */
  mode: ScanMode;
  bandwidth_hz: number;
}

export interface ScanRange {
  start: number;
  stop: number;
  mode: ScanMode;
  /** null = the usual one of the mode. */
  spacing: number | null;
}

/** What the scanner offers. */
export interface ScanOptions {
  bands: ScanBand[];
  custom: { min: number; max: number; max_width: number; spacings: Record<ScanMode, number[]> };
  threshold_db: [number, number];
  default_threshold_db: number;
}

/** A channel that was heard at least once. Times are seconds since 1970, levels dBFS. */
export interface ScanChannel {
  freq: number;
  looks: number;
  /** In this many of the looks. */
  heard: number;
  level_db: number;
  max_db: number;
  first_heard: number;
  last_heard: number;
  /** Heard in the latest look. */
  active: boolean;
  /** Heard in nearly every look. */
  always_on: boolean;
}

export interface ScanState {
  type: "scan";
  status: "scanning" | "paused" | "stopped";
  /** Why scanning ended by itself while the radio goes on. */
  problem: string | null;
  threshold_db: number;
  /** Of the latest look. */
  time: number | null;
  /** What the results are of; null if there are none. */
  band: ScanBand | null;
  source: SourceKind | null;
  /** Watched all the time, because it is narrow enough. */
  continuous: boolean;
  /** Complete sweeps. */
  looks: number;
  look_s: number | null;
  /** Measured time from one look at a frequency to the next. */
  revisit_s: number | null;
  /** Levels at evenly spaced frequencies from `low` to `high`; null = not received yet. */
  spectrum: {
    low: number;
    high: number;
    level: (number | null)[];
    max: (number | null)[];
  } | null;
  channels: ScanChannel[];
  /** There were too many channels; those heard least are missing. */
  dropped: boolean;
}

/** A picture in the gallery, from GET /api/sstv. */
/** How a transmitter sends: a steady carrier, or an FM broadcast. */
export type TransmitterKind = "carrier" | "fm";

/** A distant transmitter whose echoes from meteors can be heard. */
export interface Transmitter {
  id: string;
  name: string;
  freq: number;
  kind: TransmitterKind;
  latitude: number | null;
  longitude: number | null;
  region: string;
  /** Azimuths between which it radiates, clockwise; null = all. */
  beam: [number, number] | null;
  coverage: string;
  notes: string;
  on_air: boolean;
  source: string;
  checked: string | null;
  /** From the user's own file. */
  own: boolean;
  /** Length of each leg of a dipole, calculated. */
  leg_m: number;
  /** How well it suits the stored location, calculated; null without a location. */
  prospect: Prospect | null;
}

export interface Prospect {
  score: number;
  sentence: string;
  distance_km: number | null;
  bearing_deg: number | null;
  /** Where the broad side of the antenna should face; null = it doesn't matter. */
  face_deg: number | null;
  /** Above which part of the Earth echoes can come from. */
  area: {
    center: [number, number];
    outline: [number, number][];
    size_km2: number;
  } | null;
}

export interface TransmitterList {
  /** The user's own file, and what is wrong with it. */
  file: string;
  problem: string | null;
  /** The most suitable first, if a location is stored. */
  transmitters: Transmitter[];
}

export type EchoType = "short" | "long" | "head" | "moving" | "interference" | "unclear";

export interface Echo {
  id: number;
  /** Seconds since 1970. */
  time: number;
  length_s: number;
  /** Over the noise in 25 Hz. */
  peak_db: number;
  /** From the transmitter's frequency. */
  shift_hz: number | null;
  drift_hz_s: number | null;
  width_hz: number | null;
  decay_db_s: number | null;
  /** How far a head echo rushed at the beginning, and for how long. */
  sweep_hz: number | null;
  sweep_s: number;
  /** Inferred, like what follows. */
  type: EchoType;
  reason: string;
  /** Counts as a probable meteor. */
  probable: boolean;
  /** Its spectrum and curve are still there. */
  detailed: boolean;
  /** Its sound is still there, or was saved. */
  clip: boolean;
}

export interface EchoDetails extends Echo {
  freq: number;
  /** Strength from `start_s` after its beginning, in steps. */
  curve: { start_s: number; step_s: number; db: number[] };
  /** Seconds after its beginning, and the shift then. */
  path: [number, number][];
  picture: {
    /** Base64: a row per time, each with `width` frequencies. */
    data: string;
    width: number;
    low_hz: number;
    high_hz: number;
    start_s: number;
    step_s: number;
    floor_db: number;
    db_per_step: number;
  } | null;
}

export interface ClipSettings {
  on: boolean;
  /** Nothing more is saved beyond this. Nothing is deleted, either. */
  limit_mb: number;
}

/** About listening for meteors. (`MeteorState` is about Meteor-M satellites.) */
export interface EchoState {
  type: "echoes";
  status: "live" | "paused" | "stopped";
  /** Why listening ended by itself. */
  problem: string | null;
  /** Why echoes aren't being saved. */
  history_problem: string | null;
  transmitter: Pick<Transmitter, "id" | "name" | "freq" | "kind"> | null;
  source: SourceKind | null;
  /** The noise is known, and echoes are found. */
  ready: boolean;
  noise_db: number | null;
  overloaded: boolean;
  /** How many echoes are going on. */
  following: number;
  usual_shift_hz: number | null;
  last_hour: { probable: number; others: number; listened_s: number };
  /** Clips of probable meteors. */
  clips: ClipSettings & {
    /** How many were saved, and their size. */
    count: number;
    used_mb: number;
    folder: string;
    /** Why none are being saved, although that is on. */
    problem: string | null;
  };
  /** The latest, the oldest first. */
  echoes: Echo[];
}

/** The radiant of a shower in the sky of the stored location during 24 hours. Calculated. */
export interface RadiantSky {
  /** Seconds since 1970, azimuth and elevation, every ten minutes. */
  path: [number, number, number][];
  highest: number;
  lowest: number;
  /** Between which times it is highest; null if it stays low or never rises. */
  best: [number, number] | null;
}

/** A meteor shower, from published lists. Times are seconds since 1970. */
export interface Shower {
  code: string;
  name: string;
  /** Right ascension and declination at the peak. */
  radiant: [number, number];
  speed_km_s: number;
  /** Meteors per hour that one would see under a perfect sky at the usual peak. */
  zhr: number | null;
  /** Usually nothing, rarely much. */
  variable: boolean;
  /** Its radiant is close to the Sun. */
  daytime: boolean;
  active: boolean;
  begin: number;
  peak: number;
  end: number;
  /** Of the next 24 hours if it is active, otherwise around its peak. Null without a location. */
  sky: RadiantSky | null;
}

/** From `GET /api/echoes/showers`: the active showers, then the others by when they begin. */
export interface ShowerCalendar {
  now: number;
  credits: { text: string; url: string }[];
  located: boolean;
  showers: Shower[];
  /** Height of the point that the Earth flies toward: time and degrees, every half hour. */
  rhythm: [number, number][] | null;
}

/** What was heard in the last days, from `GET /api/echoes/history`. */
export interface EchoHistory {
  source: SourceKind;
  /** Seconds since 1970, like all times. */
  now: number;
  piece_s: number;
  days: number;
  /** Transmitters that were listened to, the latest first. */
  channels: {
    freq: number;
    kind: TransmitterKind;
    transmitter: string;
    first: number;
    last: number;
    listened_s: number;
  }[];
  /** The one that `pieces` is about. */
  freq: number | null;
  /** Start, seconds listened, probable meteors, others. When nobody listened is left out. */
  pieces: [number, number, number, number][];
}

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

/** An image of a weather satellite. */
export interface MeteorImage {
  file: string;
  /** 1 to 6; null if it was made from several. */
  channel: number | null;
  label: string;
  width: number;
  height: number;
  /** Enough is known to place it on the map. */
  on_map: boolean;
}

/** Where an image is on the ground, from GET /api/meteor/{pass}/{file}/map. */
export interface ImageMesh {
  /** Pixels and lines at which the places are given; the last ones are the size of the image. */
  x: number[];
  y: number[];
  /** Latitude and longitude for each, line by line. null: past the horizon. */
  points: ([number, number] | null)[][];
}

/** How far coastlines in an image are from the map's, from GET /api/meteor/{pass}/{file}/coast. */
export interface CoastMatch {
  /** Pixels to the right and lines down by which the image has to be read farther to fit. */
  dx: number;
  dy: number;
  error_km: number;
  across_km: number;
  along_km: number;
}

/** The images of a pass, from GET /api/meteor. */
export interface MeteorPass {
  id: string;
  /** The id of a satellite, or null if it isn't known which it was. */
  satellite: string | null;
  name: string;
  recording: string;
  time: string;
  freq: number;
  /** Thousands of symbols per second. */
  rate: number;
  snr_db: number | null;
  /** Part of the lines that are missing. */
  missing: number;
  /** The first line is the southernmost. */
  northbound: boolean;
  images: MeteorImage[];
}

export interface MeteorGallery {
  folder: string;
  passes: MeteorPass[];
}

/** Making weather images from recordings, which SatDump does. */
export interface MeteorState {
  type: "meteor";
  /** SatDump is installed. */
  satdump: boolean;
  gallery_rev: number;
  /** The latest recording that was worked on. */
  job: {
    recording: string;
    running: boolean;
    step: "demodulating" | "decoding" | "images" | null;
    /** 0 to 1, within the step. */
    progress: number;
    rate: number | null;
    /** The pass in the gallery; null if there was no image, which is no failure. */
    found: string | null;
    cancelled: boolean;
    problem: string | null;
    /** Best signal during the recording, dB above the noise. */
    snr_db: number | null;
  } | null;
}

/** Who is heard by packet radio. All of it is what somebody sent, under any name. */
export interface PacketStation {
  id: string;
  name: string;
  /** Null for a station. Otherwise this is something that the reporter says is there. */
  reporter: string | null;
  packets: number;
  time: string;
  relayed_by: string[];
  latitude: number | null;
  longitude: number | null;
  /** It can be this far from there, because the sender left digits out. */
  within_km: number | null;
  symbol: string | null;
  course: number | null;
  speed_kn: number | null;
  altitude_m: number | null;
  text: string | null;
  distance_km: number | null;
  bearing_deg: number | null;
}

export interface RadioPacket {
  id: number;
  time: string;
  source: string;
  destination: string;
  path: string;
  report: "position" | "object" | "message" | "status" | "other";
  name: string | null;
  to: string | null;
  text: string;
  signal_db: number | null;
  /** Measured: Doppler shift and the dongle's error together. */
  offset_hz: number | null;
}

/** Packets read during a pass or from a recording. */
export interface PacketState {
  type: "packets";
  /** The frequency on which they are being read. */
  receiving: number | null;
  from: { recording: string | null; simulated: boolean; freq: number | null; started: string } | null;
  count: number;
  /** The newest first. */
  packets: RadioPacket[];
  /** The one heard last comes first. */
  stations: PacketStation[];
  job: FileJob | null;
}

/** What the FM station that is listened to says about itself. Unknown values are null. */
export interface RdsState {
  type: "rds";
  /** "none": nothing was received so far; "edge": not enough of the band on one side of it. */
  status: "off" | "edge" | "searching" | "none" | "receiving";
  /** The station that all of this is about. */
  freq: number | null;
  /** Blocks without errors, percent. */
  quality: number | null;
  pi: string | null;
  name: string | null;
  /** It sends changing texts in place of its name. */
  name_changes: boolean;
  text: string | null;
  programme_type: number | null;
  programme_type_name: string | null;
  /** The list that the name of the type is from: Europe or North America. */
  names_from: "RDS" | "RBDS";
  traffic_programme: boolean | null;
  traffic_announcement: boolean | null;
  /** False is speech. */
  music: boolean | null;
  /** Local time according to the station, with its time zone. Often wrong. */
  clock: string | null;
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
  rows_per_s: [number, number];
  scan: ScanOptions;
  sensors: { bands: SensorBand[]; psi_per_bar: number };
}

export interface EngineState {
  type: "state";
  running: boolean;
  /** While scanning, `source` and `receiver` are what the radio goes back to. */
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
  /** Of a recorded pass: the satellite, what it sends and when it rose. */
  pass: RecordedPass | null;
}

export interface RecordedPass {
  satellite: string;
  name: string;
  type: Downlink["type"];
  freq: number;
  time: string;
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
  /** During a satellite pass: how far its signal is above the noise. */
  snr_db: number | null;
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
  | MeteorState
  | PacketState
  | RdsState
  | PassState
  | SatelliteState
  | AircraftState
  | ShipState
  | BalloonState
  | SensorState
  | ScanState
  | EchoState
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
  | { cmd: "track"; on: boolean; what: Tracked; freq?: number; band?: string }
  | ({ cmd: "sensor"; key: string } & Partial<SensorSettings>)
  | { cmd: "scan"; on: true; band: string | ScanRange; threshold_db: number }
  | { cmd: "scan"; on: false }
  | { cmd: "scan_clear" }
  | { cmd: "echoes"; on: true; transmitter: string }
  | { cmd: "echoes"; on: true; freq: number; kind: TransmitterKind }
  | { cmd: "echoes"; on: false }
  | { cmd: "clips"; settings: ClipSettings }
  | { cmd: "listen"; settings: ReceiverSettings }
  | { cmd: "sstv"; settings: SstvSettings }
  | { cmd: "sstv_file"; recording: string }
  | { cmd: "sstv_cancel" }
  | { cmd: "meteor"; recording: string }
  | { cmd: "meteor_cancel" }
  | { cmd: "packets"; recording: string }
  | { cmd: "packets_cancel" }
  | { cmd: "location"; location: Location | null }
  | { cmd: "auto_record"; on: boolean; min_elevation: number }
  | {
      cmd: "satellite";
      satellite: string;
      shown: boolean;
      downlink: string;
      auto_record?: boolean;
      min_elevation?: number;
    }
  | { cmd: "satellite_order"; satellites: string[] }
  | { cmd: "record_pass"; pass_id: string; on: boolean }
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

/** Strengths around the transmitter's frequency in a quarter of a second. */
export interface EchoRow {
  seq: number;
  /** When it ended, seconds since 1970. */
  time: number;
  /** Distance of the first and last value from the transmitter's frequency, Hz. */
  halfWidth: number;
  /** Of a value of 0; the noise is at 0 dB. */
  floorDb: number;
  dbPerStep: number;
  bins: Uint8Array;
}

/** Decode a binary frame if it holds a row of the spectrum of echoes, from `offset` on. */
export function parseEchoRow(buffer: ArrayBuffer, offset = 0): EchoRow | null {
  if (buffer.byteLength < offset + ECHO_HEADER_BYTES) return null;
  const v = new DataView(buffer, offset);
  const width = v.getUint16(2, true);
  if (v.getUint8(0) !== FRAME_ECHO_ROW || v.getUint8(1) !== PROTOCOL_VERSION) return null;
  if (v.byteLength < ECHO_HEADER_BYTES + width) return null;
  return {
    seq: v.getUint32(4, true),
    time: v.getFloat64(8, true),
    halfWidth: v.getFloat32(16, true),
    floorDb: v.getFloat32(20, true),
    dbPerStep: v.getFloat32(24, true),
    bins: new Uint8Array(buffer, offset + ECHO_HEADER_BYTES, width),
  };
}

/** The same for many rows, one after the other. */
export function parseEchoRows(buffer: ArrayBuffer): EchoRow[] {
  const rows: EchoRow[] = [];
  let offset = 0;
  for (;;) {
    const row = parseEchoRow(buffer, offset);
    if (!row) return rows;
    rows.push(row);
    offset += ECHO_HEADER_BYTES + row.bins.length;
  }
}
