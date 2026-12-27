/** The list of wireless sensors: order, filter and wording. */

import type { Detail } from "./details";
import { formatFreqInput, UNKNOWN } from "./format";
import { holdOrder } from "./order";
import type { Sensor, SensorReading, SensorState, SensorType } from "./protocol";

export const TYPE_NAMES: Record<SensorType, string> = {
  tyre: "Tyre",
  weather: "Weather",
  home: "Home",
  energy: "Energy and water",
  other: "Other",
};
export const TYPES = Object.keys(TYPE_NAMES) as SensorType[];

/** What the user calls it or, without that, its model. */
export const nameOf = (s: Sensor): string => s.name || s.model;

/** What identifies it, as far as anything does. */
export function identityOf(s: Sensor): string {
  const parts = [s.model];
  if (s.id !== null) parts.push(`ID ${s.id}`);
  if (s.channel !== null) parts.push(`channel ${s.channel}`);
  return parts.join(", ");
}

// -- filter --------------------------------------------------------------------------------------
export interface Filter {
  /** "mine", a type, or everything. */
  show: SensorType | "mine" | "all";
  /** Every word has to be somewhere in the name, model, number, channel or type. */
  text: string;
}

export function isShown(s: Sensor, { show, text }: Filter): boolean {
  if (show === "mine" ? !s.mine : show !== "all" && s.type !== show) return false;
  const all = `${s.name} ${identityOf(s)} ${TYPE_NAMES[s.type]}`.toLowerCase();
  return text.toLowerCase().split(/\s+/).every((word) => all.includes(word));
}

// -- order ---------------------------------------------------------------------------------------
export type SortBy = "name" | "type" | "id" | "battery" | "signal" | "times" | "heard";
export interface Sort {
  by: SortBy;
  /** The other way round than is usual for it. */
  reversed: boolean;
}

/** What to sort by; null = not known. Usually from low to high, so what one looks for is low. */
const KEYS: Record<SortBy, (s: Sensor) => string | number | null> = {
  name: (s) => nameOf(s).toLowerCase(),
  type: (s) => TYPES.indexOf(s.type),
  id: (s) => s.id,
  battery: (s) => s.battery, // empty ones first
  signal: (s) => (s.signal_db === null ? null : -s.signal_db), // strong ones first
  times: (s) => -s.transmissions,
  heard: (s) => s.seen_s,
};
/** Those for which that means from high to low. */
const DESCENDING = new Set<SortBy>(["signal", "times"]);

export const directionOf = ({ by, reversed }: Sort): "ascending" | "descending" =>
  DESCENDING.has(by) !== reversed ? "descending" : "ascending";

/** Numbers within texts count as numbers: 9 comes before 10. */
const texts = new Intl.Collator("en", { numeric: true });

function compare(a: string | number | null, b: string | number | null): number {
  if (typeof a === "string" && typeof b === "string") return texts.compare(a, b);
  return Number(a) - Number(b);
}

/** The user's own first, whatever the order. What isn't known comes last. */
export function compareSensors(a: Sensor, b: Sensor, { by, reversed }: Sort): number {
  if (a.mine !== b.mine) return a.mine ? -1 : 1;
  const [x, y] = [KEYS[by](a), KEYS[by](b)];
  if ((x === null) !== (y === null)) return x === null ? 1 : -1;
  const order = x === null ? 0 : compare(x, y) * (reversed ? -1 : 1);
  if (order) return order;
  return texts.compare(nameOf(a), nameOf(b)) || texts.compare(a.id ?? "", b.id ?? "") || (a.key < b.key ? -1 : 1);
}

/** Keys in the order to show. While `hold` is set, rows stay where they are. */
export function orderSensors(
  previous: readonly string[],
  sensors: readonly Sensor[],
  sort: Sort,
  hold: boolean,
): string[] {
  const sorted = [...sensors].sort((a, b) => compareSensors(a, b, sort)).map((s) => s.key);
  return hold ? holdOrder(previous, sorted) : sorted;
}

// -- wording -------------------------------------------------------------------------------------
const DECIMALS: Record<string, number> = { bar: 2, "°C": 1, hPa: 0, "%": 0, "km/h": 1, W: 0, lx: 0 };

/** A value with as many decimals as make sense for its unit, without a unit as it came. */
export function formatValue(value: number, unit: string): string {
  const decimals = DECIMALS[unit];
  // (The + 0 makes -0 a 0.)
  return decimals === undefined ? String(Number(value.toFixed(3)) + 0) : (Number(value.toFixed(decimals)) + 0).toFixed(decimals);
}

/** With its unit: "18.5 °C", and tyres in both units: "2.40 bar (34.8 psi)". */
export function formatReading({ value, unit }: Pick<SensorReading, "value" | "unit">, psiPerBar: number): string {
  const text = `${formatValue(value, unit)}${unit === "" || unit === "°" ? "" : " "}${unit}`;
  return unit === "bar" ? `${text} (${(value * psiPerBar).toFixed(1)} psi)` : text;
}

