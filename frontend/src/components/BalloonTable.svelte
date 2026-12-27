<script lang="ts">
  import { formatAge, formatClimb, formatDistance, formatMeters, orderBalloons } from "../lib/balloons";
  import { balloonHighlight } from "../lib/highlight.svelte";
  import type { Balloon } from "../lib/protocol";
  import TrackTable from "./TrackTable.svelte";

  let { balloons, highlighted }: { balloons: Balloon[]; highlighted: string | null } = $props();
</script>

{#snippet head()}
  <th scope="col">Serial number</th>
  <th scope="col">Altitude<small>m</small></th>
  <th scope="col">Vertical<small>m/s</small></th>
  <th scope="col">Distance<small>km</small></th>
  <th scope="col">Heard<small>ago</small></th>
{/snippet}

{#snippet note(b: Balloon)}
  {#if b.encrypted}
    <small class="note">encrypted</small>
  {:else if b.latitude === null}
    <small class="note">no position</small>
  {:else if b.stale}
    <small class="note">last position</small>
  {/if}
{/snippet}

{#snippet cells(b: Balloon)}
  <td>{formatMeters(b.altitude_m)}</td>
  <td>{formatClimb(b.climb_ms)}</td>
  <td>{formatDistance(b.distance_km)}</td>
  <td>{formatAge(b.seen_s)}</td>
{/snippet}

<TrackTable
  label="Balloons"
  items={balloons}
  idOf={(b) => b.serial}
  order={orderBalloons}
  highlight={balloonHighlight}
  {highlighted}
  attribute="data-serial"
  name={(b) => b.serial}
  title={(b) => `${b.kind} on ${(b.freq / 1e6).toFixed(3)} MHz`}
  {head}
  {note}
  {cells}
/>

<style>
  .note {
    font-family: system-ui, sans-serif;
  }
</style>
