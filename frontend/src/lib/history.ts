/**
 * Echoes per hour, over days. An hour in which nobody listened is a gap and never a zero, and one that
 * was listened to in part counts by how long that was.
 *
 * Hours are those of the clock on the wall. When the clocks change, a day has 23 or 25 of them: one is
 * then missing, or two are added up in one.
 */

import type { EchoHistory } from "./protocol";

/** Less than this says nothing about a whole hour, seconds. */
export const ENOUGH_S = 900;
/** An hour of an earlier day needs this much to be compared with. */
const COMPARABLE_S = 1800;
/** And there must be this many of such days. */
export const ENOUGH_DAYS = 7;
/** Days that count for what is usual. */
const USUAL_DAYS = 30;

export interface Hour {
  /** The first moment of it, seconds since 1970. */
  start: number;
  /** Its number, 0 to 23. */
  hour: number;
  listened_s: number;
  probable: number;
  others: number;
}

export interface Day {
  /** As YYYY-MM-DD. */
  id: string;
  start: number;
  /** By hour of the clock; undefined where the clock skipped one, or that is still to come. */
  hours: (Hour | undefined)[];
}

/** What is usual at an hour, and on how many days that is based. */
export interface Usual {
  rate: number;
  days: number;
}

/** All days from the first to today, the oldest first. `timeZone` is that of the browser if not given. */
export function daysOf(history: EchoHistory, timeZone?: string): Day[] {
  const format = new Intl.DateTimeFormat("en-CA", {
    timeZone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", hourCycle: "h23",
  }); // prettier-ignore
  const { now, piece_s, pieces } = history;
  const byStart = new Map(pieces.map((p) => [p[0], p]));
  const days: Day[] = [];
  const first = pieces[0]?.[0];
  if (first === undefined) return days;
  let day: Day | undefined;
  for (let start = first; start <= now; start += piece_s) {
    const [id, at] = format.format(start * 1000).split(", ") as [string, string];
    const hour = Number(at);
    if (day?.id !== id) {
      day = { id, start, hours: Array.from({ length: 24 }, () => undefined) };
      days.push(day);
    }
    const cell = (day.hours[hour] ??= { start, hour, listened_s: 0, probable: 0, others: 0 });
    const piece = byStart.get(start);
    if (!piece) continue;
    cell.listened_s += piece[1];
    cell.probable += piece[2];
    cell.others += piece[3];
  }
  return days;
}

/** Probable meteors per hour, or null if too little was listened to. */
export const rateOf = (h: Hour | undefined): number | null =>
  h && h.listened_s >= ENOUGH_S ? (h.probable * 3600) / h.listened_s : null;

export function median(values: readonly number[]): number {
  const sorted = values.toSorted((a, b) => a - b);
  const middle = sorted.length >> 1;
  return sorted.length % 2 ? sorted[middle]! : (sorted[middle - 1]! + sorted[middle]!) / 2;
}

/** The median of the same hour on the days before `day`, or null while there are too few of them. */
export function usualAt(days: readonly Day[], day: Day, hour: number): Usual | null {
  const at = days.indexOf(day);
  const rates = days
    .slice(Math.max(0, at - USUAL_DAYS), at)
    .map((d) => d.hours[hour])
    .filter((h) => h !== undefined && h.listened_s >= COMPARABLE_S)
    .map((h) => rateOf(h)!);
  return rates.length >= ENOUGH_DAYS ? { rate: median(rates), days: rates.length } : null;
}

/** The last 24 hours of the clock, the oldest first, each with its day. */
export function lastHours(days: readonly Day[], count = 24): { day: Day; hour: Hour }[] {
  return days
    .slice(-3)
    .flatMap((day) => day.hours.flatMap((hour) => (hour ? [{ day, hour }] : [])))
    .slice(-count);
}

/** A round number at or above the greatest rate, for the scale. */
export function scaleFor(rates: readonly (number | null)[]): number {
  const most = Math.max(0, ...rates.filter((r) => r !== null));
  return [5, 10, 20, 30, 50, 100, 200, 300, 500, 1000].find((n) => n >= most) ?? Math.ceil(most / 1000) * 1000;
}

/** What an hour had, in words. */
export function describeHourOf(h: Hour, usual: Usual | null): string {
  const minutes = Math.round(h.listened_s / 60);
  if (minutes < 1) return "nobody was listening";
  const echoes = `${h.probable} probable ${h.probable === 1 ? "meteor" : "meteors"} in ${minutes} min`;
  const rate = rateOf(h);
  if (rate === null) return `${echoes}: too short for a rate`;
  const than = usual ? `. Usual: ${formatRate(usual.rate)}, the median of ${usual.days} earlier days` : "";
  return `${echoes}, that is ${formatRate(rate)} per hour${than}`;
}

export const formatRate = (rate: number): string => (rate < 9.95 && rate % 1 ? rate.toFixed(1) : rate.toFixed(0));

/** How the last 24 hours compare with the same hours of earlier days. */
export interface Activity {
  /** Days that could be compared, and on how many of them there were fewer. */
  days: number;
  fewer: number;
  /** Times as many as on the median of these days. */
  ratio: number;
  above: boolean;
}

/** With fewer hours than this, a day isn't compared. */
const ENOUGH_HOURS = 6;

/**
 * Whether there were more meteors in the last 24 hours than usual, or null while too little is known.
 *
 * Only hours listened to on both days are compared, so that the daily rhythm and gaps don't matter.
 * "Above" needs all of: more than on nine of ten days, a quarter more than the median, and more than
 * chance explains (twice the square root of what was expected).
 */
export function activityOf(days: readonly Day[]): Activity | null {
  const comparable = (h: Hour | undefined): h is Hour => h !== undefined && h.listened_s >= COMPARABLE_S;
  const last = lastHours(days).filter(({ hour }) => comparable(hour));
  const ratios: number[] = [];
  let probable = 0;
  for (const { hour } of last) probable += hour.probable;
  for (let back = 1; back <= USUAL_DAYS; back++) {
    let [now, now_s, then, then_s, hours] = [0, 0, 0, 0, 0];
    for (const { day, hour } of last) {
      const other = days[days.indexOf(day) - back]?.hours[hour.hour];
      if (!comparable(other)) continue;
      now += hour.probable;
      now_s += hour.listened_s;
      then += other.probable;
      then_s += other.listened_s;
      hours++;
    }
    // (Half an echo more on both sides, for days without any.)
    if (hours >= ENOUGH_HOURS) ratios.push((now + 0.5) / now_s / ((then + 0.5) / then_s));
  }
  if (ratios.length < ENOUGH_DAYS) return null;
  const ratio = median(ratios);
  const fewer = ratios.filter((r) => r > 1).length;
  const expected = probable / ratio;
  const above = fewer >= 0.9 * ratios.length && ratio >= 1.25 && probable - expected > 2 * Math.sqrt(expected);
  return { days: ratios.length, fewer, ratio, above };
}
