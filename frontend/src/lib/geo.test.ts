import { readFileSync } from "node:fs";
import { expect, test } from "vitest";
import {
  chooseOrigin, clampMap, destination, distanceKm, edgeArrow, fitMap, HALF_WAY_KM, mapPath, MAX_KM, project,
  rings, roundKm, toScreen, trackOnMap, zoomMap, type MapData, type Position,
} from "./geo"; // prettier-ignore

const LONDON: Position = [51.5, -0.13];
const PARIS: Position = [48.86, 2.35];
const size = { width: 800, height: 600 };

test("distances are right", () => {
  expect(distanceKm(LONDON, PARIS)).toBeCloseTo(343, 0);
  expect(distanceKm(LONDON, LONDON)).toBe(0);
  expect(distanceKm([0, 0], [1, 0])).toBeCloseTo(111.19, 2);
});

test("north is up, east is right, and distances from the origin are kept", () => {
  const [x, y] = project(LONDON, PARIS);
  expect(x).toBeGreaterThan(0);
  expect(y).toBeLessThan(0);
  expect(Math.hypot(x, y)).toBeCloseTo(distanceKm(LONDON, PARIS), 6);
  expect(project(LONDON, LONDON)).toEqual([0, 0]);
  const [nx, ny] = project(LONDON, [52.5, -0.13]);
  expect(nx).toBeCloseTo(0, 6);
  expect(ny).toBeCloseTo(111.19, 1);
});

test("the 180th meridian is a place like any other", () => {
  const [x, y] = project([-17, 179.9], [-17, -179.9]);
  expect(x).toBeCloseTo(21.27, 1);
  expect(Math.abs(y)).toBeLessThan(0.1);
  const there = destination([-17, 179.9], 90, 21.27);
  expect(there[1]).toBeCloseTo(-179.9, 2);
});

test("going somewhere and measuring agree", () => {
  for (const degrees of [0, 45, 133, 270]) {
    const there = destination(LONDON, degrees, 200);
    const [x, y] = project(LONDON, there);
    expect(x).toBeCloseTo(200 * Math.sin((degrees * Math.PI) / 180), 3);
    expect(y).toBeCloseTo(200 * Math.cos((degrees * Math.PI) / 180), 3);
  }
});

test("one can start from a pole", () => {
  for (const pole of [90, -90]) {
    for (const degrees of [0, 45, 133, 270]) {
      const there = destination([pole, 0], degrees, 3000);
      expect(distanceKm([pole, 0], there)).toBeCloseTo(3000, 6);
      const [x, y] = project([pole, 0], there);
      expect(x).toBeCloseTo(3000 * Math.sin((degrees * Math.PI) / 180), 3);
      expect(y).toBeCloseTo(3000 * Math.cos((degrees * Math.PI) / 180), 3);
    }
  }
});

test("symbols point along the track as it is drawn", () => {
  expect(trackOnMap(LONDON, LONDON, 90)).toBeCloseTo(90, 1);
  // North-east of the origin, meridians lean to the left on the map.
  const leaning = trackOnMap(LONDON, [55, 15], 0);
  expect(leaning).toBeGreaterThan(340);
  expect(leaning).toBeLessThan(355);
});

test("zooming keeps the place under the pointer, within limits", () => {
  const view = { x: 10, y: -20, scale: 2 };
  const zoomed = zoomMap(view, size, 1.5, [100, 50]);
  expect(zoomed.scale).toBe(3);
  const km = [view.x + (100 - 400) / 2, view.y + (300 - 50) / 2] as const;
  const [sx, sy] = toScreen(zoomed, size, km);
  expect(sx).toBeCloseTo(100);
  expect(sy).toBeCloseTo(50);
  expect(zoomMap(view, size, 1e9, [0, 0]).scale).toBe(100); // 300 px are 3 km
  expect(zoomMap(view, size, 1e-9, [0, 0]).scale).toBeCloseTo(300 / MAX_KM);
  expect(clampMap({ x: 1e6, y: -1e6, scale: 1 }, size)).toEqual({ x: MAX_KM, y: -MAX_KM, scale: 1 });
});

test("fitting shows all points, and not too little", () => {
  const points = [[-100, 0], [300, 50], [20, -80]] as const; // prettier-ignore
  const view = fitMap(points, size, 60);
  for (const p of points) expect(edgeArrow(size, toScreen(view, size, p))).toBeNull();
  expect(fitMap([[7, 8]], size, 60)).toEqual({ x: 7, y: 8, scale: 5 });
  expect(fitMap([], size, 200)).toEqual({ x: 0, y: 0, scale: 1.5 });
});