/** The first readings, for the table, and how many more there are. */
export function readingsOf(s: Sensor, psiPerBar: number, most = 3): { text: string; more: number } {
  const text = s.readings
    .slice(0, most)
    .map((r) => {
      const value = formatReading(r, psiPerBar);
      // What these are is clear from the unit.
      return ["temperature", "humidity", "pressure"].includes(r.name) ? value : `${r.label.toLowerCase()} ${value}`;
    })
    .join(", ");
  return { text: text || UNKNOWN, more: Math.max(0, s.readings.length - most) };
}

/** What to look at: "Fast leak". Also from sensors that aren't the user's. */
export const alarmsOf = (s: Sensor): string[] => s.flags.filter((f) => f.on && f.matters).map((f) => f.label);

const WARNINGS: Record<Sensor["warnings"][number], string> = {
  battery: "low battery",
  pressure: "low pressure",
};
export const warningsOf = (s: Sensor): string[] => s.warnings.map((w) => WARNINGS[w]);

export function formatBattery(s: Sensor): string {
  if (s.battery === null) return UNKNOWN;
  if (s.battery_low) return "low";
  return s.battery >= 1 ? "good" : `${Math.round(s.battery * 100)}%`;
}

/** "45 s", "3 min", "2 h", "5 d". */
export function formatAge(seconds: number): string {
  const s = Math.floor(seconds);
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  return s < 2 * 86400 ? `${Math.floor(s / 3600)} h` : `${Math.floor(s / 86400)} d`;
}

/** How long it has listened: "45 s", "12 min", "2 h 5 min". */
export function formatListened(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  if (minutes < 1) return `${Math.floor(seconds)} s`;
  if (minutes < 60) return `${minutes} min`;
  return `${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ""}`;
}

/** How often it usually sends: "about every 48 s". */
export function formatInterval(seconds: number | null): string {
  if (seconds === null) return "not known yet";
  return seconds < 90 ? `about every ${Math.round(seconds)} s` : `about every ${Math.round(seconds / 60)} min`;
}


/** All that is known about a sensor, except for what it measures. */
export function detailsOf(s: Sensor): Detail[] {
  const out: Detail[] = [["Model", s.model]];
  if (s.id !== null) out.push(["ID", s.id]);
  if (s.channel !== null) out.push(["Channel", s.channel]);
  out.push(["Type", TYPE_NAMES[s.type], "Inferred from the model and what it sends"]);
  if (s.seen_s === null) return out;
  out.push(["Battery", s.battery === null ? "not sent" : formatBattery(s)]);
  out.push(["Last heard", `${formatAge(s.seen_s)} ago`]);
  out.push(["Heard", s.transmissions === 1 ? "once" : `${s.transmissions} times`]);
  out.push(["Sends", formatInterval(s.interval_s), "Measured, and also right if some were missed"]);
  if (s.freq !== null) out.push(["Frequency", `${formatFreqInput(Math.round(s.freq / 1e3) * 1e3)} MHz`, "Measured by the dongle, which can be some kHz off"]);
  if (s.signal_db !== null) out.push(["Signal", `${s.signal_db.toFixed(0)} dBFS`, "This doesn't tell the distance"]);
  if (s.snr_db !== null) out.push(["Above noise", `${s.snr_db.toFixed(0)} dB`]);
  out.push(["Checked", s.checked === null ? "no, may be wrong" : "yes", s.checked === null ? "This model sends nothing to tell mistakes by" : `By what was sent along with it: ${s.checked}`]);
  return out;
}

/**
 * The status in the bar on top: "3 sensors in 12 min, 1 of them yours." Those that were only named
 * and never heard don't count.
 */
export function describeListening({ sensors, listened_s }: Pick<SensorState, "sensors" | "listened_s">): string {
  if (listened_s < 1) return "";
  const heard = sensors.filter((s) => s.seen_s !== null);
  const mine = heard.filter((s) => s.mine).length;
  const count = heard.length ? `${heard.length} ${heard.length === 1 ? "sensor" : "sensors"}` : "Nothing heard";
  return `${count} in ${formatListened(listened_s)}${mine ? `, ${mine} of them yours` : ""}.`;
}

/** Read a pressure as typed. null if it isn't one that a tyre can have. */
export function parsePressure(text: string): number | null {
  if (!/^\s*\d{1,2}([.,]\d*)?\s*$/.test(text)) return null;
  const bar = Number(text.replace(",", "."));
  return bar >= 0.5 && bar <= 15 ? bar : null;
}

// -- charts --------------------------------------------------------------------------------------
/** The range of a chart: a little more than the values have, so that noise doesn't fill it. */
export function rangeOf(values: readonly number[], unit: string): [number, number] {
  const least = { bar: 0.2, "°C": 2, "%": 10, hPa: 4 }[unit] ?? 0;
  const [low, high] = [Math.min(...values), Math.max(...values)];
  const span = Math.max((high - low) * 1.2, least) || Math.abs(high) * 0.1 || 1;
  const middle = (low + high) / 2;
  return [middle - span / 2, middle + span / 2];
}
