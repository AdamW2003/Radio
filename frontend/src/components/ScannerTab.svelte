<script lang="ts">
  /** Which frequencies of a band are in use: a graph and a table. */
  import { onDestroy } from "svelte";
  import { formatFreqInput, formatKHz, parseFreq } from "../lib/format";
  import { channelHighlight } from "../lib/highlight.svelte";
  import { SOURCE_PROBLEMS, type ScanMode, type ScanRange } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import {
    checkRange, describeBand, formatChannel, formatPace, isSelected, MODE_LABELS,
  } from "../lib/scanner"; // prettier-ignore
  import DipoleLeg from "./DipoleLeg.svelte";
  import ScannerGraph from "./ScannerGraph.svelte";
  import ScannerTable from "./ScannerTable.svelte";

  let busy = $state(false);

  // Nothing is pointed at in a view that is gone. What was clicked stays.
  onDestroy(() => (channelHighlight.hovered = channelHighlight.focused = null));

  const scan = $derived(radio.scan);
  const engine = $derived(radio.engine);
  const options = $derived(radio.hello?.scan ?? null);
  const connected = $derived(radio.link === "open");
  const ready = $derived(connected && scan !== null && engine !== null && options !== null && !busy);
  const status = $derived(scan?.status ?? "stopped");
  const live = $derived(connected && status === "scanning");
  const band = $derived(scan?.band ?? null);

  const found = $derived(scan?.channels ?? []);
  const ignored = $derived(found.filter((c) => radio.ignored.includes(c.freq)));
  const channels = $derived(found.filter((c) => !radio.ignored.includes(c.freq)));
  const highlighted = $derived(channelHighlight.among(new Set(channels.map((c) => String(c.freq)))));

  // -- what to scan --
  const prefs = radio.prefs;
  const custom = $derived(prefs.scanBand === "custom");
  const preset = $derived(
    custom || !options
      ? null
      : (options.bands.find((b) => b.id === prefs.scanBand) ?? options.bands[0] ?? null),
  );
  const selected = $derived(custom ? "custom" : (preset?.id ?? ""));
  const threshold = $derived(
    (live ? scan?.threshold_db : prefs.scanThreshold) ?? options?.default_threshold_db ?? 10,
  );
  let dragged = $state<number | null>(null); // while the slider is being moved

  // Follow what is being scanned, perhaps started from another window.
  const running = $derived(status !== "stopped" && band ? JSON.stringify(band) : null);
  $effect(() => {
    if (!running) return;
    const b = JSON.parse(running) as NonNullable<typeof band>;
    prefs.scanBand = b.id;
    if (b.id === "custom") {
      prefs.scanRange = { start: b.start, stop: b.stop, mode: b.mode, spacing: b.spacing };
      from = to = null;
    }
  });

  let from = $state<string | null>(null); // as typed; null = as stored
  let to = $state<string | null>(null);
  const range = $derived<ScanRange>({
    ...prefs.scanRange,
    start: from === null ? prefs.scanRange.start : (parseFreq(from) ?? NaN),
    stop: to === null ? prefs.scanRange.stop : (parseFreq(to) ?? NaN),
  });
  const spacings = $derived(options?.custom.spacings[range.mode] ?? []);
  const spacing = $derived(range.spacing ?? spacings[0] ?? null);
  const mistake = $derived(custom && options ? checkRange(range, options.custom) : null);
  /** The middle of what is selected. */
  const middle = $derived.by(() => {
    const { start, stop } = custom ? range : (preset ?? { start: NaN, stop: NaN });
    return mistake ? null : (start + stop) / 2 || null;
  });
  /** The results shown are of the band that is selected. */
  const same = $derived(band !== null && isSelected(band, selected, { ...range, spacing }));

  async function run(command: () => Promise<unknown>) {
    busy = true;
    await command();
    busy = false;
  }

  function start() {
    if (custom) {
      if (mistake) return;
      prefs.scanRange = { ...range, spacing };
      from = to = null;
      void run(() => radio.startScanning($state.snapshot(prefs.scanRange), threshold));
    } else if (preset) {
      void run(() => radio.startScanning(preset.id, threshold));
    }
  }

  function setThreshold(db: number) {
    prefs.scanThreshold = db;
    dragged = null;
    // For the band being scanned, not for one that is only selected.
    if (status !== "stopped" && band) {
      const { id, start, stop, mode, spacing } = band;
      void radio.startScanning(id === "custom" ? { start, stop, mode, spacing } : id, db);
    }
  }

  // -- status --
  const clock = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });
  const count = $derived(
    `${channels.length} ${channels.length === 1 ? "frequency" : "frequencies"} heard` +
      (ignored.length ? `, ${ignored.length} ignored` : ""),
  );
  /** The one status: a word for it, and what else there is to say. */
  const summary = $derived.by((): { word: string; text: string } => {
    if (!connected) return { word: "Not connected", text: "" };
    if (!scan || !engine) return { word: "Connecting", text: "" };
    const pace = formatPace(scan);
    switch (status) {
      case "scanning":
        return { word: "Scanning", text: `${found.length ? count : "Nothing heard yet"}. ${pace}` };
      case "paused":
        return {
          word: "Paused",
          text: "The radio is recording a space station pass. Scanning goes on afterwards.",
        };
      default:
        if (engine.error) return { word: SOURCE_PROBLEMS[engine.error.code] ?? "The radio stopped", text: "" };
        return { word: "Stopped", text: scan.problem ?? "" };
    }
  });
