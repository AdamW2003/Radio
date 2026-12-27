<script lang="ts">
  /** Everything known about the highlighted aircraft, or else about the traffic as a whole. */
  import { inferredOf, nameOf, overviewOf, receivedOf } from "../lib/aircraft";
  import type { Aviation } from "../lib/aviation";
  import { alertOf } from "../lib/flight";
  import type { Aircraft, Location } from "../lib/protocol";
  import DetailGroups from "./DetailGroups.svelte";
  import DetailList from "./DetailList.svelte";

  interface Props {
    aircraft: Aircraft[];
    chosen: Aircraft | null;
    home: Location | null;
    reach: (number | null)[] | null;
    aviation: Aviation | null;
  }
  let { aircraft, chosen, home, reach, aviation }: Props = $props();

  const place = $derived<[number, number] | null>(home && [home.latitude, home.longitude]);
  const alert = $derived(chosen && alertOf(chosen));
</script>

<!-- Always there and always as high, so that pointing at a row doesn't move the rows. -->
<section class="details" aria-label="Details" data-testid="details">
  {#if chosen}
    <h2>
      {nameOf(chosen)}
      {#if !chosen.callsign}<span class="muted">callsign not known yet</span>{/if}
      {#if alert}<span class="alert">{alert}</span>{/if}
    </h2>
    <DetailGroups from="the aircraft" received={receivedOf(chosen)} inferred={inferredOf(chosen, place, aviation)} />
  {:else}
    <h2>Overview</h2>
    <DetailList details={overviewOf(aircraft, reach, aviation)} rows />
    <p class="muted">
      Point at an aircraft to see what it sends and what follows from that: airline, country, airport and when
      it is closest to you. Click to keep it.
    </p>
  {/if}
</section>

<style>
  .muted {
    color: var(--muted);
    font-weight: normal;
  }

  .details {
    display: block;
    height: 352px;
    padding-top: 8px;
    padding-bottom: 8px;
    overflow-y: auto;
  }

  h2 {
    margin-bottom: 4px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  p {
    margin: 8px 0 0;
  }

  .alert {
    margin-left: 6px;
    padding: 1px 6px;
    background: var(--bad-bg);
    border: 1px solid var(--bad);
    border-radius: 3px;
    color: var(--bad);
  }
</style>
