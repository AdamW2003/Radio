import { describe, expect, it } from "vitest";
import {
  activityOf, daysOf, describeHourOf, lastHours, median, rateOf, scaleFor, usualAt, type Hour,
} from "./history"; // prettier-ignore
import type { EchoHistory } from "./protocol";

const at = (iso: string) => Date.parse(iso) / 1000;

/** Listening all the time between two moments, with `perPiece` meteors in every quarter of an hour. */
function heard(from: string, to: string, perPiece = 1, now = to): EchoHistory {
  const pieces: EchoHistory["pieces"] = [];
  for (let t = at(from); t < at(to); t += 900) pieces.push([t, 900, perPiece, 0]);
  return { source: "rtlsdr", now: at(now), piece_s: 900, days: 35, channels: [], freq: 1, pieces };
}
const hour = (listened_s: number, probable: number): Hour => ({ start: 0, hour: 5, listened_s, probable, others: 0 });

describe("hours of the clock", () => {
  it("are gaps where nobody listened, also across midnight", () => {
    const history = heard("2026-01-10T22:00Z", "2026-01-11T02:00Z", 2, "2026-01-11T04:30Z");
    history.pieces.splice(4, 4); // from 23 to 24 h
    const days = daysOf(history, "UTC");
    expect(days.map((d) => d.id)).toEqual(["2026-01-10", "2026-01-11"]);
    const [first, second] = days;
    expect(first!.hours[21]).toBeUndefined();
    expect(first!.hours[22]).toMatchObject({ listened_s: 3600, probable: 8 });
    expect(rateOf(first!.hours[23])).toBeNull();
    expect(second!.hours.slice(0, 6).map(rateOf)).toEqual([8, 8, null, null, null, null]);
    expect(second!.hours[5]).toBeUndefined(); // still to come
  });

  it("count by how long someone listened", () => {
    expect(rateOf(hour(1800, 5))).toBe(10);
    expect(rateOf(hour(3600, 0))).toBe(0);
    expect(rateOf(hour(600, 5))).toBeNull();
    expect(rateOf(undefined)).toBeNull();
  });

  it("are 23 when the clocks go forward", () => {
    // In Berlin, 02:00 to 03:00 doesn't exist on this day.
    const [day] = daysOf(heard("2026-03-28T23:00Z", "2026-03-29T22:00Z"), "Europe/Berlin");
    expect(day!.id).toBe("2026-03-29");
    expect(day!.hours[2]).toBeUndefined();
    expect(day!.hours.filter((h) => rateOf(h) === 4)).toHaveLength(23);
  });

  it("are 25 when they go back, and one has twice the time but not twice the rate", () => {
    const [day] = daysOf(heard("2026-10-24T22:00Z", "2026-10-25T23:00Z"), "Europe/Berlin");
    expect(day!.id).toBe("2026-10-25");
    expect(day!.hours[2]).toMatchObject({ listened_s: 7200, probable: 8 });
    expect(day!.hours.map(rateOf)).toEqual(Array(24).fill(4));
  });

  it("work where the time is off by half an hour, and south of the equator", () => {
    const history = heard("2026-04-04T13:00Z", "2026-04-05T13:29Z");
    const days = daysOf(history, "Australia/Lord_Howe"); // goes back by half an hour on this day
    const total = days.flatMap((d) => d.hours).reduce((sum, h) => sum + (h?.listened_s ?? 0), 0);
    expect(total).toBe(900 * history.pieces.length);
    expect(days.at(-1)!.hours[1]).toMatchObject({ listened_s: 5400 });
    const [kolkata] = daysOf(heard("2026-01-09T18:30Z", "2026-01-10T18:30Z"), "Asia/Kolkata");
    expect(kolkata!.id).toBe("2026-01-10");
    expect(kolkata!.hours.map(rateOf)).toEqual(Array(24).fill(4));
  });

  it("end with the last 24", () => {
    const last = lastHours(daysOf(heard("2026-01-08T00:00Z", "2026-01-10T07:15Z"), "UTC"));
    expect(last).toHaveLength(24);
    expect(last[0]!.hour.hour).toBe(8);
    expect(last.at(-1)!.hour.hour).toBe(7);
    expect(daysOf(heard("2026-01-08T00:00Z", "2026-01-08T00:00Z"))).toEqual([]);
  });
});

