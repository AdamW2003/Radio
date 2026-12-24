<script lang="ts">
  /** Which frequencies of a band are in use: a graph of the band and a list. */
  import { onDestroy, untrack } from "svelte";
  import { channelHighlight as highlight } from "../lib/highlight.svelte";
  import { SOURCE_PROBLEMS, type BandId, type ScanMode, type ScanSettings } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import { formatChannel, formatInterval, isSameBand, readRange } from "../lib/scanner";
  import ScannerGraph from "./ScannerGraph.svelte";
  import ScannerTable from "./ScannerTable.svelte";

  let busy = $state(false);
  let rangeProblem = $state<string | null>(null);
  let sensitivity = $state<number | null>(null); // until the radio has taken it over

  // Nothing is pointed at in a view that is gone. What was clicked stays.
  onDestroy(() => (highlight.hovered = highlight.focused = null));

  const info = $derived(radio.scan);
  const engine = $derived(radio.engine);
  const prefs = $derived(radio.prefs);
  const options = $derived(radio.hello?.scanner ?? null);
  const ready = $derived(radio.link === "open" && info !== null && options !== null && !busy);
  const live = $derived(radio.link === "open" && info?.status === "scanning");
  /** It has been started and not stopped, even if it has to wait. */
  const going = $derived(info !== null && info.status !== "stopped");
  const threshold = $derived(sensitivity ?? (going ? info!.threshold_db : prefs.scanThreshold));

  /** What the controls are set to, or what is wrong with it. */
  const wanted = $derived.by((): ScanSettings | string | null => {
    const common = { band: prefs.scanBand, threshold_db: threshold };
    if (prefs.scanBand !== "custom") return common;
    if (!options) return null;
    const range = readRange(
      { from: prefs.scanFrom, to: prefs.scanTo, mode: prefs.scanMode },
      options.custom,
    );
    return typeof range === "string" ? range : { ...common, ...range };
  });
  const same = $derived(
    typeof wanted !== "string" && info !== null && isSameBand(info.band, wanted),
  );
  // Results of another band than the one chosen are kept, but only shown when it is chosen again.
  const shown = $derived(info?.band && info.looks > 0 && (same || going) ? info : null);

  const all = $derived(shown?.channels ?? []);
  const channels = $derived(all.filter((c) => !radio.ignored.has(c.freq)));
  const ignored = $derived(all.filter((c) => radio.ignored.has(c.freq)).map((c) => c.freq));
  const highlighted = $derived.by(() => {
    const id = highlight.among(new Set(channels.map((c) => String(c.freq))));
    return id === null ? null : Number(id);
  });

  // Another page may have started a different band.
  const running = $derived(going ? info!.band : null);
  const runningId = $derived(running && `${running.id} ${running.start_hz} ${running.stop_hz} ${running.mode}`);
  $effect(() => {
    if (runningId === null) return;
    untrack(() => {
      const band = running!;
      prefs.scanBand = band.id;
      if (band.id !== "custom" || same) return;
      prefs.scanFrom = String(band.start_hz / 1e6);
      prefs.scanTo = String(band.stop_hz / 1e6);
      prefs.scanMode = band.mode;
    });
  });

  const clock = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });
  const count = (n: number) => (n === 1 ? "1 channel" : `${n} channels`);

  const heard = $derived(
    count(channels.length) + (ignored.length ? ` and ${ignored.length} ignored` : ""),
  );

  /** The one status: a word for it, and what else there is to say. */
  const status = $derived.by((): { word: string; text: string } => {
    if (radio.link !== "open") return { word: "Not connected", text: "" };
    switch (info?.status) {
      case "scanning":
        return {
          word: "Scanning",
          text: all.length ? `${heard} heard so far.` : "Nothing heard yet.",
        };
      case "paused":
        return {
          word: "Paused",
          text: "The radio is recording a space station pass. Scanning goes on afterwards.",
        };
      case "stopped":
        if (engine?.error) {
          return { word: SOURCE_PROBLEMS[engine.error.code] ?? "The radio stopped", text: "" };
        }
        return { word: "Stopped", text: info.problem ? `${info.problem}.` : "" };
      default:
        return { word: "Connecting", text: "" };
    }
  });

  const interval = $derived(
    shown?.band ? formatInterval(shown.interval_s, shown.band.continuous) : "",
  );
  const simulated = $derived(
    (shown?.source ?? engine?.source.kind) === "simulated" ? "Simulated radio" : null,
  );
  const target = $derived.by(() => {
    if (wanted === null || typeof wanted === "string") return "";
    const band = options?.bands.find((b) => b.id === wanted.band);
    const [from, to] = [band?.start_hz ?? wanted.start_hz!, band?.stop_hz ?? wanted.stop_hz!];
    return ` to ${from / 1e6}–${to / 1e6} MHz`;
  });

  async function run(command: () => Promise<unknown>) {
    busy = true;
    await command();
    busy = false;
  }

  async function start() {
    rangeProblem = typeof wanted === "string" ? wanted : null;
    if (wanted === null || typeof wanted === "string") return;
    const settings = wanted;
    await run(() => radio.startScanning(settings));
  }

  function chooseBand(id: BandId) {
    prefs.scanBand = id;
    rangeProblem = null;
    // A custom range has to be typed in first.
    if (live && id !== "custom") void start();
  }

  /** Several steps may follow each other faster than the radio answers: the last one counts. */
  let sending = false;
  async function changeSensitivity(value: number) {
    prefs.scanThreshold = sensitivity = value;
    if (sending) return; // the loop below goes on with it
    sending = true;
    let sent: number | null = null;
    while (live && info?.band && sensitivity !== null && sensitivity !== sent) {
      const { id, start_hz, stop_hz, mode } = info.band;
      const range = id === "custom" ? { start_hz, stop_hz, mode } : {};
      sent = sensitivity;
      if (!(await radio.startScanning({ band: id, threshold_db: sent, ...range }))) sent = null;
      if (sent === null) break;
    }
    sending = false;
    if (sent === null) sensitivity = null;
  }
  // The radio's own value counts again once it has arrived there.
  $effect(() => {
    if (!going || info?.threshold_db === sensitivity) untrack(() => sending || (sensitivity = null));
  });
