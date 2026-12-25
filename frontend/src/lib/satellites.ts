/**
 * Where satellites are between the points that the server calculated, and how to say it.
 *
 * All of this is calculated. Nothing here means that anything was received.
 */

import { destination, type Point, type Position } from "./geo";
import type { Downlink, PassPlan, Satellite, SatellitePass, SatelliteState, SatelliteTrack } from "./protocol"; // prettier-ignore

const RAD = Math.PI / 180;
const LIGHT_KM_S = 299_792.458;

/** Passes that get higher than this are good ones. */
export const HIGH_DEG = 30;
/** Orbit data older than this makes times wrong by minutes. */
export const OLD_ORBIT_S = 7 * 86400;

type Vector = readonly [number, number, number];

/** Where a satellite is at one moment. */
export interface Fix {
  /** The place below it. */
  position: Position;
  altitude_km: number;
  /** How far around that place it is above the horizon. */
  coverage_km: number;
  /** As seen by the user. */
  elevation: number;
  azimuth: number;
  range_km: number;
  /** Speed away from the user, km/s. */
  range_rate: number;
}

/** A smooth curve through b and c, given their neighbors: the place at `t` (0..1), and its change. */
function curve(a: number, b: number, c: number, d: number, t: number): [number, number] {
  const p = (c - a) / 2;
  const q = (d - b) / 2;
  const k2 = 3 * (c - b) - 2 * p - q;
  const k3 = 2 * (b - c) + p + q;
  return [b + t * (p + t * (k2 + t * k3)), p + t * (2 * k2 + t * 3 * k3)];
}

const surface = ([lat, lon]: readonly number[]): Vector => {
  const r = Math.cos(lat! * RAD);
  return [r * Math.cos(lon! * RAD), r * Math.sin(lon! * RAD), Math.sin(lat! * RAD)];
};

/** Where the satellite is at `time` (seconds since 1970), or null if that isn't covered. */
export function fixAt(track: SatelliteTrack, time: number): Fix | null {
  const x = (time - track.start) / track.step_s;
  const i = Math.floor(x);
  const around = [i - 1, i, i + 1, i + 2].map((k) => track.points[k]);
  if (around.some((p) => p === undefined)) return null;
  const [a, b, c, d] = around as SatelliteTrack["points"];
  const t = x - i;
  const at = (axis: number) => curve(a![axis]!, b![axis]!, c![axis]!, d![axis]!, t);

  // On the globe, so that nothing special happens at the poles and the 180th meridian.
  const [va, vb, vc, vd] = [surface(a!), surface(b!), surface(c!), surface(d!)];
  const v = ([0, 1, 2] as const).map((n) => curve(va[n], vb[n], vc[n], vd[n], t)[0]);
  const latitude = Math.atan2(v[2]!, Math.hypot(v[0]!, v[1]!)) / RAD;
  const longitude = Math.atan2(v[1]!, v[0]!) / RAD;

  const [[east, de], [north, dn], [up, du]] = [at(4), at(5), at(6)];
  const range = Math.hypot(east, north, up);
  return {
    position: [latitude, longitude],
    altitude_km: at(2)[0],
    coverage_km: at(3)[0],
    elevation: Math.asin(up / range) / RAD,
    azimuth: (Math.atan2(east, north) / RAD + 360) % 360,
    range_km: range,
    range_rate: (east * de + north * dn + up * du) / range / track.step_s,
  };
}

/** How far a signal on `freq` is shifted when it arrives. */
export const dopplerHz = (fix: Fix, freq: number): number => (-fix.range_rate / LIGHT_KM_S) * freq;

/** Places it will be over during the next orbit, from now on. */
export function pathAhead(track: SatelliteTrack, time: number): Position[] {
  const out: Position[] = [];
  for (let t = 0; t <= track.period_s; t += 15) {
    const fix = fixAt(track, time + t);
    if (!fix) break;
    out.push(fix.position);
  }
  return out;
}

/** The edge of the area in which it is above the horizon. */
export function coverageOutline(fix: Fix): Position[] {
  return Array.from({ length: 121 }, (_, i) => destination(fix.position, i * 3, fix.coverage_km));
}

