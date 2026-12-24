<script lang="ts">
  /** Aircraft nearby, from what they send on 1090 MHz: a map and a table. */
  import { onDestroy } from "svelte";
  import { highlight } from "../lib/highlight.svelte";
  import { radio } from "../lib/radio.svelte";
  import AircraftMap from "./AircraftMap.svelte";
  import AircraftTable from "./AircraftTable.svelte";
  import TrackingTab from "./TrackingTab.svelte";

  let chart = $state<AircraftMap>();

  // Nothing is pointed at in a view that is gone. What was clicked stays.
  onDestroy(() => (highlight.hovered = highlight.focused = null));

  export const zoom = (factor: number) => chart?.zoom(factor);
  export const reset = () => chart?.reset();

  const info = $derived(radio.aircraft);
  const aircraft = $derived(info?.aircraft ?? []);
  const live = $derived(radio.link === "open" && (info?.status === "live" || info?.status === "playback"));
  const home = $derived(radio.passes?.location ?? null);
  const highlighted = $derived(highlight.among(new Set(aircraft.map((a) => a.icao))));

  const count = $derived.by(() => {
    if (!aircraft.length) return null;
    const positions = aircraft.filter((a) => a.latitude !== null).length;
    return `${aircraft.length} aircraft, ${positions} with a position`;
  });
</script>

<TrackingTab
  what="aircraft"
  {info}
  {count}
  frequency="1090 MHz"
  startLabel="Start tracking"
  silence="a minute"
  hint="Put the antenna near a window or outside, upright, with each leg about 6.9 cm long."
>
  {#snippet map()}
    <AircraftMap bind:this={chart} {aircraft} {home} {highlighted} {live} />
  {/snippet}

  {#snippet list()}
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
  {/snippet}

  {#snippet more(ready, run)}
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
  {/snippet}
</TrackingTab>
