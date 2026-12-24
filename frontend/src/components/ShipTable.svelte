<script lang="ts">
  import { shipHighlight } from "../lib/highlight.svelte";
  import type { Ship } from "../lib/protocol";
  import {
    awaitsName, formatAge, formatDistance, formatKnots, formatTrack, nameOf, orderShips, shortTypeOf, typeOf,
  } from "../lib/ships"; // prettier-ignore
  import TrackTable from "./TrackTable.svelte";

  let { ships, highlighted }: { ships: Ship[]; highlighted: string | null } = $props();
</script>

{#snippet head()}
  <th scope="col">Name or MMSI</th>
  <th scope="col">Type</th>
  <th scope="col">Speed<small>kn</small></th>
  <th scope="col" title="Over ground">Course</th>
  <th scope="col">Distance<small>km</small></th>
  <th scope="col">Heard<small>ago</small></th>
{/snippet}

{#snippet note(s: Ship)}
  {#if awaitsName(s)}<small class="note">name not known yet</small>{/if}
{/snippet}

{#snippet cells(s: Ship)}
  <td class="type" title={typeOf(s)}>{shortTypeOf(s)}</td>
  <td>{formatKnots(s)}</td>
  <td>{formatTrack(s.course)}</td>
  <td class={{ none: s.latitude === null }}>
    {s.latitude === null ? "no position" : formatDistance(s.distance_km)}
  </td>
  <td>{formatAge(s.seen_s)}</td>
{/snippet}

<TrackTable
  label="Ships"
  items={ships}
  idOf={(s) => s.mmsi}
  order={orderShips}
  highlight={shipHighlight}
  {highlighted}
  attribute="data-mmsi"
  name={nameOf}
  title={(s) => `MMSI ${s.mmsi}`}
  {head}
  {note}
  {cells}
/>

<style>
  .note,
  td.type {
    font-family: system-ui, sans-serif;
  }

  /* Gets the room that the other columns leave, and shortens what doesn't fit. */
  td.type {
    width: 100%;
    max-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
  }
</style>
