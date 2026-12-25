<script lang="ts" module>
  import { skyPoint } from "../lib/satellites";

  const R = 84;

  /** Where to draw something in the sky, both in degrees. */
  export const inSky = (azimuth: number, elevation: number): [number, number] => {
    const [x, y] = skyPoint(azimuth, elevation);
    return [x * R, y * R];
  };
</script>

<script lang="ts">
  /** The sky above: the horizon is the edge, overhead is the middle, and north is up. */
  import type { Snippet } from "svelte";

  let { label, testid, children }: { label: string; testid: string; children: Snippet } = $props();

  const LETTERS = ["N", "E", "S", "W"].map((letter, i) => {
    const [x, y] = skyPoint(i * 90, 0);
    return { letter, x: x * (R + 9), y: y * (R + 9) + 4 };
  });
</script>

<svg viewBox="-100 -100 200 200" role="img" aria-label={label} data-testid={testid}>
  <circle class="horizon" r={R} />
  {#each [30, 60] as e (e)}
    <circle class="ring" r={(R * (90 - e)) / 90} />
    <text class="height" x="2" y={(R * (90 - e)) / 90 - 2}>{e}°</text>
  {/each}
  <path class="ring" d="M{-R} 0H{R}M0 {-R}V{R}" />
  {#each LETTERS as { letter, x, y } (letter)}
    <text class="point" {x} {y}>{letter}</text>
  {/each}
  {@render children()}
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
</style>
