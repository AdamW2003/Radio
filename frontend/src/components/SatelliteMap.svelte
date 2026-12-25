<script lang="ts" module>
  import type { Satellite } from "../lib/protocol";
  import type { Fix } from "../lib/satellites";

  /** A satellite whose place is known. */
  export interface Placed {
    satellite: Satellite;
    fix: Fix;
  }
</script>

<script lang="ts">
  /** Satellites, the areas they cover and where they go next. */
  import { distanceKm, HALF_WAY_KM, mapLine, type Position } from "../lib/geo";
  import { satelliteHighlight } from "../lib/highlight.svelte";
  import { describeStation } from "../lib/packets";
  import type { Location, PacketStation } from "../lib/protocol";
  import { coverageOutline, pathAhead } from "../lib/satellites";
  import { overlay } from "../lib/overlay.svelte";
  import { outline } from "../lib/overlay";
  import ImageLayer from "./ImageLayer.svelte";
  import TrackMap, { type MapFrame, type MapItem } from "./TrackMap.svelte";

  interface Props {
    placed: Placed[];
    /** Heard by packet radio. */
    stations: PacketStation[];
    home: Location;
    /** Id of a satellite or station. */
    highlighted: string | null;
    /** Milliseconds. */
    now: number;
  }
  let { placed, stations, home, highlighted, now }: Props = $props();

  let map = $state<TrackMap<Item>>();
  export const zoom = (factor: number) => map?.zoom(factor);
  export const reset = () => map?.reset();

  // Look at an image when it is put on the map, but let the user move away from it.
  let seen: string | null = null;
  $effect(() => {
    const { pass, mesh } = overlay;
    if (!pass) seen = null;
    if (!pass || !mesh || !map || pass.id === seen) return;
    seen = pass.id;
    map.lookAt(outline(mesh));
  });

  type Item = MapItem & { station: boolean };
  const heard = $derived(
    stations.map(
      (s): Item => ({
        id: s.id,
        name: s.name,
        position: s.latitude === null || s.longitude === null ? null : [s.latitude, s.longitude],
        direction: null,
        trail: [],
        stale: false,
        distance_km: s.distance_km,
        more: describeStation(s),
        station: true,
      }),
    ),
  );
  const satellites = $derived(
    placed.map(({ satellite, fix }): Item => {
      const up = fix.elevation > 0 ? `${fix.elevation.toFixed(0)}° above your horizon` : "below your horizon";
      return {
        id: satellite.id,
        name: satellite.name,
        position: fix.position,
        direction: null,
        trail: [],
        stale: false,
        distance_km: distanceKm([home.latitude, home.longitude], fix.position),
        more: `${fix.altitude_km.toFixed(0)} km high, ${up}`,
        station: false,
      };
    }),
  );
  const items = $derived([...heard, ...satellites]);

  // It hardly changes, so not with every step. (The line begins under the symbol.)
  const since = $derived(Math.floor(now / 4000) * 4);
  const paths = $derived(
    placed.flatMap(({ satellite: s }) => (s.track ? [{ id: s.id, points: pathAhead(s.track, since) }] : [])),
  );
</script>

{#snippet symbol(item: Item)}
  {#if item.station}
    <path class="shape hollow" d="M0-6 6 0 0 6-6 0Z" />
  {:else}
    <path class="shape" d="M-11-4H-5V-1.2H-3V-4H3V-1.2H5V-4H11V4H5V1.2H3V4H-3V1.2H-5V4H-11Z" />
  {/if}
{/snippet}

{#snippet beneath(frame: MapFrame)}
  {#if overlay.visible && overlay.mesh && overlay.url}
    <ImageLayer
      {frame}
      url={overlay.url}
      mesh={overlay.mesh}
      shift={(overlay.fitted && overlay.match) || { dx: 0, dy: 0 }}
      opacity={overlay.opacity}
    />
  {/if}
{/snippet}

{#snippet under(origin: Position)}
  {#each paths as { id, points } (id)}
    <path
      class={["path", { chosen: id === highlighted }]}
      d={mapLine(points, origin, HALF_WAY_KM)}
      data-path={id}
    />
  {/each}
  {#each placed as { satellite: { id }, fix } (id)}
    <path
      class={["coverage", { visible: fix.elevation > 0, chosen: id === highlighted }]}
      d={mapLine(coverageOutline(fix), origin, HALF_WAY_KM)}
      data-coverage={id}
    />
  {/each}
{/snippet}

<TrackMap
  bind:this={map}
  {items}
  {home}
  highlight={satelliteHighlight}
  {highlighted}
  live
  {symbol}
  {beneath}
  {under}
  noun="satellites"
  mark="satellite"
  attribute="data-satellite"
  maxKm={HALF_WAY_KM}
  follow={false}
  minKm={10_000}
  emptyKm={10_000}
  faintTrail={0}
/>

<style>
  path {
    vector-effect: non-scaling-stroke;
    stroke-linejoin: round;
  }

  .path,
  .coverage {
    fill: none;
    stroke: var(--trace);
  }

  .path {
    stroke-width: 1.2;
    stroke-dasharray: 2 5;
    stroke-linecap: round;
    opacity: 0.6;
  }

  .coverage {
    stroke-width: 1;
    stroke-dasharray: 8 5;
    opacity: 0.55;
  }

  /* You are inside. */
  .coverage.visible {
    stroke-width: 2;
    stroke-dasharray: none;
    opacity: 1;
  }

  .path.chosen,
  .coverage.chosen {
    stroke: var(--accent);
    opacity: 1;
  }

  .path.chosen {
    stroke-width: 2;
  }
</style>
