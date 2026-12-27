/** Application state shared by the components. */

import { AudioOutput } from "./audio";
import { COLORMAPS, type ColormapName } from "./colormaps";
import { Connection, RequestError } from "./connection";
import type { PlayerStats } from "./player.worklet";
import {
  PROTOCOL_VERSION,
  SOURCE_PROBLEMS,
  type AircraftState,
  type BalloonState,
  type ClipSettings,
  type EchoRow,
  type EchoState,
  type EngineState,
  type Gallery,
  type Hello,
  type Meter,
  type Location,
  type MeteorGallery,
  type MeteorState,
  type PacketState,
  type ModeInfo,
  type PassState,
  type Picture,
  type PictureLines,
  type Preset,
  type RdsState,
  type ReceiverSettings,
  type RecordingEntry,
  type RecordingList,
  type Request,
  type Row,
  type Satellite,
  type SatelliteState,
  type Sensor,
  type SensorSettings,
  type SensorState,
  type ScanBand,
  type ScanChannel,
  type ScanRange,
  type ScanState,
  type ShipState,
  type SourceConfig,
  type SpectrumSettings,
  type SstvSettings,
  type SstvState,
  type Stats,
  type Tracked,
  type TransmitterKind,
} from "./protocol";
import { stepFor } from "./scanner";
import type { LinkStatus } from "./socket.worker";

/** Display and volume settings, kept in this browser. */
export interface DisplayPrefs {
  colormap: ColormapName;
  autoRange: boolean;
  floor: number;
  ceiling: number;
  averaging: number;
  volume: number;
  /** What the record button records. */
  record: RecordChoice;
  /** The SSTV panel is open. */
  sstvOpen: boolean;
  tab: Tab;
  /** What to scan next: the id of a band, or "custom" for `scanRange`. */
  scanBand: string;
  scanRange: ScanRange;
  /** How far above the noise a signal has to be, dB; null = the usual. */
  scanThreshold: number | null;
  /** What the Meteors tab shows. */
  echoView: EchoView;
  /** What to listen to for meteors; null = the most suitable. */
  echoTarget: EchoTarget | null;
  /** Show only probable meteors in the list. */
  onlyMeteors: boolean;
  /** Where to listen for sensors next: the id of a band, or "custom" for `sensorFreq` in Hz. */
  sensorBand: string;
  sensorFreq: number;
}

export const ECHO_VIEWS = ["echoes", "history", "showers", "setup"] as const;
export type EchoView = (typeof ECHO_VIEWS)[number];
/** The id of a transmitter, or a frequency of the user's. */
export type EchoTarget = string | { freq: number; kind: TransmitterKind };

export const TABS = ["receiver", "aircraft", "balloons", "ships", "satellites", "scanner", "meteors", "sensors"] as const;
export type Tab = (typeof TABS)[number];
export type RecordChoice = "both" | "iq" | "audio";

const PREFS_KEY = "radiokit.display";
const DEFAULTS: DisplayPrefs = {
  colormap: "classic",
  autoRange: true,
  floor: -90,
  ceiling: -20,
  averaging: 0.6,
  volume: 0.6,
  record: "both",
  sstvOpen: false,
  tab: "receiver",
  scanBand: "airband",
  scanRange: { start: 430e6, stop: 440e6, mode: "nbfm", spacing: null },
  scanThreshold: null,
  echoView: "echoes",
  echoTarget: null,
  onlyMeteors: true,
  sensorBand: "433",
  sensorFreq: 434.4e6,
};