/**
 * Place in the round plot of the sky: the horizon is at distance 1 from the middle, and overhead is
 * the middle. As on a map, north is up and east is right.
 */
export function skyPoint(azimuth: number, elevation: number): Point {
  const r = (90 - Math.max(0, elevation)) / 90;
  return [r * Math.sin(azimuth * RAD), -r * Math.cos(azimuth * RAD)];
}

/** The passes that aren't over, `now` being in milliseconds. */
export const remaining = (passes: readonly SatellitePass[], now: number): SatellitePass[] =>
  passes.filter((p) => Date.parse(p.set) > now);

export const hasRisen = (pass: SatellitePass, now: number): boolean => Date.parse(pass.rise) <= now;

/**
 * What to highlight. Pointing at a pass means that pass and its satellite, pointing at a satellite
 * means its next pass, too. `id` is that of either.
 */
export function highlightedPass(
  id: string | null,
  passes: readonly SatellitePass[],
): { satellite: string | null; pass: SatellitePass | null } {
  if (id === null) return { satellite: null, pass: null };
  const pass = passes.find((p) => p.id === id) ?? passes.find((p) => p.satellite === id) ?? null;
  return { satellite: pass?.satellite ?? id, pass };
}

export const downlinkOf = (s: Satellite): Downlink =>
  s.downlinks.find((d) => d.id === s.downlink) ?? s.downlinks[0]!;

/** Size of the recording of a whole pass. */
export const recordingBytes = (
  pass: Pick<SatellitePass, "rise" | "set">,
  { bytes_per_s, margin_s }: Pick<SatelliteState, "bytes_per_s" | "margin_s">,
): number => ((Date.parse(pass.set) - Date.parse(pass.rise)) / 1000 + 2 * margin_s) * bytes_per_s;

const PLANS: Record<string, [word: string, sentence: string]> = {
  receiving: ["recording", "It is being recorded."],
  stopped: ["stopped", "Its recording was stopped. The radio goes back when it has set."],
  planned: ["planned", "It will be recorded, because passes of this satellite are."],
  requested: ["planned", "It will be recorded, because you asked for it."],
  low: ["skipped: low", "It is not recorded: it stays lower than you have chosen."],
  declined: ["skipped", "It is not recorded, because you left it out."],
  failed: ["skipped: failed", "Recording it did not work."],
  cut: ["stopped", "Its recording was stopped, and the radio used for something else."],
};

/** What will become of a pass, in a word or two for a table, and in a sentence. */
export function describePlan(
  plan: PassPlan | null,
  nameOf: (passId: string) => string,
): { word: string; sentence: string } | null {
  if (!plan) return null;
  if (plan.status === "skipped" && plan.reason === "overlap") {
    const name = nameOf(plan.by);
    return {
      word: `skipped: ${name}`,
      sentence: `It is not recorded: the radio will be receiving ${name}.`,
    };
  }
  let key: string = plan.status;
  if (plan.status === "planned" && plan.requested) key = "requested";
  if (plan.status === "skipped") key = plan.reason === "stopped" ? "cut" : plan.reason;
  const [word, sentence] = PLANS[key]!;
  return { word, sentence };
}

/** Someone wants it recorded, now or later, even if another pass is in the way. */
export const isWanted = (plan: PassPlan | null): boolean =>
  plan !== null &&
  (plan.status === "receiving" ||
    plan.status === "planned" ||
    (plan.status === "skipped" && plan.reason === "overlap" && plan.requested));

/** Seconds since the time for which the orbit data is right. */
export const orbitAge = (epoch: string, now: number): number => (now - Date.parse(epoch)) / 1000;

const clock = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" });
const weekday = new Intl.DateTimeFormat(undefined, { weekday: "short" });

export const formatClock = (iso: string): string => clock.format(new Date(iso));

/** The time, after the day if that isn't today. */
export function formatWhen(iso: string, now: number): string {
  const d = new Date(iso);
  const today = d.toDateString() === new Date(now).toDateString();
  return `${today ? "" : `${weekday.format(d)} `}${clock.format(d)}`;
}

export const formatShift = (hz: number): string => `${hz > 0 ? "+" : ""}${(hz / 1000).toFixed(1)} kHz`;
