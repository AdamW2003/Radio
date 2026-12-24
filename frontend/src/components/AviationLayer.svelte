<script lang="ts">
  /** Cities, airports and runways on the aircraft map: more of them the closer one looks. */
  import { around, lastCityRank, placeLabels, type Aviation, type Label } from "../lib/aviation";
  import { toScreen, type Point } from "../lib/geo";
  import type { MapFrame } from "./TrackMap.svelte";

  let { aviation, frame }: { aviation: Aviation; frame: MapFrame } = $props();

  // Where things are on the map only changes with its origin, not when it is moved or zoomed.
  const origin = $derived(frame.origin);
  const airports = $derived(around(aviation.airports, origin));
  const cities = $derived(around(aviation.cities, origin));

  const scale = $derived(frame.view.scale);
  const screen = (at: Point): Point => toScreen(frame.view, frame.size, at);
  const visible = ([x, y]: Point): boolean =>
    x > -20 && y > -20 && x < frame.size.width + 20 && y < frame.size.height + 20;

  const shownAirports = $derived(
    airports
      .filter((a) => scale >= (a.large ? 0.5 : 2))
      .map((airport) => ({ airport, point: screen(airport.at) }))
      .filter(({ point }) => visible(point)),
  );
  const shownCities = $derived.by(() => {
    const last = lastCityRank(scale);
    return cities
      .filter((c) => c.rank <= last)
      .map((city) => ({ city, point: screen(city.at) }))
      .filter(({ point }) => visible(point));
  });

  /** Runways, once they are long enough to be seen. */
  const runways = $derived(
    scale < 4
      ? []
      : shownAirports.flatMap(({ airport }) =>
          airport.runways.map(([a, b]) => ({ a, b, from: frame.at(a.position), to: frame.at(b.position) })),
        ),
  );

  type Kind = "airport" | "city" | "runway";
  const MOST_LABELS = 150;
  const labels = $derived.by(() => {
    const all: (Label & { kind: Kind; at: Point })[] = [];
    const add = (kind: Kind, text: string, at: Point) =>
      all.push({ kind, text, x: at[0] + 6, y: at[1] + 4, at });
    const airport = ({ airport: a, point }: (typeof shownAirports)[number]) =>
      add("airport", scale < 6 ? a.iata || a.code : `${a.name} ${a.iata || a.code}`, point);
    if (scale >= 25) {
      for (const { a, b, from, to } of runways) {
        add("runway", a.name, from);
        add("runway", b.name, to);
      }
    }
    shownAirports.filter((s) => s.airport.large).forEach(airport);
    for (const { city, point } of shownCities) add("city", city.name, point);
    shownAirports.filter((s) => !s.airport.large).forEach(airport);
    const first = all.slice(0, MOST_LABELS);
    const room = placeLabels(first);
    return first.filter((_, i) => room[i]);
  });
</script>

<g aria-hidden="true" data-testid="places">
  {#each runways as { from, to }, i (i)}
    <line class="runway" x1={from[0]} y1={from[1]} x2={to[0]} y2={to[1]} />
  {/each}
  {#if scale < 12}
    {#each shownAirports as { airport, point } (airport.code)}
      <path
        class={["airport", { large: airport.large }]}
        transform="translate({point[0].toFixed(1)} {point[1].toFixed(1)})"
        d="M0-4.5V4.5M-4.5 0H4.5"
        data-airport={airport.code}
      />
    {/each}
  {/if}
  {#each labels as { kind, text, x, y, at }, i (i)}
    <!-- (A dot without a name says nothing.) -->
    {#if kind === "city"}<circle class="city" cx={at[0].toFixed(1)} cy={at[1].toFixed(1)} r="2" />{/if}
    <text class={kind} x={x.toFixed(1)} y={y.toFixed(1)}>{text}</text>
  {/each}
</g>

<style>
  .city {
    fill: #7d8a8d;
  }

  line.runway {
    stroke: #b9a3d6;
    stroke-width: 2.5;
  }

  path.airport {
    fill: none;
    stroke: #b9a3d6;
    stroke-width: 1.2;
    opacity: 0.8;
  }

  path.airport.large {
    stroke-width: 2.2;
    opacity: 1;
  }

  text {
    font-size: 10px;
    paint-order: stroke;
    stroke: var(--bg);
    stroke-width: 3px;
  }

  text.city {
    fill: #8f9c9f;
  }

  text.airport,
  text.runway {
    fill: #b9a3d6;
  }
</style>
