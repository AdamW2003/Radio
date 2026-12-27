import { expect, test } from "vitest";
import { formatLeg, dipoleLeg } from "./antenna";
import {
  ALTITUDE_BANDS, altitudeColor, compareBalloons, doingOf, formatClimb, formatMeters, foundNothing,
  inferredOf, labelOf, landingLabel, landingTime, orderBalloons, receivedOf, shapeOf, trailPieces,
} from "./balloons"; // prettier-ignore
import { makeBalloon as make, makeLanding, makeState } from "./balloons.fixture";
import { NO_ALTITUDE_COLOR } from "./trail";

const value = (details: [string, string, string?][], name: string) =>
  details.find(([n]) => n === name)?.[1];

test("balloons are sorted by distance, then by serial number, and stay while pointed at", () => {
  const far = make("D", { distance_km: 80 });
  const list = [make("C"), make("A"), far, make("B", { distance_km: 9 })];
  expect([...list].sort(compareBalloons).map((b) => b.serial)).toEqual(["B", "D", "A", "C"]);
  const moved = [make("B", { distance_km: 90 }), far, make("E", { distance_km: 1 })];
  expect(orderBalloons(["B", "D", "A"], moved, true)).toEqual(["B", "D", "E"]);
  expect(orderBalloons(["B", "D", "A"], moved, false)).toEqual(["E", "D", "B"]);
});

test("what was not received is a dash, never 0", () => {
  const none = make("X0000009");
  const received = receivedOf(none);
  for (const name of ["Set to", "GPS time", "Latitude", "Longitude", "Altitude", "Vertical", "Speed",
    "Direction", "Satellites", "Battery", "Temperature", "Humidity", "Pressure", "Switches off",
    "Instruments"]) {
    expect(value(received, name), name).toBe("–");
  } // prettier-ignore
  for (const [name, text] of inferredOf(none)) expect(text, name).toBe("–");
  expect([formatMeters(null), formatClimb(null), labelOf(none)]).toEqual(["–", "–", ""]);
});

test("a real 0 is not a dash", () => {
  const zero = make("A", {
    latitude: 0, longitude: 0, altitude_m: 0, climb_ms: 0, temperature_c: 0, humidity: 0,
    satellites: 0, kill_countdown_s: 0,
  }); // prettier-ignore
  const received = receivedOf(zero);
  expect(value(received, "Latitude")).toBe("0.00000°");
  expect(value(received, "Altitude")).toBe("0 m");
  expect(value(received, "Vertical")).toBe("0.0 m/s");
  expect(value(received, "Temperature")).toBe("0.0 °C");
  expect(value(received, "Humidity")).toBe("0 %");
  expect(value(received, "Satellites")).toBe("0");
  expect(value(received, "Switches off")).not.toBe("–");
  expect(formatClimb(-0.04)).toBe("0.0");
});

test("an estimated pressure is inferred, a measured one is received", () => {
  const estimated = make("A", { estimated_pressure_hpa: 11.84 });
  expect(value(receivedOf(estimated), "Pressure")).toBe("–");
  expect(value(inferredOf(estimated), "Pressure")).toBe("about 11.8 hPa");
  const measured = make("A", { pressure_hpa: 584.11, estimated_pressure_hpa: 580 });
  expect(value(receivedOf(measured), "Pressure")).toBe("584.1 hPa");
  expect(value(inferredOf(measured), "Pressure")).toBeUndefined();
});

test("the landing is inferred, with how sure it is", () => {
  const b = make("A", { landing: makeLanding({ distance_km: 45.2, bearing_deg: 123, burst_m: 30_400, wind_known: 0.4 }) });
  const names = inferredOf(b);
  expect(value(names, "Landing")).toBe("51.200°, 3.400°");
  expect(value(names, "Within")).toBe("4.8 km of that");
  expect(value(names, "Lands in")).toBe("25 min (20 to 33)");
  expect(value(names, "From you")).toBe("45 km, 123° SE");
  expect(value(names, "Bursts at")).toBe("perhaps 30 km");
  expect(value(names, "Winds")).toBe("40% measured");
  expect(receivedOf(b).some(([n]) => n.startsWith("Land"))).toBe(false);
  // After the burst, and without a location.
  const falling = inferredOf(make("A", { landing: makeLanding() }));
  expect(value(falling, "Bursts at")).toBeUndefined();
  expect(value(falling, "From you")).toBeUndefined();
  // Silent for longer than it takes to land.
  const past = makeLanding({ in_s: -700, between_s: [-900, -300] });
  expect(landingTime(past)).toBe("perhaps 11 min ago");
  expect(landingLabel(past)).toBe("Landed here? ±4.8 km");
  expect(landingLabel(makeLanding())).toBe("Landing ±4.8 km");
  // On the ground its position is the landing place.
  const down = inferredOf(make("A", { flight: "landed" }));
  expect(value(down, "Flight")).toBe("landed");
  expect(value(down, "Landing")).toBeUndefined();
});

