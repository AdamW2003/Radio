/**
 * Coastlines and borders, made ready for drawing many times a second.
 *
 * The map of the world has about 80,000 points. In a view of all of it, most are closer together than
 * a pixel, and in a close one most are outside. So lines are projected once for each origin, thinned
 * out once for each step of the zoom, and left out where they can't be seen.
 */

import { HALF_WAY_KM, JUMP_KM, MAX_KM, projector, type MapData, type MapView, type Position, type Size } from "./geo"; // prettier-ignore

/** Lines in km from the origin. */
export interface Lines {
  /** x and y of all points, line after line. */
  xy: Float32Array;
  /** The number of the first point of each line, and of the one after the last. */
  starts: Uint32Array;
}

/**
 * The lines near the origin. Long straight pieces are divided, both because they are curved on the
 * map and because their middle may be near when their ends aren't.
 */
export function projectLines(
  lines: readonly number[][],
  scale: number,
  origin: Position,
  maxKm = MAX_KM,
): Lines {
  const project = projector(origin);
  const xy: number[] = [];
  const starts: number[] = [];
  const reach = maxKm * 1.4;
  for (const line of lines) {
    let [lon, lat, lastX, lastY] = [0, 0, 0, 0];
    let drawing = false;
    for (let i = 0; i + 1 < line.length; i += 2) {
      const dx = line[i]! / scale;
      const dy = line[i + 1]! / scale;
      const pieces = i === 0 ? 1 : Math.max(1, Math.ceil(Math.max(Math.abs(dx), Math.abs(dy))));
      for (let k = 1; k <= pieces; k++) {
        const [x, y] = project(lat + (dy * k) / pieces, lon + (dx * k) / pieces);
        const inside = Math.hypot(x, y) < reach;
        // On the other side of the Earth, a step can lead from one edge of the map to another.
        if (drawing && Math.hypot(x - lastX, y - lastY) > JUMP_KM) drawing = false;
        if (inside) {
          if (!drawing) starts.push(xy.length / 2);
          xy.push(x, y);
        }
        drawing = inside;
        lastX = x;
        lastY = y;
      }
      lon += dx;
      lat += dy;
    }
  }
  starts.push(xy.length / 2);
  return { xy: Float32Array.from(xy), starts: Uint32Array.from(starts) };
}

/** Such lines as an SVG path, in km. */
export function mapPath(lines: readonly number[][], scale: number, origin: Position, maxKm = MAX_KM): string {
  const { xy, starts } = projectLines(lines, scale, origin, maxKm);
  let d = "";
  for (let l = 0; l + 1 < starts.length; l++) {
    for (let i = starts[l]!; i < starts[l + 1]!; i++) {
      d += `${i === starts[l] ? "M" : "L"}${xy[2 * i]!.toFixed(1)} ${xy[2 * i + 1]!.toFixed(1)}`;
    }
  }
  return d;
}

/** The same lines with fewer points, nowhere farther than `km` from where they were (Douglas-Peucker). */
export function thinOut({ xy, starts }: Lines, km: number): Lines {
  const keep = new Uint8Array(xy.length / 2);
  const open: number[] = [];
  for (let l = 0; l + 1 < starts.length; l++) {
    const [first, last] = [starts[l]!, starts[l + 1]! - 1];
    keep[first] = keep[last] = 1;
    open.push(first, last);
    while (open.length) {
      const b = open.pop()!;
      const a = open.pop()!;
      const [ax, ay] = [xy[2 * a]!, xy[2 * a + 1]!];
      const [dx, dy] = [xy[2 * b]! - ax, xy[2 * b + 1]! - ay];
      const square = dx * dx + dy * dy;
      let farthest = km * km;
      let at = -1;
      for (let i = a + 1; i < b; i++) {
        const [px, py] = [xy[2 * i]! - ax, xy[2 * i + 1]! - ay];
        const t = square ? Math.max(0, Math.min(1, (px * dx + py * dy) / square)) : 0;
        const [ex, ey] = [px - t * dx, py - t * dy];
        const d = ex * ex + ey * ey;
        if (d > farthest) [farthest, at] = [d, i];
      }
      if (at < 0) continue;
      keep[at] = 1;
      open.push(a, at, at, b);
    }
  }
  const out: number[] = [];
  const outStarts: number[] = [];
  for (let l = 0; l + 1 < starts.length; l++) {
    const begin = out.length;
    for (let i = starts[l]!; i < starts[l + 1]!; i++) if (keep[i]) out.push(xy[2 * i]!, xy[2 * i + 1]!);
    // An island too small to be seen as one is a dot, but not one on another.
    const dot = out.length - begin <= 4 && Math.hypot(out[begin]! - out.at(-2)!, out[begin + 1]! - out.at(-1)!) < km;
    if (dot) out.length = begin + 2;
    outStarts.push(begin / 2);
  }
  outStarts.push(out.length / 2);
  return { xy: Float32Array.from(out), starts: Uint32Array.from(outStarts) };
}

/** Lines are left out by the piece. A piece has at most this many points. */
const PIECE = 48;

