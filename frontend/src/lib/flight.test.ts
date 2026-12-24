import { readFileSync } from "node:fs";
import { describe, expect, test } from "vitest";
import {
  alertsOf, altitudeColor, formatLevel, inferredOf, overviewOf, receivedOf, trailPieces,
} from "./aircraft"; // prettier-ignore
import { makeAircraft as make } from "./aircraft.fixture";
import { around, lastCityRank, placeLabels, readAviation, type AviationFile } from "./aviation";
import { ADDRESS_BLOCKS } from "./countries";
import {
  aheadOf, airlineOf, airportOf, alertOf, closestApproach, elevationOf, phaseOf, turnOf, untilSelected,
} from "./flight"; // prettier-ignore
import { bearingDeg, destination, distanceKm, type Position } from "./geo";
import type { Aircraft } from "./protocol";
import { countryOf, isUsMilitary, usRegistration } from "./registration";

const text = readFileSync(new URL("../assets/aviation.json", import.meta.url), "utf8");
const aviation = readAviation(JSON.parse(text) as AviationFile);
const GREENWICH: Position = [51.4779, 0];
const airport = (code: string) => aviation.airports.find((a) => a.code === code)!;

const flying = (position: Position, track: number, more: Partial<Aircraft> = {}): Aircraft =>
  make("400001", {
    latitude: position[0],
    longitude: position[1],
    altitude_ft: 30_000,
    speed_kt: 360,
    speed_type: "ground",
    track_deg: track,
    track_type: "track",
    vertical_rate_fpm: 0,
    ...more,
  });

test("the bundled data is small enough and has what it should", () => {
  expect(text.length).toBeLessThan(1_000_000);
  const heathrow = airport("EGLL");
  expect([heathrow.iata, heathrow.large, heathrow.elevation_ft]).toEqual(["LHR", true, 83]);
  expect(heathrow.runways.flat().map((e) => e.name).sort()).toEqual(["09L", "09R", "27L", "27R"]);
  // Runways point where their names say, and are as long as runways are.
  for (const [a, b] of heathrow.runways) {
    expect(Math.abs(bearingDeg(a.position, b.position) - 90)).toBeLessThan(2);
    expect(distanceKm(a.position, b.position)).toBeGreaterThan(3.3);
    expect(distanceKm(a.position, b.position)).toBeLessThan(4.2);
  }
  expect(aviation.cities.some((c) => c.name === "London" && c.rank < 2)).toBe(true);
  expect(aviation.lakes.length).toBeGreaterThan(500);
  expect(aviation.airlines.get("BAW")).toBe("British Airways");
});

describe("registration", () => {
  test("countries come from the address", () => {
    expect(["4840D6", "3C6444", "4CA123", "A00001", "F00001", "000001"].map(countryOf)).toEqual([
      "Netherlands", "Germany", "Ireland", "United States", null, null,
    ]); // prettier-ignore
    expect(countryOf("~4840D6")).toBeNull(); // made up by the sender
  });

  test("address blocks are in order and don't overlap", () => {
    let end = -1;
    for (const [first, last, country] of ADDRESS_BLOCKS) {
      expect(first, country).toBeGreaterThan(end);
      expect(last, country).toBeGreaterThan(first);
      end = last;
    }
  });

  test("registrations in the United States follow from the address", () => {
    expect(["A00001", "A00002", "A00003", "A061D9", "ADF7C7"].map(usRegistration)).toEqual([
      "N1", "N1A", "N1AA", "N12345", "N99999",
    ]); // prettier-ignore
    expect(["A00000", "ADF7C8", "4840D6", "~A00001"].map(usRegistration)).toEqual([null, null, null, null]);
    expect([isUsMilitary("ADF7C8"), isUsMilitary("AE1234"), isUsMilitary("ADF7C7")]).toEqual([true, true, false]);
    // All different, and all possible ones.
    const all = new Set<string>();
    for (let n = 0xa00001; n <= 0xadf7c7; n++) all.add(usRegistration(n.toString(16).toUpperCase())!);
    expect(all.size).toBe(915_399);
    expect([...all].every((r) => /^N[1-9]\d{0,4}$|^N[1-9]\d{0,3}[A-HJ-NP-Z]$|^N[1-9]\d{0,2}[A-HJ-NP-Z]{2}$/.test(r))).toBe(true);
  });
});

