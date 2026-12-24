import { expect, test } from "vitest";
import type { Ship } from "./protocol";
import {
  awaitsName, compareShips, detailsOf, directionOf, formatAge, formatDraught, formatKnots, formatSize,
  isMoving, labelOf, nameOf, orderShips, otherTypes, SHAPES, shapeOf, shortTypeOf, typeOf,
} from "./ships"; // prettier-ignore

function ship(mmsi: string, more: Partial<Ship> = {}): Ship {
  return {
    mmsi, kind: "ship", station: "A", name: null, callsign: null, imo: null, ship_type: null,
    length_m: null, beam_m: null, draught_m: null, destination: null, eta: null, virtual: null,
    off_position: null, latitude: null, longitude: null, speed_kn: null, course: null, heading: null,
    turning: null, status: null, altitude_m: null, signal_db: -30, messages: 1, seen_s: 0,
    position_s: null, stale: false, distance_km: null, bearing_deg: null, trail: [], ...more,
  }; // prettier-ignore
}

test("a ship goes by its number until its name is known", () => {
  const s = ship("900000001");
  expect(nameOf(s)).toBe("900000001");
  expect(awaitsName(s)).toBe(true);
  expect(labelOf(s)).toBe("name not known yet");
  expect(nameOf({ ...s, name: "TEST" })).toBe("TEST");
  expect(awaitsName({ ...s, name: "TEST" })).toBe(false);
  // These never send one.
  for (const kind of ["base", "sar", "beacon"] as const) expect(awaitsName({ ...s, kind })).toBe(false);
});

test("order: nearest first, unknown distances last, then by name, then by number", () => {
  const near = ship("5", { distance_km: 1 });
  const far = ship("4", { distance_km: 30, name: "AAA" });
  const named = ship("9", { name: "ZZZ" });
  const other = ship("8", { name: "BBB" });
  const nameless = ship("1");
  const list = [nameless, named, far, other, near];
  expect([...list].sort(compareShips).map((s) => s.mmsi)).toEqual(["5", "4", "8", "9", "1"]);
  // Without a location: by name.
  const all = list.map((s) => ({ ...s, distance_km: null }));
  expect(orderShips([], all, false)).toEqual(["4", "8", "9", "1", "5"]);
  // Two with the same name are always in the same order.
  const twins = [ship("7", { name: "X" }), ship("3", { name: "X" })];
  expect(orderShips([], twins, false)).toEqual(["3", "7"]);
});

test("rows stay while someone points at one; new ones come below", () => {
  const list = [ship("1", { distance_km: 9 }), ship("2", { distance_km: 5 }), ship("3", { distance_km: 1 })];
  expect(orderShips(["1", "4", "2"], list, true)).toEqual(["1", "2", "3"]);
  expect(orderShips(["1", "4", "2"], list, false)).toEqual(["3", "2", "1"]);
  // A name that arrives meanwhile doesn't move the row either.
  const named = [ship("1"), ship("2", { name: "AAA" })];
  expect(orderShips(["1", "2"], named, true)).toEqual(["1", "2"]);
  expect(orderShips(["1", "2"], named, false)).toEqual(["2", "1"]);
});

test("whether it moves", () => {
  expect(isMoving(ship("1"))).toBeNull();
  expect(isMoving(ship("1", { speed_kn: 0 }))).toBe(false);
  expect(isMoving(ship("1", { speed_kn: 0.4 }))).toBe(false);
  expect(isMoving(ship("1", { speed_kn: 0.5 }))).toBe(true);
  // At anchor it swings; faster than 3 knots it has left.
  expect(isMoving(ship("1", { speed_kn: 1.2, status: "at anchor" }))).toBe(false);
  expect(isMoving(ship("1", { speed_kn: 9, status: "moored" }))).toBe(true);
  expect(isMoving(ship("1", { status: "moored" }))).toBe(false);
});

test("symbols: by kind, and by heading before course", () => {
  const moving = ship("1", { speed_kn: 9, course: 90, heading: 80 });
  expect([shapeOf(moving), directionOf(moving)]).toEqual(["ship", 80]);
  expect(directionOf({ ...moving, heading: null })).toBe(90);
  expect(directionOf({ ...moving, heading: 0 })).toBe(0);
  const lost = { ...moving, heading: null, course: null };
  expect([shapeOf(lost), directionOf(lost)]).toEqual(["undirected", null]);
  const still = { ...moving, speed_kn: 0 };
  expect([shapeOf(still), directionOf(still)]).toEqual(["still", null]);
  expect(shapeOf(ship("1"))).toBe("undirected");
  expect(shapeOf(ship("1", { kind: "aid", virtual: true }))).toBe("virtual");
  expect(shapeOf(ship("1", { kind: "aid", virtual: false }))).toBe("aid");
  for (const kind of ["base", "sar", "beacon"] as const) {
    const s = ship("1", { kind, speed_kn: 90, course: 10 });
    expect([shapeOf(s), directionOf(s)]).toEqual([kind, null]);
  }
  expect(new Set(SHAPES.map(([shape]) => shape)).size).toBe(8);
});

test("types", () => {
  expect(typeOf(ship("1"))).toBe("type not known yet");
  expect(shortTypeOf(ship("1"))).toBe("–");
  expect(shortTypeOf(ship("1", { ship_type: "tanker" }))).toBe("tanker");
  expect(shortTypeOf(ship("1", { kind: "base" }))).toBe("base station");
  expect(typeOf(ship("1", { kind: "aid", virtual: true, ship_type: "safe water" }))).toBe("virtual safe water");
});

test("numbers, and the values that stand for more", () => {
  const speed = (speed_kn: number | null, kind: Ship["kind"] = "ship") => formatKnots(ship("1", { speed_kn, kind }));
  expect([speed(null), speed(0), speed(12.34), speed(102.2)]).toEqual(["–", "0.0", "12.3", "102+"]);
  expect([speed(95, "sar"), speed(1022, "sar")]).toEqual(["95", "1022+"]);
  expect([formatAge(0), formatAge(59.9), formatAge(60), formatAge(185), formatAge(3700)]).toEqual([
    "0 s", "59 s", "1 min", "3 min", "1 h",
  ]); // prettier-ignore
  const size = (length_m: number | null, beam_m: number | null) => formatSize(ship("1", { length_m, beam_m }));
  expect([size(120, 20), size(null, null), size(0, 0), size(0, 20), size(120, 0)]).toEqual([
    "120 × 20 m", "–", "–", "20 m wide", "120 m long",
  ]); // prettier-ignore
  expect([formatDraught(null), formatDraught(5.4), formatDraught(25.5)]).toEqual(["–", "5.4 m", "25.5 m or more"]);
});

test("details say what isn't known, but only what could be", () => {
  const a = new Map(detailsOf(ship("900000001")));
  expect(a.get("Destination")).toBe("–");
  expect(a.get("Position")).toBe("not sent");
  expect(a.has("IMO number")).toBe(false);
  const b = new Map(detailsOf(ship("900000001", { station: "B", position_s: 70 })));
  expect(b.has("Destination")).toBe(false); // class B doesn't send it
  expect(b.get("Position")).toBe("1 min ago");
  const buoy = new Map(detailsOf(ship("999000001", { kind: "aid", off_position: true })));
  expect(buoy.get("Place")).toBe("has drifted away");
  expect(buoy.has("Draught")).toBe(false);
});

test("messages that aren't read are counted", () => {
  expect(otherTypes({ "1": 5, "5": 2 })).toBeNull();
  expect(otherTypes({ "1": 5, "8": 2, "20": 1 })).toBe("2 of type 8, 1 of type 20");
});
