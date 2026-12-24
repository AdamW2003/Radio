/**
 * What can be inferred from what an aircraft sends. None of this is received: it is a calculation or a
 * good guess, and the page says so. When in doubt, these functions return null.
 */

import type { Airport, RunwayEnd } from "./aviation";
import { bearingDeg, destination, distanceKm, project, trackOnMap, type Position } from "./geo";
import type { Aircraft } from "./protocol";

const KM_PER_S_PER_KT = 1.852 / 3600;
const KM_PER_FT = 0.0003048;
const EARTH_KM = 6371;
const RAD = Math.PI / 180;

/** Less than this is level flight, ft/min. */
const LEVEL_FPM = 300;

export const positionOf = (a: Aircraft): Position | null =>
  a.latitude === null || a.longitude === null ? null : [a.latitude, a.longitude];

/** From one direction to another, degrees: negative is to the left. */
const turnBetween = (from: number, to: number): number => ((((to - from + 180) % 360) + 360) % 360) - 180;

/** The airline that uses a callsign such as BAW12P: three letters, then a digit. */
export function airlineOf(callsign: string | null, airlines: ReadonlyMap<string, string>): string | null {
  const letters = /^([A-Z]{3})\d[A-Z0-9]*$/.exec(callsign ?? "")?.[1];
  return (letters && airlines.get(letters)) || null;
}

export type Phase = "standing" | "taxiing" | "runway" | "climbing" | "descending" | "level";

export function phaseOf(a: Aircraft): Phase | null {
  if (a.on_ground) {
    if (a.speed_kt === null) return null;
    return a.speed_kt < 2 ? "standing" : a.speed_kt < 50 ? "taxiing" : "runway";
  }
  if (a.vertical_rate_fpm === null) return null;
  if (Math.abs(a.vertical_rate_fpm) < LEVEL_FPM) return "level";
  return a.vertical_rate_fpm > 0 ? "climbing" : "descending";
}

export const PHASES: Record<Phase, string> = {
  standing: "Standing on the ground",
  taxiing: "Taxiing",
  runway: "Fast on the ground: taking off or landing",
  climbing: "Climbing",
  descending: "Descending",
  level: "Level flight",
};

export type Turn = "left" | "right" | "circling";

const sum = (list: readonly number[]): number => list.reduce((total, n) => total + n, 0);

/** Whether it is turning, or has gone round in the last minutes, from where it has been. */
export function turnOf(a: Aircraft): Turn | null {
  if (a.on_ground) return null;
  const directions: number[] = [];
  let last: Position | null = null;
  for (const [lat, lon] of a.trail) {
    const p: Position = [lat, lon];
    // Between points close together, the direction is mostly inaccuracy.
    if (last && distanceKm(last, p) < 0.15) continue;
    if (last) directions.push(bearingDeg(last, p));
    last = p;
  }
  const turns = directions.slice(1).map((d, i) => turnBetween(directions[i]!, d));
  if (Math.abs(sum(turns)) >= 330) return "circling";
  const recent = turns.slice(-3);
  if (recent.length < 3 || Math.abs(sum(recent)) < 15) return null;
  return sum(recent) < 0 ? "left" : "right";
}

/** Speed and direction over the ground, if it sends those. (Through the air, wind is missing.) */
function motion(a: Aircraft): { kmPerS: number; track: number } | null {
  if (a.speed_type !== "ground" || a.track_type !== "track") return null;
  if (a.speed_kt === null || a.track_deg === null || a.speed_kt < 30) return null;
  return { kmPerS: a.speed_kt * KM_PER_S_PER_KT, track: a.track_deg };
}

/** Where it will be in so many seconds if it goes straight on. */
export function aheadOf(a: Aircraft, seconds: number): Position | null {
  const [from, m] = [positionOf(a), motion(a)];
  return from && m && !a.on_ground ? destination(from, m.track, m.kmPerS * seconds) : null;
}

/** Degrees above the horizon of something so far away and so high, on a round Earth. */
export function elevationOf(km: number, altitude_ft: number): number {
  const height = altitude_ft * KM_PER_FT - km ** 2 / (2 * EARTH_KM);
  return Math.atan2(height, km) / RAD;
}