function loadPrefs(): DisplayPrefs {
  const prefs = { ...DEFAULTS };
  try {
    const saved = JSON.parse(localStorage.getItem(PREFS_KEY) ?? "{}") as Partial<DisplayPrefs>;
    if (COLORMAPS.some((c) => c.name === saved.colormap)) prefs.colormap = saved.colormap!;
    if (["both", "iq", "audio"].includes(saved.record!)) prefs.record = saved.record!;
    if (TABS.includes(saved.tab!)) prefs.tab = saved.tab!;
    if (typeof saved.scanBand === "string") prefs.scanBand = saved.scanBand;
    if (Number.isFinite(saved.scanThreshold)) prefs.scanThreshold = saved.scanThreshold!;
    const range = saved.scanRange;
    if (
      range &&
      Number.isFinite(range.start) &&
      Number.isFinite(range.stop) &&
      ["am", "nbfm", "wbfm"].includes(range.mode) &&
      (range.spacing === null || Number.isFinite(range.spacing))
    ) {
      prefs.scanRange = range;
    }
    if (ECHO_VIEWS.includes(saved.echoView!)) prefs.echoView = saved.echoView!;
    if (typeof saved.onlyMeteors === "boolean") prefs.onlyMeteors = saved.onlyMeteors;
    if (typeof saved.sensorBand === "string") prefs.sensorBand = saved.sensorBand;
    if (Number.isFinite(saved.sensorFreq)) prefs.sensorFreq = saved.sensorFreq!;
    const target = saved.echoTarget;
    if (typeof target === "string") prefs.echoTarget = target;
    else if (target && Number.isFinite(target.freq) && ["carrier", "fm"].includes(target.kind)) {
      prefs.echoTarget = target;
    }
    if (typeof saved.autoRange === "boolean") prefs.autoRange = saved.autoRange;
    if (typeof saved.sstvOpen === "boolean") prefs.sstvOpen = saved.sstvOpen;
    for (const key of ["floor", "ceiling", "averaging", "volume"] as const) {
      if (Number.isFinite(saved[key])) prefs[key] = saved[key]!;
    }
  } catch {
    // Unreadable or blocked storage: use the defaults.
  }
  return prefs;
}

/**
 * Sends only the latest of a rapid series of values (a slider or marker being dragged): the
 * next one goes out when the previous one has been answered.
 */
class Latest<T> {
  private next: { value: T } | null = null;
  private busy = false;

  constructor(
    private readonly send: (value: T) => Promise<unknown>,
    private readonly idle: () => void = () => {},
  ) {}

  async push(value: T): Promise<void> {
    this.next = { value };
    if (this.busy) return;
    this.busy = true;
    while (this.next) {
      const { value } = this.next;
      this.next = null;
      await this.send(value);
    }
    this.busy = false;
    this.idle();
  }
}

export async function getJson<T>(url: string): Promise<T> {
  const response = await fetch(url);
  const body = (await response.json()) as T & { message?: string };
  if (!response.ok) throw new Error(body.message);
  return body;
}

export const pictureUrl = (id: string) => `/api/sstv/pictures/${encodeURIComponent(id)}`;

/** Clipping above this fraction of samples is worth a warning. */
const CLIP_WARNING = 1e-4;

class Radio {
  link = $state<LinkStatus>("connecting");
  hello = $state.raw<Hello | null>(null);
  engine = $state.raw<EngineState | null>(null);
  stats = $state.raw<Stats | null>(null);
  meter = $state.raw<Meter | null>(null);
  clipping = $state(false);
  audio = $state<"off" | "starting" | "on">("off");
  player = $state.raw<PlayerStats | null>(null);
  muted = $state(false);
  /** Tuning step chosen by the user; null = the mode's usual one. */
  chosenStep = $state<number | null>(null);
  /** Receiver settings asked for but not confirmed yet, so controls respond at once. */
  private wanted = $state.raw<ReceiverSettings | null>(null);
  /** Message about the last refused command, until dismissed or superseded. */
  notice = $state<string | null>(null);
  /** The recordings folder, or why it can't be shown. */
  recordings = $state.raw<RecordingList | null>(null);
  recordingsError = $state<string | null>(null);
  sstv = $state.raw<SstvState | null>(null);
  passes = $state.raw<PassState | null>(null);
  satellites = $state.raw<SatelliteState | null>(null);
  aircraft = $state.raw<AircraftState | null>(null);
  ships = $state.raw<ShipState | null>(null);
  balloons = $state.raw<BalloonState | null>(null);
  sensors = $state.raw<SensorState | null>(null);
  scan = $state.raw<ScanState | null>(null);
  echoes = $state.raw<EchoState | null>(null);
  /** Channels that the scanner doesn't show, by frequency. Forgotten when the page is closed. */
  ignored = $state.raw<readonly number[]>([]);
  /** Received pictures, or why they can't be shown. */
  gallery = $state.raw<Gallery | null>(null);
  galleryError = $state<string | null>(null);
  meteor = $state.raw<MeteorState | null>(null);
  packets = $state.raw<PacketState | null>(null);
  rds = $state.raw<RdsState | null>(null);
  /** Images of weather satellites, or why they can't be shown. */
  weather = $state.raw<MeteorGallery | null>(null);
  weatherError = $state<string | null>(null);
  /** Playback position in seconds. */
  position = $state(0);
  /** The recording problem that the user has dismissed. */
  dismissedProblem = $state(-1);
  /** The page was loaded from a different version than the server now runs. */
  outdated = $state(false);
  prefs = $state<DisplayPrefs>(loadPrefs());