test("airlines come from callsigns with three letters and a number", () => {
  const of = (callsign: string | null) => airlineOf(callsign, aviation.airlines);
  expect([of("KLM1023"), of("BAW12P")]).toEqual(["KLM", "British Airways"]);
  expect([of("GBAWX"), of("BAW"), of("N123AB"), of("QQQ1"), of("BAW 1"), of(null)]).toEqual(Array(6).fill(null));
});

test("what it is doing", () => {
  expect(phaseOf(flying(GREENWICH, 0, { vertical_rate_fpm: 1200 }))).toBe("climbing");
  expect(phaseOf(flying(GREENWICH, 0, { vertical_rate_fpm: -1200 }))).toBe("descending");
  expect(phaseOf(flying(GREENWICH, 0, { vertical_rate_fpm: -64 }))).toBe("level");
  expect(phaseOf(make("1"))).toBeNull();
  const ground = (speed_kt: number | null) => phaseOf(make("1", { on_ground: true, speed_kt }));
  expect([ground(0), ground(15), ground(120), ground(null)]).toEqual(["standing", "taxiing", "runway", null]);
});

describe("turning", () => {
  /** Where it has been after flying a circle with so many degrees at each step. */
  const trail = (step: number, count: number): Aircraft["trail"] => {
    let p: Position = GREENWICH;
    return Array.from({ length: count }, (_, i) => {
      p = destination(p, i * step, 0.8);
      return [p[0], p[1], 5000];
    });
  };
  test("is seen in the trail", () => {
    const of = (step: number, count: number) => turnOf(flying(GREENWICH, 0, { trail: trail(step, count) }));
    expect([of(0, 20), of(2, 20), of(12, 8), of(-12, 8), of(12, 40), of(12, 3)]).toEqual([
      null, null, "right", "left", "circling", null,
    ]); // prettier-ignore
  });
  test("isn't seen in one that hardly moves", () => {
    const jitter = Array.from({ length: 30 }, (_, i): [number, number, number] => [51 + (i % 2) * 1e-4, (i % 3) * 1e-4, 0]);
    expect(turnOf(flying(GREENWICH, 0, { trail: jitter }))).toBeNull();
  });
});

describe("closest approach", () => {
  test("of one that passes by", () => {
    // 100 km to the west and 10 km north, flying east at 360 kt = 11.1 km a minute.
    const west = destination(destination(GREENWICH, 0, 10), 270, 100);
    const next = closestApproach(flying(west, 90), GREENWICH)!;
    // Not 10 km: this far north, a straight way that starts to the east bends to the south.
    expect(next.km).toBeCloseTo(8, 0);
    expect(next.seconds / 60).toBeCloseTo(100 / 11.11, 0);
    expect(Math.min(next.bearing, 360 - next.bearing)).toBeLessThan(3);
    expect(next.elevation).toBeCloseTo((Math.atan2(9.14, next.km) * 180) / Math.PI, 0);
    // It is the closest of all points on its way.
    for (const s of [-60, 60]) {
      expect(distanceKm(GREENWICH, aheadOf(flying(west, 90), next.seconds + s)!)).toBeGreaterThan(next.km);
    }
  });
  test("isn't given when it can't be known", () => {
    const west = destination(GREENWICH, 270, 100);
    expect(closestApproach(flying(west, 270), GREENWICH)).toBeNull(); // moving away
    expect(closestApproach(flying(west, 90, { speed_type: "true", track_type: "heading" }), GREENWICH)).toBeNull();
    expect(closestApproach(flying(west, 90, { on_ground: true }), GREENWICH)).toBeNull();
    expect(closestApproach(flying(destination(GREENWICH, 270, 700), 90), GREENWICH)).toBeNull(); // too long ahead
    expect(closestApproach(make("1"), GREENWICH)).toBeNull();
  });
  test("the Earth is round", () => {
    expect(elevationOf(10, 32_808)).toBeCloseTo(45, 0);
    expect(elevationOf(0, 30_000)).toBe(90);
    expect(elevationOf(450, 36_000)).toBeLessThan(0);
  });
});