interface Level extends Lines {
  /** West, south, east and north of each piece. Those of a line follow each other. */
  boxes: Float32Array;
}

function withBoxes(lines: Lines): Level {
  const { xy, starts } = lines;
  const boxes: number[] = [];
  for (let l = 0; l + 1 < starts.length; l++) {
    for (let from = starts[l]!; from < starts[l + 1]!; from += PIECE) {
      let [w, s, e, n] = [Infinity, Infinity, -Infinity, -Infinity];
      // (With the first point of the next piece, to which the line goes on.)
      for (let i = from; i <= from + PIECE && i < starts[l + 1]!; i++) {
        const [x, y] = [xy[2 * i]!, xy[2 * i + 1]!];
        if (x < w) w = x;
        if (x > e) e = x;
        if (y < s) s = y;
        if (y > n) n = y;
      }
      boxes.push(w, s, e, n);
    }
  }
  return { ...lines, boxes: Float32Array.from(boxes) };
}

/** What lines are drawn on: a canvas, or a stand-in for one in tests. */
export type Pen = Pick<CanvasRenderingContext2D, "moveTo" | "lineTo">;

/** Lines are drawn at most this far from where they are, in CSS pixels. */
const TOLERANCE_PX = 0.5;
/** From this many px per km on, thinning out would hardly leave out any points: 2 to the power of this. */
const LAST_STEP = -1;
const stepOf = (scale: number) => Math.min(LAST_STEP + 1, Math.ceil(Math.log2(scale)));

/** Lines that can be drawn at any zoom. */
export class LineSet {
  private readonly lines: Lines;
  private readonly levels = new Map<number, Level>();

  /** `whole`: lines are drawn whole if any of them is in view, so that dashes stay where they are. */
  constructor(
    lines: readonly number[][],
    scale: number,
    origin: Position,
    maxKm: number,
    private readonly whole = false,
  ) {
    this.lines = projectLines(lines, scale, origin, maxKm);
  }

  /** The lines as they are drawn at `scale` px per km. Each doubling of it has its own. */
  level(scale: number): Level {
    const step = stepOf(scale);
    return this.levels.get(step) ?? this.make(step);
  }

  private make(step: number): Level {
    const level = withBoxes(step > LAST_STEP ? this.lines : thinOut(this.lines, TOLERANCE_PX / 2 ** step));
    this.levels.set(step, level);
    return level;
  }

  /** Make one of the levels that zooming from `scale` leads to. Returns false if there are all. */
  prepare(scale: number): boolean {
    const step = stepOf(scale);
    const next = [step + 1, step - 1].find((s) => s <= LAST_STEP + 1 && !this.levels.has(s));
    if (next === undefined) return false;
    this.make(next);
    return true;
  }

  /** Add what is in view to a path, in CSS pixels. Returns how many points that were. */
  trace(pen: Pen, view: MapView, { width, height }: Size): number {
    const { xy, starts, boxes } = this.level(view.scale);
    const { scale } = view;
    const [left, top] = [width / 2 - view.x * scale, height / 2 + view.y * scale];
    const margin = 2 / scale;
    const [w, e] = [view.x - width / 2 / scale - margin, view.x + width / 2 / scale + margin];
    const [s, n] = [view.y - height / 2 / scale - margin, view.y + height / 2 / scale + margin];
    const seen = (b: number) =>
      boxes[4 * b]! <= e && boxes[4 * b + 2]! >= w && boxes[4 * b + 1]! <= n && boxes[4 * b + 3]! >= s;
    let count = 0;
    let box = 0;
    for (let l = 0; l + 1 < starts.length; l++) {
      const [first, end] = [starts[l]!, starts[l + 1]!];
      const pieces = Math.ceil((end - first) / PIECE);
      let any = false;
      if (this.whole) for (let k = 0; k < pieces && !any; k++) any = seen(box + k);
      let drawing = false;
      for (let k = 0; k < pieces; k++, box++) {
        if (!any && !seen(box)) {
          drawing = false;
          continue;
        }
        const from = first + k * PIECE;
        const to = Math.min(end - 1, from + PIECE);
        if (!drawing) pen.moveTo(left + xy[2 * from]! * scale, top - xy[2 * from + 1]! * scale);
        for (let i = from + 1; i <= to; i++) pen.lineTo(left + xy[2 * i]! * scale, top - xy[2 * i + 1]! * scale);
        // (A line without a length is drawn as a dot, thanks to its round ends.)
        if (end - first === 1) pen.lineTo(left + xy[2 * from]! * scale, top - xy[2 * from + 1]! * scale);
        count += to - from + 1;
        drawing = true;
      }
    }
    return count;
  }
}

/** The coastlines and borders around an origin. */
export class Land {
  readonly coast: LineSet;
  readonly borders: LineSet;

  constructor(map: MapData, origin: Position, maxKm = HALF_WAY_KM) {
    this.coast = new LineSet(map.coast, map.scale, origin, maxKm);
    this.borders = new LineSet(map.borders, map.scale, origin, maxKm, true);
  }
}
