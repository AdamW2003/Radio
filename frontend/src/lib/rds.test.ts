import { expect, test } from "vitest";
import type { RdsState } from "./protocol";
import { stationDetails, stationLine } from "./rds";

const empty: RdsState = {
  type: "rds", status: "searching", freq: 100.1e6, quality: null, pi: null, name: null,
  name_changes: false, text: null, programme_type: null, programme_type_name: null,
  names_from: "RDS", traffic_programme: null, traffic_announcement: null, music: null, clock: null,
}; // prettier-ignore
const station: RdsState = {
  ...empty, status: "receiving", quality: 95, pi: "0F01", name: "SIM ONE", text: "<b>Hello</b>",
  programme_type: 10, programme_type_name: "Pop music", traffic_programme: true,
  traffic_announcement: false, music: true, clock: "2026-01-01T00:01+01:00",
}; // prettier-ignore

test("a name is only shown with the frequency that it belongs to", () => {
  expect(stationLine(station, 100.1e6)).toEqual({ name: "SIM ONE", type: "Pop music", text: "<b>Hello</b>", hint: "" });
  for (const line of [stationLine(station, 100.2e6), stationLine(station, null), stationLine(null, 100.1e6)]) {
    expect(line).toMatchObject({ name: null, type: null, text: null, hint: /^Looking/ });
  }
});

test("it says why there is nothing", () => {
  const hint = (status: RdsState["status"]) => stationLine({ ...empty, status }, empty.freq).hint;
  expect(hint("searching")).toMatch(/^Looking/);
  expect(hint("none")).toMatch(/normal if the signal is weak/);
  expect(hint("edge")).toMatch(/edge of the band/);
  expect(hint("off")).toBe("");
  expect(stationLine({ ...station, name: null, text: null }, station.freq).hint).toMatch(/isn't complete yet/);
});

test("details leave out what isn't known", () => {
  const values = (rds: RdsState) => Object.fromEntries(stationDetails(rds).map(([name, value]) => [name, value]));
  expect(values(empty)).toEqual({ "Types from": "Europe (RDS)" });
  expect(values(station)).toEqual({
    Name: "SIM ONE", Text: "<b>Hello</b>", Type: "Pop music", "Types from": "Europe (RDS)", "Code (PI)": "0F01",
    Reception: "95% good", Content: "Music", Traffic: "Has news", "Its clock": "2026-01-01 00:01 (UTC+01:00)",
  }); // prettier-ignore
  const other = { ...station, name_changes: true, names_from: "RBDS", music: false, traffic_announcement: true } as const;
  expect(values(other)).toMatchObject({
    Name: "SIM ONE (changes)", "Types from": "North America (RBDS)", Content: "Speech", Traffic: "News now",
  }); // prettier-ignore
  expect(values({ ...station, traffic_programme: false, clock: "2026-01-01T00:01+00:00" })).toMatchObject({
    Traffic: "No news",
    "Its clock": "2026-01-01 00:01 (UTC)",
  });
});