  /** Receives waterfall rows; set by the waterfall. Kept out of reactivity for speed. */
  onRow: ((row: Row) => void) | null = null;

  /** Receives lines of the SSTV picture being received; set by its panel. */
  onPictureLines: ((lines: PictureLines) => void) | null = null;

  /** Receives the spectrum around the transmitter listened to for meteors; set by its view. */
  onEchoRow: ((row: EchoRow) => void) | null = null;

  private connection: Connection | null = null;
  private output: AudioOutput | null = null;
  private clipTimer: ReturnType<typeof setTimeout> | undefined;

  private readonly receiverQueue = new Latest<ReceiverSettings>(
    (settings) => this.send({ cmd: "receiver", settings }),
    () => (this.wanted = null),
  );
  private readonly gainQueue = new Latest<number | "auto">((gain) =>
    this.send({ cmd: "gain", gain }),
  );

  connect(): void {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    this.connection = new Connection(`${scheme}://${location.host}/ws`, {
      row: (row) => this.onRow?.(row),
      picture: (lines) => this.onPictureLines?.(lines),
      echoRow: (row) => this.onEchoRow?.(row),
      status: (status) => {
        this.link = status;
        if (status !== "open") this.stats = this.meter = null;
        else if (this.output) void this.send({ cmd: "audio", on: true }); // reconnected
      },
      message: (m) => {
        if (m.type === "hello") {
          this.hello = m;
          this.dismissedProblem = -1; // the server may have been restarted
          void this.loadRecordings();
          void this.loadGallery();
          void this.loadWeather();
          this.outdated = m.protocol !== PROTOCOL_VERSION;
        } else if (m.type === "state") {
          const changed = this.engine && m.recordings_rev !== this.engine.recordings_rev;
          if (m.playback) this.position = m.playback.position_s;
          this.engine = m;
          if (!m.running) this.stats = this.meter = null;
          if (changed) void this.loadRecordings();
        } else if (m.type === "sstv") {
          const changed = this.sstv && m.gallery_rev !== this.sstv.gallery_rev;
          this.sstv = m;
          if (changed) void this.loadGallery();
        } else if (m.type === "meteor") {
          const changed = this.meteor && m.gallery_rev !== this.meteor.gallery_rev;
          this.meteor = m;
          if (changed) void this.loadWeather();
        } else if (m.type === "packets") {
          this.packets = m;
        } else if (m.type === "rds") {
          this.rds = m;
        } else if (m.type === "passes") {
          this.passes = m;
        } else if (m.type === "satellites") {
          this.satellites = m;
        } else if (m.type === "aircraft") {
          this.aircraft = m;
        } else if (m.type === "ships") {
          this.ships = m;
        } else if (m.type === "balloons") {
          this.balloons = m;
        } else if (m.type === "sensors") {
          this.sensors = m;
        } else if (m.type === "scan") {
          this.scan = m;
        } else if (m.type === "echoes") {
          this.echoes = m;
        } else if (m.type === "meter") {
          this.meter = m;
          if (m.clipped > CLIP_WARNING) this.showClipping();
        } else if (m.type === "stats") {
          this.stats = m;
          if (m.position_s !== null) this.position = m.position_s;
        }
      },
    });
  }

  disconnect(): void {
    this.connection?.close();
  }

  savePrefs(): void {
    try {
      localStorage.setItem(PREFS_KEY, JSON.stringify(this.prefs));
    } catch {
      // Storage may be blocked; the settings then last until the page is closed.
    }
  }

  private async send(command: Request): Promise<boolean> {
    this.notice = null;
    try {
      await this.connection?.request(command);
      return true;
    } catch (e) {
      // Problems with the source are part of the engine state and shown from there.
      if (e instanceof RequestError && !(e.code in SOURCE_PROBLEMS)) this.notice = e.message;
      return false;
    }
  }

  /** (Re)start the source. Naming a kind of radio returns from playback to its settings. */
  start(changes: Partial<SourceConfig> = {}): Promise<boolean> {
    if (!this.engine) return Promise.resolve(false);
    const current = changes.kind ? this.engine.live : this.engine.source;
    return this.send({ cmd: "start", source: { ...current, ...changes } });
  }

  /** Why the hardware settings can't be changed right now. */
  get locked(): "recording" | "playback" | null {
    if (this.engine?.recording?.iq) return "recording";
    return this.engine?.source.kind === "recording" ? "playback" : null;
  }

