import type { Balloon, BalloonSearch, BalloonState, Landing } from "./protocol";

/** A sonde of which nothing but its serial number is known, and what `more` says. */
export const makeBalloon = (serial: string, more: Partial<Balloon> = {}): Balloon => ({
  serial, kind: "RS41", encrypted: false, freq: 402.7e6, set_freq: null, frame: 100,
  time: null, time_scale: null, latitude: null, longitude: null, altitude_m: null,
  speed_ms: null, track: null, climb_ms: null, satellites: null, battery_v: null,
  temperature_c: null, humidity: null, pressure_hpa: null, calibration: 0, noticed_descent: false,
  kill_countdown_s: null, kill_after_s: null, xdata: [], signal_db: -40, snr_db: null, frames: 1,
  corrected: 0, seen_s: 0, position_s: null, stale: false, flight: null, burst: false,
  highest_m: null, estimated_pressure_hpa: null, distance_km: null, bearing_deg: null,
  elevation_deg: null, landing: null, trail: [], ...more,
}); // prettier-ignore

export const makeLanding = (more: Partial<Landing> = {}): Landing => ({
  latitude: 51.2, longitude: 3.4, radius_km: 4.8, in_s: 1500, between_s: [1200, 1980],
  burst_m: null, wind_known: 0.98, distance_km: null, bearing_deg: null, half: [], most: [],
  points: [], ...more,
}); // prettier-ignore

export const makeState = (
  search: Partial<BalloonSearch>,
  more: Partial<BalloonState> = {},
): BalloonState => ({
  type: "balloons", status: "live", started_here: true, source: "rtlsdr", messages: 0, time: 0,
  search: {
    phase: "staying", freq: null, window: [402.1e6, 404.1e6], part: null, parts: null, sweeps: 0,
    patience_s: null, ...search,
  },
  signals: [], problem: null, balloons: [], ...more,
}); // prettier-ignore
