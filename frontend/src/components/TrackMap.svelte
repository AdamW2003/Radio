<script lang="ts" module>
  import fineUrl from "../assets/map-fine.json?url";
  import mapUrl from "../assets/map.json?url";
  import type { MapData, MapView, Point, Position, Size } from "../lib/geo";

  /** Something on the map. Those with an unknown position aren't drawn. */
  export interface MapItem {
    id: string;
    name: string;
    position: Position | null;
    /** Direction in degrees clockwise from north, or null if it has none. */
    direction: number | null;
    /** Earlier positions, oldest first. */
    trail: Position[];
    stale: boolean;
    distance_km: number | null;
    /** Second line of the label when it is highlighted. */
    more: string;
    /** Second line of the label otherwise. */
    note?: string;
  }

  /** What is needed to draw something on the map. */
  export interface MapFrame {
    origin: Position;
    view: MapView;
    size: Size;
    /** Where a position is on the screen. */
    at: (p: Position) => Point;
  }

  const loading: Record<string, Promise<MapData>> = {};

  /** Coastlines, fetched when first needed. */
  function loadMap(url: string): Promise<MapData> {
    const map = (loading[url] ??= fetch(url).then((r) => {
      if (!r.ok) throw new Error(r.statusText);
      return r.json() as Promise<MapData>;
    }));
    map.catch(() => delete loading[url]); // try again next time
    return map;
  }

  /** The finer coastlines are only drawn up to this far from the origin, or there would be too many. */
  const FINE_KM = 600;
</script>