  playRecording(id: string): Promise<boolean> {
    return this.start({ kind: "recording", recording: id });
  }

  setPlayback(changes: { paused?: boolean; position_s?: number }): Promise<boolean> {
    if (changes.position_s !== undefined) this.position = changes.position_s;
    return this.send({ cmd: "playback", ...changes });
  }

  toggleRecording(): Promise<boolean> {
    if (this.engine?.recording) return this.send({ cmd: "stop_recording" });
    const what = this.engine?.source.kind === "recording" ? "audio" : this.prefs.record;
    return this.send({ cmd: "record", iq: what !== "audio", audio: what !== "iq" });
  }

  private async loadRecordings(): Promise<void> {
    try {
      this.recordings = await getJson<RecordingList>("/api/recordings");
      this.recordingsError = null;
    } catch (e) {
      this.recordingsError = `The recordings could not be loaded. ${e instanceof Error ? e.message : ""}`;
    }
  }

  private async loadGallery(): Promise<void> {
    try {
      this.gallery = await getJson<Gallery>("/api/sstv");
      this.galleryError = null;
    } catch (e) {
      this.galleryError = `The pictures could not be loaded. ${e instanceof Error ? e.message : ""}`;
    }
  }

  /** (This also makes radiokit look again whether SatDump is installed.) */
  async loadWeather(): Promise<void> {
    try {
      this.weather = await getJson<MeteorGallery>("/api/meteor");
      this.weatherError = null;
    } catch (e) {
      this.weatherError = `The images could not be loaded. ${e instanceof Error ? e.message : ""}`;
    }
  }

  /** Change what SSTV decoding does; it is independent of listening. */
  setSstv(changes: Partial<SstvSettings>): Promise<boolean> {
    if (!this.sstv) return Promise.resolve(false);
    const { on, freq, mode } = this.sstv;
    return this.send({ cmd: "sstv", settings: { on, freq, mode, ...changes } });
  }

  /** Set or forget where the antenna is. It is stored by radiokit on its own computer. */
  setLocation(location: Location | null): Promise<boolean> {
    return this.send({ cmd: "location", location });
  }

  setAutoRecord(on: boolean, min_elevation: number): Promise<boolean> {
    return this.send({ cmd: "auto_record", on, min_elevation });
  }

  /** Show or hide a satellite, or choose what to receive from it and when. */
  setSatellite(
    satellite: Satellite,
    changes: Partial<Pick<Satellite, "shown" | "downlink" | "auto_record" | "min_elevation">>,
  ): Promise<boolean> {
    const { id, shown, downlink } = satellite;
    return this.send({ cmd: "satellite", satellite: id, shown, downlink, ...changes });
  }

  /** Move a satellite up in the order that decides between overlapping passes, or down. */
  moveSatellite(id: string, by: -1 | 1): Promise<boolean> {
    const ids = (this.satellites?.satellites ?? []).map((s) => s.id);
    const from = ids.indexOf(id);
    ids.splice(from + by, 0, ...ids.splice(from, 1));
    return this.send({ cmd: "satellite_order", satellites: ids });
  }

  /** Receive a pass, now or when it begins, or don't, which also ends its recording. */
  receivePass(id: string, on: boolean): Promise<boolean> {
    return this.send({ cmd: "record_pass", pass_id: id, on });
  }

  updateOrbit(): Promise<boolean> {
    return this.send({ cmd: "update_orbit" });
  }

  /** Start tracking, which retunes the radio, or go back to what it received before. */
  setTracking(what: Tracked, on: boolean): Promise<boolean> {
    return this.send({ cmd: "track", on, what });
  }

  /** Search for weather balloons, also again, or listen for them at a frequency in Hz. */
  trackBalloons(freq: number | null): Promise<boolean> {
    return this.send({ cmd: "track", on: true, what: "balloons", ...(freq === null ? {} : { freq }) });
  }

  /** Listen for sensors in a band, by its id, or at a frequency in Hz. */
  listenForSensors(where: string | number): Promise<boolean> {
    const at = typeof where === "string" ? { band: where } : { freq: where };
    return this.send({ cmd: "track", on: true, what: "sensors", ...at });
  }

  /** Name a sensor, or mark it as one's own. radiokit stores it on its own computer. */
  setSensor(sensor: Sensor, changes: Partial<SensorSettings>): Promise<boolean> {
    return this.send({ cmd: "sensor", key: sensor.key, ...changes });
  }

