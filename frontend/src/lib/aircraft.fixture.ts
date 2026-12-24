/** For tests. */

import type { Aircraft } from "./protocol";

/** An aircraft of which nothing else is known. */
export const makeAircraft = (icao: string, more: Partial<Aircraft> = {}): Aircraft => ({
  icao,
  callsign: null,
  latitude: null,
  longitude: null,
  on_ground: false,
  altitude_ft: null,
  speed_kt: null,
  speed_type: null,
  track_deg: null,
  track_type: null,
  vertical_rate_fpm: null,
  category: null,
  gnss_minus_baro_ft: null,
  squawk: null,
  emergency: null,
  selected_altitude_ft: null,
  selected_by: null,
  selected_heading_deg: null,
  pressure_hpa: null,
  modes: null,
  adsb_version: null,
  accuracy_m: null,
  signal_db: -20,
  messages: 1,
  seen_s: 0,
  position_s: null,
  stale: false,
  distance_km: null,
  bearing_deg: null,
  trail: [],
  ...more,
});