</script>

<div class="head">
  <p data-testid="scan-status">
    <b role="status" class={{ on: live }}>{summary.word}</b>
    {summary.text}
    {#if !live && scan?.looks && scan.time}
      Not live: this is what was heard until {clock.format(scan.time * 1000)}.
    {/if}
    {#if (scan?.source ?? engine?.source.kind) === "simulated"}<span class="tag">Simulated radio</span>{/if}
  </p>
  {#if live && radio.clipping}
    <p class="clipping" role="alert">
      Signal is clipping, which can invent signals: lower the gain (Receiver tab)
    </p>
  {/if}
  <DipoleLeg freq={middle} />
  <div class="action">
    {#if status === "stopped" || !same}
      <span class="muted" id="scan-note">
        {#if band && !same}Starts a new list.{/if}
        {#if status === "stopped"}
          Retunes the radio{radio.endedBy("scanning")}.
        {/if}
      </span>
      <button
        class="primary"
        disabled={!ready || status === "paused" || mistake !== null}
        aria-describedby="scan-note"
        onclick={start}
      >
        {status !== "stopped" ? "Scan this band" : same && scan?.looks ? "Resume scanning" : "Start scanning"}
      </button>
    {/if}
    {#if status !== "stopped"}
      <button disabled={!connected || busy} onclick={() => run(() => radio.stopScanning())}>
        Stop scanning
      </button>
    {/if}
  </div>
</div>

<div class="body">
  <div class="results">
    <ScannerGraph {scan} {channels} {highlighted} {live} />
    {#if band && channels.length}
      <ScannerTable {channels} {band} {highlighted} {live} now={scan?.time ?? 0} />
    {:else}
      <p class="empty">
        {#if ignored.length}
          All frequencies that were heard are ignored.
        {:else if scan?.looks}
          Nothing heard in {scan.looks} {scan.looks === 1 ? "look" : "looks"}. That doesn't mean that the
          band is unused.
        {:else}
          Frequencies on which something is heard appear here.
        {/if}
      </p>
    {/if}
  </div>

  <aside aria-label="Scanner settings">
    <section>
      <label>
        Band
        <select
          value={selected}
          disabled={!options}
          onchange={(e) => (prefs.scanBand = e.currentTarget.value)}
        >
          {#each options?.bands ?? [] as b (b.id)}
            <option value={b.id}>{b.name}</option>
          {/each}
          <option value="custom">Custom range</option>
        </select>
      </label>
      {#if custom}
        {@render edge("From", from ?? formatFreqInput(prefs.scanRange.start), (v) => (from = v))}
        {@render edge("To", to ?? formatFreqInput(prefs.scanRange.stop), (v) => (to = v))}
        <label>
          Mode
          <select
            value={range.mode}
            onchange={(e) => {
              prefs.scanRange.mode = e.currentTarget.value as ScanMode;
              prefs.scanRange.spacing = null;
            }}
          >
            {#each Object.entries(MODE_LABELS) as [mode, label] (mode)}
              <option value={mode}>{label}</option>
            {/each}
          </select>
        </label>
        <label>
          Channels
          <select
            value={spacing}
            onchange={(e) => (prefs.scanRange.spacing = Number(e.currentTarget.value))}
          >
            {#each spacings as s (s)}
              <option value={s}>every {formatKHz(s)}</option>
            {/each}
          </select>
        </label>
        {#if mistake}<p class="bad" id="range-error" role="alert">{mistake}</p>{/if}
      {:else if preset}
        <p>{describeBand(preset)}.</p>
      {/if}
      <label class="slider">
        <span>
          Sensitivity
          <span class="value">{dragged ?? threshold} dB above the noise</span>
        </span>
        <input
          type="range"
          aria-valuetext="{dragged ?? threshold} dB above the noise"
          min={options?.threshold_db[0] ?? 6}
          max={options?.threshold_db[1] ?? 40}
          step="1"
          value={dragged ?? threshold}
          disabled={!ready}
          oninput={(e) => (dragged = Number(e.currentTarget.value))}
          onchange={(e) => setThreshold(Number(e.currentTarget.value))}
        />
      </label>
      <p>Further left, weaker signals count too, and more interference.</p>
      <div>
        <button disabled={!ready || !scan?.looks} onclick={() => run(() => radio.clearScan())}>
          Clear results
        </button>
      </div>
    </section>

    {#if band && ignored.length}
      <section aria-labelledby="ignored-title">
        <h2 id="ignored-title">Ignored</h2>
        <div class="buttons">
          {#each ignored as c (c.freq)}
            <button
              aria-label="Show {formatChannel(c.freq, band)} MHz again"
              title="Show it again"
              onclick={() => radio.showAgain(c.freq)}
            >
              <span class="num">{formatChannel(c.freq, band)}</span> Show
            </button>
          {/each}
          {#if ignored.length > 1}
            <button onclick={() => radio.showAgain(...ignored.map((c) => c.freq))}>Show all</button>
          {/if}
        </div>
      </section>
    {/if}

    <section aria-labelledby="limits-title">
      <h2 id="limits-title">What this can tell</h2>
      <p>
        The radio looks at each frequency only briefly, so it misses short transmissions.
        <b>Heard</b> says in how many of the looks there was a signal, not how much of the time.
        A frequency that isn't listed may still be in use.
      </p>
      <p>
        <b>Always on</b> means heard in nearly every look. That is often a broadcast, a beacon or
        interference made by the dongle itself; the scanner can't tell which.
      </p>
      {#if (band ?? preset)?.id === "airband"}
        <p>
          The frequency shown is the one to tune to. The names of 8.33 kHz channels differ a little: the
          channel called 118.010 is on 118.0083 MHz.
        </p>
      {/if}
      <p>What you may listen to depends on where you are. See the legal note in the README.</p>
    </section>
  </aside>
</div>

{#snippet edge(name: string, value: string, set: (v: string) => void)}
  <label>
    {name}
    <span class="field">
      <input
        class="num"
        type="text"
        inputmode="decimal"
        autocomplete="off"
        spellcheck="false"
        aria-invalid={mistake !== null}
        aria-describedby={mistake ? "range-error" : undefined}
        {value}
        oninput={(e) => set(e.currentTarget.value)}
        onkeydown={(e) => e.key === "Enter" && ready && status !== "paused" && start()}
      />
      MHz
    </span>
  </label>
{/snippet}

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

  @media (max-width: 600px) {
    .head {
      flex-wrap: wrap;
      gap: 6px 14px;
    }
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

  .bad,
  .clipping {
    color: var(--bad);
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

  /* The note and the buttons are too long for one line of a narrow window. */
  @media (max-width: 900px) {
    .action {
      flex-wrap: wrap;
      justify-content: flex-end;
    }

    .action .muted {
      white-space: normal;
    }
  }

  .body {
    display: flex;
    flex: 1;
    min-height: 0;
  }

  .results {
    display: flex;
    flex: 1;
    flex-direction: column;
    min-width: 0;
  }

  .empty {
    margin: 0;
    padding: 16px 12px;
    color: var(--muted);
  }

  aside {
    flex: none;
    width: 300px;
    background: var(--panel);
    border-left: 1px solid var(--line);
    overflow-y: auto;
  }

  aside b {
    color: var(--text);
  }

  .field {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .field input {
    width: 124px;
    color: var(--text);
    text-align: right;
  }

  .field input[aria-invalid="true"] {
    border-color: var(--bad);
  }

  .buttons {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
</style>
