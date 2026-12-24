/** The table and the symbols of ships: order and wording. */

import { formatDistance, formatTrack, UNKNOWN } from "./format";
import { holdOrder } from "./order";
import type { Ship } from "./protocol";

/** What a ship is called: its name or, until that is known, its number. */
export const nameOf = (s: Ship): string => s.name ?? s.mmsi;

/** Base stations, rescue aircraft and distress beacons don't send a name. */
export const awaitsName = (s: Ship): boolean =>
  s.name === null && (s.kind === "ship" || s.kind === "aid");

const KINDS: Record<Ship["kind"], string> = {
  ship: "type not known yet",
  base: "base station",
  aid: "aid to navigation",
  sar: "rescue aircraft",
  beacon: "distress beacon",
};

/** What it is, in words. */
export function typeOf(s: Ship): string {
  const type = s.ship_type ?? KINDS[s.kind];
  return s.virtual ? `virtual ${type}` : type;
}

/** What it is, for the narrow column of the table. */
export const shortTypeOf = (s: Ship): string =>
  s.ship_type === null && s.kind === "ship" ? UNKNOWN : typeOf(s);

const STILL_KN = 0.5;
/** Ships at anchor swing and drift. Faster than this, someone forgot to change the status. */
const ANCHORED_KN = 3;
const STILL_STATUS = new Set(["at anchor", "moored", "aground"]);

/** Whether a ship moves, or null if that isn't known. */
export function isMoving(s: Ship): boolean | null {
  const still = s.status !== null && STILL_STATUS.has(s.status);
  if (s.speed_kn === null) return still ? false : null;
  return s.speed_kn >= (still ? ANCHORED_KN : STILL_KN);
}

export type Shape = "ship" | "still" | "undirected" | "base" | "aid" | "virtual" | "sar" | "beacon";

/** Where the symbol points: the bow or, if that isn't known, the way the ship goes. */
export const directionOf = (s: Ship): number | null =>
  s.kind === "ship" && isMoving(s) !== false ? (s.heading ?? s.course) : null;

export function shapeOf(s: Ship): Shape {
  if (s.kind === "aid") return s.virtual ? "virtual" : "aid";
  if (s.kind !== "ship") return s.kind;
  if (isMoving(s) === false) return "still";
  return directionOf(s) === null ? "undirected" : "ship";
}

/** What the symbols mean, for the legend. */
export const SHAPES: [Shape, string][] = [
  ["ship", "Ship, pointing where it heads"],
  ["still", "Ship that isn't moving"],
  ["undirected", "Ship, direction not known"],
  ["base", "Base station on shore"],
  ["aid", "Buoy, beacon or light"],
  ["virtual", "Virtual mark: nothing is there"],
  ["sar", "Rescue aircraft"],
  ["beacon", "Distress beacon"],
];

/** Nearest first; those at an unknown distance last. Then by name, and by number without one. */
export function compareShips(a: Ship, b: Ship): number {
  const near = (a.distance_km ?? Infinity) - (b.distance_km ?? Infinity);
  if (near < 0 || near > 0) return near; // (not NaN, which is what two unknowns give)
  if ((a.name === null) !== (b.name === null)) return a.name === null ? 1 : -1;
  const [x, y] = [nameOf(a), nameOf(b)];
  return x === y ? (a.mmsi < b.mmsi ? -1 : 1) : x < y ? -1 : 1;
}

/**
 * Numbers in the order to show. While `hold` is set, because someone is pointing at a row,
 * rows stay where they are; new ones are added below.
 */
export function orderShips(
  previous: readonly string[],
  ships: readonly Ship[],
  hold: boolean,
): string[] {
  const sorted = [...ships].sort(compareShips).map((s) => s.mmsi);
  return hold ? holdOrder(previous, sorted) : sorted;
}

/** Knots. The highest value that can be sent means that or more. */
export function formatKnots(s: Ship): string {
  if (s.speed_kn === null) return UNKNOWN;
  if (s.kind === "sar") return s.speed_kn >= 1022 ? "1022+" : s.speed_kn.toFixed(0);
  return s.speed_kn >= 102.2 ? "102+" : s.speed_kn.toFixed(1);
}

/** "45 s", "3 min", "1 h". */
export function formatAge(seconds: number): string {
  const s = Math.floor(seconds);
  if (s < 60) return `${s} s`;
  return s < 3600 ? `${Math.floor(s / 60)} min` : `${Math.floor(s / 3600)} h`;
}

/** Length and width. Either can be missing, and is 0 then. */
export function formatSize(s: Ship): string {
  const [length, beam] = [s.length_m || null, s.beam_m || null];
  if (length === null && beam === null) return UNKNOWN;
  if (beam === null) return `${length} m long`;
  return length === null ? `${beam} m wide` : `${length} × ${beam} m`;
}

export function formatDraught(meters: number | null): string {
  if (meters === null) return UNKNOWN;
  return meters >= 25.5 ? "25.5 m or more" : `${meters.toFixed(1)} m`;
}

/** The second line of the label on the map. */
export function labelOf(s: Ship): string {
  if (awaitsName(s)) return "name not known yet";
  if (s.kind === "sar" && s.altitude_m !== null) return `${s.altitude_m} m high`;
  if (s.kind !== "ship") return typeOf(s);
  return s.speed_kn === null ? "" : `${formatKnots(s)} kn`;
}

/** Everything about a ship that isn't in the table. What isn't known is said, if it is usual. */
export function detailsOf(s: Ship): [name: string, value: string][] {
  const out: [string, string][] = [["MMSI", s.mmsi]];
  const add = (name: string, value: string | null, always = false) => {
    if (always || (value !== null && value !== UNKNOWN)) out.push([name, value ?? UNKNOWN]);
  };
  const ship = s.kind === "ship";
  add("Type", typeOf(s));
  add("Callsign", s.callsign, ship);
  if (ship) {
    add("Status", s.status, s.station !== "B"); // class B doesn't send any
    add("Destination", s.destination, s.station !== "B");
    add("Expected", s.eta && `${s.eta} UTC`);
    add("Size", formatSize(s), true);
    add("Draught", formatDraught(s.draught_m), s.station !== "B");
    add("Heading", formatTrack(s.heading));
    add("Turning", s.turning);
    add("IMO number", s.imo === null ? null : String(s.imo));
  }
  if (s.kind === "aid") {
    add("Size", formatSize(s));
    if (s.off_position !== null) add("Place", s.off_position ? "has drifted away" : "where it should be");
  }
  if (s.altitude_m !== null) add("Altitude", `${s.altitude_m} m`);
  add("Position", s.position_s === null ? "not sent" : `${formatAge(s.position_s)} ago`);
  return out;
}

/** Messages by type that aren't read, e.g. "3 of type 8, 1 of type 20", or null. */
const READ = new Set(["1", "2", "3", "4", "5", "9", "11", "18", "19", "21", "24"]);
export function otherTypes(types: Record<string, number>): string | null {
  const others = Object.entries(types).filter(([type]) => !READ.has(type));
  return others.length ? others.map(([type, n]) => `${n} of type ${type}`).join(", ") : null;
}

export { formatDistance, formatTrack, UNKNOWN };