test("the map is centered on the user, or on traffic that is elsewhere", () => {
  const near: Position = [51, 1];
  const sydney: Position = [-33.9, 151.2];
  expect(chooseOrigin(null, null, [])).toBeNull();
  expect(chooseOrigin(null, LONDON, [])).toBe(LONDON);
  expect(chooseOrigin(null, LONDON, [near])).toBe(LONDON);
  const elsewhere = chooseOrigin(sydney, sydney, [near, PARIS])!;
  expect(distanceKm(elsewhere, near)).toBeCloseTo(distanceKm(elsewhere, PARIS), 0);
  // It stays where it is while that will do, ...
  expect(chooseOrigin(elsewhere, sydney, [LONDON])).toBe(elsewhere);
  expect(chooseOrigin(elsewhere, null, [])).toBe(elsewhere);
  const same: Position = [LONDON[0], LONDON[1]];
  expect(chooseOrigin(LONDON, same, [near])).toBe(LONDON);
  // ... and moves on when it won't.
  expect(chooseOrigin(elsewhere, null, [sydney])).not.toBe(elsewhere);
});

test("range rings have round distances and fill the view", () => {
  expect([1, 1.9, 2, 4.9, 5, 9, 120, 730].map(roundKm)).toEqual([1, 1, 2, 2, 5, 5, 100, 500]);
  const all = rings({ x: 0, y: 0, scale: 2 }, size, [0, 0]);
  expect(all.slice(0, 3)).toEqual([100, 200, 300]);
  expect(all.at(-1)).toBeGreaterThanOrEqual(250);
  expect(rings({ x: 1400, y: 0, scale: 100 }, size, [0, 0]).length).toBeLessThanOrEqual(12);
});

test("an arrow at the edge points to what is outside", () => {
  expect(edgeArrow(size, [799, 1])).toBeNull();
  const right = edgeArrow(size, [2000, 300])!;
  expect(right).toEqual({ x: 776, y: 300, angle: 90 });
  const up = edgeArrow(size, [400, -500])!;
  expect([up.x, up.y, up.angle]).toEqual([400, 24, 0]);
  const corner = edgeArrow(size, [-5000, 5000])!;
  expect(corner.x).toBeGreaterThanOrEqual(24);
  expect(corner.y).toBeCloseTo(576);
  expect(corner.angle).toBeCloseTo(180 + 48.96, 1);
});

test("map lines are decoded, divided and left out when far away", () => {
  // From 0°E 51°N, 2 degrees east; then a line on the other side of the world.
  const d = mapPath([[0, 5100, 200, 0], [17000, -4000, 100, 0]], 100, [51, 0]); // prettier-ignore
  expect(d).toMatch(/^M0\.0 0\.0L[\d.]+ [\d.]+L[\d.]+ [\d.]+$/);
  expect(Number(d.split("L")[2]!.split(" ")[0])).toBeCloseTo(139.9, 0);
});

test("the bundled map is small enough and has coasts near London", () => {
  const text = readFileSync(new URL("../assets/map.json", import.meta.url), "utf8");
  expect(text.length).toBeLessThanOrEqual(500_000);
  const map = JSON.parse(text) as MapData;
  expect(map.source).toContain("Natural Earth");
  const points = mapPath(map.coast, map.scale, LONDON).split(/[ML]/).slice(1);
  const nearest = Math.min(...points.map((p) => Math.hypot(...(p.split(" ").map(Number) as [number, number]))));
  expect(nearest).toBeLessThan(80);
});

test("a map has its own limit", () => {
  const far = { x: 5000, y: -30000, scale: 1e-6 };
  expect(clampMap(far, size)).toEqual({ x: MAX_KM, y: -MAX_KM, scale: 300 / MAX_KM });
  expect(clampMap(far, size, HALF_WAY_KM)).toEqual({ x: 5000, y: -HALF_WAY_KM, scale: 300 / HALF_WAY_KM });
  expect(zoomMap({ x: 0, y: 0, scale: 0.05 }, size, 0.1, [400, 300], HALF_WAY_KM).scale).toBeCloseTo(300 / HALF_WAY_KM, 9);
  expect(fitMap([[0, 0]], size, 7000, HALF_WAY_KM).scale).toBeCloseTo(300 / 7000, 9);
  // No rings beyond the other side of the Earth.
  for (const km of rings({ x: 0, y: 0, scale: 300 / HALF_WAY_KM }, size, [0, 0])) expect(km).toBeLessThan(HALF_WAY_KM);
});

test("coastlines of the whole Earth have no lines across the map", () => {
  const map = JSON.parse(readFileSync("src/assets/map.json", "utf-8")) as MapData;
  for (const origin of [LONDON, [90, 0], [-17, 180]] as Position[]) {
    const d = mapPath(map.coast, map.scale, origin, HALF_WAY_KM);
    let longest = 0;
    for (const line of d.split("M").slice(1)) {
      const points = line.split("L").map((p) => p.split(" ").map(Number));
      for (let i = 1; i < points.length; i++) {
        longest = Math.max(longest, Math.hypot(points[i]![0]! - points[i - 1]![0]!, points[i]![1]! - points[i - 1]![1]!));
      }
    }
    expect(longest).toBeLessThan(3000);
  }
  // Antarctica is there, but only its outline.
  expect(map.coast.some((line) => line[1]! < -60 * map.scale)).toBe(true);
});
