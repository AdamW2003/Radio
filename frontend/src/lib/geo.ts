/**
 * Geometry of the maps of aircraft, ships and satellites. Positions are [latitude, longitude] in degrees.
 *
 * The map is a plane in km around an origin, x to the east and y to the north, on which
 * distances and directions from the origin are true (azimuthal equidistant). Circles around the
 * user are therefore real circles, and nothing special happens at the 180th meridian.
 */

export type Position = readonly [latitude: number, longitude: number];
export type Point = readonly [x: number, y: number];

const EARTH_KM = 6371;
const RAD = Math.PI / 180;

/** Farthest from the origin that is drawn, km, unless a map has a limit of its own. */
export const MAX_KM = 1500;
/** To the other side of the Earth. That one point is the whole edge of a map that goes so far. */
export const HALF_WAY_KM = Math.PI * EARTH_KM;

export function distanceKm([la, oa]: Position, [lb, ob]: Position): number {
  const h =
    Math.sin(((lb - la) * RAD) / 2) ** 2 +
    Math.cos(la * RAD) * Math.cos(lb * RAD) * Math.sin(((ob - oa) * RAD) / 2) ** 2;
  return 2 * EARTH_KM * Math.asin(Math.sqrt(Math.min(1, h)));
}

/** Direction from `a` to `b`, radians clockwise from north. */
function bearing([la, oa]: Position, [lb, ob]: Position): number {
  const d = (ob - oa) * RAD;
  return Math.atan2(
    Math.sin(d) * Math.cos(lb * RAD),
    Math.cos(la * RAD) * Math.sin(lb * RAD) - Math.sin(la * RAD) * Math.cos(lb * RAD) * Math.cos(d),
  );
}

/** The same in degrees, from 0 to 360. */
export const bearingDeg = (a: Position, b: Position): number => (bearing(a, b) / RAD + 360) % 360;

export function project(origin: Position, p: Position): Point {
  const r = distanceKm(origin, p);
  const a = bearing(origin, p);
  return [r * Math.sin(a), r * Math.cos(a)];
}

/** Where something ends up after `km` in the direction `degrees`. */
export function destination([lat, lon]: Position, degrees: number, km: number): Position {
  const d = km / EARTH_KM;
  const a = degrees * RAD;
  const la = lat * RAD;
  const lb = Math.asin(Math.sin(la) * Math.cos(d) + Math.cos(la) * Math.sin(d) * Math.cos(a));
  // (In this form it also works at the poles, where the more common one divides 0 by 0.)
  const north = Math.cos(la) * Math.cos(d) - Math.sin(la) * Math.sin(d) * Math.cos(a);
  const o = lon + Math.atan2(Math.sin(a) * Math.sin(d), north) / RAD;
  return [lb / RAD, ((((o + 180) % 360) + 360) % 360) - 180];
}

/** Direction on the map, degrees clockwise from up, of a track at `p`. */
export function trackOnMap(origin: Position, p: Position, track: number): number {
  const [x0, y0] = project(origin, p);
  const [x1, y1] = project(origin, destination(p, track, 1));
  return (Math.atan2(x1 - x0, y1 - y0) / RAD + 360) % 360;
}

/** The part of the plane that is shown: its middle in km, and px per km. */
export interface MapView {
  x: number;
  y: number;
  scale: number;
}

export interface Size {
  width: number;
  height: number;
}

export function toScreen(v: MapView, { width, height }: Size, [x, y]: Point): Point {
  return [width / 2 + (x - v.x) * v.scale, height / 2 - (y - v.y) * v.scale];
}

/** Zoom limits: from the middle to the nearer edges it is between 3 km and `maxKm`. */
export function clampMap(v: MapView, { width, height }: Size, maxKm = MAX_KM): MapView {
  const half = Math.max(1, Math.min(width, height) / 2);
  const limit = (n: number) => Math.max(-maxKm, Math.min(maxKm, n));
  return {
    x: limit(v.x),
    y: limit(v.y),
    scale: Math.max(half / maxKm, Math.min(half / 3, v.scale)),
  };
}

/** Zoom so that what is at the screen position stays there. */
export function zoomMap(
  v: MapView,
  size: Size,
  factor: number,
  [sx, sy]: Point,
  maxKm = MAX_KM,
): MapView {
  const scale = clampMap({ ...v, scale: v.scale * factor }, size, maxKm).scale;
  const dx = sx - size.width / 2;
  const dy = size.height / 2 - sy;
  const x = v.x + dx / v.scale - dx / scale;
  const y = v.y + dy / v.scale - dy / scale;
  return clampMap({ x, y, scale }, size, maxKm);
}

/** Show all `points`, with some room around them, but not less than `minKm` to each side. */
export function fitMap(points: readonly Point[], size: Size, minKm: number, maxKm = MAX_KM): MapView {
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  const [x0, x1] = points.length ? [Math.min(...xs), Math.max(...xs)] : [0, 0];
  const [y0, y1] = points.length ? [Math.min(...ys), Math.max(...ys)] : [0, 0];
  const room = 1.25;
  const w = Math.max(minKm, ((x1 - x0) / 2) * room);
  const h = Math.max(minKm, ((y1 - y0) / 2) * room);
  const scale = Math.min(size.width / 2 / w, size.height / 2 / h);
  return clampMap({ x: (x0 + x1) / 2, y: (y0 + y1) / 2, scale }, size, maxKm);
}

/** Traffic farther from the user than this can't be what is received there. */
const ELSEWHERE_KM = 800;

