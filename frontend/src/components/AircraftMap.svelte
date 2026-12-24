<script lang="ts">
  import { formatAltitude, nameOf } from "../lib/aircraft";
  import { highlight } from "../lib/highlight.svelte";
  import type { Aircraft, Location } from "../lib/protocol";
  import TrackMap, { type MapItem } from "./TrackMap.svelte";

  interface Props {
    aircraft: Aircraft[];
    home: Location | null;
    highlighted: string | null;
    live: boolean;
  }
  let { aircraft, home, highlighted, live }: Props = $props();

  let map = $state<TrackMap<MapItem>>();
  export const zoom = (factor: number) => map?.zoom(factor);
  export const reset = () => map?.reset();

  const items = $derived(
    aircraft.map((a): MapItem => ({
      id: a.icao,
      name: nameOf(a),
      position: a.latitude === null || a.longitude === null ? null : [a.latitude, a.longitude],
      direction: a.track_deg,
      trail: a.trail,
      stale: a.stale,
      distance_km: a.distance_km,
      more: `${formatAltitude(a)}${a.altitude_ft === null ? "" : " ft"}`,
    })),
  );
</script>

{#snippet symbol(_: MapItem, angle: number | null)}
  {#if angle === null}
    <circle class="shape" r="5" data-shape="round" />
  {:else}
    <path
      class="shape"
      data-shape="arrow"
      transform="rotate({angle.toFixed(1)})"
      d="M0-10 1.8-3.5 9 2.5 9 4.5 1.8 2.2 1.2 7 4 9.2 4 10.5 0 9.5-4 10.5-4 9.2-1.2 7-1.8 2.2-9 4.5-9 2.5-1.8-3.5Z"
    />
  {/if}
{/snippet}

<TrackMap
  bind:this={map}
  {items}
  {home}
  {highlight}
  {highlighted}
  {live}
  {symbol}
  noun="aircraft"
  mark="aircraft"
  attribute="data-icao"
  minKm={60}
  emptyKm={200}
  faintTrail={15}
/>
