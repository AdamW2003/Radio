/** Airports, cities, lakes and airlines that come with radiokit. Made by scripts/make_aviation.py. */

import aviationUrl from "../assets/aviation.json?url";
import { distanceKm, MAX_KM, project, type Point, type Position } from "./geo";

/** One end of a runway, with the name it has when landing from there: "27L". */
export interface RunwayEnd {
  name: string;
  position: Position;
}

export interface Airport {
  /** Four letters, or another identifier if it has none. */
  code: string;
  iata: string;
  name: string;
  position: Position;
  elevation_ft: number | null;
  large: boolean;
  runways: [RunwayEnd, RunwayEnd][];
}

export interface City {
  name: string;
  position: Position;
  /** 0 is most important. */
  rank: number;
}

export interface Aviation {
  airports: Airport[];
  cities: City[];
  /** As in map.json. */
  lakes: number[][];
  lakeScale: number;
  airlines: Map<string, string>;
}

type Strip = [string, number, number, string, number, number];

/** The file. */
export interface AviationFile {
  scale: number;
  airports: [string, string, string, number, number, number | null, number, Strip[]][];
  cities: [string, number, number, number][];
  lakes: number[][];
  lake_scale: number;
  airlines: Record<string, string>;
}

export function readAviation(file: AviationFile): Aviation {
  const s = file.scale;
  return {
    airports: file.airports.map(([code, iata, name, lat, lon, elevation_ft, large, strips]) => {
      const end = (name: string, dlat: number, dlon: number): RunwayEnd => ({
        name,
        position: [(lat + dlat) / s, (lon + dlon) / s],
      });
      return {
        code,
        iata,
        name,
        position: [lat / s, lon / s],
        elevation_ft,
        large: large === 1,
        runways: strips.map(([a, alat, alon, b, blat, blon]) => [end(a, alat, alon), end(b, blat, blon)]),
      };
    }),
    cities: file.cities.map(([name, lat, lon, rank]) => ({ name, position: [lat / s, lon / s], rank })),
    lakes: file.lakes,
    lakeScale: file.lake_scale,
    airlines: new Map(Object.entries(file.airlines)),
  };
}

let loading: Promise<Aviation> | null = null;

/** Fetched, from radiokit itself, when first needed. */
export function loadAviation(): Promise<Aviation> {
  loading ??= fetch(aviationUrl).then(async (r) => {
    if (!r.ok) throw new Error(r.statusText);
    return readAviation((await r.json()) as AviationFile);
  });
  loading.catch(() => (loading = null)); // try again next time
  return loading;
}

/** Something with a place on the map, in km from its origin. */
export type Placed<T> = T & { at: Point };

/** Those that can be on a map around `origin`, with their places on it. */
export function around<T extends { position: Position }>(
  things: readonly T[],
  origin: Position,
  maxKm = MAX_KM,
): Placed<T>[] {
  // (Most are elsewhere, which the latitude alone often tells.)
  const degrees = maxKm / 111;
  return things
    .filter((t) => Math.abs(t.position[0] - origin[0]) < degrees && distanceKm(t.position, origin) < maxKm)
    .map((t) => ({ ...t, at: project(origin, t.position) }));
}

/** At so many px per km, the rank of the least important cities to show. */
const CITY_RANKS: [scale: number, rank: number][] = [
  [4, 8],
  [2, 7],
  [1.2, 6],
  [0.9, 4],
  [0.6, 3],
  [0.3, 2],
];

export const lastCityRank = (scale: number): number =>
  CITY_RANKS.find(([from]) => scale >= from)?.[1] ?? 1;

export interface Label {
  text: string;
  /** Where it begins, px. */
  x: number;
  y: number;
}

/** Of labels in the order of importance, whether each has room next to those before it. */
export function placeLabels(labels: readonly Label[], charPx = 6, linePx = 13): boolean[] {
  const taken: [number, number, number, number][] = [];
  return labels.map(({ text, x, y }) => {
    const [x1, y0] = [x + text.length * charPx, y - linePx];
    if (taken.some((t) => x < t[2] && t[0] < x1 && y0 < t[3] && t[1] < y)) return false;
    taken.push([x, y0, x1, y]);
    return true;
  });
}