test("time is named after the clock it is from", () => {
  const time = "2026-01-02T03:04:05";
  expect(value(receivedOf(make("A", { time, time_scale: "GPS" })), "GPS time")).toBe("03:04:05");
  expect(value(receivedOf(make("A", { time, time_scale: "UTC" })), "Time (UTC)")).toBe("03:04:05");
});

test("rising and falling differ in shape and in the label", () => {
  const at = (flight: "ascending" | "burst" | "descending" | "level" | null) =>
    make("A", { flight, altitude_m: 12_345 });
  expect((["ascending", "burst", "descending", "level", null] as const).map((f) => shapeOf(at(f)))).toEqual([
    "balloon", "parachute", "parachute", "unknown", "unknown",
  ]); // prettier-ignore
  expect(labelOf(at("ascending"))).toBe("12.3 km ↑");
  expect(labelOf(at("burst"))).toBe("12.3 km ↓");
  expect(labelOf(at("level"))).toBe("12.3 km");
  expect([formatClimb(5.04), formatClimb(-49.8)]).toEqual(["↑ 5.0", "↓ 49.8"]);
});

test("colors cover 0 to 40 km, and the trail changes color where the altitude does", () => {
  const colors = [-20, 0, 6_000, 15_000, 25_000, 39_000].map((altitude_m) =>
    altitudeColor(make("A", { altitude_m })),
  );
  expect(new Set(colors).size).toBe(ALTITUDE_BANDS.length);
  expect(altitudeColor(make("A"))).toBe(NO_ALTITUDE_COLOR);

  const flight = make("A", {
    latitude: 51.3, longitude: 2.3, altitude_m: 5_500,
    trail: [[51, 2, 4_000], [51.1, 2.1, 4_900], [51.2, 2.2, 5_200]],
  }); // prettier-ignore
  const pieces = trailPieces(flight);
  expect(pieces.map((p) => p.color)).toEqual([ALTITUDE_BANDS[0]!.color, ALTITUDE_BANDS[1]!.color]);
  expect(pieces[1]!.points[0]).toEqual(pieces[0]!.points.at(-1)); // no gap
  expect(pieces[1]!.points.at(-1)).toEqual([51.3, 2.3]);
  expect(trailPieces(make("A"))).toEqual([]);
});

test("says what the radio is doing", () => {
  const text = (...args: Parameters<typeof makeState>) => {
    const { word, text } = doingOf(makeState(...args));
    return `${word} ${text}`;
  };
  const sweep = { phase: "searching", part: 2, parts: 3 } as const;
  expect(text(sweep)).toBe("Searching part 2 of 3, 402.10 to 404.10 MHz.");
  expect(text({ ...sweep, sweeps: 1 })).toContain("No balloon found in 1 sweep so far.");
  const heard = [make("A", { freq: 403.31e6 }), make("B")];
  expect(text({}, { balloons: heard })).toBe("Receiving 2 balloons on 402.700 and 403.310 MHz.");
  // Stale, or heard in another part of the band during the sweep.
  const gone = [make("A", { stale: true }), make("B", { freq: 405.5e6 })];
  expect(text({ patience_s: 120 }, { balloons: gone, messages: 9 })).toMatch(
    /^Listening from 402\.10 to 404\.10 MHz\. Nothing heard at the moment\. Searching again in /,
  );
  expect(text({ phase: "manual", freq: 403e6 })).toBe("Listening around 403.000 MHz. Nothing heard yet.");
  expect(text({}, { signals: [{ freq: 403.1e6, snr_db: 5 }] })).toBe(
    "Listening to a signal that can't be read, on 403.100 MHz.",
  );
  const signals = [403.1e6, 402.5e6].map((freq) => ({ freq, snr_db: 5 }));
  expect(text({}, { signals })).toBe("Listening to 2 signals that can't be read, on 402.500 and 403.100 MHz.");
});

test("explains an empty list only once there was a chance to find something", () => {
  const search = (phase: "searching" | "manual" | "staying", sweeps = 0) => makeState({ phase, sweeps }).search;
  expect(foundNothing(search("searching"), true)).toBe(false);
  expect(foundNothing(search("searching", 1), true)).toBe(true);
  expect(foundNothing(search("manual"), true)).toBe(true);
  expect(foundNothing(search("manual"), false)).toBe(false);
});

test("the antenna for balloons is given with its millimeters", () => {
  expect(formatLeg(dipoleLeg(403e6), true)).toBe("17.7 cm");
  expect(formatLeg(dipoleLeg(162e6))).toBe("44 cm"); // the others as before
});