test("time to the altitude that is set", () => {
  const climb = { altitude_ft: 10_000, vertical_rate_fpm: 2000, selected_altitude_ft: 16_000 };
  expect(untilSelected(flying(GREENWICH, 0, climb))).toBe(180);
  expect(untilSelected(flying(GREENWICH, 0, { ...climb, vertical_rate_fpm: -2000 }))).toBeNull(); // away from it
  expect(untilSelected(flying(GREENWICH, 0, { ...climb, altitude_ft: 15_900 }))).toBeNull(); // there
});

describe("airports", () => {
  const guess = (a: Aircraft) => {
    const g = airportOf(a, aviation.airports);
    return g && [g.what, g.airport.code, g.runway];
  };
  const heathrow = airport("EGLL");
  const end = (name: string) => heathrow.runways.flat().find((e) => e.name === name)!.position;
  const final = (name: string, km: number, more: Partial<Aircraft> = {}) =>
    flying(destination(end(name), 90, km), 270, {
      altitude_ft: 83 + 172 * km,
      vertical_rate_fpm: -700,
      speed_kt: 140,
      ...more,
    });

  test("landing, on the right one of two parallel runways", () => {
    expect(guess(final("27L", 10))).toEqual(["landing", "EGLL", "27L"]);
    expect(guess(final("27R", 10))).toEqual(["landing", "EGLL", "27R"]);
  });
  test("but not if it is too high, across, or level above it", () => {
    expect(guess(final("27L", 10, { altitude_ft: 5500 }))?.[0]).not.toBe("landing");
    expect(guess(final("27L", 10, { track_deg: 180 }))?.[0]).not.toBe("landing");
    expect(guess(final("27L", 10, { altitude_ft: 36_000, vertical_rate_fpm: 0 }))).toBeNull();
  });
  test("no other airport is guessed when it is low beside one", () => {
    // Between the runways, where it would otherwise seem to go on to the next airfield to the west.
    const between = destination([51.471, -0.4], 90, 1);
    const low = { altitude_ft: 1725, vertical_rate_fpm: -448, speed_kt: 145 };
    expect(guess(flying(between, 285, low))).toBeNull();
    // Nor one so far away that it would be much too low already.
    const [lat, lon] = airport("BIKF").position;
    const far = destination([lat, lon], 250, 50);
    expect(guess(flying(far, bearingDeg(far, [lat, lon]), { ...low, altitude_ft: 2000 }))).toBeNull();
  });
  test("taken off from, if it was low there", () => {
    const [lat, lon] = heathrow.position;
    const away = destination(heathrow.position, 270, 15);
    const climb = { altitude_ft: 6000, vertical_rate_fpm: 2500 };
    expect(guess(flying(away, 270, { ...climb, trail: [[lat, lon, 900]] }))).toEqual(["from", "EGLL", null]);
    expect(guess(flying(away, 270, { ...climb, trail: [[lat, lon, 5000]] }))).toBeNull();
    expect(guess(flying(away, 270, climb))).toBeNull();
  });
  test("standing at, and nothing where there is none", () => {
    expect(guess(flying(end("27L"), 0, { on_ground: true }))).toEqual(["at", "EGLL", null]);
    expect(guess(flying([48, -30], 90, { altitude_ft: 3000, vertical_rate_fpm: -900 }))).toBeNull();
    expect(guess(make("1"))).toBeNull();
  });
  test("going down towards the only one ahead", () => {
    // Keflavik from the west: nothing else is near.
    const keflavik = airport("BIKF").position;
    const from = destination(keflavik, 250, 45);
    const down = { altitude_ft: 8000, vertical_rate_fpm: -1500 };
    expect(guess(flying(from, bearingDeg(from, keflavik), down))).toEqual(["towards", "BIKF", null]);
    expect(guess(flying(from, 250, down))).toBeNull();
  });
});

test("emergencies come from the status or the squawk", () => {
  const of = (more: Partial<Aircraft>) => alertOf(make("1", more));
  expect(of({ emergency: "fuel", squawk: "7700" })).toBe("Low on fuel");
  expect([of({ squawk: "7500" }), of({ squawk: "7600" }), of({ squawk: "7700", emergency: "none" })]).toEqual([
    "Unlawful interference", "Radio failure", "Emergency",
  ]); // prettier-ignore
  expect([of({}), of({ squawk: "7000", emergency: "none" })]).toEqual([null, null]);
  expect(alertsOf([make("1"), make("2", { squawk: "7700" })]).map((a) => a.aircraft.icao)).toEqual(["2"]);
});

