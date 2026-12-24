/** The list and the details of aircraft: order, colors and wording. */

import type { Aviation } from "./aviation";
import {
  airlineOf, airportOf, alertOf, CATEGORIES, closestApproach, elevationOf, phaseOf, PHASES, positionOf,
  SQUAWKS, turnOf, untilSelected, type Phase,
} from "./flight"; // prettier-ignore
import { compass, formatDistance, formatTrack, UNKNOWN } from "./format";
import type { Position } from "./geo";
import { holdOrder } from "./order";
import type { Aircraft } from "./protocol";
import { countryOf, isUsMilitary, usRegistration } from "./registration";

export { formatDistance, formatTrack, UNKNOWN };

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
  return hold ? holdOrder(previous, sorted) : sorted;
}

const whole = (n: number | null): string => (n === null ? UNKNOWN : String(Math.round(n)));

export const formatAltitude = (a: Aircraft): string =>
  a.on_ground ? "ground" : whole(a.altitude_ft);

export const formatSpeed = (a: Aircraft): string => whole(a.speed_kt);

export function formatClimb(fpm: number | null): string {
  if (fpm === null) return UNKNOWN;
  return fpm === 0 ? "0" : `${fpm > 0 ? "↑" : "↓"} ${Math.abs(fpm)}`;
}

export const formatSeen = (seconds: number): string => `${Math.floor(seconds)} s`;

/** What kind of speed it is, for the tooltip. */
export function speedKind(a: Aircraft): string {
  return { ground: "Ground speed", true: "True airspeed", indicated: "Indicated airspeed" }[
    a.speed_type ?? "ground"
  ];
}

/** Colors for altitudes: one hue, lighter the higher. Checked for contrast and for color blindness. */
export const ALTITUDE_BANDS: readonly { below: number; color: string; label: string }[] = [
  { below: 5_000, color: "#2f6f9f", label: "below 5 000 ft" },
  { below: 15_000, color: "#3f8fc4", label: "5 000 to 15 000 ft" },
  { below: 25_000, color: "#63b0de", label: "15 000 to 25 000 ft" },
  { below: 35_000, color: "#98d0ef", label: "25 000 to 35 000 ft" },
  { below: Infinity, color: "#dff3fd", label: "above 35 000 ft" },
];
/** On the ground, or at an unknown altitude. */
export const NO_ALTITUDE_COLOR = "#93a1a4";

const colorAt = (ft: number | null): string =>
  ft === null ? NO_ALTITUDE_COLOR : ALTITUDE_BANDS.find((b) => ft < b.below)!.color;

export const altitudeColor = (a: Aircraft): string => colorAt(a.on_ground ? null : a.altitude_ft);

/** The way it has come, up to where it is, in pieces of one color. */
export function trailPieces(a: Aircraft): { color: string; points: Position[] }[] {
  const here = positionOf(a);
  if (!here) return [];
  const pieces: { color: string; points: Position[] }[] = [];
  let last: Position | null = null;
  for (const [lat, lon, ft] of [...a.trail, [...here, a.on_ground ? null : a.altitude_ft] as const]) {
    const point: Position = [lat, lon];
    const color = colorAt(ft);
    const piece = pieces.at(-1);
    if (piece?.color === color) piece.points.push(point);
    else pieces.push({ color, points: last ? [last, point] : [point] });
    last = point;
  }
  return pieces.filter((p) => p.points.length > 1);
}

/** Hundreds of feet, as controllers see it, and whether it climbs or descends: "240 ↓". */
export function formatLevel(a: Aircraft): string {
  if (a.on_ground) return "ground";
  if (a.altitude_ft === null) return "";
  const level = String(Math.max(0, Math.round(a.altitude_ft / 100))).padStart(3, "0");
  const phase = phaseOf(a);
  return level + (phase === "climbing" ? " ↑" : phase === "descending" ? " ↓" : "");
}

/** Time ahead. Inferred ones aren't exact, so not to the second. */
export const formatMinutes = (seconds: number): string =>
  seconds < 60 ? "less than a minute" : `${Math.round(seconds / 60)} min`;

const feet = (ft: number): string => `${Math.round(ft)} ft (${(ft * 0.0003048).toFixed(1)} km)`;

