/** Trails on the map in the color of the altitude, for aircraft and balloons. */

import type { Position } from "./geo";

export interface AltitudeBand {
  below: number;
  color: string;
  label: string;
  /** For a legend that says the unit elsewhere. */
  short?: string;
}

/** One hue, lighter the higher. Checked for contrast and for color blindness. */
export const ALTITUDE_COLORS = ["#2f6f9f", "#3f8fc4", "#63b0de", "#98d0ef", "#dff3fd"] as const;
/** On the ground, or at an unknown altitude. */
export const NO_ALTITUDE_COLOR = "#93a1a4";

export const colorIn = (bands: readonly AltitudeBand[], altitude: number | null): string =>
  altitude === null ? NO_ALTITUDE_COLOR : bands.find((b) => altitude < b.below)!.color;

export interface TrailPiece {
  color: string;
  points: Position[];
}

/** A trail in pieces of one color. Each begins where the last one ends. */
export function piecesOf(
  trail: readonly (readonly [latitude: number, longitude: number, altitude: number | null])[],
  bands: readonly AltitudeBand[],
): TrailPiece[] {
  const pieces: TrailPiece[] = [];
  let last: Position | null = null;
  for (const [lat, lon, altitude] of trail) {
    const point: Position = [lat, lon];
    const color = colorIn(bands, altitude);
    const piece = pieces.at(-1);
    if (piece?.color === color) piece.points.push(point);
    else pieces.push({ color, points: last ? [last, point] : [point] });
    last = point;
  }
  return pieces.filter((p) => p.points.length > 1);
}