describe("in words", () => {
  const a = flying(destination(GREENWICH, 270, 50), 90, {
    icao: "4840D6",
    callsign: "KLM1023",
    category: "A3",
    altitude_ft: 24_000,
    vertical_rate_fpm: -1280,
    gnss_minus_baro_ft: 500,
    selected_altitude_ft: 16_992,
    selected_by: "pilot",
    modes: ["autopilot"],
    squawk: "1000",
    distance_km: 50,
    bearing_deg: 270,
    accuracy_m: 30,
  });
  const names = (list: [string, string, string?][]) => Object.fromEntries(list.map(([n, v]) => [n, v]));

  test("what is received and what is inferred are kept apart", () => {
    const received = names(receivedOf(a));
    expect(received).toMatchObject({
      Kind: "Large aircraft, 34 to 136 t",
      Altitude: "24000 ft (7.3 km)",
      "Set altitude": "17000 ft, by the pilot",
      "Switched on": "autopilot",
      Squawk: "1000",
    });
    expect(received.Position).toMatch(/ ± 30 m$/);
    const list = inferredOf(a, GREENWICH, aviation);
    expect(names(list)).toMatchObject({
      Doing: "Descending",
      Airline: "KLM",
      Registered: "Netherlands",
      "Levels off": "in 5 min",
      Look: "W (270°), 8° above the horizon",
      "GPS height": "24500 ft (7.5 km)",
    });
    expect(names(list).Closest).toMatch(/km in \d+ min/);
    expect(list.every(([, , how]) => how)).toBe(true); // always says from what
    for (const name of ["Airline", "Registered", "Closest", "Look"]) expect(received).not.toHaveProperty(name);
  });

  test("what isn't known is left out", () => {
    const unknown = make("F00001");
    expect(names(receivedOf(unknown))).toEqual({ Address: "F00001", Signal: "-20 dBFS, 1 messages" });
    expect(inferredOf(unknown, null, null)).toEqual([]);
  });

  test("the overview", () => {
    const reach = Array.from({ length: 36 }, (_, i) => (i === 9 ? 210 : null));
    const overview = names(overviewOf([a, make("1"), flying(GREENWICH, 0)], reach, aviation));
    expect(overview).toMatchObject({
      Traffic: "1 level, 1 descending",
      Highest: "400001, 30000 ft (9.1 km)",
      Range: "up to 210 km, in the E",
      Airlines: "KLM",
    });
    expect(overviewOf([], null, null)).toEqual([]);
  });

  test("levels and colors", () => {
    expect(formatLevel(a)).toBe("240 ↓");
    expect(formatLevel(flying(GREENWICH, 0, { altitude_ft: 900 }))).toBe("009");
    expect([formatLevel(make("1")), formatLevel(make("1", { on_ground: true }))]).toEqual(["", "ground"]);
    const colors = [0, 10_000, 20_000, 30_000, 40_000].map((altitude_ft) => altitudeColor(make("1", { altitude_ft })));
    expect(new Set([...colors, altitudeColor(make("1"))]).size).toBe(6);
  });

  test("the trail changes color without gaps", () => {
    const pieces = trailPieces({ ...a, trail: [[51, 0, 26_000], [51, 0.1, 25_500], [51, 0.2, 24_500]] }); // prettier-ignore
    expect(pieces.map((p) => p.points.length)).toEqual([2, 3]);
    expect(pieces[1]!.points[0]).toEqual(pieces[0]!.points.at(-1));
    expect(trailPieces(make("1"))).toEqual([]);
  });
});

test("the closer one looks, the more places there are, and labels don't overlap", () => {
  const near = around(aviation.airports, GREENWICH, 100);
  expect(near.some((a) => a.code === "EGLL")).toBe(true);
  expect(near.every((a) => Math.hypot(...a.at) < 100)).toBe(true);
  expect([0.1, 0.5, 1, 20].map(lastCityRank)).toEqual([1, 2, 4, 8]);
  const label = (text: string, x: number, y: number) => ({ text, x, y });
  expect(placeLabels([label("London", 0, 0), label("LCY", 10, 5), label("LGW", 0, 30)])).toEqual([true, false, true]);
});
