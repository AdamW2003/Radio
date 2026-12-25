<script lang="ts">
  /** The way of a shower's radiant across the sky. Not that of its meteors: they appear anywhere. */
  import type { Shower } from "../lib/protocol";
  import { at, describeSky, visibleParts } from "../lib/showers";
  import SkyDome, { inSky } from "./SkyDome.svelte";

  let { shower, now }: { shower: Shower; now: number } = $props();

  const sky = $derived(shower.sky!);
  const parts = $derived(visibleParts(sky.path));
  const draw = (path: typeof sky.path) =>
    path.map(([, a, e]) => inSky(a, e).map((n) => n.toFixed(1)).join(",")).join(" "); // prettier-ignore
  const inBest = (time: number) => {
    if (!sky.best) return false;
    // The best hours may go beyond the 24 hours, and then continue at their other end.
    return [-86164, 0, 86164].some((d) => time + d >= sky.best![0] && time + d <= sky.best![1]);
  };
  const best = $derived(
    parts.flatMap((part) => visibleParts(part.map(([t, a, e]) => [t, a, inBest(t) ? e : -1]))),
  );
  const current = $derived.by(() => {
    const p = shower.active ? at(sky.path, now) : null;
    return p && p[2] > 0 ? inSky(p[1], p[2]) : null;
  });
  /** Every third hour of the clock. */
  const hours = $derived(
    sky.path
      .map(([t, a, e]) => ({ t, e, at: inSky(a, e), clock: new Date(t * 1000) }))
      .filter((p, i) => i > 0 && p.e > 3 && p.clock.getHours() % 3 === 0 && p.clock.getMinutes() < 10),
  );
</script>

<SkyDome label="Radiant of the {shower.name} across the sky. {describeSky(sky)}" testid="radiant">
  {#each parts as part (part[0]![0])}
    <polyline class="way" points={draw(part)} />
  {/each}
  {#each best as part (part[0]![0])}
    <polyline class="best" points={draw(part)} />
  {/each}
  {#each hours as h (h.t)}
    <circle class="hour" cx={h.at[0]} cy={h.at[1]} r="2" />
    <text x={h.at[0] + 4} y={h.at[1] - 4}>{String(h.clock.getHours()).padStart(2, "0")}</text>
  {/each}
  {#if current}
    <g class="now" transform="translate({current[0]} {current[1]})">
      <circle r="7" />
      <title>Now</title>
    </g>
  {/if}
</SkyDome>

<style>
  polyline {
    fill: none;
    stroke: var(--trace);
    stroke-linejoin: round;
  }

  .way {
    stroke-width: 1.5;
    stroke-dasharray: 3 3;
  }

  .best {
    stroke-width: 4;
    stroke-linecap: round;
  }

  .hour {
    fill: var(--text);
  }

  text {
    font-size: 9px;
    fill: var(--text);
  }

  .now {
    fill: none;
    stroke: var(--accent);
    stroke-width: 2;
  }
</style>
