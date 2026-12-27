/** The list and the details of weather balloons: order, colors and wording. */

import type { Detail } from "./details";
import { compass, formatCountdown, formatDistance, formatTrack, UNKNOWN } from "./format";
import type { Position } from "./geo";
import { holdOrder } from "./order";
import type { Balloon, BalloonSearch, BalloonState, Landing } from "./protocol";
import { formatAge } from "./ships";
import { ALTITUDE_COLORS, colorIn, piecesOf, type AltitudeBand, type TrailPiece } from "./trail";

export { formatAge, formatDistance, UNKNOWN };

/** Where sondes transmit, Hz. */
export const BAND = [400.15e6, 406e6] as const;
/** For the length of the antenna, MHz. */
export const MIDDLE_MHZ = 403;

/** From the ground to where even the best ones burst. */
export const ALTITUDE_BANDS: readonly AltitudeBand[] = [
  { below: 5_000, color: ALTITUDE_COLORS[0], label: "below 5 km", short: "< 5" },
  { below: 12_000, color: ALTITUDE_COLORS[1], label: "5 to 12 km", short: "5–12" },
  { below: 20_000, color: ALTITUDE_COLORS[2], label: "12 to 20 km", short: "12–20" },
  { below: 30_000, color: ALTITUDE_COLORS[3], label: "20 to 30 km", short: "20–30" },
  { below: Infinity, color: ALTITUDE_COLORS[4], label: "above 30 km", short: "> 30" },
];

export const positionOf = (b: Balloon): Position | null =>
  b.latitude === null || b.longitude === null ? null : [b.latitude, b.longitude];

export const altitudeColor = (b: Balloon): string => colorIn(ALTITUDE_BANDS, b.altitude_m);

/** The whole flight up to where it is, in pieces of one color. */
export function trailPieces(b: Balloon): TrailPiece[] {
  const here = positionOf(b);
  return here ? piecesOf([...b.trail, [...here, b.altitude_m]], ALTITUDE_BANDS) : [];
}

export type Shape = "balloon" | "parachute" | "unknown";

/** Rising and falling differ in shape, not only in color. */
export function shapeOf(b: Balloon): Shape {
  if (b.flight === "ascending") return "balloon";
  return b.flight === "burst" || b.flight === "descending" ? "parachute" : "unknown";
}

export const SHAPES: [Shape, string][] = [
  ["balloon", "Rising under its balloon"],
  ["parachute", "Falling on its parachute"],
  ["unknown", "Neither, landed, or not known"],
];

/** Digits in groups of three, with a space that doesn't break. */
const group = (n: number): string => String(Math.round(n)).replace(/\B(?=(\d{3})+$)/g, "\u202f");

export const formatMeters = (m: number | null): string => (m === null ? UNKNOWN : group(m));

const arrow = (n: number): string => (n > 0 ? "↑" : n < 0 ? "↓" : "");

/** Vertical speed with an arrow, in m/s. */
export function formatClimb(ms: number | null): string {
  if (ms === null) return UNKNOWN;
  const text = Math.abs(ms).toFixed(1);
  return Number(text) === 0 ? "0.0" : `${arrow(ms)} ${text}`;
}

/** Below the name on the map: "12.3 km ↑". */
export function labelOf(b: Balloon): string {
  if (b.altitude_m === null) return "";
  const way = shapeOf(b) === "balloon" ? " ↑" : shapeOf(b) === "parachute" ? " ↓" : "";
  return `${(b.altitude_m / 1000).toFixed(1)} km${way}`;
}

/** The same for the highlighted one, with more. */
export function longLabelOf(b: Balloon): string {
  const climb = b.climb_ms === null ? "" : `, ${formatClimb(b.climb_ms)} m/s`;
  return b.altitude_m === null ? "" : `${(b.altitude_m / 1000).toFixed(1)} km${climb}`;
}

/** Nearest first; those at an unknown distance last, by serial number. */
export function compareBalloons(a: Balloon, b: Balloon): number {
  const near = (a.distance_km ?? Infinity) - (b.distance_km ?? Infinity);
  if (near < 0 || near > 0) return near; // (not NaN, which is what two unknowns give)
  return a.serial < b.serial ? -1 : a.serial > b.serial ? 1 : 0;
}

/** Serial numbers in the order to show. While `hold` is set, rows stay where they are. */
export function orderBalloons(
  previous: readonly string[],
  balloons: readonly Balloon[],
  hold: boolean,
): string[] {
  const sorted = [...balloons].sort(compareBalloons).map((b) => b.serial);
  return hold ? holdOrder(previous, sorted) : sorted;
}

const mhz = (hz: number): string => (hz / 1e6).toFixed(3);

const FLIGHTS: Record<NonNullable<Balloon["flight"]>, string> = {
  ascending: "ascending",
  burst: "burst, falling now",
  descending: "descending",
  level: "neither rising nor falling",
  landed: "landed",
};

