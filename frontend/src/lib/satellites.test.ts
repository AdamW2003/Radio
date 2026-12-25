import { expect, test } from "vitest";
import { distanceKm, HALF_WAY_KM, mapLine, project, type Position } from "./geo";
import type { PassPlan, SatellitePass, SatelliteTrack } from "./protocol";
import {
  coverageOutline, describePlan, dopplerHz, fixAt, formatShift, hasRisen, highlightedPass, isWanted, pathAhead,
  recordingBytes, remaining, skyPoint,
} from "./satellites"; // prettier-ignore
import fixture from "./tracks.fixture.json";

/** Tracks as the server sends them, and what it calculated for moments between their points. */
const cases = Object.entries(fixture) as unknown as [string, { track: SatelliteTrack; truth: number[][] }][];

test.each(cases)("positions between two points are right: %s", (_, { track, truth }) => {
  for (const [time, lat, lon, altitude, elevation, azimuth, range, rate] of truth as [number, ...number[]][]) {
    const fix = fixAt(track, time)!;
    expect(distanceKm(fix.position, [lat!, lon!])).toBeLessThan(1);
    expect(fix.altitude_km).toBeCloseTo(altitude!, 0);
    expect(fix.range_km).toBeCloseTo(range!, 0);
    // Compared as directions, since the azimuth means nothing overhead.
    const [x, y] = skyPoint(azimuth!, elevation!);
    const [fx, fy] = skyPoint(fix.azimuth, fix.elevation);
    if (elevation! > 0) expect(Math.hypot(x - fx, y - fy) * 90).toBeLessThan(0.1); // degrees
    expect(dopplerHz(fix, 145.8e6)).toBeCloseTo((-rate! / 299_792.458) * 145.8e6, -1.3);
  }
});

test("there are no positions outside the track", () => {
  const { track } = cases[0]![1];
  expect(fixAt(track, track.start)).toBeNull(); // (it takes a point on both sides)
  expect(fixAt(track, track.start + 60)).not.toBeNull();
  expect(fixAt(track, track.start + 60 * track.points.length)).toBeNull();
  expect(pathAhead(track, track.start + 60).length).toBeGreaterThan(30);
  expect(pathAhead(track, track.start + 1e6)).toEqual([]);
});

const segments = (d: string) =>
  d.split("M").slice(1).map((part) => part.split("L").map((p) => p.split(" ").map(Number) as [number, number])); // prettier-ignore

/** The longest step of a line on the map, in km. */
const longest = (d: string) =>
  Math.max(
    ...segments(d).flatMap((s) => s.slice(1).map((p, i) => Math.hypot(p[0] - s[i]![0], p[1] - s[i]![1]))),
  );

const under = (position: Position, coverage_km = 3070) => ({
  position, coverage_km, altitude_km: 820, elevation: 0, azimuth: 0, range_km: 1, range_rate: 0,
}); // prettier-ignore

const GREENWICH: Position = [51.48, 0];
const PLACES: Position[] = [GREENWICH, [90, 0], [-90, 0], [-17, 180], [0, -90]];

test("a coverage area is a circle only around the user", () => {
  const radii = (at: Position) => coverageOutline(under(at)).map((p) => Math.hypot(...project(GREENWICH, p)));
  const own = radii(GREENWICH);
  expect(Math.max(...own) - Math.min(...own)).toBeLessThan(0.01);
  const far = coverageOutline(under([0, 60])).map((p) => project(GREENWICH, p));
  const width = (axis: 0 | 1) => Math.max(...far.map((p) => p[axis])) - Math.min(...far.map((p) => p[axis]));
  expect(Math.max(width(0), width(1))).toBeGreaterThan(2 * 3070 * 1.05);
});

test("the user is inside a coverage area exactly when the satellite is above the horizon", () => {
  for (const [, { track, truth }] of cases) {
    for (const [time, , , , elevation] of truth as [number, ...number[]][]) {
      if (Math.abs(elevation!) < 0.3) continue; // (the Earth isn't quite a ball)
      const fix = fixAt(track, time)!;
      const from: Position = track === cases[1]![1].track ? [-17, 179] : [81.6, NaN];
      if (Number.isNaN(from[1])) continue;
      expect(distanceKm(from, fix.position) < fix.coverage_km).toBe(elevation! > 0);
    }
  }
});

test("outlines have no gaps or jumps at the poles, the 180th meridian and the far side", () => {
  for (const origin of PLACES) {
    for (const at of [...PLACES, [84, 179], [-84, -179], [51.48, 180], [-51.48, 90]] as Position[]) {
      const d = mapLine(coverageOutline(under(at)), origin, HALF_WAY_KM);
      expect(d).not.toContain("NaN");
      expect(longest(d)).toBeLessThanOrEqual(501);
      expect(segments(d).length).toBe(1); // none of these passes exactly through the opposite point
    }
  }
});