/**
 * The origin of the map: the user, or, if that is unknown or far from the traffic (which is
 * then simulated or recorded elsewhere), the middle of the traffic. Returns `previous` as long as
 * it will do, so the map doesn't move with every aircraft.
 */
export function chooseOrigin(
  previous: Position | null,
  home: Position | null,
  traffic: readonly Position[],
): Position | null {
  const near = (p: Position) => traffic.some((t) => distanceKm(p, t) < ELSEWHERE_KM);
  if (home && (traffic.length === 0 || near(home))) {
    return previous && previous[0] === home[0] && previous[1] === home[1] ? previous : home;
  }
  if (previous && (traffic.length === 0 || near(previous))) return previous;
  const first = traffic[0];
  if (!first) return null;
  const points = traffic.filter((t) => distanceKm(first, t) < ELSEWHERE_KM).map((t) => project(first, t));
  const mean = (axis: 0 | 1) => points.reduce((sum, p) => sum + p[axis], 0) / points.length;
  const [x, y] = [mean(0), mean(1)];
  return destination(first, Math.atan2(x, y) / RAD, Math.hypot(x, y));
}

/** A round number of km close to, but not above, `km`. */
export function roundKm(km: number): number {
  const power = 10 ** Math.floor(Math.log10(km));
  const lead = km / power;
  return power * (lead >= 5 ? 5 : lead >= 2 ? 2 : 1);
}

/** Radii of the range rings: about three within the view, and enough to fill it. */
export function rings(v: MapView, size: Size, home: Point): number[] {
  const step = roundKm(Math.min(size.width, size.height) / 2 / v.scale / 1.5);
  const reach = Math.hypot(home[0] - v.x, home[1] - v.y) + Math.hypot(size.width, size.height) / 2 / v.scale;
  const count = Math.min(12, Math.ceil(reach / step));
  return Array.from({ length: count }, (_, i) => step * (i + 1)).filter((km) => km < HALF_WAY_KM);
}

/** Where an arrow at the edge points to something outside; null if it is in view. */
export function edgeArrow(
  { width, height }: Size,
  [x, y]: Point,
  margin = 24,
): { x: number; y: number; angle: number } | null {
  if (x >= 0 && x <= width && y >= 0 && y <= height) return null;
  const dx = x - width / 2;
  const dy = y - height / 2;
  const t = Math.min((width / 2 - margin) / Math.abs(dx), (height / 2 - margin) / Math.abs(dy));
  const angle = (Math.atan2(dx, -dy) / RAD + 360) % 360;
  return { x: width / 2 + dx * t, y: height / 2 + dy * t, angle };
}

/** Farther than this on the map isn't a step along a line, but one across its edge. */
const JUMP_KM = 3000;

/** The place in the middle of the shortest way between two. */
function halfWay(a: Position, b: Position): Position {
  return destination(a, bearing(a, b) / RAD, distanceKm(a, b) / 2);
}

/**
 * SVG path, in km, of a line through `points`, such as the path of a satellite or the edge of the
 * area it covers. Far from the origin the map stretches: pieces that become long are divided. Where
 * the line passes the point opposite the origin, it leaves the map at one edge and goes on at
 * another, so it is interrupted there.
 */
export function mapLine(points: readonly Position[], origin: Position, maxKm = MAX_KM): string {
  const LONG_KM = 500;
  let d = "";
  let last: { place: Position; at: Point } | null = null;
  let drawing = false;
  const add = (place: Position, divisions: number) => {
    const at = project(origin, place);
    const long = last !== null && Math.hypot(at[0] - last.at[0], at[1] - last.at[1]) > LONG_KM;
    if (long && divisions > 0) {
      add(halfWay(last!.place, place), divisions - 1);
      add(place, divisions - 1);
      return;
    }
    const inside = Math.hypot(...at) < maxKm * 1.4;
    if (inside) d += `${drawing && !long ? "L" : "M"}${at[0].toFixed(1)} ${at[1].toFixed(1)}`;
    drawing = inside;
    last = { place, at };
  };
  for (const p of points) add(p, 7);
  return d;
}

/** The file made by scripts/make_map.py. */
export interface MapData {
  source: string;
  scale: number;
  coast: number[][];
  borders: number[][];
}

/**
 * SVG path, in km, of the lines near the origin. Long straight pieces are divided, both because
 * they are curved on the map and because their middle may be near when their ends aren't.
 */
export function mapPath(
  lines: readonly number[][],
  scale: number,
  origin: Position,
  maxKm = MAX_KM,
): string {
  let d = "";
  for (const line of lines) {
    let lon = 0;
    let lat = 0;
    let drawing = false;
    let last: Point = [0, 0];
    const add = (o: number, l: number) => {
      const [x, y] = project(origin, [l, o]);
      const inside = Math.hypot(x, y) < maxKm * 1.4;
      // On the other side of the Earth, a step can lead from one edge of the map to another.
      if (drawing && Math.hypot(x - last[0], y - last[1]) > JUMP_KM) drawing = false;
      if (inside) d += `${drawing ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`;
      drawing = inside;
      last = [x, y];
    };
    for (let i = 0; i + 1 < line.length; i += 2) {
      const dx = line[i]! / scale;
      const dy = line[i + 1]! / scale;
      const pieces = i === 0 ? 1 : Math.max(1, Math.ceil(Math.max(Math.abs(dx), Math.abs(dy))));
      for (let k = 1; k <= pieces; k++) add(lon + (dx * k) / pieces, lat + (dy * k) / pieces);
      lon += dx;
      lat += dy;
    }
  }
  return d;
}
