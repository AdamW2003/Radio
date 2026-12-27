import { expect, test } from "vitest";
import type { Sensor, SensorReading } from "./protocol";
import {
  alarmsOf, compareSensors, describeListening, detailsOf, directionOf, formatAge, formatBattery, formatInterval,
  formatListened, formatReading, formatValue, identityOf, isShown, nameOf, orderSensors, parsePressure, rangeOf,
  readingsOf, warningsOf, type Sort,
} from "./sensors"; // prettier-ignore

const PSI = 14.503773773;
const reading = (name: string, value: number, unit: string): SensorReading => ({
  name, label: name[0]!.toUpperCase() + name.slice(1), value, unit, seen_s: 0, points: 1,
}); // prettier-ignore

function sensor(key: string, more: Partial<Sensor> = {}): Sensor {
  return {
    key, model: "Nexus-TH", id: "90", channel: "1", type: "weather", name: "", mine: false, warn_battery: true,
    min_pressure_bar: null, warnings: [], readings: [], flags: [], others: {}, battery: null, battery_low: null,
    checked: null, freq: null, signal_db: -20, snr_db: null, transmissions: 1, interval_s: null, seen_s: 0,
    stale: false, ...more,
  }; // prettier-ignore
}
const sorted = (list: Sensor[], sort: Sort) => [...list].sort((a, b) => compareSensors(a, b, sort)).map((s) => s.key);

test("names", () => {
  expect(nameOf(sensor("a"))).toBe("Nexus-TH");
  expect(nameOf(sensor("a", { name: "Garden" }))).toBe("Garden");
  expect(identityOf(sensor("a"))).toBe("Nexus-TH, ID 90, channel 1");
  expect(identityOf(sensor("a", { id: null, channel: null }))).toBe("Nexus-TH");
});

test("filter by type, by being mine, and by every word", () => {
  const s = sensor("a", { name: "Garden", mine: true });
  expect(isShown(s, { show: "all", text: "" })).toBe(true);
  expect(isShown(s, { show: "weather", text: "" })).toBe(true);
  expect(isShown(s, { show: "tyre", text: "" })).toBe(false);
  expect(isShown(s, { show: "mine", text: "" })).toBe(true);
  expect(isShown({ ...s, mine: false }, { show: "mine", text: "" })).toBe(false);
  for (const text of ["garden", " nexus  90 ", "WEATHER"]) expect(isShown(s, { show: "all", text })).toBe(true);
  expect(isShown(s, { show: "all", text: "nexus 91" })).toBe(false);
});

test("order: mine first either way, and what isn't known last", () => {
  const list = [
    sensor("weak", { signal_db: -40, id: "10" }),
    sensor("strong", { signal_db: -5, id: "9" }),
    sensor("silent", { signal_db: null, id: null, seen_s: null }),
    sensor("own", { signal_db: -30, id: "11", mine: true }),
  ];
  expect(sorted(list, { by: "signal", reversed: false })).toEqual(["own", "strong", "weak", "silent"]);
  expect(sorted(list, { by: "signal", reversed: true })).toEqual(["own", "weak", "strong", "silent"]);
  expect(sorted(list, { by: "id", reversed: false })).toEqual(["own", "strong", "weak", "silent"]);
  expect(directionOf({ by: "signal", reversed: false })).toBe("descending");
  expect(directionOf({ by: "heard", reversed: false })).toBe("ascending");
  expect(directionOf({ by: "heard", reversed: true })).toBe("descending");
});

test("equal ones always come in the same order", () => {
  const list = [sensor("b"), sensor("a"), sensor("c", { id: "7" })];
  expect(sorted(list, { by: "type", reversed: false })).toEqual(["c", "a", "b"]);
  expect(sorted([...list].reverse(), { by: "type", reversed: false })).toEqual(["c", "a", "b"]);
});

test("rows stay while someone points at one", () => {
  const list = [sensor("a", { seen_s: 9 }), sensor("b", { seen_s: 1 }), sensor("c", { seen_s: 0 })];
  const sort: Sort = { by: "heard", reversed: false };
  expect(orderSensors(["a", "gone", "b"], list, sort, true)).toEqual(["a", "b", "c"]);
  expect(orderSensors(["a", "gone", "b"], list, sort, false)).toEqual(["c", "b", "a"]);
});

