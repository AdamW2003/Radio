import { expect, test } from "vitest";
import { distanceKm, project, type Position } from "./geo";
import { describeMatch, outline, triangulate } from "./overlay";
import type { CoastMatch, ImageMesh } from "./protocol";

/** A grid of places, 1 degree apart. */
const grid = (place: (i: number, j: number) => [number, number] | null): ImageMesh => ({
  x: [0, 10, 20],
  y: [0, 10, 20, 30],
  points: [0, 1, 2, 3].map((j) => [0, 1, 2].map((i) => place(i, j))),
});

test("each corner is where the map has the place, with its pixel", () => {
  const home: Position = [51.5, 0];
  const mesh = grid((i, j) => [52 - j, 3 + i]);
  const { corners, indices } = triangulate(mesh, home);
  expect(indices.length).toBe(3 * 2 * 2 * 3);
  const [x, y] = project(home, [52 - 2, 3 + 1]);
  expect([...corners.slice(4 * 7, 4 * 8)]).toEqual([Math.fround(x), Math.fround(y), 10, 20]);
  const moved = triangulate(mesh, home, { dx: -3, dy: 5 });
  expect([...moved.corners.slice(4 * 7 + 2, 4 * 8)]).toEqual([7, 25]);
});

test("the 180th meridian and the pole don't tear the image", () => {
  const across = grid((i, j) => [j, i === 0 ? 179 : -181 + i]);
  expect(triangulate(across, [0, 170]).indices.length).toBe(36);
  // Around the pole: lines of longitude 120 degrees apart are still neighbors.
  const pole = grid((i, j) => [89.5 - j / 10, 120 * i - 180]);
  const { corners, indices } = triangulate(pole, [80, 0]);
  expect(indices.length).toBe(36);
  for (let k = 0; k < corners.length; k += 4) expect(Math.hypot(corners[k]!, corners[k + 1]! - 1112)).toBeLessThan(150);
});

test("nothing is drawn across the edge of the map, or where there is no place", () => {
  // The point opposite the origin is somewhere in here: its surroundings are the whole edge.
  const opposite = grid((i, j) => [-1.5 + j, i === 0 ? 179.5 : -180.5 + i]);
  const { corners, indices } = triangulate(opposite, [0, 0]);
  expect(indices.length).toBeLessThan(36);
  for (let k = 0; k < indices.length; k += 3) {
    const [a, b] = [indices[k]! * 4, indices[k + 1]! * 4];
    expect(Math.hypot(corners[a]! - corners[b]!, corners[a + 1]! - corners[b + 1]!)).toBeLessThan(1500);
  }
  const partly = grid((i, j) => (i === 2 ? null : [j, i]));
  expect(triangulate(partly, [0, 0]).indices.length).toBe(18);
  expect(outline(partly).every((p) => distanceKm(p, [0, 0]) < 500)).toBe(true);
});

test("the error is told in words", () => {
  const match: CoastMatch = { dx: -7, dy: -28, error_km: 29.4, across_km: 7.2, along_km: 28.4 };
  expect(describeMatch(match)).toBe(
    "Its coastlines are 29 km from those of the map: 28 km along the satellite's path and 7 km across.",
  );
  expect(describeMatch({ ...match, error_km: 1.4 })).toContain("agree with the map to within 3 km");
  expect(describeMatch(null)).toContain("can't be told");
});
