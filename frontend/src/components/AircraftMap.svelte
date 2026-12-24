<script lang="ts" module>
  import mapUrl from "../assets/map.json?url";
  import type { MapData } from "../lib/geo";

  let loading: Promise<MapData> | null = null;

  /** The coastlines, fetched when first needed. */
  function loadMap(): Promise<MapData> {
    loading ??= fetch(mapUrl).then((r) => {
      if (!r.ok) throw new Error(r.statusText);
      return r.json() as Promise<MapData>;
    });
    loading.catch(() => (loading = null)); // try again next time
    return loading;
  }
</script>

<script lang="ts">
  import { onMount, untrack } from "svelte";
  import { formatAltitude, formatDistance, nameOf } from "../lib/aircraft";
  import {
    chooseOrigin, clampMap, distanceKm, edgeArrow, fitMap, mapPath, MAX_KM, project, rings, roundKm,
    toScreen, trackOnMap, zoomMap, type MapView, type Point, type Position,
  } from "../lib/geo"; // prettier-ignore
  import { highlight } from "../lib/highlight.svelte";
  import type { Aircraft, Location } from "../lib/protocol";

  let {
    aircraft,
    home,
    highlighted,
    live,
  }: {
    aircraft: Aircraft[];
    home: Location | null;
    highlighted: string | null;
    live: boolean;
  } = $props();

  const CLICK_PX = 4; // less movement than this is a click
  /** Nobody needs to see less than this around the traffic, or, without traffic, around home. */
  const MIN_KM = 60;
  const EMPTY_KM = 200;
  /** Points of the faint trail; the highlighted aircraft shows all it has. */
  const SHORT_TRAIL = 15;

  let map = $state.raw<MapData | null>(null);
  let failed = $state(false);
  let width = $state(0);
  let height = $state(0);
  const size = $derived({ width, height });

  onMount(() => {
    loadMap().then(
      (m) => (map = m),
      () => (failed = true),
    );
  });

  interface Located {
    a: Aircraft;
    position: Position;
  }
  const located = $derived(
    aircraft.flatMap((a): Located[] =>
      a.latitude === null || a.longitude === null ? [] : [{ a, position: [a.latitude, a.longitude] }],
    ),
  );

  const homePosition = $derived<Position | null>(home ? [home.latitude, home.longitude] : null);
  let origin = $state.raw<Position | null>(null);
  let view = $state.raw<MapView>({ x: 0, y: 0, scale: 1 });
  /** The user has moved or zoomed the map, so it no longer adjusts itself. */
  let moved = $state(false);
  let fitted = ""; // for which origin and size

  $effect.pre(() => {
    const next = chooseOrigin(untrack(() => origin), homePosition, located.map((l) => l.position)); // prettier-ignore
    if (next !== untrack(() => origin)) {
      origin = next;
      moved = false;
    }
  });

  const atHome = $derived(origin !== null && origin === homePosition);
  const homePoint = $derived.by(() => {
    // Simulated or recorded aircraft may be on the other side of the world.
    if (!origin || !homePosition || distanceKm(origin, homePosition) > MAX_KM) return null;
    return project(origin, homePosition);
  });

  // Show everything, until the user takes over. Never while an aircraft is being looked at.
  $effect.pre(() => {
    if (!origin || moved || highlighted || !width || !height) return;
    const points = located.map((l) => project(origin!, l.position)).filter((p) => Math.hypot(...p) < 600);
    if (atHome) points.push([0, 0]);
    const key = `${origin} ${width} ${height} ${located.length > 0}`;
    const current = untrack(() => view);
    const outside = points.some((p) => edgeArrow(size, toScreen(current, size, p)) !== null);
    if (key === fitted && !outside) return;
    fitted = key;
    view = fitMap(points, size, located.length ? MIN_KM : EMPTY_KM);
  });

  const coast = $derived(map && origin ? mapPath(map.coast, map.scale, origin) : "");
  const borders = $derived(map && origin ? mapPath(map.borders, map.scale, origin) : "");

  const drawn = $derived.by(() => {
    if (!origin) return [];
    const from = origin;
    const at = (p: Position) => toScreen(view, size, project(from, p));
    return located.map(({ a, position }) => ({
      a,
      point: at(position),
      angle: a.track_deg === null ? null : trackOnMap(from, position, a.track_deg),
      trail: [...a.trail.map(at), at(position)],
    }));
  });
  const chosen = $derived(drawn.find((d) => d.a.icao === highlighted) ?? null);
  const arrow = $derived(chosen ? edgeArrow(size, chosen.point) : null);
  const homeAt = $derived(homePoint ? toScreen(view, size, homePoint) : null);
  const ringKm = $derived(homePoint && width && height ? rings(view, size, homePoint) : []);
  const barKm = $derived(roundKm(140 / view.scale));

  const line = (points: Point[]) => points.map((p) => p.map((n) => n.toFixed(1)).join(",")).join(" ");

  export function zoom(factor: number, at: Point = [width / 2, height / 2]) {
    if (!origin) return;
    moved = true;
    view = zoomMap(view, size, factor, at);
  }

  /** Back to showing everything. */
  export function reset() {
    moved = false;
    fitted = "";
  }

  function pan(dx: number, dy: number) {
    if (!origin) return;
    moved = true;
    view = clampMap({ ...view, x: view.x - dx / view.scale, y: view.y + dy / view.scale }, size);
  }

  function onkeydown(e: KeyboardEvent) {
    const step = 60;
    const by = {
      ArrowLeft: [step, 0],
      ArrowRight: [-step, 0],
      ArrowUp: [0, step],
      ArrowDown: [0, -step],
    }[e.key];
    if (!by || e.ctrlKey || e.metaKey || e.altKey) return;
    e.preventDefault();
    pan(by[0]!, by[1]!);
  }

  // Registered by hand because Svelte adds wheel listeners as passive.
  function wheelZoom(node: HTMLElement) {
    const onwheel = (e: WheelEvent) => {
      e.preventDefault();
      const unit = e.deltaMode === WheelEvent.DOM_DELTA_LINE ? 30 : 1;
      const box = node.getBoundingClientRect();
      const at: Point = [e.clientX - box.left, e.clientY - box.top];
      zoom(Math.exp(-Math.max(-200, Math.min(200, e.deltaY * unit)) * 0.002), at);
    };
    node.addEventListener("wheel", onwheel, { passive: false });
    return () => node.removeEventListener("wheel", onwheel);
  }

  let drag: { x: number; y: number; moving: boolean } | null = null;

  function onpointerdown(e: PointerEvent) {
    if (e.button === 0) drag = { x: e.clientX, y: e.clientY, moving: false };
  }

  function onpointermove(e: PointerEvent & { currentTarget: HTMLElement }) {
    if (!drag) return;
    if (!(e.buttons & 1)) {
      drag = null; // released outside the map
      return;
    }
    const [dx, dy] = [e.clientX - drag.x, e.clientY - drag.y];
    if (!drag.moving) {
      if (Math.hypot(dx, dy) < CLICK_PX) return;
      drag.moving = true;
      // Only now, or a click wouldn't reach the aircraft.
      e.currentTarget.setPointerCapture(e.pointerId);
    }
    drag.x = e.clientX;
    drag.y = e.clientY;
    pan(dx, dy);
  }
