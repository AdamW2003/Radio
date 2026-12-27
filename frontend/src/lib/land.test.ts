import { readFileSync } from "node:fs";
import { expect, test } from "vitest";
import { HALF_WAY_KM, type MapData, type Position } from "./geo";
import { LineSet, mapPath, projectLines, thinOut, type Lines } from "./land";

const LONDON: Position = [51.5, -0.13];
const size = { width: 1100, height: 800 };
const world = JSON.parse(readFileSync("src/assets/map.json", "utf-8")) as MapData;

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

/** Farthest that a point of `before` is from the lines `after`, line by line. */
function error(before: Lines, after: Lines): number {
  let worst = 0;
  for (let l = 0; l + 1 < before.starts.length; l++) {
    for (let i = before.starts[l]!; i < before.starts[l + 1]!; i++) {
      const [px, py] = [before.xy[2 * i]!, before.xy[2 * i + 1]!];
      let nearest = Infinity;
      const [first, last] = [after.starts[l]!, after.starts[l + 1]! - 1];
      for (let k = first; k <= last; k++) {
        const n = Math.min(k + 1, last);
        const [ax, ay] = [after.xy[2 * k]!, after.xy[2 * k + 1]!];
        const [dx, dy] = [after.xy[2 * n]! - ax, after.xy[2 * n + 1]! - ay];
        const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy || 1)));
        nearest = Math.min(nearest, Math.hypot(px - ax - t * dx, py - ay - t * dy));
      }
      worst = Math.max(worst, nearest);
    }
  }
  return worst;
}

test("thinned out lines stay where they were", () => {
  const lines = projectLines(world.coast, world.scale, LONDON, 3000);
  for (const km of [1, 10]) {
    const fewer = thinOut(lines, km);
    expect(fewer.starts.length).toBe(lines.starts.length); // no island is lost
    expect(fewer.xy.length).toBeLessThan(lines.xy.length);
    expect(error(lines, fewer)).toBeLessThan(km * 1.5);
  }
});

/** Remembers what is drawn. */
class Sketch {
  points: [number, number][] = [];
  jumps = 0;
  moveTo(x: number, y: number) {
    this.jumps++;
    this.points.push([x, y]);
  }
  lineTo(x: number, y: number) {
    this.points.push([x, y]);
  }
}

test("the whole Earth is drawn with a fraction of its points", () => {
  const coast = new LineSet(world.coast, world.scale, LONDON, HALF_WAY_KM);
  const all = projectLines(world.coast, world.scale, LONDON, HALF_WAY_KM).xy.length / 2;
  const count = coast.trace(new Sketch(), { x: 0, y: 0, scale: 400 / HALF_WAY_KM }, size);
  expect(count).toBeGreaterThan(3000);
  expect(count).toBeLessThan(all / 3);
});

test("nothing in view is left out, and little else is drawn", () => {
  const coast = new LineSet(world.coast, world.scale, LONDON, HALF_WAY_KM);
  const inside = ([x, y]: [number, number]) => x >= 0 && x <= size.width && y >= 0 && y <= size.height;
  for (const view of [{ x: 0, y: 0, scale: 1 }, { x: 900, y: -1400, scale: 0.3 }, { x: -300, y: 200, scale: 6 }]) {
    const sketch = new Sketch();
    coast.trace(sketch, view, size);
    const drawn = new Set(sketch.points.filter(inside).map((p) => p.join()));
    const { xy } = coast.level(view.scale);
    let expected = 0;
    for (let i = 0; i < xy.length; i += 2) {
      const p: [number, number] = [
        size.width / 2 - view.x * view.scale + xy[i]! * view.scale,
        size.height / 2 + view.y * view.scale - xy[i + 1]! * view.scale,
      ];
      if (!inside(p)) continue;
      expected++;
      expect(drawn.has(p.join())).toBe(true);
    }
    expect(expected).toBeGreaterThan(20);
    expect(sketch.points.length).toBeLessThan(xy.length / 2 / 2);
  }
});
