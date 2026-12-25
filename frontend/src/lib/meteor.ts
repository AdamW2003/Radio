/** Images of the Meteor-M weather satellites. */

import type { MeteorImage, MeteorPass, MeteorState, RecordingEntry } from "./protocol";

const FREQUENCIES = [137.9e6, 137.1e6];
const BANDWIDTH_HZ = 150e3;
/** Below this, dB above the noise, hardly anything can be decoded. */
const WEAK_DB = 5;

/** What each channel of the instrument (MSU-MR) sees. */
const CHANNELS = [
  "visible light, 0.5–0.7 µm",
  "near infrared, 0.7–1.1 µm",
  "shortwave infrared, 1.6–1.8 µm",
  "infrared, 3.5–4.1 µm",
  "heat, 10.5–11.5 µm",
  "heat, 11.5–12.5 µm",
];

/** A recording that may contain weather images. */
export function mayHaveImages(r: RecordingEntry): boolean {
  if (r.kind !== "iq" || r.problem !== null) return false;
  if (r.pass) return r.pass.type === "lrpt";
  const reach = (r.sample_rate ?? 0) / 2 - BANDWIDTH_HZ / 2;
  return FREQUENCIES.some((f) => Math.abs(f - (r.center_freq ?? 0)) <= reach);
}

export const imageUrl = (pass: string, file: string): string =>
  `/api/meteor/${encodeURIComponent(pass)}/${encodeURIComponent(file)}`;

/** Its name, and for a single channel what that sees. */
export const describeImage = (i: MeteorImage): string =>
  i.channel === null ? i.label : `${i.label}: ${CHANNELS[i.channel - 1]}`;

/** What a pass brought, in a line. */
export function describePass(p: MeteorPass): string {
  const channels = p.images.flatMap((i) => (i.channel === null ? [] : [i.channel]));
  const parts = [
    channels.length ? `channel${channels.length === 1 ? "" : "s"} ${channels.join(", ")}` : "",
    `${Math.max(...p.images.map((i) => i.height))} lines`,
    p.missing >= 0.005 ? `${Math.max(1, Math.round(p.missing * 100))}% missing` : "",
  ];
  return parts.filter(Boolean).join(", ");
}

type Job = NonNullable<MeteorState["job"]>;

/** What is being done, while it is. */
export function describeJob(job: Job): string {
  const step = { demodulating: "Demodulating", decoding: "Decoding", images: "Making images" };
  const doing = job.step ? step[job.step] : "Starting SatDump";
  if (job.rate === null) return doing;
  return `${doing}, at ${job.rate} kbit/s${job.rate === 72 ? "" : " (nothing found at 72)"}`;
}

/** Why there may be no image in a recording, most likely first. */
export function whyNoImage(snr_db: number | null): string[] {
  const place = "The satellite passed low, or something was in the way. Passes above 30° are best.";
  const antenna =
    "The antenna: each leg about 52 cm, lying flat and opened to 120°, with a clear view of the sky.";
  const gain = "The gain: too little and the signal drowns in noise, too much and strong stations distort it.";
  const silent = "The satellite wasn't sending images, or was sending on its other frequency.";
  if (snr_db !== null && snr_db >= WEAK_DB) {
    return [
      `There was a signal, at best ${snr_db.toFixed(0)} dB above the noise. It may have been something else.`,
      silent,
      gain,
    ];
  }
  const weak = snr_db === null ? [] : [`The signal was weak: at best ${snr_db.toFixed(0)} dB above the noise.`];
  return [...weak, place, antenna, gain, silent];
}
