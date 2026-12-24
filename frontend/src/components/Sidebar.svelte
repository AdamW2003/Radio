<script lang="ts">
  import { COLORMAPS } from "../lib/colormaps";
  import { formatRate, formatSpan } from "../lib/format";
  import type { SourceKind } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";

  const engine = $derived(radio.engine);
  const hello = $derived(radio.hello);
  const prefs = $derived(radio.prefs);
  const ready = $derived(radio.link === "open" && engine !== null && hello !== null);

  // The preset the radio is currently set to, judged by its settings.
  const preset = $derived(
    hello?.presets.find(
      (p) =>
        p.source.center_freq === engine?.source.center_freq &&
        p.source.sample_rate === engine.source.sample_rate &&
        p.source.direct_sampling === engine.source.direct_sampling,
    ),
  );
  const offset = $derived(preset ? preset.source.center_freq - preset.freq : 0);

  // Rates from a preset or the command line may not be in the list.
  const rates = $derived.by(() => {
    const list = hello?.sample_rates ?? [];
    const current = engine?.source.sample_rate;
    if (current === undefined || list.some((r) => r.rate === current)) return list;
    return [...list, { rate: current, reliable: true }].sort((a, b) => a.rate - b.rate);
  });

  let speed = $state<number | null>(null); // while the slider is being dragged

  function applyPreset(name: string) {
    const chosen = hello?.presets.find((p) => p.name === name);
    if (chosen) void radio.start(chosen.source);
  }

  function setFloor(value: number) {
    prefs.autoRange = false;
    prefs.floor = value;
    prefs.ceiling = Math.max(prefs.ceiling, value + 10);
  }

  function setCeiling(value: number) {
    prefs.autoRange = false;
    prefs.ceiling = value;
    prefs.floor = Math.min(prefs.floor, value - 10);
  }

  function changeSource(e: Event & { currentTarget: HTMLSelectElement }) {
    void radio.start({ kind: e.currentTarget.value as SourceKind });
  }
</script>

<aside>
  <section aria-labelledby="source-title">
    <h2 id="source-title">Radio</h2>
    <label>
      Source
      <select value={engine?.source.kind} disabled={!ready} onchange={changeSource}>
        <option value="rtlsdr">RTL-SDR dongle</option>
        <option value="simulated">Simulated radio</option>
      </select>
    </label>
    <label>
      Preset
      <select
        value={preset?.name ?? ""}
        disabled={!ready}
        onchange={(e) => applyPreset(e.currentTarget.value)}
      >
        <option value="" disabled>Custom</option>
        {#each hello?.presets ?? [] as p (p.name)}
          <option value={p.name} title={p.description}>{p.name}</option>
        {/each}
      </select>
    </label>
    {#if offset}
      <p>
        Tuned {formatSpan(Math.abs(offset))} {offset > 0 ? "above" : "below"} the preset's frequency
        to keep the spike at the center clear of it.
      </p>
    {/if}
    <label>
      Sample rate
      <select
        value={engine?.source.sample_rate}
        disabled={!ready}
        onchange={(e) => radio.start({ sample_rate: Number(e.currentTarget.value) })}
      >
        {#each rates as r (r.rate)}
          <option value={r.rate}>{formatRate(r.rate)}{r.reliable ? "" : " (may drop)"}</option>
        {/each}
      </select>
    </label>
    {#if engine?.running}
      <button disabled={!ready} onclick={() => radio.stop()}>Stop</button>
    {:else}
      <button class="primary" disabled={!ready} onclick={() => radio.start()}>Start</button>
    {/if}
  </section>

  <section aria-labelledby="display-title">
    <h2 id="display-title">Display</h2>
    <label>
      FFT size
      <select
        value={engine?.spectrum.nfft}
        disabled={!ready}
        onchange={(e) => radio.setSpectrum({ nfft: Number(e.currentTarget.value) })}
      >
        {#each hello?.fft_sizes ?? [] as n (n)}<option value={n}>{n}</option>{/each}
      </select>
    </label>
    <label class="slider">
      <span>Speed <span class="num value">{speed ?? engine?.spectrum.rows_per_s ?? "–"} rows/s</span></span>
      <input
        type="range"
        min={hello?.rows_per_s[0] ?? 5}
        max={hello?.rows_per_s[1] ?? 100}
        step="5"
        value={speed ?? engine?.spectrum.rows_per_s ?? 30}
        disabled={!ready}
        oninput={(e) => (speed = Number(e.currentTarget.value))}
        onchange={async (e) => {
          await radio.setSpectrum({ rows_per_s: Number(e.currentTarget.value) });
          speed = null;
        }}
      />
    </label>
    <label class="slider">
      <span>Trace averaging <span class="num value">{Math.round(prefs.averaging * 100)}%</span></span>
      <input type="range" min="0" max="0.95" step="0.05" bind:value={radio.prefs.averaging} />
    </label>
    <label>
      Colors
      <select bind:value={radio.prefs.colormap}>
        {#each COLORMAPS as c (c.name)}<option value={c.name}>{c.label}</option>{/each}
      </select>
    </label>
    <label class="check">
      <input type="checkbox" bind:checked={radio.prefs.autoRange} /> Auto range
    </label>
    <label class="slider">
      <span>Ceiling <span class="num value">{Math.round(prefs.ceiling)} dB</span></span>
      <input
        type="range"
        min="-110"
        max="10"
        value={prefs.ceiling}
        oninput={(e) => setCeiling(Number(e.currentTarget.value))}
      />
    </label>
    <label class="slider">
      <span>Floor <span class="num value">{Math.round(prefs.floor)} dB</span></span>
      <input
        type="range"
        min="-130"
        max="0"
        value={prefs.floor}
        oninput={(e) => setFloor(Number(e.currentTarget.value))}
      />
    </label>
  </section>
</aside>

<style>
  aside {
    grid-area: side;
    background: var(--panel);
    border-left: 1px solid var(--line);
    overflow-y: auto;
  }

  section {
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 12px;
  }

  section + section {
    border-top: 1px solid var(--line);
  }

  h2 {
    margin: 0;
    font-size: 13px;
    font-weight: 600;
  }

  p {
    margin: 0;
    color: var(--muted);
  }

  label {
    display: grid;
    grid-template-columns: 88px minmax(0, 1fr);
    align-items: center;
    color: var(--muted);
  }

  label.slider {
    display: block;
  }

  label.slider > span {
    display: flex;
    justify-content: space-between;
  }

  label.check {
    display: flex;
    gap: 8px;
    color: var(--text);
  }

  .value,
  select {
    color: var(--text);
  }
</style>