<script lang="ts" generics="T extends MapItem">
  /** The map of what is tracked: coastlines, distances, symbols and trails. */
  import { onMount, untrack, type Snippet } from "svelte";
  import {
    chooseOrigin, clampMap, distanceKm, edgeArrow, fitMap, mapPath, MAX_KM, project,
    rings, roundKm, toScreen, trackOnMap, zoomMap,
  } from "../lib/geo"; // prettier-ignore
  import { formatDistance } from "../lib/format";
  import type { Highlight } from "../lib/highlight.svelte";
  import type { Location } from "../lib/protocol";

  interface Props {
    items: T[];
    home: Location | null;
    highlight: Highlight;
    highlighted: string | null;
    live: boolean;
    /** What they are: "aircraft", "balloons", "ships". */
    noun: string;
    /** Class of a symbol, and the attribute with its id. */
    mark: string;
    attribute: string;
    /** Not less than this is shown around them, or, without any, around home. */
    minKm: number;
    emptyKm: number;
    /** Points of the faint trail that all have. The highlighted one shows all there are. */
    faintTrail: number;
    /** What an item looks like, around 0,0. The angle is clockwise from up. */
    symbol: Snippet<[item: T, angle: number | null]>;
    /** How far from its origin the map goes. */
    maxKm?: number;
    /** The map adjusts itself to show all items. Otherwise it starts, and stays, around home. */
    follow?: boolean;
    /** Other places that the map adjusts itself to. */
    also?: Position[];
    /** Show finer coastlines when looking closely. */
    fine?: boolean;
    /** Under everything, even the coastlines. Not part of the SVG. */
    beneath?: Snippet<[frame: MapFrame]>;
    /** Lines under the items, in km from the origin. */
    under?: Snippet<[origin: Position]>;
    /** More under the items, in px. */
    overlay?: Snippet<[frame: MapFrame]>;
    /** In a corner, what colors mean. Not part of the SVG. */
    legend?: Snippet;
  }
  let {
    items, home, highlight, highlighted, live, noun, mark, attribute, minKm, emptyKm, faintTrail, symbol,
    maxKm = MAX_KM, follow = true, fine = false, beneath, under, overlay, legend,
    also = [],
  }: Props = $props(); // prettier-ignore

  const CLICK_PX = 4; // less movement than this is a click

  let map = $state.raw<MapData | null>(null);
  let fineMap = $state.raw<MapData | null>(null);
  let failed = $state(false);
  let width = $state(0);
  let height = $state(0);
  const size = $derived({ width, height });

  onMount(() => {
    loadMap(mapUrl).then(
      (m) => (map = m),
      () => (failed = true),
    );
    // (Without it, the others stay.)
    if (fine) loadMap(fineUrl).then((m) => (fineMap = m), () => {}); // prettier-ignore
  });

  interface Located {
    item: T;
    position: Position;
  }
  const located = $derived(
    items.flatMap((item): Located[] => (item.position ? [{ item, position: item.position }] : [])),
  );

  const homePosition = $derived<Position | null>(home ? [home.latitude, home.longitude] : null);
  let origin = $state.raw<Position | null>(null);
  let view = $state.raw<MapView>({ x: 0, y: 0, scale: 1 });
  /** The user has moved or zoomed the map, so it no longer adjusts itself. */
  let moved = $state(false);
  let fitted = ""; // for which origin and size

  $effect.pre(() => {
    const traffic = follow ? located.map((l) => l.position) : [];
    const next = chooseOrigin(untrack(() => origin), homePosition, traffic);
    if (next !== untrack(() => origin)) {
      origin = next;
      moved = false;
    }
  });

  const atHome = $derived(origin !== null && origin === homePosition);
  const homePoint = $derived.by(() => {
    // What is simulated or recorded may be on the other side of the world.
    if (!origin || !homePosition || distanceKm(origin, homePosition) > maxKm) return null;
    return project(origin, homePosition);
  });

  // Show everything, until the user takes over. Never while something is being looked at.
  $effect.pre(() => {
    if (!origin || moved || highlighted || !width || !height) return;
    const shown = follow ? located : [];
    const places = [...shown.map((l) => l.position), ...also];
    const points = places.map((p) => project(origin!, p)).filter((p) => Math.hypot(...p) < 600);
    if (atHome) points.push([0, 0]);
    const key = `${origin} ${width} ${height} ${shown.length > 0}`;
    const current = untrack(() => view);
    const outside = points.some((p) => edgeArrow(size, toScreen(current, size, p)) !== null);
    if (key === fitted && !outside) return;
    fitted = key;
    view = fitMap(points, size, shown.length ? minKm : emptyKm, maxKm);
  });

  const paths = (m: MapData | null, km: number) =>
    m && origin
      ? { coast: mapPath(m.coast, m.scale, origin, km), borders: mapPath(m.borders, m.scale, origin, km) }
      : null;
  const wholePaths = $derived(paths(map, maxKm));
  const finePaths = $derived(paths(fineMap, FINE_KM));
  /** From the origin to the farthest corner of the view, km. */
  const cornerKm = $derived(Math.hypot(view.x, view.y) + Math.hypot(width, height) / 2 / view.scale);
  const land = $derived((cornerKm < FINE_KM && finePaths) || wholePaths);

  const frame = $derived.by((): MapFrame | null => {
    if (!origin) return null;
    const from = origin;
    return { origin, view, size, at: (p) => toScreen(view, size, project(from, p)) };
  });

  const drawn = $derived.by(() => {
    if (!frame) return [];
    const { origin: from, at } = frame;
    return located.map(({ item, position }) => ({
      item,
      point: at(position),
      angle: item.direction === null ? null : trackOnMap(from, position, item.direction),
      trail: [...item.trail.map(at), at(position)],
    }));
  });
  const chosen = $derived(drawn.find((d) => d.item.id === highlighted) ?? null);
  const arrow = $derived(chosen ? edgeArrow(size, chosen.point) : null);
  const homeAt = $derived(homePoint ? toScreen(view, size, homePoint) : null);
  const ringKm = $derived(homePoint && width && height ? rings(view, size, homePoint) : []);
  const barKm = $derived(roundKm(140 / view.scale));

  /** From km to the screen. */
  const transform = $derived(
    `translate(${width / 2} ${height / 2}) scale(${view.scale} ${-view.scale}) translate(${-view.x} ${-view.y})`,
  );

  const line = (points: Point[]) => points.map((p) => p.map((n) => n.toFixed(1)).join(",")).join(" ");

  export function zoom(factor: number, at: Point = [width / 2, height / 2]) {
    if (!origin) return;
    moved = true;
    view = zoomMap(view, size, factor, at, maxKm);
  }

  /** Back to showing everything. */
  export function reset() {
    moved = false;
    fitted = "";
  }

  /** Look at the part of the map with these places. */
  export function lookAt(places: Position[]) {
    if (!origin || !width || !height) return;
    const from = origin;
    moved = true;
    view = fitMap(places.map((p) => project(from, p)), size, minKm / 10, maxKm); // prettier-ignore
  }

  function pan(dx: number, dy: number) {
    if (!origin) return;
    moved = true;
    view = clampMap({ ...view, x: view.x - dx / view.scale, y: view.y + dy / view.scale }, size, maxKm);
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
      // Only now, or a click wouldn't reach the symbol.
      e.currentTarget.setPointerCapture(e.pointerId);
    }
    drag.x = e.clientX;
    drag.y = e.clientY;
    pan(dx, dy);
  }
</script>

