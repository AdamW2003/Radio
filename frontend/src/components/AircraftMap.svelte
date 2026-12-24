<script lang="ts">
  import { altitudeColor, formatAltitude, formatLevel, formatMinutes, nameOf, trailPieces } from "../lib/aircraft";
  import type { Aviation } from "../lib/aviation";
  import { aheadOf, closestApproach, lookOf, positionOf, type Approach, type Look } from "../lib/flight";
  import { formatDistance } from "../lib/format";
  import { destination, mapLine, mapPath, type Point, type Position } from "../lib/geo";
  import { highlight } from "../lib/highlight.svelte";
  import type { Aircraft, Location } from "../lib/protocol";
  import AircraftSymbol from "./AircraftSymbol.svelte";
  import AviationLayer from "./AviationLayer.svelte";
  import TrackMap, { type MapFrame, type MapItem } from "./TrackMap.svelte";

  interface Props {
    aircraft: Aircraft[];
    home: Location | null;
    highlighted: string | null;
    live: boolean;
    /** Null until it is loaded: the map works without. */
    aviation: Aviation | null;
    /** Farthest received in each of 36 directions, km. */
    reach: (number | null)[] | null;
  }
  let { aircraft, home, highlighted, live, aviation, reach }: Props = $props();

  type AircraftItem = MapItem & { look: Look; heavy: boolean; color: string };

  let map = $state<TrackMap<AircraftItem>>();
  export const zoom = (factor: number) => map?.zoom(factor);
  export const reset = () => map?.reset();

  const items = $derived(
    aircraft.map((a): AircraftItem => ({
      id: a.icao,
      name: nameOf(a),
      position: positionOf(a),
      direction: a.track_deg,
      trail: a.trail.map(([lat, lon]) => [lat, lon]),
      stale: a.stale,
      distance_km: a.distance_km,
      more: `${formatAltitude(a)}${a.on_ground || a.altitude_ft === null ? "" : " ft"}`,
      note: formatLevel(a),
      look: lookOf(a),
      heavy: a.category === "A5" || a.category === "A4",
      color: altitudeColor(a),
    })),
  );

  const place = $derived<Position | null>(home && [home.latitude, home.longitude]);

  /** How far has been received: for each direction, an arc, connected with those of its neighbors. */
  const reachArcs = $derived.by((): Position[][] => {
    if (!reach || !place) return [];
    const at = (i: number, km: number) => destination(place, (i * 360) / reach.length, km);
    return reach.flatMap((km, i) => {
      if (km === null) return [];
      const next = reach[(i + 1) % reach.length];
      return [[at(i, km), at(i + 0.5, km), at(i + 1, km), ...(next ? [at(i + 1, next)] : [])]];
    });
  });

  /** Minutes ahead that are shown of each, and of the highlighted one. */
  const AHEAD_MIN = 2;
  const FAR_AHEAD_MIN = 5;
  const moving = $derived(
    !live
      ? []
      : aircraft.flatMap((a) => {
          const chosen = a.icao === highlighted;
          const minutes = chosen ? FAR_AHEAD_MIN : AHEAD_MIN;
          const marks = Array.from({ length: minutes }, (_, i) => aheadOf(a, 60 * (i + 1)));
          const from = positionOf(a);
          if (!from || a.stale || marks.some((m) => m === null)) return [];
          return [{ id: a.icao, chosen, from, marks: marks as Position[] }];
        }),
  );
  const nearest = $derived.by(() => {
    const chosen = live && place && aircraft.find((a) => a.icao === highlighted && !a.stale);
    const approach = chosen && closestApproach(chosen, place);
    return approach && approach.seconds < 600 ? { from: positionOf(chosen)!, approach } : null;
  });

  /** Whether marks that are so far apart have room for a label each. */
  const roomy = (frame: MapFrame, a: Position, b: Position) => {
    const [[x0, y0], [x1, y1]] = [frame.at(a), frame.at(b)];
    return Math.hypot(x1 - x0, y1 - y0) > 34;
  };
  const px = ([x, y]: Point) => `${x.toFixed(1)},${y.toFixed(1)}`;