/** Why temperature and humidity can be missing. */
const calibrating = (b: Balloon): string | undefined =>
  b.calibration < 51 ? `Calculated once enough of its calibration has arrived. So far ${b.calibration} of 51 parts` : undefined;

/** What it has sent. What it hasn't is a dash. */
export function receivedOf(b: Balloon): Detail[] {
  const unit = (n: number | null, digits: number, name: string): string =>
    n === null ? UNKNOWN : `${n.toFixed(digits)} ${name}`;
  const timer =
    b.kill_countdown_s !== null
      ? `in ${formatCountdown(b.kill_countdown_s)}`
      : b.kill_after_s !== null
        ? `set to ${formatCountdown(b.kill_after_s)}`
        : UNKNOWN;
  const wait = calibrating(b);
  const out: Detail[] = [
    ["Serial", b.serial],
    ["Type", b.kind + (b.encrypted ? ", encrypted" : "")],
    ["Frequency", `${mhz(b.freq)} MHz`, "As measured with your radio, which can be some kHz off"],
    ["Set to", b.set_freq === null ? UNKNOWN : `${mhz(b.set_freq)} MHz`, "What the transmitter is set to"],
    ["Frame", String(b.frame), "It sends one per second, and counts from when it was switched on"],
    [
      b.time_scale === "UTC" ? "Time (UTC)" : "GPS time",
      b.time === null ? UNKNOWN : b.time.slice(11, 19),
      b.time === null ? undefined : `${b.time.slice(0, 10)}${b.time_scale === "GPS" ? ". GPS time is 18 seconds ahead of UTC" : ""}`,
    ],
    ["Latitude", b.latitude === null ? UNKNOWN : `${b.latitude.toFixed(5)}°`],
    ["Longitude", b.longitude === null ? UNKNOWN : `${b.longitude.toFixed(5)}°`],
    ["Altitude", b.altitude_m === null ? UNKNOWN : `${group(b.altitude_m)} m`, "Above the ellipsoid of GPS, not the sea"],
    ["Vertical", b.climb_ms === null ? UNKNOWN : `${formatClimb(b.climb_ms)} m/s`],
    ["Speed", b.speed_ms === null ? UNKNOWN : `${b.speed_ms.toFixed(0)} m/s, ${(b.speed_ms * 3.6).toFixed(0)} km/h`],
    ["Direction", b.track === null ? UNKNOWN : `${formatTrack(b.track)} ${compass(b.track)}`],
    ["Satellites", b.satellites === null ? UNKNOWN : String(b.satellites)],
    ["Battery", unit(b.battery_v, 1, "V")],
    ["Temperature", unit(b.temperature_c, 1, "°C"), wait],
    ["Humidity", unit(b.humidity, 0, "%"), wait],
    ["Pressure", unit(b.pressure_hpa, 1, "hPa"), b.pressure_hpa === null ? "Only some have a sensor for it" : undefined],
    ["Switches off", timer, "The timer that ends the transmission some time after the burst"],
    ["Signal", unit(b.signal_db, 0, "dBFS") + (b.snr_db === null ? "" : `, ${b.snr_db.toFixed(0)} dB SNR`)],
    ["Received", `${group(b.frames)} frame${b.frames === 1 ? "" : "s"}`],
    ["Corrected", `${group(b.corrected)} byte${b.corrected === 1 ? "" : "s"}`, "Damaged on the way, and repaired"],
    ["Instruments", b.xdata.join(", ") || UNKNOWN, "Data of attached instruments (XDATA), not interpreted"],
  ];
  if (b.stale || (b.position_s ?? 0) > 10) {
    out.push(["Position", b.position_s === null ? "none" : `${formatAge(b.position_s)} old`]);
  }
  return out;
}

const minutes = (seconds: number): number => Math.max(0, Math.round(seconds / 60));

/** "25 min (20 to 33)", or how long ago that was. */
export function landingTime({ in_s, between_s: [early, late] }: Landing): string {
  if (in_s < 0) return `perhaps ${formatAge(-in_s)} ago`;
  return `${minutes(in_s)} min (${minutes(early)} to ${minutes(late)})`;
}

/** Next to the cross on the map. */
export const landingLabel = (l: Landing): string =>
  `${l.in_s < 0 ? "Landed here?" : "Landing"} ±${formatDistance(l.radius_km)} km`;