test("a line through the point opposite the user leaves the map and comes back", () => {
  const line: Position[] = Array.from({ length: 41 }, (_, i) => [-20 + i, 180]);
  const d = mapLine(line, [0, 0], HALF_WAY_KM);
  expect(segments(d).filter((s) => s.length > 1)).toHaveLength(2); // (the point itself is alone)
  expect(longest(d)).toBeLessThanOrEqual(501);
  const [x, y] = segments(d)[0]!.at(-1)!;
  expect(Math.hypot(x, y)).toBeGreaterThan(HALF_WAY_KM - 300);
});

test("the paths of the satellites have no jumps, wherever the user is", () => {
  for (const [, { track }] of cases) {
    for (const origin of PLACES) {
      const d = mapLine(pathAhead(track, track.start + 60), origin, HALF_WAY_KM);
      expect(segments(d)).toHaveLength(1);
      expect(longest(d)).toBeLessThanOrEqual(501);
    }
  }
});

test("the round plot has north up, east right, and overhead in the middle", () => {
  const close = (p: readonly number[], x: number, y: number) => {
    expect(p[0]).toBeCloseTo(x, 9);
    expect(p[1]).toBeCloseTo(y, 9);
  };
  close(skyPoint(0, 0), 0, -1);
  close(skyPoint(90, 0), 1, 0);
  close(skyPoint(180, 45), 0, 0.5);
  close(skyPoint(123, 90), 0, 0);
  close(skyPoint(270, -5), -1, 0); // never outside
});

const pass = (id: string, rise: string, set: string): SatellitePass => ({
  id, satellite: id.split(" ")[0]!, rise, culmination: rise, set, max_elevation: 40, rise_azimuth: 0,
  culmination_azimuth: 90, set_azimuth: 180, path: [], plan: null,
}); // prettier-ignore

test("pointing at a satellite means its next pass, and at a pass its satellite", () => {
  const passes = [
    pass("iss 1", "2026-12-24T10:00:00Z", "2026-12-24T10:10:00Z"),
    pass("meteor 1", "2026-12-24T11:00:00Z", "2026-12-24T11:15:00Z"),
    pass("iss 2", "2026-12-24T11:35:00Z", "2026-12-24T11:45:00Z"),
  ];
  expect(highlightedPass("iss", passes)).toEqual({ satellite: "iss", pass: passes[0] });
  expect(highlightedPass("iss 2", passes)).toEqual({ satellite: "iss", pass: passes[2] });
  expect(highlightedPass("other", passes)).toEqual({ satellite: "other", pass: null });
  expect(highlightedPass(null, passes)).toEqual({ satellite: null, pass: null });

  const now = Date.parse("2026-12-24T11:05:00Z");
  expect(remaining(passes, now).map((p) => p.id)).toEqual(["meteor 1", "iss 2"]);
  expect(hasRisen(passes[1]!, now)).toBe(true);
  expect(hasRisen(passes[2]!, now)).toBe(false);
});

test("shifts have a sign", () => {
  expect(formatShift(3123)).toBe("+3.1 kHz");
  expect(formatShift(-3123)).toBe("-3.1 kHz");
});

test("the size of a recording follows from the length of the pass", () => {
  const long = pass("meteor 1", "2026-12-24T11:00:00Z", "2026-12-24T11:14:20Z");
  expect(recordingBytes(long, { bytes_per_s: 2.048e6, margin_s: 20 })).toBe(900 * 2.048e6); // 1.8 GB
});

test("says what will become of a pass, and why", () => {
  const nameOf = (id: string) => (id === "iss 1" ? "ISS" : "?");
  const say = (plan: PassPlan | null) => describePlan(plan, nameOf);
  expect(say(null)).toBeNull();
  expect(say({ status: "planned", requested: true })!.sentence).toContain("you asked for it");
  expect(say({ status: "planned", requested: false })!.sentence).not.toContain("you asked");
  const blocked: PassPlan = { status: "skipped", reason: "overlap", by: "iss 1", requested: false };
  expect(say(blocked)).toEqual({
    word: "skipped: ISS",
    sentence: "It is not recorded: the radio will be receiving ISS.",
  });
  for (const reason of ["low", "declined", "failed", "stopped"] as const) {
    expect(say({ status: "skipped", reason })!.sentence).toMatch(/not|stopped/);
    expect(isWanted({ status: "skipped", reason })).toBe(false);
  }
  expect(isWanted(null)).toBe(false);
  expect(isWanted(blocked)).toBe(false);
  expect(isWanted({ ...blocked, requested: true })).toBe(true); // can be cancelled
  expect(isWanted({ status: "receiving" })).toBe(true);
  expect(isWanted({ status: "stopped" })).toBe(false); // can begin again
});
