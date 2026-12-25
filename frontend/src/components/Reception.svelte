<script lang="ts">
  /** The pass that has the radio: what is measured, and how long it goes on. */
  import { formatBytes, formatCountdown, formatFreqInput } from "../lib/format";
  import type { Receiving, SatellitePass, SatelliteState } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import { dopplerHz, fixAt, formatShift, recordingBytes } from "../lib/satellites";

  interface Props {
    receiving: Receiving;
    info: SatelliteState;
    pass: SatellitePass | null;
    /** Milliseconds. */
    now: number;
  }
  let { receiving, info, pass, now }: Props = $props();

  /** Less than this can be chance. */
  const VISIBLE_DB = 1;
  const FULL_SCALE_DB = 25;

  const satellite = $derived(info.satellites.find((s) => s.id === receiving.satellite)!);
  const link = $derived(satellite.downlinks.find((d) => d.id === receiving.downlink)!);
  const fix = $derived(satellite.track && fixAt(satellite.track, now / 1000));
  const progress = $derived(radio.stats?.recording ?? null);
  const snr = $derived(radio.meter?.snr_db ?? null);
  const end = $derived(pass ? Date.parse(pass.set) : Date.parse(receiving.until));
  const left = $derived((end - now) / 1000);
</script>

<section class="reception" aria-labelledby="reception-title" data-testid="reception">
  <h2 id="reception-title">
    <span class={{ dot: receiving.recording }} aria-hidden="true"></span>
    {receiving.recording ? "Recording" : "Tuned to"}
    {satellite.name}
  </h2>
  <dl>
    <dt>Frequency</dt>
    <dd>{formatFreqInput(link.freq)} MHz</dd>
    <dt>Doppler</dt>
    <dd title="Calculated. The recording is wide enough for it.">
      {fix ? formatShift(dopplerHz(fix, link.freq)) : "–"}
    </dd>
    <dt>Time left</dt>
    <dd data-testid="time-left">{left > 0 ? formatCountdown(left) : "has set"}</dd>
    <dt>Recorded</dt>
    <dd data-testid="size">
      {formatBytes(progress?.bytes ?? 0)}{#if pass && receiving.recording}{" "}
        <small>of at most {formatBytes(recordingBytes(pass, info))}</small>{/if}
    </dd>
    <dt>Signal</dt>
    <dd class="wide" data-testid="signal">
      <span class="bar" aria-hidden="true">
        <span style:width="{Math.min(100, Math.max(0, (100 * (snr ?? 0)) / FULL_SCALE_DB))}%"></span>
      </span>
      {#if snr === null}
        not measured
      {:else if snr < VISIBLE_DB}
        nothing above the noise
      {:else}
        {snr.toFixed(0)} dB above the noise
      {/if}
    </dd>
  </dl>
  {#if !receiving.recording}
    <p>The recording was stopped. The radio goes back when the satellite has set.</p>
  {/if}
  <div class="buttons">
    {#if !receiving.recording && left > 0}
      <button disabled={radio.link !== "open"} onclick={() => radio.receivePass(receiving.pass, true)}>
        Record again
      </button>
    {/if}
    <button disabled={radio.link !== "open"} onclick={() => radio.receivePass(receiving.pass, false)}>
      {receiving.recording ? "Stop and go back" : "Go back now"}
    </button>
    {#if receiving.recording}<span class="muted">to what you were receiving</span>{/if}
  </div>
</section>

<style>
  .reception {
    flex: none;
    border-bottom: 1px solid var(--record);
  }

  h2 {
    font-size: 14px;
  }

  .dot {
    display: inline-block;
    width: 10px;
    height: 10px;
    margin-right: 4px;
    border-radius: 50%;
    background: var(--record);
  }

  dl {
    display: grid;
    grid-template-columns: auto 1fr auto 1fr;
    gap: 3px 10px;
    margin: 0;
    font-size: 12px;
  }

  dt {
    color: var(--muted);
  }

  dd {
    margin: 0;
    font-family: var(--mono);
  }

  small {
    color: var(--muted);
    font-family: system-ui, sans-serif;
  }

  .wide {
    display: flex;
    grid-column: 2 / -1;
    align-items: center;
    gap: 8px;
  }

  .bar {
    width: 110px;
    height: 8px;
    overflow: hidden;
    border: 1px solid var(--line);
    border-radius: 3px;
  }

  .bar span {
    display: block;
    height: 100%;
    background: var(--trace);
  }

  .buttons {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .muted {
    color: var(--muted);
  }
</style>
