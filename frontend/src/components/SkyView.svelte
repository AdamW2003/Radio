<script lang="ts">
  /** The way of a pass across the sky: the horizon is the edge, overhead is the middle. */
  import { compass } from "../lib/format";
  import type { SatellitePass } from "../lib/protocol";
  import { skyPoint, type Fix } from "../lib/satellites";

  /** `fix`: where the satellite is, if this pass is under way. */
  let { pass, name, fix }: { pass: SatellitePass; name: string; fix: Fix | null } = $props();

  const R = 84;
  const at = (azimuth: number, elevation: number) => skyPoint(azimuth, elevation).map((n) => n * R);
  const LETTERS = ["N", "E", "S", "W"].map((letter, i) => {
    const [x, y] = skyPoint(i * 90, 0);
    return { letter, x: x * (R + 9), y: y * (R + 9) + 4 };
  });
  const points = $derived(pass.path.map(([a, e]) => at(a, e)));
  const line = $derived(points.map((p) => p.map((n) => n.toFixed(1)).join(",")).join(" "));
  const rise = $derived(points[0]);
  const set = $derived(points[points.length - 1]);
  /** The arrow in the middle of the way. */
  const arrow = $derived.by(() => {
    const m = Math.floor(points.length / 2);
    const [a, b] = [points[m - 1], points[m]];
    if (!a || !b) return null;
    return { x: b[0]!, y: b[1]!, angle: (Math.atan2(b[0]! - a[0]!, a[1]! - b[1]!) * 180) / Math.PI };
  });
  const now = $derived(fix && fix.elevation > 0 ? at(fix.azimuth, fix.elevation) : null);
  const label = $derived(
    `${name} across the sky: from ${compass(pass.rise_azimuth)} to ${compass(pass.set_azimuth)}, ` +
      `highest at ${pass.max_elevation.toFixed(0)}° in the ${compass(pass.culmination_azimuth)}`,
  );
</script>

<svg viewBox="-100 -100 200 200" role="img" aria-label={label} data-testid="sky">
  <circle class="horizon" r={R} />
  {#each [30, 60] as e (e)}
    <circle class="ring" r={(R * (90 - e)) / 90} />
    <text class="height" x="2" y={(R * (90 - e)) / 90 - 2}>{e}°</text>
  {/each}
  <path class="ring" d="M{-R} 0H{R}M0 {-R}V{R}" />
  {#each LETTERS as { letter, x, y } (letter)}
    <text class="point" {x} {y}>{letter}</text>
  {/each}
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
</svg>

<style>
  svg {
    display: block;
    flex: none;
    width: 190px;
    height: 190px;
  }

  .horizon {
    fill: var(--bg);
    stroke: var(--muted);
  }

  .ring {
    fill: none;
    stroke: var(--line);
  }

  text {
    font-size: 11px;
    fill: var(--text);
  }

  .point {
    text-anchor: middle;
  }

  .height {
    font-size: 9px;
    fill: var(--muted);
  }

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