test("values with their units", () => {
  expect(formatReading({ value: 2.396, unit: "bar" }, PSI)).toBe("2.40 bar (34.8 psi)");
  expect(formatReading({ value: 18.5, unit: "°C" }, PSI)).toBe("18.5 °C");
  expect(formatReading({ value: 225, unit: "°" }, PSI)).toBe("225°");
  expect(formatReading({ value: 3.25, unit: "" }, PSI)).toBe("3.25"); // no unit is known, so none is claimed
  expect(formatValue(-0.04, "°C")).toBe("0.0");
  expect(formatValue(0.1 + 0.2, "mm")).toBe("0.3");
});

test("readings in the table", () => {
  const s = sensor("a", {
    readings: [reading("temperature", 18.5, "°C"), reading("wind", 12, "km/h"), reading("humidity", 60, "%"), reading("rain", 1, "mm")],
  });
  expect(readingsOf(s, PSI)).toEqual({ text: "18.5 °C, wind 12.0 km/h, 60 %", more: 1 });
  expect(readingsOf(sensor("a"), PSI)).toEqual({ text: "–", more: 0 });
});

test("warnings and battery", () => {
  expect(warningsOf(sensor("a", { warnings: ["battery", "pressure"] }))).toEqual(["low battery", "low pressure"]);
  const flags = [
    { label: "Fast leak", on: true, matters: true },
    { label: "Pressure alert", on: false, matters: true },
    { label: "Moving", on: true, matters: false },
  ];
  expect(alarmsOf(sensor("a", { flags }))).toEqual(["Fast leak"]);
  expect(formatBattery(sensor("a"))).toBe("–");
  expect(formatBattery(sensor("a", { battery: 0, battery_low: true }))).toBe("low");
  expect(formatBattery(sensor("a", { battery: 1, battery_low: false }))).toBe("good");
  expect(formatBattery(sensor("a", { battery: 0.625, battery_low: false }))).toBe("63%");
});

test("times", () => {
  expect([0, 59.9, 60, 3600, 172800].map(formatAge)).toEqual(["0 s", "59 s", "1 min", "1 h", "2 d"]);
  expect([5, 65, 3600, 7500].map(formatListened)).toEqual(["5 s", "1 min", "1 h", "2 h 5 min"]);
  expect(formatInterval(null)).toBe("not known yet");
  expect(formatInterval(47.6)).toBe("about every 48 s");
  expect(formatInterval(300)).toBe("about every 5 min");
});

test("only what was heard is counted", () => {
  const silent = sensor("a", { seen_s: null, mine: true });
  const describe = (sensors: Sensor[], listened_s = 65) => describeListening({ sensors, listened_s });
  expect(describe([silent])).toBe("Nothing heard in 1 min.");
  expect(describe([silent, sensor("b")])).toBe("1 sensor in 1 min.");
  expect(describe([sensor("a", { mine: true }), sensor("b")])).toBe("2 sensors in 1 min, 1 of them yours.");
  expect(describe([], 0)).toBe("");
});

test("details say what isn't known", () => {
  const found = Object.fromEntries(detailsOf(sensor("a", { freq: 433_919_400 })).map(([name, value]) => [name, value]));
  expect(found).toMatchObject({ Battery: "not sent", Sends: "not known yet", Checked: "no, may be wrong", Heard: "once" });
  expect(found.Frequency).toBe("433.919 MHz");
  expect(detailsOf(sensor("a", { seen_s: null })).map(([name]) => name)).toEqual(["Model", "ID", "Channel", "Type"]);
});

test("a pressure as typed", () => {
  expect(parsePressure("2.1")).toBe(2.1);
  expect(parsePressure(" 2,1 ")).toBe(2.1);
  for (const wrong of ["", "x", "0.2", "32", "-2", "2.1 bar"]) expect(parsePressure(wrong)).toBeNull();
});

test("the range of a chart isn't filled by noise", () => {
  const [low, high] = rangeOf([20, 20.1], "°C");
  expect(high - low).toBeCloseTo(2);
  expect(rangeOf([5, 5], "")).toEqual([4.75, 5.25]);
  expect(rangeOf([0, 0], "")).toEqual([-0.5, 0.5]);
  const wide = rangeOf([0, 100], "°C");
  expect(wide[0]).toBeLessThan(0);
  expect(wide[1]).toBeGreaterThan(100);
});
