<script lang="ts">
  import { formatKHz } from "../lib/format";
  import { radio } from "../lib/radio.svelte";

  const METER_MIN = -100;
  const DEFAULT_SQUELCH = -60;

  const mode = $derived(radio.mode);
  const ready = $derived(radio.link === "open" && mode !== null);
  const level = $derived(radio.meter?.level_db ?? null);
  const squelch = $derived(radio.receiver?.squelch_db ?? null);
  const position = (db: number) =>
    Math.min(100, Math.max(0, ((db - METER_MIN) / -METER_MIN) * 100));

  // SSB is described by its audio width, the others by the width of the whole channel.
  const width = $derived(mode?.side ? radio.bandwidth * mode.far_ratio : radio.bandwidth);
</script>

<section aria-labelledby="receiver-title">
  <h2 id="receiver-title">Receiver</h2>

  <div class="level">
    <span>
      Signal
      <span class="num value" data-testid="level">{level === null ? "–" : `${level.toFixed(0)} dB`}</span>
    </span>
    <div class={["meter", { closed: radio.meter?.squelched }]} aria-hidden="true">
      <div class="bar" style:width="{level === null ? 0 : position(level)}%"></div>
      {#if squelch !== null}<div class="mark" style:left="{position(squelch)}%"></div>{/if}
    </div>
    <input
      type="range"
      aria-label="Squelch level"
      min={METER_MIN}
      max="0"
      value={squelch ?? DEFAULT_SQUELCH}
      disabled={!ready || squelch === null}
      oninput={(e) => radio.receive({ squelch_db: Number(e.currentTarget.value) })}
    />
  </div>
  <label class="check">
    <input
      type="checkbox"
      checked={squelch !== null}
      disabled={!ready}
      onchange={(e) =>
        radio.receive({ squelch_db: e.currentTarget.checked ? DEFAULT_SQUELCH : null })}
    />
    Squelch
    {#if squelch !== null}
      <span class="num value">{squelch} dB{radio.meter?.squelched ? ", closed" : ""}</span>
    {/if}
  </label>

  <label class="slider">
    <span>
      {mode?.side ? "Audio width" : "Bandwidth"}
      <span class="num value" data-testid="bandwidth">{ready ? formatKHz(width) : "–"}</span>
    </span>
    <input
      type="range"
      min={mode?.min_bandwidth ?? 0}
      max={mode?.max_bandwidth ?? 1}
      step={mode?.name === "wbfm" ? 5000 : 200}
      value={radio.bandwidth}
      disabled={!ready}
      oninput={(e) => radio.receive({ bandwidth_hz: Number(e.currentTarget.value) })}
    />
  </label>

  <label>
    De-emphasis
    <select
      value={radio.receiver?.deemphasis_us}
      disabled={!ready || mode?.name !== "wbfm"}
      title={mode?.name === "wbfm" ? "" : "Only used for WBFM"}
      onchange={(e) =>
        radio.receive({ deemphasis_us: Number(e.currentTarget.value) as 0 | 50 | 75 })}
    >
      <option value={50}>50 µs</option>
      <option value={75}>75 µs (Americas)</option>
      <option value={0}>Off</option>
    </select>
  </label>
</section>

<style>
  .level > span {
    display: flex;
    justify-content: space-between;
    color: var(--muted);
  }

  .meter {
    position: relative;
    height: 8px;
    margin: 4px 0 2px;
    background: var(--bg);
    border-radius: 2px;
  }

  .bar {
    height: 100%;
    background: var(--trace);
    border-radius: 2px;
    transition: width 100ms linear;
  }

  .closed .bar {
    background: var(--muted);
    opacity: 0.6;
  }

  .mark {
    position: absolute;
    top: -2px;
    width: 2px;
    height: 12px;
    background: var(--accent);
  }
</style>
