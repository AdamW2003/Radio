<script lang="ts">
  import {
    formatAltitude, formatClimb, formatDistance, formatSeen, formatSpeed, formatTrack, nameOf,
    orderRows, speedKind,
  } from "../lib/aircraft"; // prettier-ignore
  import { alertOf } from "../lib/flight";
  import { highlight } from "../lib/highlight.svelte";
  import type { Aircraft } from "../lib/protocol";
  import TrackTable from "./TrackTable.svelte";

  let { aircraft, highlighted }: { aircraft: Aircraft[]; highlighted: string | null } = $props();
</script>

{#snippet head()}
  <th scope="col">Callsign</th>
  <th scope="col" title="Barometric altitude">Altitude<small>ft</small></th>
  <th scope="col">Speed<small>kt</small></th>
  <th scope="col">Track</th>
  <th scope="col">Climb<small>ft/min</small></th>
  <th scope="col">Distance<small>km</small></th>
  <th scope="col">Seen<small>ago</small></th>
{/snippet}

{#snippet note(a: Aircraft)}
  {#if alertOf(a)}<b class="alert" title={alertOf(a)}>!</b>{/if}
{/snippet}

{#snippet cells(a: Aircraft)}
  <td>{formatAltitude(a)}</td>
  <td title={speedKind(a)}>
    {formatSpeed(a)}{#if a.speed_kt !== null && a.speed_type !== "ground"}<small>air</small>{/if}
  </td>
  <td title={a.track_type === "heading" ? "Heading: where the nose points" : undefined}>
    {formatTrack(a.track_deg)}
  </td>
  <td>{formatClimb(a.vertical_rate_fpm)}</td>
  <td class={{ none: a.latitude === null }}>
    {a.latitude === null ? "no position" : formatDistance(a.distance_km)}
  </td>
  <td>{formatSeen(a.seen_s)}</td>
{/snippet}

<TrackTable
  label="Aircraft"
  items={aircraft}
  idOf={(a) => a.icao}
  order={orderRows}
  {highlight}
  {highlighted}
  attribute="data-icao"
  name={nameOf}
  title={(a) => (a.callsign ? `Address ${a.icao}` : "The callsign isn't known yet")}
  {head}
  {note}
  {cells}
/>

<style>
  .alert {
    padding: 0 5px;
    border: 1px solid var(--bad);
    border-radius: 3px;
    color: var(--bad);
  }
</style>