</script>

{#snippet symbol({ look, heavy, color }: AircraftItem, angle: number | null)}
  <AircraftSymbol {look} {heavy} {angle} fill={color} />
{/snippet}

{#snippet under(origin: Position)}
  {#if aviation}<path class="lake" d={mapPath(aviation.lakes, aviation.lakeScale, origin)} />{/if}
  {#if reachArcs.length}
    <path class="reach" d={reachArcs.map((a) => mapLine(a, origin)).join("")} data-testid="reach" />
  {/if}
{/snippet}

{#snippet overlay(frame: MapFrame)}
  {#if aviation}<AviationLayer {aviation} {frame} />{/if}
  {#each aircraft as a (a.icao)}
    {#each trailPieces(a) as { color, points }, i (i)}
      <polyline
        class={["trail", { stale: a.stale, chosen: a.icao === highlighted }]}
        points={points.map((p) => px(frame.at(p))).join(" ")}
        style:stroke={color}
      />
    {/each}
  {/each}
  {#each moving as { id, chosen, from, marks } (id)}
    <g class={["ahead", { chosen }]} data-ahead={id}>
      <polyline points={[from, marks.at(-1)!].map((p) => px(frame.at(p))).join(" ")} />
      {#each marks.map(frame.at) as [x, y], i (i)}
        <circle cx={x} cy={y} r={chosen ? 2.5 : 1.5} />
        {#if chosen && (i === marks.length - 1 || roomy(frame, from, marks[0]!))}<text x={x + 6} y={y - 4}>{i + 1} min</text>{/if}
      {/each}
    </g>
  {/each}
  {#if nearest && place}
    {@render closest(nearest.approach, [nearest.from, nearest.approach.position, place].map(frame.at))}
  {/if}
{/snippet}

{#snippet closest(approach: Approach, [from, at, you]: Point[])}
  <g class="nearest" data-testid="closest">
    <polyline points={[from!, at!, you!].map(px).join(" ")} />
    <path d="M-4-4 4 4M4-4-4 4" transform="translate({px(at!)})" />
    <text x={at![0] + 8} y={at![1] + 14}>
      closest: {formatDistance(approach.km)} km in {formatMinutes(approach.seconds)}
    </text>
  </g>
{/snippet}

<TrackMap
  bind:this={map}
  {items}
  {home}
  {highlight}
  {highlighted}
  {live}
  {symbol}
  {under}
  {overlay}
  fine
  noun="aircraft"
  mark="aircraft"
  attribute="data-icao"
  minKm={60}
  emptyKm={200}
  faintTrail={0}
/>

<style>
  .lake {
    fill: #56707a22;
    stroke: #3e535b;
    vector-effect: non-scaling-stroke;
  }

  .reach {
    fill: none;
    stroke: var(--muted);
    stroke-dasharray: 1 5;
    stroke-linecap: round;
    stroke-width: 1.6;
    opacity: 0.7;
    vector-effect: non-scaling-stroke;
  }

  polyline {
    fill: none;
    stroke-linejoin: round;
  }

  .trail {
    stroke-width: 2;
    opacity: 0.75;
  }

  .trail.stale {
    opacity: 0.3;
  }

  .trail.chosen {
    stroke-width: 4;
    opacity: 1;
  }

  .ahead polyline {
    stroke: var(--text);
    stroke-dasharray: 5 4;
    opacity: 0.45;
  }

  .ahead circle {
    fill: var(--text);
    opacity: 0.6;
  }

  .ahead.chosen polyline {
    stroke: var(--accent);
    opacity: 1;
  }

  .ahead.chosen circle {
    fill: var(--accent);
    opacity: 1;
  }

  .nearest polyline,
  .nearest path {
    stroke: var(--accent);
    stroke-width: 1.5;
  }

  .nearest polyline {
    stroke-dasharray: 1 4;
    stroke-linecap: round;
  }

  text {
    font-size: 11px;
    fill: var(--accent);
    paint-order: stroke;
    stroke: var(--bg);
    stroke-width: 3px;
  }
</style>