describe("what is usual", () => {
  const days = daysOf(heard("2026-01-01T00:00Z", "2026-01-12T00:00Z", 3, "2026-01-11T23:59Z"), "UTC");

  it("needs enough earlier days, and says how many there were", () => {
    expect(usualAt(days, days[6]!, 5)).toBeNull();
    expect(usualAt(days, days[7]!, 5)).toEqual({ rate: 12, days: 7 });
    expect(usualAt(days, days[10]!, 5)).toEqual({ rate: 12, days: 10 });
  });

  it("leaves out gaps and hours with little listening", () => {
    const some = structuredClone(days);
    some[2]!.hours[5]!.listened_s = 0;
    some[3]!.hours[5]!.listened_s = 1000;
    expect(usualAt(some, some[10]!, 5)).toEqual({ rate: 12, days: 8 });
    expect(usualAt(some, some[8]!, 5)).toBeNull();
  });

  it("is a median, so one night with many changes nothing", () => {
    expect(median([1, 100, 2])).toBe(2);
    expect(median([1, 2, 3, 100])).toBe(2.5);
  });
});

it("puts hours into words", () => {
  expect(describeHourOf(hour(0, 0), null)).toBe("nobody was listening");
  expect(describeHourOf(hour(3600, 0), null)).toBe("0 probable meteors in 60 min, that is 0 per hour");
  expect(describeHourOf(hour(600, 1), null)).toBe("1 probable meteor in 10 min: too short for a rate");
  expect(describeHourOf(hour(2400, 5), { rate: 6.25, days: 9 })).toBe(
    "5 probable meteors in 40 min, that is 7.5 per hour. Usual: 6.3, the median of 9 earlier days",
  );
});

it("has a round scale", () => {
  expect([[], [0], [7, null], [31], [2500]].map(scaleFor)).toEqual([5, 5, 10, 50, 3000]);
});

describe("more than usual", () => {
  /** Twenty days with `usual` meteors in a quarter of an hour, and `last` in the last 24 hours. */
  const history = (usual: number, last: number) => {
    const h = heard("2026-03-01T00:00Z", "2026-03-21T00:00Z", usual);
    h.pieces.slice(-96).forEach((p) => (p[2] = last));
    return h;
  };
  const activity = (h: EchoHistory) => activityOf(daysOf(h, "UTC"));

  it("needs a week", () => {
    expect(activity(heard("2026-03-14T00:00Z", "2026-03-20T12:00Z"))).toBeNull();
    expect(activity(heard("2026-03-10T00:00Z", "2026-03-20T12:00Z"))).toMatchObject({ above: false });
    expect(activity(heard("2026-03-10T00:00Z", "2026-03-10T00:00Z"))).toBeNull();
  });

  it("sees a busy day, and nothing in an ordinary one", () => {
    expect(activity(history(2, 4))).toMatchObject({ days: 19, fewer: 19, above: true });
    expect(activity(history(2, 4))!.ratio).toBeCloseTo(2, 1);
    expect(activity(history(2, 2))).toMatchObject({ above: false });
    expect(activity(history(0, 0))).toMatchObject({ ratio: 1, above: false });
  });

  it("doesn't take the morning for a shower", () => {
    // Listened in the evening until yesterday, and also in the busy morning today.
    const h = history(1, 1);
    h.pieces = h.pieces.filter(([t]) => (t % 86400) / 3600 >= 14 || t >= at("2026-03-20T00:00Z"));
    h.pieces.forEach((p) => (p[2] = (p[0] % 86400) / 3600 < 14 ? 9 : 1));
    expect(activity(h)).toMatchObject({ above: false, ratio: 1 });
  });

  it("isn't fooled by chance where there are few", () => {
    const h = history(0, 0);
    h.pieces.filter((_, i) => i % 48 === 0).forEach((p) => (p[2] = 1)); // two a day
    h.pieces.at(-1)![2] = 2; // and four on the last
    expect(activity(h)).toMatchObject({ above: false });
  });
});
