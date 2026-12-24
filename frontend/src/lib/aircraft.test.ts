import { expect, test } from "vitest";
import {
  compareAircraft, formatAltitude, formatClimb, formatDistance, formatSeen, formatSpeed,
  formatTrack, nameOf, orderRows, speedKind,
} from "./aircraft"; // prettier-ignore
import type { Aircraft } from "./protocol";

const make = (icao: string, more: Partial<Aircraft> = {}): Aircraft => ({
  icao,
  callsign: null,
  latitude: null,
  longitude: null,
  on_ground: false,
  altitude_ft: null,
  speed_kt: null,
  speed_type: null,
  track_deg: null,
  track_type: null,
  vertical_rate_fpm: null,
  signal_db: -20,
  messages: 1,
  seen_s: 0,
  position_s: null,
  stale: false,
  distance_km: null,
  bearing_deg: null,
  trail: [],
  ...more,
});

test("aircraft are sorted by distance, then by callsign or address", () => {
  const list = [
    make("F00003"),
    make("F00002", { callsign: "ZED1" }),
    make("F00004", { distance_km: 80 }),
    make("F00001", { callsign: "ABC1" }),
    make("F00005", { distance_km: 9 }),
    make("F00006", { callsign: "ABC1" }),
  ];
  const sorted = [...list].sort(compareAircraft).map((a) => a.icao);
  expect(sorted).toEqual(["F00005", "F00004", "F00001", "F00006", "F00003", "F00002"]);
  expect([...list].reverse().sort(compareAircraft).map((a) => a.icao)).toEqual(sorted);
});

test("rows stay in place while someone points at them", () => {
  const near = make("A", { distance_km: 5 });
  const far = make("B", { distance_km: 50 });
  const first = orderRows([], [far, near], false);
  expect(first).toEqual(["A", "B"]);
  const swapped = [make("A", { distance_km: 60 }), far];
  expect(orderRows(first, swapped, true)).toEqual(["A", "B"]);
  // New ones go below, and those that have gone disappear.
  expect(orderRows(first, [...swapped, make("C", { distance_km: 1 })], true)).toEqual(["A", "B", "C"]);
  expect(orderRows(first, [far], true)).toEqual(["B"]);
  expect(orderRows(first, swapped, false)).toEqual(["B", "A"]);
});

test("values are written as pilots do, and unknown ones as a dash", () => {
  const none = make("F00001");
  expect(nameOf(none)).toBe("F00001");
  expect(nameOf(make("F00001", { callsign: "TEST1" }))).toBe("TEST1");
  expect([formatAltitude(none), formatSpeed(none), formatTrack(null)]).toEqual(["–", "–", "–"]);
  expect([formatClimb(null), formatDistance(null)]).toEqual(["–", "–"]);
  expect(formatAltitude(make("A", { altitude_ft: 0 }))).toBe("0");
  expect(formatAltitude(make("A", { on_ground: true }))).toBe("ground");
  expect(formatSpeed(make("A", { speed_kt: 159.2 }))).toBe("159");
  expect([formatTrack(6.6), formatTrack(182.88), formatTrack(359.7)]).toEqual(["007°", "183°", "000°"]);
  expect([formatClimb(0), formatClimb(1280), formatClimb(-832)]).toEqual(["0", "↑ 1280", "↓ 832"]);
  expect([formatDistance(0), formatDistance(9.94), formatDistance(9.96), formatDistance(123.4)]).toEqual([
    "0.0", "9.9", "10", "123",
  ]); // prettier-ignore
  expect(formatSeen(3.9)).toBe("3 s");
  expect(speedKind(make("A", { speed_type: "indicated" }))).toBe("Indicated airspeed");
});
