/** Application state shared by the components. */

import { COLORMAPS, type ColormapName } from "./colormaps";
import { Connection, RequestError, type LinkStatus } from "./connection";
import {
  PROTOCOL_VERSION,
  SOURCE_PROBLEMS,
  type EngineState,
  type Hello,
  type Request,
  type Row,
  type SourceConfig,
  type SpectrumSettings,
  type Stats,
} from "./protocol";

/** Display settings, kept in this browser. */
export interface DisplayPrefs {
  colormap: ColormapName;
  autoRange: boolean;
  floor: number;
  ceiling: number;
  averaging: number;
}

const PREFS_KEY = "radiokit.display";
const DEFAULTS: DisplayPrefs = {
  colormap: "classic",
  autoRange: true,
  floor: -90,
  ceiling: -20,
  averaging: 0.6,
};

function loadPrefs(): DisplayPrefs {
  const prefs = { ...DEFAULTS };
  try {
    const saved = JSON.parse(localStorage.getItem(PREFS_KEY) ?? "{}") as Partial<DisplayPrefs>;
    if (COLORMAPS.some((c) => c.name === saved.colormap)) prefs.colormap = saved.colormap!;
    if (typeof saved.autoRange === "boolean") prefs.autoRange = saved.autoRange;
    for (const key of ["floor", "ceiling", "averaging"] as const) {
      if (Number.isFinite(saved[key])) prefs[key] = saved[key]!;
    }
  } catch {
    // Unreadable or blocked storage: use the defaults.
  }
  return prefs;
}

class Radio {
  link = $state<LinkStatus>("connecting");
  hello = $state.raw<Hello | null>(null);
  engine = $state.raw<EngineState | null>(null);
  stats = $state.raw<Stats | null>(null);
  /** Message about the last refused command, until dismissed or superseded. */
  notice = $state<string | null>(null);
  /** The page was loaded from a different version than the server now runs. */
  outdated = $state(false);
  prefs = $state<DisplayPrefs>(loadPrefs());

  /** Receives waterfall rows; set by the waterfall. Kept out of reactivity for speed. */
  onRow: ((row: Row) => void) | null = null;

  private connection: Connection | null = null;

  connect(): void {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    this.connection = new Connection(`${scheme}://${location.host}/ws`, {
      row: (row) => this.onRow?.(row),
      status: (status) => {
        this.link = status;
        if (status !== "open") this.stats = null;
      },
      message: (m) => {
        if (m.type === "hello") {
          this.hello = m;
          this.outdated = m.protocol !== PROTOCOL_VERSION;
        } else if (m.type === "state") {
          this.engine = m;
          if (!m.running) this.stats = null;
        } else {
          this.stats = m;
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

  start(changes: Partial<SourceConfig> = {}): Promise<boolean> {
    if (!this.engine) return Promise.resolve(false);
    return this.send({ cmd: "start", source: { ...this.engine.source, ...changes } });
  }

  stop(): Promise<boolean> {
    return this.send({ cmd: "stop" });
  }

  tune(center_freq: number): Promise<boolean> {
    return this.send({ cmd: "tune", center_freq });
  }

  setSpectrum(changes: Partial<SpectrumSettings>): Promise<boolean> {
    if (!this.engine) return Promise.resolve(false);
    return this.send({ cmd: "spectrum", settings: { ...this.engine.spectrum, ...changes } });
  }
}

export const radio = new Radio();