  /** What else that the radio was asked to do ends if it is asked for `next`. */
  endedBy(next: Tracked | "scanning" | "meteors"): string {
    const listening = this.echoes && this.echoes.status !== "stopped";
    if (next !== "meteors" && listening) return " and ends listening for meteors";
    if (next !== "aircraft" && this.aircraft?.started_here) return " and ends aircraft tracking";
    if (next !== "ships" && this.ships?.started_here) return " and ends ship tracking";
    if (next !== "balloons" && this.balloons?.started_here) return " and ends balloon tracking";
    if (next !== "sensors" && this.sensors?.started_here) return " and ends listening for sensors";
    const scanning = this.scan && this.scan.status !== "stopped";
    if (next !== "scanning" && scanning) return " and ends scanning";
    return "";
  }

  /** The preset for aircraft voice, unless the user has replaced it with something unusable. */
  get airband(): Preset | null {
    return this.hello?.presets.find((p) => p.name === "airband") ?? null;
  }

  /** Use the radio for voice. That it is wanted elsewhere is what ends tracking. */
  async listenToAirband(): Promise<void> {
    if (this.airband && (await this.applyPreset(this.airband))) this.prefs.tab = "receiver";
  }

  /** Sweep a band, which retunes the radio. For the band being scanned: change the sensitivity. */
  startScanning(band: string | ScanRange, threshold_db: number): Promise<boolean> {
    return this.send({ cmd: "scan", on: true, band, threshold_db });
  }

  /** Go back to what the radio received before scanning. */
  stopScanning(): Promise<boolean> {
    return this.send({ cmd: "scan", on: false });
  }

  /** Listen for echoes of a transmitter from meteors, which retunes the radio. */
  startEchoes(target: EchoTarget): Promise<boolean> {
    if (typeof target === "string") return this.send({ cmd: "echoes", on: true, transmitter: target });
    return this.send({ cmd: "echoes", on: true, ...target });
  }

  /** Choose whether clips of probable meteors are saved. */
  setClips(settings: ClipSettings): Promise<boolean> {
    return this.send({ cmd: "clips", settings });
  }

  /** Go back to what the radio received before. */
  stopEchoes(): Promise<boolean> {
    return this.send({ cmd: "echoes", on: false });
  }

  clearScan(): Promise<boolean> {
    return this.send({ cmd: "scan_clear" });
  }

  /** Hide a channel in the scanner until the page is closed. */
  ignore(freq: number): void {
    this.ignored = [...this.ignored, freq];
  }

  showAgain(...freqs: number[]): void {
    this.ignored = this.ignored.filter((f) => !freqs.includes(f));
  }

  /** Listen to a channel that the scanner has found. Has to be called from a click or key press. */
  async listenTo(channel: ScanChannel, band: ScanBand): Promise<void> {
    if (!this.engine) return;
    const silent = this.audio === "off";
    await this.play();
    const noSound = this.notice;
    const done = await this.send({
      cmd: "listen",
      settings: {
        freq: channel.freq,
        mode: band.mode,
        bandwidth_hz: band.bandwidth_hz,
        squelch_db: null,
        deemphasis_us: this.engine.receiver.deemphasis_us,
      },
    });
    if (done) {
      this.notice = noSound;
      this.chosenStep = stepFor(band);
      this.prefs.tab = "receiver";
    } else if (silent) {
      await this.silence();
    }
  }

  /** Look for SSTV pictures in a recording, in the background. */
  findPictures(recording: string): Promise<boolean> {
    return this.send({ cmd: "sstv_file", recording });
  }

  stopFindingPictures(): Promise<boolean> {
    return this.send({ cmd: "sstv_cancel" });
  }

  /** Make weather images from a recording, in the background. */
  makeImages(recording: string): Promise<boolean> {
    return this.send({ cmd: "meteor", recording });
  }

  stopMakingImages(): Promise<boolean> {
    return this.send({ cmd: "meteor_cancel" });
  }

  /** Read the packets in a recording, in the background. */
  readPackets(recording: string): Promise<boolean> {
    return this.send({ cmd: "packets", recording });
  }

  stopReadingPackets(): Promise<boolean> {
    return this.send({ cmd: "packets_cancel" });
  }

  /** Delete for good. Only call these after the user has confirmed it. They return any problem. */
  deleteRecording(entry: RecordingEntry): Promise<string | null> {
    return this.delete(`/api/recordings/${encodeURIComponent(entry.id)}`);
  }