<!-- Everything here is also available from the table, the buttons or the keyboard. -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
<div
  class={["map", { old: !live }]}
  role="group"
  aria-label="Map of {noun}. Arrow keys move it."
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
    {#if beneath && frame}{@render beneath(frame)}{/if}
    <svg {width} {height} data-testid="map">
      <g class="land" {transform}>
        <path class="coast" d={land?.coast ?? ""} data-testid="coast" />
        <path class="border" d={land?.borders ?? ""} />
      </g>
      {#if under}<g class="under" {transform}>{@render under(origin)}</g>{/if}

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

      {#if overlay && frame}<g class="overlay">{@render overlay(frame)}</g>{/if}

      {#each faintTrail ? drawn : [] as { item, trail } (item.id)}
        {#if item.id !== highlighted}
          <polyline class={["trail", { stale: item.stale }]} points={line(trail.slice(-faintTrail))} />
        {/if}
      {/each}

      {#each drawn as { item, point, angle } (item.id)}
        <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
        <g
          class={["item", mark, { stale: item.stale, chosen: item.id === highlighted }]}
          {...{ [attribute]: item.id }}
          transform="translate({point[0].toFixed(1)} {point[1].toFixed(1)})"
          onpointerenter={() => highlight.enter(item.id)}
          onpointerleave={() => highlight.leave(item.id)}
          onclick={() => highlight.toggle(item.id)}
        >
          <circle class="hit" r="14" />
          <g class="look">
            {@render symbol(item, angle)}
            <text x="13" y="4">{item.name}</text>
            {#if item.note}<text class="note" x="13" y="16">{item.note}</text>{/if}
          </g>
        </g>
      {/each}

      <!-- Drawn once more, on top. Moving the original there would take it from under the pointer. -->
      {#if chosen}
        <polyline class="trail full" points={line(chosen.trail)} />
        <g
          class="highlight"
          data-testid="highlight"
          {...{ [attribute]: chosen.item.id }}
          transform="translate({chosen.point[0].toFixed(1)} {chosen.point[1].toFixed(1)})"
        >
          <circle class="halo" r="20" />
          <g transform="scale(1.5)">{@render symbol(chosen.item, chosen.angle)}</g>
          <text x="25" y="0">{chosen.item.name}</text>
          <text class="more" x="25" y="14">{chosen.item.more}</text>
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
            {chosen.item.name}{chosen.item.distance_km === null
              ? ""
              : `, ${formatDistance(chosen.item.distance_km)} km`}
          </text>
        </g>
      {/if}

      <!-- A map of half the world has one scale along the rings and another across them. -->
      {#if maxKm === MAX_KM}
        <g class="bar" transform="translate(12 {height - 14})">
          <path d="M0-5V0H{barKm * view.scale}V-5" />
          <text x="4" y="-6">{barKm} km</text>
        </g>
      {/if}
      <text class="north" x="14" y="20">N ↑</text>
    </svg>
  {:else}
    <p class="message">
      The map appears with the first position{homePosition ? "" : ", or when you enter your location"}.
    </p>
  {/if}
  {#if legend && located.length}<div class="legend" data-testid="legend">{@render legend()}</div>{/if}
  {#if failed}<p class="failed" role="alert">The coastlines could not be loaded.</p>{/if}
  {#if !live && items.length}<p class="badge" data-testid="not-live">Not live</p>{/if}
  <div class="buttons">
    <button aria-label="Zoom in" title="Zoom in" disabled={!origin} onclick={() => zoom(1.6)}>+</button>
    <button aria-label="Zoom out" title="Zoom out" disabled={!origin} onclick={() => zoom(1 / 1.6)}>−</button>
    <button disabled={!origin} title={follow ? `Show all ${noun}` : "Back to the start"} onclick={reset}>Reset</button>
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

  .note {
    font-size: 10px;
    fill: var(--muted);
  }

  .overlay {
    pointer-events: none;
  }

  .old .overlay {
    opacity: 0.6;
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

  /* The symbols are drawn by whoever uses this map. */
  .map :global(.shape) {
    fill: var(--trace);
    stroke: var(--bg);
  }

  .map :global(.shape.hollow) {
    fill: var(--bg);
    stroke: var(--trace);
    stroke-width: 2;
  }

  .hit {
    fill: transparent;
  }

  .item {
    cursor: pointer;
  }

  .item.stale .look,
  .trail.stale {
    opacity: 0.4;
  }

  .trail.stale {
    opacity: 0.15;
  }

  .item.chosen .look {
    opacity: 0;
  }

  .old .item .look,
  .old .trail {
    opacity: 0.4;
  }

  .old .item.chosen .look {
    opacity: 0;
  }

  .highlight,
  .outside {
    pointer-events: none;
  }

  .highlight :global(.shape),
  .outside path {
    fill: var(--accent);
  }

  .highlight :global(.shape.hollow) {
    fill: var(--bg);
    stroke: var(--accent);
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

  .legend {
    position: absolute;
    right: 10px;
    bottom: 10px;
    padding: 4px 8px;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 4px;
    font-size: 11px;
    pointer-events: none;
  }

  /* The map is narrow then, and the scale needs the corner next to it. */
  @media (max-width: 960px) {
    .legend {
      bottom: 30px;
    }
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