export interface Approach {
  seconds: number;
  /** Over the ground. */
  km: number;
  /** Where to look then: degrees from north, and above the horizon (if its altitude is known). */
  bearing: number;
  elevation: number | null;
  position: Position;
}

/** Farther ahead than this, few go straight on. */
const LOOK_AHEAD_S = 1200;

/** When it is closest to you if it goes straight on at the same altitude. Null if it is moving away. */
export function closestApproach(a: Aircraft, home: Position): Approach | null {
  const [from, m] = [positionOf(a), motion(a)];
  if (!from || !m || a.on_ground) return null;
  const [x, y] = project(home, from);
  const angle = trackOnMap(home, from, m.track) * RAD;
  const [vx, vy] = [m.kmPerS * Math.sin(angle), m.kmPerS * Math.cos(angle)];
  const seconds = -(x * vx + y * vy) / m.kmPerS ** 2;
  if (seconds <= 0 || seconds > LOOK_AHEAD_S) return null;
  const position = destination(from, m.track, m.kmPerS * seconds);
  const km = distanceKm(home, position);
  return {
    seconds,
    km,
    bearing: bearingDeg(home, position),
    elevation: a.altitude_ft === null ? null : elevationOf(km, a.altitude_ft),
    position,
  };
}

/** Seconds until it reaches the altitude its autopilot is set to, if it is on its way there. */
export function untilSelected(a: Aircraft): number | null {
  if (a.selected_altitude_ft === null || a.altitude_ft === null || a.vertical_rate_fpm === null) return null;
  const left = a.selected_altitude_ft - a.altitude_ft;
  if (Math.abs(left) < 200 || phaseOf(a) !== (left > 0 ? "climbing" : "descending")) return null;
  return (left / a.vertical_rate_fpm) * 60;
}

export interface AirportGuess {
  what: "at" | "landing" | "from" | "towards";
  airport: Airport;
  runway: string | null;
}

/** An approach goes down 3 degrees. */
const GLIDE_FT_PER_KM = 172;

/** How far it is beside the approach to the runway end, km, if it is flying along that. */
function besideApproach(
  from: Position,
  track: number,
  height: number,
  end: RunwayEnd,
  other: RunwayEnd,
): number | null {
  const direction = bearingDeg(end.position, other.position);
  if (Math.abs(turnBetween(direction, track)) > 10) return null;
  const [x, y] = project(end.position, from);
  const [s, c] = [Math.sin(direction * RAD), Math.cos(direction * RAD)];
  const before = -(x * s + y * c);
  const beside = Math.abs(x * c - y * s);
  if (before < -1 || before > 25 || beside > 0.3 + 0.05 * before) return null;
  return height < 800 + 1.6 * GLIDE_FT_PER_KM * Math.max(0, before) ? beside : null;
}

/**
 * Which airport it has to do with, from its position, altitude and direction. Heights come from the air
 * pressure, so they can be wrong by some hundred feet.
 */
