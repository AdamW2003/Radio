import { expect, test } from "vitest";
import { describePacket, describeStation, mayHavePackets } from "./packets";
import type { PacketStation, RadioPacket, RecordingEntry } from "./protocol";

const recording = (changes: Partial<RecordingEntry>): RecordingEntry => ({
  id: "a.sigmf-meta", name: "a", kind: "iq", started: "2026-12-25T08:54:41Z", bytes: 1, seconds: 1,
  center_freq: 437.6e6, sample_rate: 1.024e6, problem: null, pass: null, ...changes,
}); // prettier-ignore

test("packets are looked for where the space station sends them", () => {
  const pass = { satellite: "iss", name: "ISS", freq: 1, time: "" };
  expect(mayHavePackets(recording({}))).toBe(true);
  expect(mayHavePackets(recording({ center_freq: 145.6e6 }))).toBe(true);
  expect(mayHavePackets(recording({ center_freq: 100e6 }))).toBe(false);
  expect(mayHavePackets(recording({ pass: { ...pass, type: "packet" }, center_freq: 1 }))).toBe(true);
  expect(mayHavePackets(recording({ pass: { ...pass, type: "sstv" } }))).toBe(false);
  expect(mayHavePackets(recording({ kind: "audio" }))).toBe(false);
  expect(mayHavePackets(recording({ problem: "it is empty" }))).toBe(false);
});

test("stations are described with what is known", () => {
  const station: PacketStation = {
    id: "heard-1", name: "TEST1", reporter: null, packets: 1, time: "2026-12-25T12:00:00Z", relayed_by: [],
    latitude: 48.86, longitude: 2.35, within_km: null, symbol: null, course: null, speed_kn: null,
    altitude_m: null, text: "", distance_km: null, bearing_deg: null,
  }; // prettier-ignore
  expect(describeStation(station)).toBe("");
  const more = { symbol: "car", speed_kn: 27, altitude_m: 0, distance_km: 334.2, within_km: 1.9 };
  expect(describeStation({ ...station, ...more })).toBe("car, 50 km/h, 0 m high, 334 km from you, to within 1.9 km");
  expect(describeStation({ ...station, reporter: "FAKE4" })).toBe("reported by FAKE4");
});

test("packets are described by what they are", () => {
  const packet: RadioPacket = {
    id: 1, time: "", source: "A", destination: "CQ", path: "", report: "other", name: null, to: null,
    text: "Hi", signal_db: null, offset_hz: null,
  }; // prettier-ignore
  expect(describePacket(packet)).toBe("Hi");
  expect(describePacket({ ...packet, text: "" })).toBe("no text");
  expect(describePacket({ ...packet, report: "message", to: "B" })).toBe("to B: Hi");
  expect(describePacket({ ...packet, report: "object", name: "BALLOON", text: "" })).toBe("reports BALLOON");
  expect(describePacket({ ...packet, report: "position" })).toBe("position: Hi");
});
