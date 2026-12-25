/** Meteor showers in words. All of it is calculated; nothing here was received. */

import { compass } from "./format";
import type { RadiantSky, Shower } from "./protocol";

const DAY_S = 86400;
/** Showers that begin within this time are listed as coming. */
const SOON_S = 45 * DAY_S;

const dates = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short" });
const clock = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

export const formatDate = (time: number): string => dates.format(time * 1000);
export const formatHour = (time: number): string => clock.format(time * 1000);

/** The active ones and those that begin soon. */
export const soon = (showers: readonly Shower[], now: number): Shower[] =>
  showers.filter((s) => s.active || s.begin - now < SOON_S);

const days = (n: number): string => (n === 1 ? "1 day" : `${n} days`);

export function describeWhen(s: Shower, now: number): string {
  const toPeak = Math.round((s.peak - now) / DAY_S);
  if (s.active) {
    if (toPeak === 0) return "Active, at its peak";
    return toPeak > 0 ? `Active, peak in ${days(toPeak)}` : "Active, past its peak";
  }
  return `In ${days(Math.max(1, Math.round((s.begin - now) / DAY_S)))}`;
}

/** The usual strength: meteors per hour that one would see at best. */
export function describeStrength(s: Shower): string {
  if (s.zhr !== null) return `${s.zhr}`;
  return s.variable ? "varies" : "not known";
}

/** "02:10 to 07:40", rounded to ten minutes as they are calculated. */
export const describeBest = ([begin, end]: [number, number]): string =>
  end - begin >= DAY_S - 600 ? "all day" : `${formatHour(begin)} to ${formatHour(end)}`;

/** What the way of the radiant across the sky means for listening. */
export function describeSky(sky: RadiantSky): string {
  if (sky.highest <= 0) return "Its radiant never rises here, so none of its meteors can be heard.";
  if (!sky.best) return `Its radiant gets only ${sky.highest.toFixed(0)}° high here, so hardly any of its meteors can be heard.`;
  const [, azimuth] = sky.path.reduce((a, b) => (b[2] > a[2] ? b : a));
  const where = sky.highest > 80 ? "almost overhead" : `${sky.highest.toFixed(0)}° high in the ${compass(azimuth)}`;
  const sets = sky.lowest > 0 ? " It never sets." : "";
  return `Best from ${describeBest(sky.best)}, when its radiant is highest: up to ${where}.${sets}`;
}

/** The parts of the way that are above the horizon. */
export function visibleParts(path: RadiantSky["path"]): RadiantSky["path"][] {
  const parts: RadiantSky["path"][] = [];
  let open = false;
  for (const point of path) {
    if (point[2] < 0) open = false;
    else if (open) parts.at(-1)!.push(point);
    else {
      parts.push([point]);
      open = true;
    }
  }
  return parts.filter((p) => p.length > 1);
}

/** Point of the way at a time, or null outside of it. */
export const at = (path: RadiantSky["path"], time: number): RadiantSky["path"][number] | null =>
  time < path[0]![0] || time > path.at(-1)![0]
    ? null
    : path.reduce((a, b) => (Math.abs(b[0] - time) < Math.abs(a[0] - time) ? b : a));

/** By hour of the clock on the wall, 0 to 24, instead of time. */
export function byClock(rhythm: readonly [number, number][]): [number, number][] {
  return rhythm
    .map(([time, height]): [number, number] => {
      const d = new Date(time * 1000);
      return [d.getHours() + d.getMinutes() / 60 + d.getSeconds() / 3600, height];
    })
    .sort((a, b) => a[0] - b[0]);
}