</script>

{#snippet symbol(angle: number | null)}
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

<!-- Everything here is also available from the table, the buttons or the keyboard. -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
<div
  class={["map", { old: !live }]}
  role="group"
  aria-label="Map of aircraft. Arrow keys move it."
  tabindex="0"
  bind:clientWidth={width}
  bind:clientHeight={height}
  {@attach wheelZoom}
  {onkeydown}
  {onpointerdown}
  {onpointermove}
  onpointerup={() => (drag = null)}
  onpointercancel={() => (drag = null)}
>
  {#if origin && width && height}
    <svg {width} {height} data-testid="map">
      <g
        class="land"
        transform="translate({width / 2} {height / 2}) scale({view.scale} {-view.scale}) translate({-view.x} {-view.y})"
      >
        <path class="coast" d={coast} data-testid="coast" />
        <path class="border" d={borders} />
      </g>

      {#if homeAt}
        {#each ringKm as km (km)}
          <circle class="ring" cx={homeAt[0]} cy={homeAt[1]} r={km * view.scale} />
          <text class="ring-label" x={homeAt[0]} y={homeAt[1] - km * view.scale - 3}>{km} km</text>
        {/each}
        <g class="home" transform="translate({homeAt[0]} {homeAt[1]})" data-testid="home">
          <circle r="3.5" />
          <path d="M-8 0H8M0-8V8" />
          <text y="20">You</text>
        </g>
      {/if}

      {#each drawn as { a, trail } (a.icao)}
        {#if a.icao !== highlighted}
          <polyline class={["trail", { stale: a.stale }]} points={line(trail.slice(-SHORT_TRAIL))} />
        {/if}
      {/each}

      {#each drawn as { a, point, angle } (a.icao)}
        <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
        <g
          class={["aircraft", { stale: a.stale, chosen: a.icao === highlighted }]}
          data-icao={a.icao}
          transform="translate({point[0].toFixed(1)} {point[1].toFixed(1)})"
          onpointerenter={() => highlight.enter(a.icao)}
          onpointerleave={() => highlight.leave(a.icao)}
          onclick={() => highlight.toggle(a.icao)}
        >
          <circle class="hit" r="14" />
          <g class="look">
            {@render symbol(angle)}
            <text x="13" y="4">{nameOf(a)}</text>
          </g>
        </g>
      {/each}

      <!-- Drawn once more, on top. Moving the original there would take it from under the pointer. -->
      {#if chosen}
        <polyline class="trail full" points={line(chosen.trail)} />
        <g
          class="highlight"
          data-testid="highlight"
          data-icao={chosen.a.icao}
          transform="translate({chosen.point[0].toFixed(1)} {chosen.point[1].toFixed(1)})"
        >
          <circle class="halo" r="20" />
          <g transform="scale(1.5)">{@render symbol(chosen.angle)}</g>
          <text x="25" y="0">{nameOf(chosen.a)}</text>
          <text class="more" x="25" y="14">
            {formatAltitude(chosen.a)}{chosen.a.altitude_ft === null ? "" : " ft"}
          </text>
        </g>
      {/if}
      {#if chosen && arrow}
        <g class="outside" data-testid="edge-arrow" transform="translate({arrow.x} {arrow.y})">
          <path d="M0-13 10 9 0 4-10 9Z" transform="rotate({arrow.angle})" />
          <text
            x={arrow.x > width / 2 ? -18 : 18}
            y={arrow.y > height / 2 ? -14 : 22}
            text-anchor={arrow.x > width / 2 ? "end" : "start"}
          >
            {nameOf(chosen.a)}{chosen.a.distance_km === null
              ? ""
              : `, ${formatDistance(chosen.a.distance_km)} km`}
          </text>
        </g>
      {/if}

      <g class="bar" transform="translate(12 {height - 14})">
        <path d="M0-5V0H{barKm * view.scale}V-5" />
        <text x="4" y="-6">{barKm} km</text>
      </g>
      <text class="north" x="14" y="20">N ↑</text>
    </svg>
  {:else}
    <p class="message">
      The map appears with the first position{homePosition ? "" : ", or when you enter your location"}.
    </p>
  {/if}
  {#if failed}<p class="failed" role="alert">The coastlines could not be loaded.</p>{/if}
  {#if !live && aircraft.length}<p class="badge" data-testid="not-live">Not live</p>{/if}
  <div class="buttons">
    <button aria-label="Zoom in" title="Zoom in" disabled={!origin} onclick={() => zoom(1.6)}>+</button>
    <button aria-label="Zoom out" title="Zoom out" disabled={!origin} onclick={() => zoom(1 / 1.6)}>−</button>
    <button disabled={!origin} title="Show all aircraft" onclick={reset}>Reset</button>
  </div>
</div>

<style>
  .map {
    position: relative;
    flex: 1;
    min-width: 0;
    overflow: hidden;
    background: var(--bg);
    touch-action: none;
    user-select: none;
    cursor: grab;
  }

  .map:focus-visible {
    outline-offset: -2px;
  }

  .map:active {
    cursor: grabbing;
  }

  svg {
    display: block;
    position: absolute;
  }

  .land path {
    fill: none;
    vector-effect: non-scaling-stroke;
    stroke-linejoin: round;
  }

  .coast {
    stroke: #56707a;
  }

  .border {
    stroke: #4a5659;
    stroke-dasharray: 5 4;
  }

  .ring {
    fill: none;
    stroke: var(--line);
  }

  text {
    font-size: 11px;
    fill: var(--text);
    paint-order: stroke;
    stroke: var(--bg);
    stroke-width: 3px;
  }

  .ring-label {
    fill: var(--muted);
    text-anchor: middle;
  }

  .home circle {
    fill: var(--text);
  }

  .home path {
    stroke: var(--text);
  }

  .home text {
    text-anchor: middle;
  }

  .trail {
    fill: none;
    stroke: var(--trace);
    stroke-width: 1.5;
    opacity: 0.35;
    pointer-events: none;
  }

  .shape {
    fill: var(--trace);
    stroke: var(--bg);
  }

  .hit {
    fill: transparent;
  }

  .aircraft {
    cursor: pointer;
  }

  .aircraft.stale .look,
  .trail.stale {
    opacity: 0.4;
  }

  .trail.stale {
    opacity: 0.15;
  }

  .aircraft.chosen .look {
    opacity: 0;
  }

  .old .aircraft .look,
  .old .trail {
    opacity: 0.4;
  }

  .old .aircraft.chosen .look {
    opacity: 0;
  }

  .highlight,
  .outside {
    pointer-events: none;
  }

  .highlight .shape,
  .outside path {
    fill: var(--accent);
  }

  .halo {
    fill: none;
    stroke: var(--accent);
    stroke-width: 1.5;
  }

  .highlight text,
  .outside text {
    font-size: 13px;
    font-weight: 700;
    fill: var(--accent);
  }

  .highlight .more {
    font-size: 12px;
    font-weight: normal;
  }

  .trail.full,
  .old .trail.full {
    stroke: var(--accent);
    stroke-width: 2;
    opacity: 1;
  }

  .bar path {
    fill: none;
    stroke: var(--muted);
  }

  .bar text,
  .north {
    fill: var(--muted);
  }

  .message,
  .failed,
  .badge {
    position: absolute;
    margin: 0;
    padding: 6px 10px;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 4px;
  }

  .message {
    top: 40%;
    left: 50%;
    width: max-content;
    max-width: 80%;
    transform: translateX(-50%);
    text-align: center;
  }

  .failed {
    bottom: 12px;
    right: 12px;
    color: var(--bad);
  }

  .badge {
    top: 10px;
    left: 50%;
    transform: translateX(-50%);
    border-color: var(--accent);
    color: var(--accent);
    font-weight: 600;
  }

  .buttons {
    position: absolute;
    top: 10px;
    right: 10px;
    display: flex;
    gap: 4px;
  }
</style>
