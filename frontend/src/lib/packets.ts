/** Packet radio: which recordings may contain it, and stations in words. */

import { formatDistance } from "./format";
import type { PacketStation, RadioPacket, RecordingEntry } from "./protocol";

/** Of the space station: tested in December 2026, and the usual one before. */
const FREQUENCIES = [437.825e6, 145.825e6];
/** Half of what a signal needs, without Doppler shift. */
const REACH_HZ = 7e3;

/** A recording that may contain packets. */
export function mayHavePackets(r: RecordingEntry): boolean {
  if (r.kind !== "iq" || r.problem !== null) return false;
  if (r.pass) return r.pass.type === "packet";
  const reach = (r.sample_rate ?? 0) / 2 - REACH_HZ;
  return FREQUENCIES.some((f) => Math.abs(f - (r.center_freq ?? 0)) <= reach);
}

/** What a station says about itself, for its label on the map. */
export function describeStation(s: PacketStation): string {
  return [
    s.symbol,
    s.reporter && `reported by ${s.reporter}`,
    s.speed_kn && `${Math.round(s.speed_kn * 1.852)} km/h`,
    s.altitude_m !== null && `${s.altitude_m} m high`,
    s.distance_km !== null && `${formatDistance(s.distance_km)} km from you`,
    s.within_km && `to within ${s.within_km} km`,
  ]
    .filter(Boolean)
    .join(", ");
}

/** What a packet says, in one line. */
export function describePacket(p: RadioPacket): string {
  const text = p.text || "no text";
  if (p.report === "message") return `to ${p.to}: ${text}`;
  if (p.report === "object") return `reports ${p.name}${p.text && `: ${p.text}`}`;
  if (p.report === "position") return p.text ? `position: ${p.text}` : "position";
  return text;
}