  deletePicture(picture: Picture): Promise<string | null> {
    return this.delete(pictureUrl(picture.id));
  }

  deleteWeather(id: string): Promise<string | null> {
    return this.delete(`/api/meteor/${encodeURIComponent(id)}`);
  }

  private async delete(url: string): Promise<string | null> {
    try {
      const response = await fetch(url, { method: "DELETE" });
      if (response.ok) return null;
      return ((await response.json()) as { message: string }).message;
    } catch {
      return "It could not be deleted: no connection to radiokit.";
    }
  }

  stop(): Promise<boolean> {
    return this.send({ cmd: "stop" });
  }

  /** Apply a preset's radio and receiver settings, keeping the current kind of source. */
  async applyPreset(preset: Preset): Promise<boolean> {
    if (!this.engine) return false;
    this.chosenStep = null;
    const done = await this.send({
      cmd: "start",
      source: { ...this.engine.live, ...preset.source },
      receiver: preset.receiver ?? { ...this.engine.receiver, freq: preset.freq },
    });
    if (!done || preset.decoder !== "sstv") return done;
    this.prefs.sstvOpen = true;
    return this.setSstv({ on: true, freq: preset.freq });
  }

  setCenter(center_freq: number): Promise<boolean> {
    return this.send({ cmd: "center", center_freq });
  }

  /** What is being received, including changes still on their way. */
  get receiver(): ReceiverSettings | null {
    return this.wanted ?? this.engine?.receiver ?? null;
  }

  get mode(): ModeInfo | null {
    return this.hello?.modes.find((m) => m.name === this.receiver?.mode) ?? null;
  }

  get bandwidth(): number {
    return this.receiver?.bandwidth_hz ?? this.mode?.default_bandwidth ?? 0;
  }

  get step(): number {
    return this.chosenStep ?? this.mode?.step ?? 1000;
  }

  /** Change receiver settings. Rapid calls are fine: only the latest values are sent. */
  receive(changes: Partial<ReceiverSettings>): void {
    if (!this.receiver) return;
    if (changes.mode && changes.mode !== this.receiver.mode) {
      changes = { bandwidth_hz: null, ...changes };
      this.chosenStep = null;
    }
    this.wanted = { ...this.receiver, ...changes };
    void this.receiverQueue.push(this.wanted);
  }

  setGain(gain: number | "auto"): void {
    void this.gainQueue.push(gain);
  }

  setPpm(ppm: number): Promise<boolean> {
    return this.send({ cmd: "ppm", ppm });
  }

  /** Switch the bias tee. Only pass `confirmed` after the user has seen the warning. */
  setBiasTee(on: boolean, confirmed = false): Promise<boolean> {
    return this.send({ cmd: "bias_tee", on, confirmed });
  }

  private showClipping(): void {
    this.clipping = true;
    clearTimeout(this.clipTimer);
    this.clipTimer = setTimeout(() => (this.clipping = false), 2000);
  }

  /** Start listening. Has to be called from a click or key press. */
  async play(): Promise<void> {
    if (this.audio !== "off") return;
    this.audio = "starting";
    this.player = null;
    try {
      const output = await AudioOutput.open(this.loudness, (s) => (this.player = s));
      this.output = output;
      this.connection?.sendAudioTo(output.port);
      this.audio = "on";
      await this.send({ cmd: "audio", on: true });
    } catch (e) {
      this.audio = "off";
      this.notice = `Sound could not be started: ${e instanceof Error ? e.message : String(e)}`;
    }
  }

  /** Stop listening. The radio keeps running. */
  async silence(): Promise<void> {
    const output = this.output;
    if (!output) return;
    this.output = null;
    this.audio = "off";
    this.player = null;
    void this.send({ cmd: "audio", on: false });
    await output.close();
    if (!this.output) this.connection?.sendAudioTo(null);
  }

  private get loudness(): number {
    return this.muted ? 0 : this.prefs.volume;
  }

  setVolume(volume: number): void {
    this.prefs.volume = Math.min(1, Math.max(0, volume));
    this.muted = false;
    this.output?.setVolume(this.loudness);
  }

  toggleMute(): void {
    this.muted = !this.muted;
    this.output?.setVolume(this.loudness);
  }

  setSpectrum(changes: Partial<SpectrumSettings>): Promise<boolean> {
    if (!this.engine) return Promise.resolve(false);
    return this.send({ cmd: "spectrum", settings: { ...this.engine.spectrum, ...changes } });
  }
}

export const radio = new Radio();