/** The estimated landing. Nothing if it is on the ground, as that is where it is then. */
function landingOf(b: Balloon): Detail[] {
  const l = b.landing;
  const how = "From 1000 simulated flights with the winds that it has measured itself";
  if (b.flight === "landed" || b.encrypted) return [];
  if (!l) return [["Landing", UNKNOWN, "Needs a position and some seconds of rising or falling"]];
  const from = l.distance_km === null || l.bearing_deg === null ? null : [l.distance_km, l.bearing_deg] as const;
  const digits = l.radius_km < 5 ? 3 : 2; // not more exact than it is
  return [
    ["Landing", `${l.latitude.toFixed(digits)}°, ${l.longitude.toFixed(digits)}°`, how],
    ["Within", `${formatDistance(l.radius_km)} km of that`, "9 of 10 simulated flights land there. Terrain isn't taken into account"],
    [l.in_s < 0 ? "Landed" : "Lands in", landingTime(l), "8 of 10 simulated flights land between these times"],
    ...(from ? [["From you", `${formatDistance(from[0])} km, ${formatTrack(from[1])} ${compass(from[1])}`, "From the estimated landing place and your location"] as Detail] : []),
    ...(l.burst_m === null
      ? []
      : [["Bursts at", `perhaps ${(l.burst_m / 1000).toFixed(0)} km`, "Nobody can know this. It makes the landing place much less certain"] as Detail]),
    ["Winds", `${Math.round(l.wind_known * 100)}% measured`, "Part of the time until the landing. The rest is a guess"],
  ];
}

/** What follows from what it has sent. */
export function inferredOf(b: Balloon): Detail[] {
  const place = "From its position and yours";
  return [
    ["Flight", b.flight === null ? UNKNOWN : FLIGHTS[b.flight], "From its vertical speed in the last seconds"],
    ["Highest", b.highest_m === null ? UNKNOWN : `${group(b.highest_m)} m${b.burst ? " (burst)" : ""}`, "The highest altitude received here"],
    ["Distance", b.distance_km === null ? UNKNOWN : `${formatDistance(b.distance_km)} km`, place],
    ["Bearing", b.bearing_deg === null ? UNKNOWN : `${formatTrack(b.bearing_deg)} ${compass(b.bearing_deg)}`, place],
    [
      "Elevation",
      b.elevation_deg === null ? UNKNOWN : b.elevation_deg < 0 ? "below the horizon" : `${b.elevation_deg.toFixed(0)}° up`,
      place,
    ],
    ...(b.pressure_hpa === null
      ? [["Pressure", b.estimated_pressure_hpa === null ? UNKNOWN : `about ${b.estimated_pressure_hpa.toPrecision(3)} hPa`,
          "Estimated from its altitude in a standard atmosphere"] as Detail]
      : []),
    ...landingOf(b),
  ];
}

const range = ([from, to]: [number, number]): string => `${(from / 1e6).toFixed(2)} to ${(to / 1e6).toFixed(2)} MHz`;

/** "402.700, 403.310 and 404.200 MHz", at most four. */
function frequencies(list: number[]): string {
  const all = [...list].sort((a, b) => a - b).map(mhz);
  if (all.length > 4) return `${all[0]} to ${all.at(-1)} MHz`;
  return `${all.length > 1 ? `${all.slice(0, -1).join(", ")} and ` : ""}${all.at(-1)} MHz`;
}

/** What the radio is doing, while it is receiving. */
export function doingOf(info: BalloonState): { word: string; text: string } {
  const { search: s, balloons } = info;
  // What was heard elsewhere during the sweep isn't received any more, though not yet stale.
  const [from, to] = s.window ?? [0, Infinity];
  const heard = balloons.filter((b) => !b.stale && from <= b.freq && b.freq <= to);
  const where = s.window ? range(s.window) : "";
  if (s.phase === "searching") {
    const before = s.sweeps ? ` No balloon found in ${s.sweeps} sweep${s.sweeps === 1 ? "" : "s"} so far.` : "";
    return { word: "Searching", text: `part ${s.part} of ${s.parts}, ${where}.${before}` };
  }
  if (heard.length) {
    const count = `${heard.length} balloon${heard.length === 1 ? "" : "s"}`;
    return { word: "Receiving", text: `${count} on ${frequencies(heard.map((b) => b.freq))}.` };
  }
  const again = s.patience_s === null ? "" : ` Searching again in ${formatCountdown(s.patience_s)}.`;
  if (info.signals.length) {
    const seen = frequencies(info.signals.map((x) => x.freq));
    const n = info.signals.length;
    const what = n === 1 ? "a signal that can't be read" : `${n} signals that can't be read`;
    return { word: "Listening", text: `to ${what}, on ${seen}.${again}` };
  }
  const at = s.phase === "manual" && s.freq !== null ? `around ${mhz(s.freq)} MHz` : `from ${where}`;
  return { word: "Listening", text: `${at}. ${info.messages ? "Nothing heard at the moment." : "Nothing heard yet."}${again}` };
}

/** Whether it is time to explain why nothing may be there. */
export const foundNothing = (s: BalloonSearch, live: boolean): boolean =>
  live && (s.sweeps > 0 || s.phase === "manual" || s.phase === "fixed");