</script>

<div class="head">
  <p data-testid="scan-status">
    <b role="status" class={{ on: live }}>{status.word}</b>
    {status.text}
    {#if !live && shown?.time}
      Not live: this is what was heard until {clock.format(shown.time * 1000)}.
    {/if}
    {#if live}<span class="muted" data-testid="interval">{interval}</span>{/if}
    {#if simulated}<span class="tag">{simulated}</span>{/if}
  </p>
  <div class="action">
    {#if going && (same || prefs.scanBand !== "custom")}
      <button disabled={!ready} onclick={() => run(() => radio.stopScanning())}>Stop scanning</button>
    {:else}
      {#if going}
        <button disabled={!ready} onclick={() => run(() => radio.stopScanning())}>Stop scanning</button>
      {/if}
      <span class="muted" id="scan-note">Retunes the radio{target}.</span>
      <button class="primary" disabled={!ready} aria-describedby="scan-note" onclick={start}>
        {going ? "Scan this range" : shown ? "Resume scanning" : "Start scanning"}
      </button>
    {/if}
  </div>
</div>

<form
  class="strip"
  aria-label="What to scan"
  onsubmit={(e) => {
    e.preventDefault();
    if (prefs.scanBand === "custom" && !(going && same)) void start();
  }}
>
  <label>
    Band
    <select
      value={prefs.scanBand}
      disabled={!ready}
      onchange={(e) => chooseBand(e.currentTarget.value as BandId)}
    >
      {#each options?.bands ?? [] as b (b.id)}
        <option value={b.id}>{b.label}, {b.start_hz / 1e6}–{b.stop_hz / 1e6} MHz</option>
      {/each}
      <option value="custom">Custom range</option>
    </select>
  </label>
  {#if prefs.scanBand === "custom"}
    <span class="range">
      <input
        class="num"
        type="text"
        inputmode="decimal"
        autocomplete="off"
        aria-label="From, MHz"
        aria-invalid={rangeProblem !== null}
        aria-describedby={rangeProblem ? "range-problem" : undefined}
        placeholder="from"
        maxlength="20"
        value={prefs.scanFrom}
        oninput={(e) => ((prefs.scanFrom = e.currentTarget.value), (rangeProblem = null))}
      />
      –
      <input
        class="num"
        type="text"
        inputmode="decimal"
        autocomplete="off"
        aria-label="To, MHz"
        aria-invalid={rangeProblem !== null}
        aria-describedby={rangeProblem ? "range-problem" : undefined}
        placeholder="to"
        maxlength="20"
        value={prefs.scanTo}
        oninput={(e) => ((prefs.scanTo = e.currentTarget.value), (rangeProblem = null))}
      />
      MHz
      <select
        aria-label="Mode of the custom range"
        value={prefs.scanMode}
        onchange={(e) => (prefs.scanMode = e.currentTarget.value as ScanMode)}
      >
        <option value="am">AM</option>
        <option value="nbfm">NBFM</option>
        <option value="wbfm">WBFM</option>
      </select>
      <!-- Enter in one of the fields starts, as the button above does. -->
      <button type="submit" class="unseen" tabindex="-1" aria-hidden="true">Start</button>
      {#if rangeProblem}
        <span class="problem" id="range-problem" role="alert">{rangeProblem}</span>
      {/if}
    </span>
  {/if}
  <label title="Signals this far above the noise count. Less finds weaker ones, and more false ones.">
    Sensitivity
    <input
      type="range"
      min={options?.threshold_db[0] ?? 6}
      max={options?.threshold_db[1] ?? 40}
      value={threshold}
      disabled={!ready}
      aria-valuetext="{threshold} dB above the noise"
      oninput={(e) => (sensitivity = Number(e.currentTarget.value))}
      onchange={(e) => changeSensitivity(Number(e.currentTarget.value))}
    />
    <span class="num" data-testid="threshold">{threshold} dB</span> above the noise
  </label>
  <button class="clear" type="button" disabled={!ready || !shown} onclick={() => run(() => radio.clearScan())}>
    Clear results
  </button>
</form>

{#if live && radio.clipping}
  <p class="clipping" role="alert">
    Signal is clipping, which creates false signals. Lower the gain in the Receiver tab: that doesn't
    stop scanning.
  </p>
{/if}

{#if shown?.spectrum && shown.band}
  <ScannerGraph band={shown.band} spectrum={shown.spectrum} {channels} {highlighted} {live} />
{/if}
<div class="list">
  {#if channels.length}
    <ScannerTable
      {channels}
      {highlighted}
      {live}
      time={shown?.time ?? null}
      disabled={!ready}
      onlisten={(freq) => run(() => radio.listenToChannel(freq))}
    />
  {:else if !shown}
    <p class="empty">
      The scanner goes through a band, lists the frequencies in use and counts how often each was heard.
      Click <b>Listen</b> beside one to hear it.
    </p>
  {/if}
  {#if ignored.length}
    <div class="ignored" role="group" aria-label="Ignored channels">
      Ignored:
      {#each ignored as freq (freq)}
        <button
          aria-label="Show {formatChannel(freq)} MHz again"
          title="Show it again"
          onclick={() => radio.ignored.delete(freq)}><span class="num">{formatChannel(freq)}</span></button
        >
      {/each}
      <button onclick={() => ignored.forEach((f) => radio.ignored.delete(f))}>Show all again</button>
    </div>
  {/if}
  <p class="limits">
    The radio looks at each frequency only briefly, so short transmissions are missed. “Not heard” doesn't
    mean unused, and nothing here tells who is transmitting. Laws on listening differ by country.
  </p>
</div>

<style>
  .head {
    display: flex;
    align-items: center;
    gap: 14px;
    min-height: 44px;
    padding: 6px 12px;
    background: var(--panel);
    border-bottom: 1px solid var(--line);
  }

  .head p {
    margin: 0;
  }

  .on {
    color: var(--accent);
  }

  .muted {
    color: var(--muted);
  }

  .tag {
    margin-left: 6px;
    padding: 1px 6px;
    border: 1px solid var(--line);
    border-radius: 3px;
    color: var(--muted);
    white-space: nowrap;
  }

  .action {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-left: auto;
    white-space: nowrap;
  }

  label,
  .range {
    display: flex;
    align-items: center;
    gap: 7px;
  }

  .range {
    position: relative;
  }

  .range input {
    width: 84px;
    text-align: right;
  }

  .range input[aria-invalid="true"] {
    border-color: var(--bad);
  }

  .problem {
    position: absolute;
    z-index: 3;
    top: calc(100% + 4px);
    left: 0;
    padding: 4px 8px;
    background: var(--bad-bg);
    border: 1px solid var(--bad);
    border-radius: 4px;
    color: var(--bad);
  }

  label input[type="range"] {
    width: 110px;
  }

  .clear {
    margin-left: auto;
  }

  .clipping {
    margin: 0;
    padding: 6px 12px;
    background: var(--bad-bg);
    border-bottom: 1px solid var(--bad);
  }

  .list {
    flex: 1;
    min-height: 0;
    overflow: auto;
    background: var(--panel);
  }

  .empty,
  .limits,
  .ignored {
    margin: 0;
    padding: 10px 12px;
  }

  .limits {
    max-width: 110ch;
    color: var(--muted);
  }

  .ignored {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
    border-top: 1px solid var(--line);
  }

  .ignored button {
    height: 24px;
  }

  .unseen {
    position: absolute;
    clip-path: inset(50%);
    width: 1px;
    height: 1px;
    padding: 0;
    overflow: hidden;
  }
</style>