/** Name and value, and for what is inferred also from what. */
export type Detail = [name: string, value: string, how?: string];

/** What it has sent. */
export function receivedOf(a: Aircraft): Detail[] {
  const out: Detail[] = [];
  const add = (name: string, value: string | null | false) => value && out.push([name, value]);
  const kind = a.category && (CATEGORIES[a.category]?.[0] ?? `Category ${a.category}`);
  add("Kind", kind);
  add("Altitude", a.on_ground ? "on the ground" : a.altitude_ft !== null && feet(a.altitude_ft));
  if (a.speed_kt !== null) {
    const through = a.speed_type === "ground" ? "" : `, ${speedKind(a).toLowerCase()}`;
    add("Speed", `${Math.round(a.speed_kt)} kt (${Math.round(a.speed_kt * 1.852)} km/h)${through}`);
  }
  if (a.track_deg !== null) {
    add(a.track_type === "heading" ? "Heading" : "Track", `${formatTrack(a.track_deg)} (${compass(a.track_deg)})`);
  }
  if (a.vertical_rate_fpm !== null) {
    add("Climb", `${formatClimb(a.vertical_rate_fpm)} ft/min (${(a.vertical_rate_fpm * 0.00508).toFixed(1)} m/s)`);
  }
  add("Squawk", a.squawk);
  if (a.selected_altitude_ft !== null) {
    // It is sent in steps of 32 ft, but chosen in hundreds.
    const ft = Math.round(a.selected_altitude_ft / 100) * 100;
    add("Set altitude", `${ft} ft, by the ${a.selected_by === "computer" ? "flight computer" : "pilot"}`);
  }
  add("Set heading", a.selected_heading_deg !== null && formatTrack(a.selected_heading_deg));
  add("Altimeter", a.pressure_hpa !== null && `${a.pressure_hpa.toFixed(1)} hPa`);
  add("Switched on", a.modes && (a.modes.join(", ") || "none"));
  if (a.latitude !== null && a.longitude !== null) {
    const accuracy = a.accuracy_m === null ? "" : ` ± ${a.accuracy_m < 1000 ? `${a.accuracy_m} m` : `${(a.accuracy_m / 1000).toFixed(1)} km`}`;
    add("Position", `${a.latitude.toFixed(3)}, ${a.longitude.toFixed(3)}${accuracy}`);
  }
  add("Address", a.icao);
  add("Signal", `${a.signal_db.toFixed(0)} dBFS, ${a.messages} messages`);
  add("ADS-B", a.adsb_version !== null && `version ${a.adsb_version}`);
  return out;
}

const AIRPORT_WORDS = { at: "At", landing: "Probably landing at", from: "Probably took off from", towards: "Probably going to" };

/** What follows from that, by calculation or as a good guess. */
export function inferredOf(a: Aircraft, home: Position | null, aviation: Aviation | null): Detail[] {
  const out: Detail[] = [];
  const add = (name: string, value: string | null | undefined, how: string) => value && out.push([name, value, how]);

  const phase = phaseOf(a);
  const turn = turnOf(a);
  const turning = turn === "circling" ? "circling" : turn && `turning ${turn}`;
  const doing = [phase && PHASES[phase], turning].filter(Boolean).join(", ");
  add("Doing", doing && doing[0]!.toUpperCase() + doing.slice(1), "From its climb rate, speed and trail");
  const left = untilSelected(a);
  if (left !== null) add("Levels off", `in ${formatMinutes(left)}`, "From its climb rate and the altitude that is set");

  if (aviation) {
    const guess = airportOf(a, aviation.airports);
    if (guess) {
      const { airport, runway } = guess;
      const name = `${airport.name} (${airport.iata || airport.code})`;
      add("Airport", `${AIRPORT_WORDS[guess.what]} ${name}${runway ? `, runway ${runway}` : ""}`,
        "From its position, altitude and direction");
    }
    add("Airline", airlineOf(a.callsign, aviation.airlines), "From the first three letters of its callsign");
  }
  add("Registered", countryOf(a.icao), "From its address: each country has its own range");
  add("Registration", usRegistration(a.icao), "From its address, which follows from it in the United States");
  if (isUsMilitary(a.icao)) add("Operator", "Probably military or government", "Its address isn't in the civil range");
  const squawk = a.squawk && SQUAWKS[a.squawk];
  if (squawk) add("Squawk", `Usually: ${squawk}`, "The meaning of these numbers can differ by country");

  if (a.distance_km !== null && a.bearing_deg !== null && !a.on_ground) {
    const angle = a.altitude_ft === null ? null : elevationOf(a.distance_km, a.altitude_ft);
    const up = angle === null ? "" : angle < 0 ? ", below your horizon" : `, ${Math.round(angle)}° above the horizon`;
    add("Look", `${compass(a.bearing_deg)} (${formatTrack(a.bearing_deg)})${up}`, "From its position and altitude and your location");
  }
  if (home) {
    const next = closestApproach(a, home);
    if (next) {
      const up = next.elevation === null || next.elevation < 0 ? "" : `, ${Math.round(next.elevation)}° up in the ${compass(next.bearing)}`;
      add("Closest", `${formatDistance(next.km)} km in ${formatMinutes(next.seconds)}${up}`, "If it goes straight on at this speed and altitude");
    }
  }
  if (!a.on_ground && a.altitude_ft !== null && a.gnss_minus_baro_ft !== null) {
    add("GPS height", feet(a.altitude_ft + a.gnss_minus_baro_ft), "Its altitude plus the difference it sends. Above the ellipsoid, not the sea");
  }
  return out;
}

