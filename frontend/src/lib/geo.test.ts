import { expect, test } from "vitest";
import {
  chooseOrigin, clampMap, destination, distanceKm, edgeArrow, fitMap, HALF_WAY_KM, linesInView, mapPieces, MAX_KM, project,
  projector, rings, roundKm, toScreen, trackOnMap, zoomMap, type Point, type Position,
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

test("a map has its own limit", () => {
  const far = { x: 5000, y: -30000, scale: 1e-6 };
  expect(clampMap(far, size)).toEqual({ x: MAX_KM, y: -MAX_KM, scale: 300 / MAX_KM });
  expect(clampMap(far, size, HALF_WAY_KM)).toEqual({ x: 5000, y: -HALF_WAY_KM, scale: 300 / HALF_WAY_KM });
  expect(zoomMap({ x: 0, y: 0, scale: 0.05 }, size, 0.1, [400, 300], HALF_WAY_KM).scale).toBeCloseTo(300 / HALF_WAY_KM, 9);
  expect(fitMap([[0, 0]], size, 7000, HALF_WAY_KM).scale).toBeCloseTo(300 / 7000, 9);
  // No rings beyond the other side of the Earth.
  for (const km of rings({ x: 0, y: 0, scale: 300 / HALF_WAY_KM }, size, [0, 0])) expect(km).toBeLessThan(HALF_WAY_KM);
});

test("many places at once are where single ones are", () => {
  for (const origin of [LONDON, [90, 0], [-17, 179.9], [0, 0]] as Position[]) {
    const at = projector(origin);
    for (const place of [PARIS, [-60, 170], [0, -90], [89, 45], [51.5001, -0.1301]] as Position[]) {
      const [x, y] = at(...place);
      expect(Math.hypot(x, y)).toBeCloseTo(distanceKm(origin, place), 6);
      const back = destination(origin, (Math.atan2(x, y) * 180) / Math.PI, Math.hypot(x, y));
      expect(distanceKm(back, place)).toBeLessThan(0.001);
    }
    expect(at(...origin)).toEqual([0, 0]);
  }
});

/** The points of an SVG path, line by line. */
const parse = (d: string) =>
  d.split("M").slice(1).map((l) => l.split("L").map((p) => p.split(" ").map(Number) as [number, number])); // prettier-ignore

test("lines in view are whole, and little of the rest is drawn", () => {
  const equator = Array.from({ length: 121 }, (_, i): Position => [0, i * 3 - 180]);
  const pieces = mapPieces(equator, LONDON, HALF_WAY_KM);
  const world = { x: 0, y: 0, scale: 0.0201 };
  // All of it is in view: nothing is left out.
  const all = parse(linesInView(pieces, { ...world, scale: 0.01 }, size));
  expect(all.flat().length).toBe(pieces.flat().length);
  expect(linesInView(pieces, { x: 0, y: 5000, scale: 1 }, size)).toBe("");

  // Close to it, only what is in view, up to both edges.
  const [x, y] = project(LONDON, [0, 0]);
  const view = { x, y, scale: 100 };
  const near = parse(linesInView(pieces, view, size, 13)).flat();
  expect(near.length).toBeLessThan(6);
  const xs = near.map((p) => (p[0] - x) * view.scale);
  expect(Math.min(...xs)).toBeLessThan(-size.width / 2);
  expect(Math.max(...xs)).toBeGreaterThan(size.width / 2);
  for (const v of xs) expect(Math.abs(v)).toBeLessThan(size.width / 2 + 60);
});

test("dashes stay where they are when the map is moved", () => {
  const pieces: Point[][] = [[[-9000, 10], [-20, 10], [9000, 10]]]; // prettier-ignore
  const dash = 7;
  const scale = 4;
  for (const x of [0, 0.3, 1.1, 5.55, 300.7]) {
    const [first] = parse(linesInView(pieces, { x, y: 0, scale }, size, dash))[0]!;
    const dashes = ((first![0] + 9000) * scale) / dash;
    expect(Math.abs(dashes - Math.round(dashes))).toBeLessThan(0.02);
  }
});
