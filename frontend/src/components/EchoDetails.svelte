<script lang="ts">
  /** Everything about one echo: what was received, and what is inferred from it. */
  import { ECHO_TYPES, formatClock, formatFreq, formatLength, formatShift } from "../lib/echoes";
  import { UNKNOWN } from "../lib/format";
  import type { Echo, EchoDetails } from "../lib/protocol";
  import { getJson } from "../lib/radio.svelte";
  import EchoPlots from "./EchoPlots.svelte";
  import Origin from "./Origin.svelte";

  let { echo, onclose }: { echo: Echo; onclose: () => void } = $props();

  let details = $state.raw<EchoDetails | null>(null);
  let problem = $state<string | null>(null);
  let unplayable = $state(false);

  const id = $derived(echo.id);
  const kept = $derived(echo.detailed);
  $effect(() => {
    const wanted = id;
    problem = null;
    unplayable = false;
    if (!kept) return;
    getJson<EchoDetails>(`/api/echoes/${wanted}`).then(
      (d) => wanted === id && (details = d),
      (e: unknown) => wanted === id && (problem = e instanceof Error ? e.message : String(e)),
    );
  });

  const number = (value: number | null, unit: string) => (value === null ? UNKNOWN : `${value.toFixed(0)} ${unit}`);
</script>

<section aria-label="Echo at {formatClock(echo.time)}" data-testid="echo-details">
  <div class="title">
    <h2>Echo at {formatClock(echo.time)}</h2>
    <button onclick={onclose}>Close</button>
  </div>

  <h3>{ECHO_TYPES[echo.type].name} <Origin of="inferred" /></h3>
  <p class="reason">{echo.reason}</p>
  <p>
    {echo.probable ? "It counts as a probable meteor." : "It isn't counted as a meteor."}
  </p>

  <h3>Sound <Origin of="received" /></h3>
  {#if echo.clip && !unplayable}
    {#key echo.id}
      <!-- svelte-ignore a11y_media_has_caption -->
      <audio
        controls
        preload="none"
        src="/api/echoes/{echo.id}/clip.wav"
        aria-label="Sound of this echo"
        onerror={() => (unplayable = true)}
      ></audio>
    {/key}
    <p>
      From a second before it to a second after, at most 20 s. Made louder.
      <a href="/api/echoes/{echo.id}/clip.wav" download>Save it</a>
    </p>
  {:else}
    <p>
      It is no longer kept. {echo.probable ? "Clips of probable meteors can be saved: see Setup." : ""}
    </p>
  {/if}

  <h3>Measured <Origin of="received" /></h3>
  {#if details?.id === echo.id}
    <EchoPlots echo={details} />
  {:else if !kept}
    <p>Its spectrum is only kept while radiokit runs.</p>
  {:else if problem}
    <p role="alert">{problem}</p>
  {:else}
    <p>Loading</p>
  {/if}
  <dl>
    <dt>Start</dt>
    <dd>{new Date(echo.time * 1000).toISOString().slice(11, 21)} UTC</dd>
    <dt>Length</dt>
    <dd>{formatLength(echo.length_s)} s</dd>
    <dt>Greatest strength</dt>
    <dd>{echo.peak_db.toFixed(1)} dB over the noise in 25 Hz</dd>
    <dt>Shift</dt>
    <dd>
      {echo.shift_hz === null ? UNKNOWN : `${formatShift(echo.shift_hz)} Hz`}
      {#if details?.id === echo.id}from {formatFreq(details.freq)}{/if}
    </dd>
    <dt>Drift</dt>
    <dd>{echo.drift_hz_s === null ? UNKNOWN : `${formatShift(echo.drift_hz_s)} Hz per second`}</dd>
    {#if echo.sweep_hz !== null}
      <dt>Rushed by</dt>
      <dd>{formatShift(echo.sweep_hz)} Hz in {echo.sweep_s.toFixed(2)} s</dd>
    {/if}
    <dt>Width</dt>
    <dd>{number(echo.width_hz, "Hz")}</dd>
    <dt>Faded by</dt>
    <dd>{number(echo.decay_db_s, "dB per second")}</dd>
  </dl>
  <p>
    One receiver can't tell where this was in the sky, how bright it was, or which shower it belongs to.
  </p>
</section>

<style>
  .title {
    display: flex;
    align-items: center;
    justify-content: space-between;
  }

  h3 {
    display: flex;
    align-items: center;
    gap: 8px;
    margin: 6px 0 0;
    font-size: 13px;
  }

  .reason {
    color: var(--text);
  }

  audio {
    width: 100%;
    height: 34px;
  }

  a {
    color: var(--accent);
  }

  dl {
    display: grid;
    grid-template-columns: auto 1fr;
    gap: 3px 12px;
    margin: 0;
  }

  dt {
    color: var(--muted);
  }

  dd {
    margin: 0;
  }
</style>
