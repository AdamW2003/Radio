<script lang="ts">
  /** Aircraft nearby, from what they send on 1090 MHz: a map and a table. */
  import { onDestroy, onMount } from "svelte";
  import { ALTITUDE_BANDS, alertsOf, nameOf } from "../lib/aircraft";
  import { loadAviation, type Aviation } from "../lib/aviation";
  import type { Look } from "../lib/flight";
  import { highlight } from "../lib/highlight.svelte";
  import { radio } from "../lib/radio.svelte";
  import AircraftDetails from "./AircraftDetails.svelte";
  import AircraftMap from "./AircraftMap.svelte";
  import AircraftSymbol from "./AircraftSymbol.svelte";
  import AircraftTable from "./AircraftTable.svelte";
  import TrackingTab from "./TrackingTab.svelte";

  let chart = $state<AircraftMap>();

  // Without it, there are fewer things on the map and fewer guesses.
  let aviation = $state.raw<Aviation | null>(null);
  let failed = $state(false);
  onMount(() => {
    loadAviation().then(
      (a) => (aviation = a),
      () => (failed = true),
    );
  });

  // Nothing is pointed at in a view that is gone. What was clicked stays.
  onDestroy(() => (highlight.hovered = highlight.focused = null));

  export const zoom = (factor: number) => chart?.zoom(factor);
  export const reset = () => chart?.reset();

  const info = $derived(radio.aircraft);
  const aircraft = $derived(info?.aircraft ?? []);
  const live = $derived(radio.link === "open" && (info?.status === "live" || info?.status === "playback"));
  const home = $derived(radio.passes?.location ?? null);
  const highlighted = $derived(highlight.among(new Set(aircraft.map((a) => a.icao))));
  const chosen = $derived(aircraft.find((a) => a.icao === highlighted) ?? null);
  const alerts = $derived(alertsOf(aircraft));
  const reach = $derived(info?.reach_km ?? null);

  const LOOKS: [look: Look, meaning: string][] = [
    ["airliner", "Airliner; larger if heavy"],
    ["light", "Light or small aircraft"],
    ["helicopter", "Helicopter"],
    ["glider", "Glider"],
    ["fast", "Fast and agile, such as a fighter"],
    ["balloon", "Balloon or parachute"],
    ["drone", "Drone"],
    ["ground", "Vehicle on the ground"],
    ["unknown", "Kind not sent"],
  ];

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
    <AircraftMap bind:this={chart} {aircraft} {home} {highlighted} {live} {aviation} {reach} />
  {/snippet}

  {#snippet list()}
    {#if alerts.length}
      <section class="alerts" role="alert" data-testid="alerts">
        {#each alerts as { aircraft: a, text } (a.icao)}
          <p><b>{nameOf(a)}</b> reports: {text}{a.squawk ? ` (squawk ${a.squawk})` : ""}</p>
        {/each}
      </section>
    {/if}
    {#if aircraft.length}
      <AircraftTable {aircraft} {highlighted} />
      <AircraftDetails {aircraft} {chosen} {home} {reach} {aviation} />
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
      {#if failed}<p class="bad" role="alert">Airports, cities and airlines could not be loaded.</p>{/if}
    </section>
    <details>
      <summary>What the map shows</summary>
      <ul>
        {#each LOOKS as [look, meaning] (look)}
          <li>
            <svg width="28" height="28" viewBox="-14 -14 28 28" aria-hidden="true">
              <AircraftSymbol {look} angle={0} />
            </svg>
            {meaning}
          </li>
        {/each}
        <li>
          <svg width="28" height="28" viewBox="-14 -14 28 28" aria-hidden="true">
            <AircraftSymbol look="unknown" />
          </svg>
          Direction not known
        </li>
        {#each ALTITUDE_BANDS as { color, label } (color)}
          <li>
            <svg width="28" height="28" viewBox="-14 -14 28 28" aria-hidden="true">
              <path d="M-12 0H12" stroke={color} stroke-width="5" />
            </svg>
            {label}
          </li>
        {/each}
      </ul>
      <p>
        <b>240 ↓</b> under a name: at 24 000 ft, descending. The line behind an aircraft is where it was in the
        last four minutes, in the color of its altitude there.
      </p>
      <p>
        <b>Dashed, ahead:</b> where it will be in one and two minutes if it goes straight on. This is calculated.
        For the highlighted one it is five minutes, and shows where it is closest to you.
      </p>
      <p>
        <b>Dotted, around you:</b> the farthest you have received in each direction since tracking began. Dents
        are often buildings or hills in the way. <b>Purple:</b> airports and, closer up, runways.
      </p>
    </details>
  {/snippet}
</TrackingTab>

<style>
  .alerts {
    padding-top: 6px;
    padding-bottom: 6px;
    background: var(--bad-bg);
    border-left: 4px solid var(--bad);
    color: var(--bad);
  }

  .alerts p {
    margin: 0;
    color: var(--bad);
  }

  .bad {
    color: var(--bad);
  }

  details {
    flex: none;
    padding: 8px 12px;
    border-top: 1px solid var(--line);
  }

  summary {
    cursor: pointer;
    font-weight: 600;
  }

  ul {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 0 12px;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  li {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  li svg {
    flex: none;
  }

  li :global(.shape) {
    fill: var(--trace);
  }
</style>