/** The aircraft with the most of something, if any has it. */
function most(aircraft: readonly Aircraft[], of: (a: Aircraft) => number | null): Aircraft | null {
  let best: Aircraft | null = null;
  for (const a of aircraft) if (of(a) !== null && (!best || of(a)! > of(best)!)) best = a;
  return best;
}

/** The traffic as a whole, for when none is highlighted. */
export function overviewOf(
  aircraft: readonly Aircraft[],
  reach: readonly (number | null)[] | null,
  aviation: Aviation | null,
): Detail[] {
  const out: Detail[] = [];
  const count = (...phases: Phase[]) => aircraft.filter((a) => phases.includes(phaseOf(a)!)).length;
  const words: [number, string][] = [
    [count("climbing"), "climbing"],
    [count("level"), "level"],
    [count("descending"), "descending"],
    [count("standing", "taxiing", "runway"), "on the ground"],
  ];
  const doing = words.filter(([n]) => n).map(([n, word]) => `${n} ${word}`).join(", ");
  if (doing) out.push(["Traffic", doing]);

  const near = most(aircraft, (a) => (a.distance_km === null ? null : -a.distance_km));
  if (near) out.push(["Nearest", `${nameOf(near)}, ${formatDistance(near.distance_km)} km ${compass(near.bearing_deg!)}`]);
  const high = most(aircraft, (a) => (a.on_ground ? null : a.altitude_ft));
  if (high) out.push(["Highest", `${nameOf(high)}, ${feet(high.altitude_ft!)}`]);
  const fast = most(aircraft, (a) => (a.speed_type === "ground" ? a.speed_kt : null));
  if (fast) out.push(["Fastest", `${nameOf(fast)}, ${Math.round(fast.speed_kt!)} kt (${Math.round(fast.speed_kt! * 1.852)} km/h)`]);

  const farthest = Math.max(0, ...(reach ?? []).map((km) => km ?? 0));
  if (reach && farthest) {
    const direction = (reach.indexOf(farthest) + 0.5) * (360 / reach.length);
    out.push(["Range", `up to ${formatDistance(farthest)} km, in the ${compass(direction)}`]);
  }
  const airlines = new Map<string, number>();
  for (const a of aircraft) {
    const name = aviation && airlineOf(a.callsign, aviation.airlines);
    if (name) airlines.set(name, (airlines.get(name) ?? 0) + 1);
  }
  const top = [...airlines].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1)).slice(0, 4);
  if (top.length) out.push(["Airlines", top.map(([name, n]) => (n > 1 ? `${name} (${n})` : name)).join(", ")]);
  return out;
}

/** Those that report an emergency. */
export const alertsOf = (aircraft: readonly Aircraft[]): { aircraft: Aircraft; text: string }[] =>
  aircraft.flatMap((a) => {
    const text = alertOf(a);
    return text ? [{ aircraft: a, text }] : [];
  });