export function airportOf(a: Aircraft, airports: readonly Airport[]): AirportGuess | null {
  const here = positionOf(a);
  if (!here) return null;
  const near = airports
    .filter((p) => Math.abs(p.position[0] - here[0]) < 0.6) // about 65 km
    .map((airport) => ({ airport, km: distanceKm(airport.position, here) }))
    .filter(({ km }) => km < 60)
    .sort((p, q) => p.km - q.km);
  const nearest = near[0];
  if (a.on_ground) {
    return nearest && nearest.km < 5 ? { what: "at", airport: nearest.airport, runway: null } : null;
  }
  const altitude = a.altitude_ft;
  const phase = phaseOf(a);
  if (altitude === null || phase === null) return null;
  const above = (ft: number, airport: Airport) => ft - (airport.elevation_ft ?? 0);

  if (phase === "climbing") {
    // Was it low over an airport a few minutes ago?
    const from = near.find(({ airport }) =>
      a.trail.some(
        ([lat, lon, ft]) =>
          ft !== null && above(ft, airport) < 2500 && distanceKm([lat, lon], airport.position) < 6,
      ),
    );
    return from ? { what: "from", airport: from.airport, runway: null } : null;
  }

  const m = motion(a);
  if (!m) return null;
  const landings = near
    .filter(({ airport }) => above(altitude, airport) < 6000)
    .flatMap(({ airport }) =>
      airport.runways
        .flatMap(([one, two]) => [[one, two], [two, one]] as const) // prettier-ignore
        .map(([end, other]) => ({
          airport,
          runway: end.name,
          beside: besideApproach(here, m.track, above(altitude, airport), end, other),
        })),
    )
    .filter((l): l is typeof l & { beside: number } => l.beside !== null)
    .sort((p, q) => p.beside - q.beside);
  const best = landings[0];
  // Level flight along a runway may also just be passing over it.
  if (best && (phase === "descending" || above(altitude, best.airport) < 1500)) {
    return { what: "landing", airport: best.airport, runway: best.runway };
  }
  if (phase !== "descending") return null;

  // Going down towards one: only if there is no doubt about which. Low and close to one, but not along a
  // runway, it can be about to turn, so what is ahead says nothing.
  if (near.some(({ airport, km }) => km < 12 && above(altitude, airport) < 5000)) return null;
  const ahead = near.filter(({ airport, km }) => {
    const usual = GLIDE_FT_PER_KM * km;
    const height = above(altitude, airport);
    const aside = Math.abs(turnBetween(m.track, bearingDeg(here, airport.position)));
    return height < 10_000 && height > 0.4 * usual && height < 2.5 * usual && aside < 20;
  });
  return ahead.length === 1 ? { what: "towards", airport: ahead[0]!.airport, runway: null } : null;
}

export type Look =
  | "airliner"
  | "light"
  | "helicopter"
  | "glider"
  | "balloon"
  | "drone"
  | "fast"
  | "ground"
  | "unknown";

/** Kinds of aircraft, as they are sent, in words. */
export const CATEGORIES: Record<string, [text: string, look: Look]> = {
  A1: ["Light aircraft, below 7 t", "light"],
  A2: ["Small aircraft, 7 to 34 t", "light"],
  A3: ["Large aircraft, 34 to 136 t", "airliner"],
  A4: ["Large aircraft with a strong wake", "airliner"],
  A5: ["Heavy aircraft, above 136 t", "airliner"],
  A6: ["Fast and agile aircraft", "fast"],
  A7: ["Helicopter", "helicopter"],
  B1: ["Glider", "glider"],
  B2: ["Balloon or airship", "balloon"],
  B3: ["Parachutist", "balloon"],
  B4: ["Ultralight or paraglider", "light"],
  B6: ["Drone", "drone"],
  B7: ["Spacecraft", "fast"],
  C1: ["Emergency vehicle on the ground", "ground"],
  C2: ["Service vehicle on the ground", "ground"],
  C3: ["Obstacle", "ground"],
};

export const lookOf = (a: Aircraft): Look => CATEGORIES[a.category ?? ""]?.[1] ?? "unknown";

const EMERGENCIES: Record<string, string> = {
  general: "Emergency",
  medical: "Medical flight",
  fuel: "Low on fuel",
  radio: "Radio failure",
  unlawful: "Unlawful interference",
  downed: "Aircraft down",
};
const EMERGENCY_SQUAWKS: Record<string, string> = {
  "7500": "Unlawful interference",
  "7600": "Radio failure",
  "7700": "Emergency",
};

/** What it reports, if that is an emergency. */
export function alertOf(a: Aircraft): string | null {
  return EMERGENCIES[a.emergency ?? ""] ?? EMERGENCY_SQUAWKS[a.squawk ?? ""] ?? null;
}

/** What other squawks usually mean. It isn't the same in every country. */
export const SQUAWKS: Record<string, string> = {
  "1000": "identified by its address",
  "1200": "visual flight in North America",
  "2000": "none assigned",
  "7000": "visual flight in Europe",
};
