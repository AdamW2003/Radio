<script lang="ts">
  /** The way of a pass across the sky: the horizon is the edge, overhead is the middle. */
  import { compass } from "../lib/format";
  import type { SatellitePass } from "../lib/protocol";
  import type { Fix } from "../lib/satellites";
  import SkyDome, { inSky } from "./SkyDome.svelte";

  /** `fix`: where the satellite is, if this pass is under way. */
  let { pass, name, fix }: { pass: SatellitePass; name: string; fix: Fix | null } = $props();

  const points = $derived(pass.path.map(([a, e]) => inSky(a, e)));
  const line = $derived(points.map((p) => p.map((n) => n.toFixed(1)).join(",")).join(" "));
  const rise = $derived(points[0]);
  const set = $derived(points[points.length - 1]);
  /** The arrow in the middle of the way. */
  const arrow = $derived.by(() => {
    const m = Math.floor(points.length / 2);
    const [a, b] = [points[m - 1], points[m]];
    if (!a || !b) return null;
    return { x: b[0], y: b[1], angle: (Math.atan2(b[0] - a[0], a[1] - b[1]) * 180) / Math.PI };
  });
  const now = $derived(fix && fix.elevation > 0 ? inSky(fix.azimuth, fix.elevation) : null);
  const label = $derived(
    `${name} across the sky: from ${compass(pass.rise_azimuth)} to ${compass(pass.set_azimuth)}, ` +
      `highest at ${pass.max_elevation.toFixed(0)}° in the ${compass(pass.culmination_azimuth)}`,
  );
</script>

<SkyDome {label} testid="sky">
  <polyline class="way" points={line} data-testid="sky-path" />
  {#if arrow}
    <path class="arrow" d="M0-6 5 5 0 2-5 5Z" transform="translate({arrow.x} {arrow.y}) rotate({arrow.angle})" />
  {/if}
  {#if rise && set}
    <circle class="rise" cx={rise[0]} cy={rise[1]} r="4"><title>Rises here</title></circle>
    <path class="set" d="M-3.5-3.5 3.5 3.5M3.5-3.5-3.5 3.5" transform="translate({set[0]} {set[1]})"
      ><title>Sets here</title></path
    >
  {/if}
  {#if now}
    <g class="now" transform="translate({now[0]} {now[1]})" data-testid="sky-now">
      <circle r="8" />
      <circle class="dot" r="4" />
      <title>Now</title>
    </g>
  {/if}
</SkyDome>

<style>
  .way {
    fill: none;
    stroke: var(--trace);
    stroke-width: 2;
    stroke-linejoin: round;
  }

  .arrow {
    fill: var(--trace);
    stroke: var(--bg);
  }

  .rise {
    fill: var(--bg);
    stroke: var(--trace);
    stroke-width: 2;
  }

  .set {
    stroke: var(--trace);
    stroke-width: 2;
  }

  .now {
    fill: none;
    stroke: var(--accent);
    stroke-width: 2;
  }

  .now .dot {
    fill: var(--accent);
  }
</style>
