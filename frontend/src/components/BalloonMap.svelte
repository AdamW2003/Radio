<script lang="ts">
  import { ALTITUDE_BANDS, altitudeColor, labelOf, longLabelOf, positionOf, shapeOf, trailPieces, type Shape } from "../lib/balloons";
  import { balloonHighlight } from "../lib/highlight.svelte";
  import type { Balloon, Location } from "../lib/protocol";
  import BalloonSymbol from "./BalloonSymbol.svelte";
  import type { Position } from "../lib/geo";
  import ColorTrail from "./ColorTrail.svelte";
  import LandingMark from "./LandingMark.svelte";
  import TrackMap, { type MapFrame, type MapItem } from "./TrackMap.svelte";

  interface Props {
    balloons: Balloon[];
    home: Location | null;
    highlighted: string | null;
    live: boolean;
  }
  let { balloons, home, highlighted, live }: Props = $props();

  type BalloonItem = MapItem & { shape: Shape; color: string };

  let map = $state<TrackMap<BalloonItem>>();
  export const zoom = (factor: number) => map?.zoom(factor);
  export const reset = () => map?.reset();

  const landings = $derived(
    balloons.flatMap(({ landing: l }): Position[] => (l ? [[l.latitude, l.longitude]] : [])),
  );
  const items = $derived(
    balloons.map((b): BalloonItem => ({
      id: b.serial,
      name: b.serial,
      position: positionOf(b),
      direction: null, // the shape says whether it rises, and the trail where it came from
      trail: b.trail.map(([lat, lon]) => [lat, lon]),
      stale: b.stale,
      distance_km: b.distance_km,
      more: longLabelOf(b),
      note: labelOf(b),
      shape: shapeOf(b),
      color: altitudeColor(b),
    })),
  );
</script>

{#snippet symbol({ shape, color }: BalloonItem)}
  <BalloonSymbol {shape} fill={color} />
{/snippet}

{#snippet overlay(frame: MapFrame)}
  {#each balloons as b (b.serial)}
    <LandingMark balloon={b} {frame} chosen={b.serial === highlighted} />
    <ColorTrail pieces={trailPieces(b)} {frame} stale={b.stale} chosen={b.serial === highlighted} />
  {/each}
{/snippet}

{#snippet legend()}
  <div>
    <span class="name">Altitude, km</span>
    {#each ALTITUDE_BANDS as { color, label, short } (color)}
      <span class="band" title={label}><span class="color" style:background={color}></span>{short}</span>
    {/each}
  </div>
{/snippet}

<TrackMap
  bind:this={map}
  {items}
  {home}
  highlight={balloonHighlight}
  {highlighted}
  {live}
  {symbol}
  {overlay}
  {legend}
  also={landings}
  fine
  noun="balloons"
  mark="balloon"
  attribute="data-serial"
  minKm={30}
  emptyKm={200}
  faintTrail={0}
/>

<style>
  /* Flat, as it covers a part of the map. */
  div {
    display: flex;
    align-items: end;
    gap: 2px;
    line-height: 13px;
  }

  .name {
    margin-right: 6px;
  }

  .band {
    width: 36px;
    text-align: center;
  }

  .color {
    display: block;
    height: 5px;
  }
</style>
