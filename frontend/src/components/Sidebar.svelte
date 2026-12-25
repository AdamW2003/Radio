<script lang="ts">
  import { COLORMAPS } from "../lib/colormaps";
  import { formatFreqInput, formatRate, parseFreq } from "../lib/format";
  import type { SourceKind } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import BiasTee from "./BiasTee.svelte";
  import DipoleLeg from "./DipoleLeg.svelte";
  import ReceiverControls from "./ReceiverControls.svelte";

  /** Marks recordings among the values of the source list. */
  const RECORDING = "recording:";

  const engine = $derived(radio.engine);
  const hello = $derived(radio.hello);
  const prefs = $derived(radio.prefs);
  const ready = $derived(radio.link === "open" && engine !== null && hello !== null);
  const locked = $derived(radio.locked);

  // Recordings that can be opened, including the open one even if its file is gone.
  const playable = $derived.by(() => {
    const list = (radio.recordings?.recordings ?? []).filter((r) => r.kind === "iq" && !r.problem);
    const open = engine?.source.recording;
    if (!open || list.some((r) => r.id === open)) return list;
    return [{ id: open, name: open.replace(".sigmf-meta", "") }, ...list];
  });

  // The preset the radio is currently set to, judged by its settings.
  const preset = $derived(
    hello?.presets.find(
      (p) =>
        p.source.center_freq === engine?.source.center_freq &&
        p.source.sample_rate === engine.source.sample_rate &&
        p.source.direct_sampling === engine.source.direct_sampling &&
        (!p.receiver ||
          (p.receiver.freq === radio.receiver?.freq &&
            p.receiver.mode === radio.receiver.mode &&
            p.receiver.deemphasis_us === radio.receiver.deemphasis_us)),
    ),
  );

  const tuner = $derived(engine?.tuner ?? null);
  const gains = $derived(tuner?.gains_db ?? []);
  const gainWorks = $derived(ready && !locked && tuner !== null && tuner.gain_works && gains.length > 0);
  let gainIndex = $state<number | null>(null); // while the slider is being dragged
  const shownGain = $derived(
    gainIndex !== null ? gains[gainIndex]! : (tuner?.gain_db ?? gains[gains.length >> 1] ?? 0),
  );

  // Rates from a preset or the command line may not be in the list.
  const rates = $derived.by(() => {
    const list = hello?.sample_rates ?? [];
    const current = engine?.source.sample_rate;
    if (current === undefined || list.some((r) => r.rate === current)) return list;
    return [...list, { rate: current, reliable: true }].sort((a, b) => a.rate - b.rate);
  });

  /** What is listened to, or the band if that is outside it. */
  const listening = $derived.by(() => {
    if (!engine) return null;
    const { center_freq, sample_rate } = engine.source;
    const freq = radio.receiver?.freq ?? center_freq;
    return Math.abs(freq - center_freq) <= sample_rate / 2 ? freq : center_freq;
  });

  let speed = $state<number | null>(null); // while the slider is being dragged

  function applyPreset(name: string) {
    const chosen = hello?.presets.find((p) => p.name === name);
    if (chosen) void radio.applyPreset(chosen);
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

  function changeCenter(e: Event & { currentTarget: HTMLInputElement }) {
    const hz = parseFreq(e.currentTarget.value);
    if (hz === null) e.currentTarget.value = formatFreqInput(engine!.source.center_freq);
    else void radio.setCenter(hz);
  }

  function changePpm(e: Event & { currentTarget: HTMLInputElement }) {
    const ppm = Math.round(e.currentTarget.valueAsNumber);
    if (Number.isFinite(ppm) && Math.abs(ppm) <= 200) void radio.setPpm(ppm);
    else e.currentTarget.value = String(engine!.source.ppm);
  }

  function changeSource(e: Event & { currentTarget: HTMLSelectElement }) {
    const value = e.currentTarget.value;
    if (value.startsWith(RECORDING)) void radio.playRecording(value.slice(RECORDING.length));
    else void radio.start({ kind: value as SourceKind });
  }
</script>

<aside>
  <section aria-labelledby="source-title">
    <h2 id="source-title">Radio</h2>
    <p><DipoleLeg freq={listening} /></p>
    {#if locked === "recording"}
      <p class="lock" data-testid="lock">
        Source, sample rate, center, gain and correction are locked while recording IQ. You can
        still tune inside the band.
      </p>
    {/if}
    <label>
      Source
      <select
        value={engine?.source.recording ? RECORDING + engine.source.recording : engine?.source.kind}
        disabled={!ready || locked === "recording"}
        onchange={changeSource}
      >
        <option value="rtlsdr">RTL-SDR dongle</option>
        <option value="simulated">Simulated radio</option>
        {#if playable.length}
          <optgroup label="IQ recordings">
            {#each playable as r (r.id)}<option value={RECORDING + r.id}>{r.name}</option>{/each}
          </optgroup>
        {/if}
      </select>
    </label>
    <label>
      Preset
      <select
        value={preset?.name ?? ""}
        disabled={!ready || locked !== null}
        onchange={(e) => applyPreset(e.currentTarget.value)}
      >
        <option value="" disabled>Custom</option>
        {#each hello?.presets ?? [] as p (p.name)}
          <option value={p.name} title={p.description}>{p.name}</option>
        {/each}
      </select>
    </label>
    <label>
      Sample rate
      <select
        value={engine?.source.sample_rate}
        disabled={!ready || locked !== null}
        onchange={(e) => radio.start({ sample_rate: Number(e.currentTarget.value) })}
      >
        {#each rates as r (r.rate)}
          <option value={r.rate}>{formatRate(r.rate)}{r.reliable ? "" : " (may drop)"}</option>
        {/each}
      </select>
    </label>
    <label>
      Center
      <span class="field">
        <input
          class="num"
          type="text"
          value={engine ? formatFreqInput(engine.source.center_freq) : ""}
          disabled={!ready || locked !== null}
          onchange={changeCenter}
        />
        MHz
      </span>
    </label>

    {#if locked === "playback"}
      <p>These come from the recording. You can tune inside its band.</p>
    {:else if engine && engine.source.kind !== "rtlsdr"}
      <p>Gain, correction and bias tee need a dongle.</p>
    {:else if tuner && !tuner.gain_works}
      <p>Gain has no effect with direct sampling.</p>
    {/if}
    <label class="check">
      <input
        type="checkbox"
        checked={tuner ? tuner.gain_db === null : engine?.source.gain === "auto"}
        disabled={!gainWorks}
        onchange={(e) => radio.setGain(e.currentTarget.checked ? "auto" : shownGain)}
      />
      Automatic gain
    </label>
    <label class="slider">
      <span>
        Gain
        <span class="num value" data-testid="gain">
          {!tuner ? "–" : tuner.gain_db === null && gainIndex === null ? "auto" : `${shownGain} dB`}
        </span>
      </span>
      <input
        type="range"
        min="0"
        max={Math.max(1, gains.length - 1)}
        aria-valuetext="{shownGain} dB"
        value={gainIndex ?? Math.max(0, gains.indexOf(shownGain))}
        disabled={!gainWorks}
        oninput={(e) => {
          gainIndex = Number(e.currentTarget.value);
          radio.setGain(gains[gainIndex]!);
        }}
        onchange={() => (gainIndex = null)}
      />
    </label>
    <label>
      Correction
      <span class="field">
        <input
          class="num"
          type="number"
          min="-200"
          max="200"
          value={engine?.source.ppm ?? 0}
          disabled={!ready || locked !== null || engine?.source.kind !== "rtlsdr"}
          onchange={changePpm}
        />
        ppm
      </span>
    </label>
    <BiasTee />

    {#if engine?.running}
      <button disabled={!ready} onclick={() => radio.stop()}>Stop radio</button>
    {:else}
      <button class="primary" disabled={!ready} onclick={() => radio.start()}>Start radio</button>
    {/if}
  </section>

  <ReceiverControls />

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
    flex: none;
    width: 264px;
    background: var(--panel);
    border-left: 1px solid var(--line);
    overflow-y: auto;
  }

  .lock {
    color: var(--accent);
  }

  .field {
    display: flex;
    gap: 6px;
    align-items: center;
  }

  .field input {
    width: 100%;
    min-width: 0;
    text-align: right;
  }
</style>
