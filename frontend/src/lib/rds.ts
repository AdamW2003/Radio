/** What an FM station says about itself, in words. */

import type { Detail } from "./details";
import type { RdsState } from "./protocol";

/** What is shown next to the frequency. */
export interface StationLine {
  name: string | null;
  type: string | null;
  text: string | null;
  /** What to say if there is neither a name nor a text. */
  hint: string;
}

const NOTHING = { name: null, type: null, text: null };

/** `freq` is what the radio is on. What was said about another station isn't shown. */
export function stationLine(rds: RdsState | null, freq: number | null): StationLine {
  if (!rds || rds.freq !== freq || rds.status === "searching") {
    return { ...NOTHING, hint: "Looking for the station's name …" };
  }
  if (rds.status === "none") {
    return {
      ...NOTHING,
      hint: "No station name received (RDS). That is normal if the signal is weak, and some stations send none.",
    };
  }
  if (rds.status === "edge") {
    return {
      ...NOTHING,
      hint: "No station name here: the station is too close to the edge of the band. Move the center.",
    };
  }
  if (rds.status === "off") return { ...NOTHING, hint: "" };
  return {
    name: rds.name,
    type: rds.programme_type_name,
    text: rds.text,
    hint: rds.name ? "" : "This station sends RDS. Its name isn't complete yet.",
  };
}

const clock = (iso: string): string => {
  const [, date, time, zone] = /^(.+)T(\d\d:\d\d)(.*)$/.exec(iso) ?? [];
  return date ? `${date} ${time} (UTC${zone === "+00:00" ? "" : zone})` : iso;
};

/** Everything there is about the station, with where it comes from. */
export function stationDetails(rds: RdsState): Detail[] {
  const details: Detail[] = [];
  const add = (name: string, value: string | null, how?: string) => {
    if (value !== null) details.push(how ? [name, value, how] : [name, value]);
  };
  add("Name", rds.name && (rds.name_changes ? `${rds.name} (changes)` : rds.name),
    rds.name_changes ? "This station also sends other texts in place of its name" : undefined); // prettier-ignore
  add("Text", rds.text);
  add("Type", rds.programme_type_name);
  add(
    "Types from",
    rds.names_from === "RBDS" ? "North America (RBDS)" : "Europe (RDS)",
    "The same number means something else there. It follows the setting for de-emphasis",
  );
  add("Code (PI)", rds.pi, "Tells stations apart that have the same name");
  add(
    "Reception",
    rds.quality === null ? null : `${rds.quality}% good`,
    "Part of the blocks of data in the last 5 seconds that had no errors",
  );
  add("Content", rds.music === null ? null : rds.music ? "Music" : "Speech", "Many stations always say music");
  if (rds.traffic_programme !== null) {
    add("Traffic", !rds.traffic_programme ? "No news" : rds.traffic_announcement ? "News now" : "Has news");
  }
  add("Its clock", rds.clock && clock(rds.clock), "As the station sends it. It is often wrong");
  return details;
}
