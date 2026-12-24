/** The table of aircraft: order and wording. */

import type { Aircraft } from "./protocol";

export const UNKNOWN = "–";

/** What an aircraft is called: its callsign or, until that is known, its address. */
export const nameOf = (a: Aircraft): string => a.callsign ?? a.icao;

/** Nearest first; those at an unknown distance last, by name. */
export function compareAircraft(a: Aircraft, b: Aircraft): number {
  const near = (a.distance_km ?? Infinity) - (b.distance_km ?? Infinity);
  if (near < 0 || near > 0) return near; // (not NaN, which is what two unknowns give)
  const [x, y] = [nameOf(a), nameOf(b)];
  return x === y ? (a.icao < b.icao ? -1 : 1) : x < y ? -1 : 1;
}

/**
 * Addresses in the order to show. While `hold` is set, because someone is pointing at a row,
 * rows stay where they are; new ones are added below.
 */
export function orderRows(
  previous: readonly string[],
  aircraft: readonly Aircraft[],
  hold: boolean,
): string[] {
  const sorted = [...aircraft].sort(compareAircraft).map((a) => a.icao);
  if (!hold) return sorted;
  const present = new Set(sorted);
  const kept = previous.filter((icao) => present.has(icao));
  const known = new Set(kept);
  return [...kept, ...sorted.filter((icao) => !known.has(icao))];
}

const whole = (n: number | null): string => (n === null ? UNKNOWN : String(Math.round(n)));

export const formatAltitude = (a: Aircraft): string =>
  a.on_ground ? "ground" : whole(a.altitude_ft);

export const formatSpeed = (a: Aircraft): string => whole(a.speed_kt);

/** Three digits, as pilots write it: 007°. North is 000°. */
export const formatTrack = (degrees: number | null): string =>
  degrees === null ? UNKNOWN : `${String(Math.round(degrees) % 360).padStart(3, "0")}°`;

export function formatClimb(fpm: number | null): string {
  if (fpm === null) return UNKNOWN;
  return fpm === 0 ? "0" : `${fpm > 0 ? "↑" : "↓"} ${Math.abs(fpm)}`;
}

export function formatDistance(km: number | null): string {
  if (km === null) return UNKNOWN;
  return km < 9.95 ? km.toFixed(1) : km.toFixed(0);
}

export const formatSeen = (seconds: number): string => `${Math.floor(seconds)} s`;

/** What kind of speed it is, for the tooltip. */
export function speedKind(a: Aircraft): string {
  return { ground: "Ground speed", true: "True airspeed", indicated: "Indicated airspeed" }[
    a.speed_type ?? "ground"
  ];
}
