<script lang="ts">
  /** Where a balloon will probably land: a cross, and for the highlighted one also how sure that is. */
  import { landingLabel, positionOf } from "../lib/balloons";
  import type { Position } from "../lib/geo";
  import type { Balloon } from "../lib/protocol";
  import type { MapFrame } from "./TrackMap.svelte";

  let { balloon, frame, chosen }: { balloon: Balloon; frame: MapFrame; chosen: boolean } = $props();

  const landing = $derived(balloon.landing);
  const here = $derived(positionOf(balloon));
  const text = (p: Position) => frame.at(p).map((n) => n.toFixed(1)).join(","); // prettier-ignore
  const at = $derived(landing && frame.at([landing.latitude, landing.longitude]));
  const outline = (points: Position[]) => points.map(text).join(" ");
</script>

{#if landing && here && at}
  <g class={["landing", { chosen, stale: balloon.stale }]} data-landing={balloon.serial}>
    {#if chosen}
      <polygon class="most" points={outline(landing.most)} data-testid="landing-area" />
      <polygon class="half" points={outline(landing.half)} />
      {#each landing.points.map(frame.at) as [x, y], i (i)}
        <circle cx={x.toFixed(1)} cy={y.toFixed(1)} r="1.5" />
      {/each}
    {/if}
    <polyline points="{text(here)} {at.map((n) => n.toFixed(1)).join(',')}" />
    <path d="M-5-5 5 5M5-5-5 5" transform="translate({at[0].toFixed(1)} {at[1].toFixed(1)})" />
    {#if chosen}<text x={at[0]} y={at[1] + 19}>{landingLabel(landing)}</text>{/if}
  </g>
{/if}

<style>
  polyline {
    fill: none;
    stroke: var(--muted);
    stroke-dasharray: 2 5;
  }

  path {
    fill: none;
    stroke: var(--muted);
    stroke-width: 2;
  }

  polygon {
    fill: var(--accent);
    fill-opacity: 0.07;
    stroke: var(--accent);
  }

  .most {
    stroke-dasharray: 6 4;
  }

  circle {
    fill: var(--accent);
    opacity: 0.6;
  }

  text {
    font-size: 11px;
    text-anchor: middle;
    fill: var(--accent);
    paint-order: stroke;
    stroke: var(--bg);
    stroke-width: 3px;
  }

  .chosen polyline,
  .chosen path {
    stroke: var(--accent);
  }

  .stale:not(.chosen) {
    opacity: 0.5;
  }
</style>
