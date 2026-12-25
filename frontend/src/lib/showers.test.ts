import { describe, expect, it } from "vitest";
import type { RadiantSky, Shower } from "./protocol";
import {
  at, byClock, describeBest, describeSky, describeStrength, describeWhen, soon, visibleParts,
} from "./showers"; // prettier-ignore

const DAY = 86400;
const shower = (over: Partial<Shower>): Shower => ({
  code: "GEM", name: "Geminids", radiant: [112, 33], speed_km_s: 35, zhr: 150, variable: false, daytime: false,
  active: false, begin: 10 * DAY, peak: 20 * DAY, end: 26 * DAY, sky: null, ...over,
}); // prettier-ignore
const sky = (over: Partial<RadiantSky>): RadiantSky => ({
  path: [[0, 90, -5], [600, 100, 20], [1200, 180, 60], [1800, 260, 20], [2400, 270, -5]],
  highest: 60, lowest: -5, best: [600, 1800], ...over,
}); // prettier-ignore

describe("showers in words", () => {
  it("say when", () => {
    expect(describeWhen(shower({}), 0)).toBe("In 10 days");
    expect(describeWhen(shower({}), 9.9 * DAY)).toBe("In 1 day");
    expect(describeWhen(shower({ active: true }), 12 * DAY)).toBe("Active, peak in 8 days");
    expect(describeWhen(shower({ active: true }), 20.2 * DAY)).toBe("Active, at its peak");
    expect(describeWhen(shower({ active: true }), 21 * DAY)).toBe("Active, past its peak");
  });

  it("say how strong, or that it isn't known", () => {
    expect(describeStrength(shower({}))).toBe("150");
    expect(describeStrength(shower({ zhr: null, variable: true }))).toBe("varies");
    expect(describeStrength(shower({ zhr: null, daytime: true }))).toBe("not known");
  });

  it("say whether the radiant rises", () => {
    expect(describeSky(sky({}))).toContain("60° high in the S.");
    expect(describeSky(sky({ lowest: 5 }))).toContain("never sets");
    expect(describeSky(sky({ highest: 7, best: null }))).toContain("only 7° high");
    expect(describeSky(sky({ highest: -12, best: null }))).toContain("never rises here");
    expect(describeSky(sky({ highest: 88 }))).toContain("almost overhead");
    expect(describeBest([0, DAY])).toBe("all day");
    expect(describeBest([0, 3600])).toMatch(/^\d\d:\d\d to \d\d:\d\d$/);
  });
});

it("lists what is active or begins soon", () => {
  const listed = [shower({ code: "A", active: true }), shower({ code: "B" }), shower({ code: "C", begin: 90 * DAY })];
  expect(soon(listed, 0).map((s) => s.code)).toEqual(["A", "B"]);
});

describe("the way of the radiant", () => {
  it("is drawn only above the horizon, in one part or two", () => {
    expect(visibleParts(sky({}).path).map((p) => p.length)).toEqual([3]);
    const two: RadiantSky["path"] = [[0, 0, 5], [1, 0, 3], [2, 0, -1], [3, 0, 2], [4, 0, 9]]; // prettier-ignore
    expect(visibleParts(two).map((p) => p.length)).toEqual([2, 2]);
    expect(visibleParts([[0, 0, -5]])).toEqual([]);
  });

  it("has a point for now, but not for another day", () => {
    expect(at(sky({}).path, 1300)![2]).toBe(60);
    expect(at(sky({}).path, 9999)).toBeNull();
  });
});

it("sorts the daily rhythm by the clock on the wall", () => {
  const noon = new Date(2026, 4, 5, 12).getTime() / 1000;
  const points = byClock([[noon, 1], [noon + 43200, 2], [noon + 64800, 3]]); // prettier-ignore
  expect(points).toEqual([[0, 2], [6, 3], [12, 1]]); // prettier-ignore
});
