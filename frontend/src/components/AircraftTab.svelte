<script lang="ts">
  /** Aircraft nearby, from what they send on 1090 MHz: a map and a table. */
  import { onDestroy } from "svelte";
  import { highlight } from "../lib/highlight.svelte";
  import { SOURCE_PROBLEMS } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import AircraftMap from "./AircraftMap.svelte";
  import AircraftTable from "./AircraftTable.svelte";
  import LocationForm from "./LocationForm.svelte";

  let map = $state<AircraftMap>();
  let editing = $state(false);
  let busy = $state(false);

  // Nothing is pointed at in a view that is gone. What was clicked stays.
  onDestroy(() => (highlight.hovered = highlight.focused = null));

  export const zoom = (factor: number) => map?.zoom(factor);
  export const reset = () => map?.reset();

  const info = $derived(radio.aircraft);
  const engine = $derived(radio.engine);
  const ready = $derived(radio.link === "open" && info !== null && engine !== null && !busy);
  const aircraft = $derived(info?.aircraft ?? []);
  const live = $derived(radio.link === "open" && (info?.status === "live" || info?.status === "playback"));
  const home = $derived(radio.passes?.location ?? null);
  const highlighted = $derived(highlight.among(new Set(aircraft.map((a) => a.icao))));
  const simulated = $derived.by(() => {
    if (aircraft.length) return info?.source === "simulated" ? "Simulated aircraft" : null;
    return engine?.source.kind === "simulated" ? "Simulated radio" : null;
  });

  const count = $derived.by(() => {
    const positions = aircraft.filter((a) => a.latitude !== null).length;
    return `${aircraft.length} aircraft, ${positions} with a position`;
  });
  const clock = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });

  /** The one status: a word for it, and what else there is to say. */
  const status = $derived.by((): { word: string; text: string; hint?: boolean } => {
    const nothing = info?.messages ? "Nothing heard for a minute." : "Nothing heard yet.";
    if (radio.link !== "open") return { word: "Not connected", text: "" };
    switch (info?.status) {
      case "live":
        return aircraft.length
          ? { word: "Tracking", text: `${count}.` }
          : { word: "Tracking", text: nothing, hint: engine?.source.kind === "rtlsdr" };
      case "playback":
        return { word: "Playing a recording", text: aircraft.length ? `${count}.` : nothing };
      case "paused":
        return {
          word: "Paused",
          text: "The radio is recording a space station pass. Tracking goes on afterwards.",
        };
      case "stopped":
        return {
          word: engine?.error ? (SOURCE_PROBLEMS[engine.error.code] ?? "The radio stopped") : "Stopped",
          text: "",
        };
      default:
        return { word: "Connecting", text: "" };
    }
  });

  async function run(command: () => Promise<unknown>) {
    busy = true;
    await command();
    busy = false;
  }
</script>

<div class="head">
  <p data-testid="tracking-status">
    <b role="status" class={{ on: live }}>{status.word}</b>
    {status.text}
    {#if !live && aircraft.length && info?.time}
      Not live: this is what was received until {clock.format(info.time * 1000)}.
    {/if}
    {#if simulated}<span class="tag">{simulated}</span>{/if}
  </p>
  {#if status.hint}
    <p class="muted" data-testid="hint">
      Put the antenna near a window or outside, upright, with each leg about 6.9 cm long.
    </p>
  {/if}
  <div class="action">
    {#if info?.started_here}
      <button disabled={!ready} onclick={() => run(() => radio.setTracking(false))}>Stop tracking</button>
    {:else if info?.status === "live"}
      <span class="muted" id="track-note">Tuned to 1090 MHz in the Receiver tab.</span>
      <button disabled={!ready} aria-describedby="track-note" onclick={() => run(() => radio.stop())}>
        Stop radio
      </button>
    {:else if info?.status !== "playback"}
      <span class="muted" id="track-note">Retunes the radio to 1090 MHz.</span>
      <button
        class="primary"
        disabled={!ready}
        aria-describedby="track-note"
        onclick={() => run(() => radio.setTracking(true))}>Start tracking</button
      >
    {/if}
  </div>
</div>

<div class="body">
  <AircraftMap bind:this={map} {aircraft} {home} {highlighted} {live} />
  <aside aria-label="List of aircraft">
    {#if aircraft.length}
      <AircraftTable {aircraft} {highlighted} />
    {:else}
      <section class="empty">
        <p>
          Aircraft that send their position (ADS-B) appear here, usually from up to 200 km away with a
          clear view of the sky.
        </p>
      </section>
    {/if}
    <section aria-labelledby="place-title">
      <h2 id="place-title">Your location</h2>
      {#if editing}
        <LocationForm optional ondone={() => (editing = false)} />
      {:else}
        <div class="buttons">
          <button disabled={!radio.passes} onclick={() => (editing = true)}>
            {home ? "Change location" : "Enter location"}
          </button>
          {#if !home}<span class="muted">to see how far away the aircraft are</span>{/if}
        </div>
      {/if}
    </section>
    <section aria-labelledby="airband-title">
      <h2 id="airband-title">Voice</h2>
      <p>
        The radio can do one thing at a time: while you listen, the map stops updating. Type in the
        frequency of your local tower or approach. The preset's 121.5 MHz is the emergency channel and
        usually silent. Nothing in a transmission tells which of these aircraft is speaking.
      </p>
      <div class="buttons">
        <button disabled={!ready || !radio.airband} onclick={() => run(() => radio.listenToAirband())}>
          Listen to airband
        </button>
      </div>
    </section>
  </aside>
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

  .body {
    display: flex;
    flex: 1;
    min-height: 0;
  }

  aside {
    display: flex;
    flex: none;
    flex-direction: column;
    width: 480px;
    background: var(--panel);
    border-left: 1px solid var(--line);
    overflow-y: auto;
  }

  aside section {
    flex: none;
    border-top: 1px solid var(--line);
  }

  .empty {
    margin-bottom: auto;
    border-top: none;
  }

  .buttons {
    display: flex;
    align-items: center;
    gap: 8px;
  }
</style>
