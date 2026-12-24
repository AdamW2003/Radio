<script lang="ts">
  import { shipHighlight } from "../lib/highlight.svelte";
  import type { Location, Ship } from "../lib/protocol";
  import { directionOf, labelOf, nameOf, shapeOf, type Shape } from "../lib/ships";
  import ShipSymbol from "./ShipSymbol.svelte";
  import TrackMap, { type MapItem } from "./TrackMap.svelte";

  interface Props {
    ships: Ship[];
    home: Location | null;
    highlighted: string | null;
    live: boolean;
  }
  let { ships, home, highlighted, live }: Props = $props();

  type ShipItem = MapItem & { shape: Shape };

  let map = $state<TrackMap<ShipItem>>();
  export const zoom = (factor: number) => map?.zoom(factor);
  export const reset = () => map?.reset();

  const items = $derived(
    ships.map((s): ShipItem => ({
      id: s.mmsi,
      name: nameOf(s),
      position: s.latitude === null || s.longitude === null ? null : [s.latitude, s.longitude],
      direction: directionOf(s),
      trail: s.trail,
      stale: s.stale,
      distance_km: s.distance_km,
      more: labelOf(s),
      shape: shapeOf(s),
    })),
  );
</script>

{#snippet symbol(item: ShipItem, angle: number | null)}
  <ShipSymbol shape={item.shape} {angle} />
{/snippet}

<TrackMap
  bind:this={map}
  {items}
  {home}
  highlight={shipHighlight}
  {highlighted}
  {live}
  {symbol}
  noun="ships"
  mark="ship"
  attribute="data-mmsi"
  minKm={8}
  emptyKm={60}
  faintTrail={0}
/>
