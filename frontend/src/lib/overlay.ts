/** Weather images on the map: from a grid of places to triangles. */

import { project, type Point, type Position } from "./geo";
import type { CoastMatch, ImageMesh } from "./protocol";

export interface Triangles {
  /** For each corner: x and y in km from the origin, and the pixel and line shown there. */
  corners: Float32Array<ArrayBuffer>;
  indices: Uint32Array<ArrayBuffer>;
}

/** No side of a triangle is longer, unless it leads across the edge of the map. */
const LONGEST_KM = 1500;
/** Images that are closer to the map than this fit. */
const GOOD_KM = 3;

/**
 * The image as triangles on the map around `origin`. With a `shift`, each place shows what is that
 * many pixels farther right and lines farther down in the image.
 */
export function triangulate(
  { x, y, points }: ImageMesh,
  origin: Position,
  shift: { dx: number; dy: number } = { dx: 0, dy: 0 },
): Triangles {
  const corners = new Float32Array(4 * x.length * y.length);
  const at: (Point | null)[] = [];
  points.forEach((row, j) =>
    row.forEach((place, i) => {
      const p = place && project(origin, place);
      at.push(p);
      corners.set([p?.[0] ?? 0, p?.[1] ?? 0, x[i]! + shift.dx, y[j]! + shift.dy], 4 * (j * x.length + i));
    }),
  );
  const indices: number[] = [];
  const add = (...triangle: [number, number, number]) => {
    const [a, b, c] = triangle.map((i) => at[i]!) as [Point, Point, Point];
    if (!a || !b || !c) return;
    const sides = [[a, b], [b, c], [c, a]] as const; // prettier-ignore
    if (sides.every(([p, q]) => Math.hypot(p[0] - q[0], p[1] - q[1]) < LONGEST_KM)) indices.push(...triangle);
  };
  for (let j = 0; j + 1 < y.length; j++) {
    for (let i = 0; i + 1 < x.length; i++) {
      const k = j * x.length + i;
      add(k, k + 1, k + x.length);
      add(k + 1, k + x.length + 1, k + x.length);
    }
  }
  return { corners, indices: new Uint32Array(indices) };
}

/** Some places around the edge of the image, to choose a part of the map that shows all of it. */
export function outline({ points }: ImageMesh): Position[] {
  const rows = points.filter((_, j) => j % 8 === 0 || j === points.length - 1);
  return rows.flatMap((row) => [row[0], row[row.length >> 1], row.at(-1)].filter((p) => !!p));
}

/** Not worth moving the image. */
export const fits = (match: CoastMatch): boolean => match.error_km <= GOOD_KM;

/** How well the coastlines agree, in words. `null`: it can't be told. */
export function describeMatch(match: CoastMatch | null): string {
  if (!match) {
    return "How well it fits can't be told: there are too few coasts in it, or clouds hide them.";
  }
  if (fits(match)) return `Its coastlines agree with the map to within ${GOOD_KM} km.`;
  const km = (n: number) => n.toFixed(0);
  return (
    `Its coastlines are ${km(match.error_km)} km from those of the map: ` +
    `${km(match.along_km)} km along the satellite's path and ${km(match.across_km)} km across.`
  );
}
