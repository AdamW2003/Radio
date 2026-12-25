<script lang="ts">
  /** The usual rhythm of a day, so that the morning isn't mistaken for a shower. */
  import { formatRate, scaleFor, usualAt, type Day } from "../lib/history";
  import { byClock } from "../lib/showers";
  import Origin from "./Origin.svelte";

  let { rhythm, days }: { rhythm: [number, number][]; days: Day[] } = $props();

  const LEFT = 34;
  const HEIGHT = 96;
  const TOP = 8;
  const base = HEIGHT - 18;
  let width = $state(400);

  const x = (hour: number) => LEFT + (hour / 24) * (width - LEFT);
  const y = (height: number) => TOP + ((90 - height) / 180) * (base - TOP);
  const curve = $derived(byClock(rhythm));
  const line = $derived(curve.map(([h, e]) => `${x(h).toFixed(1)},${y(e).toFixed(1)}`).join(" "));
  const clock = (hour: number) => `${String(Math.round(hour) % 24).padStart(2, "0")}:00`;
  const most = $derived(clock(curve.reduce((a, b) => (b[1] > a[1] ? b : a))[0]));
  const least = $derived(clock(curve.reduce((a, b) => (b[1] < a[1] ? b : a))[0]));

  const today = $derived(days.at(-1));
  const usual = $derived(Array.from({ length: 24 }, (_, h) => (today ? usualAt(days, today, h) : null)));
  const top = $derived(scaleFor(usual.map((u) => u?.rate ?? null)));
  const bar = $derived(Math.min(24, (width - LEFT) / 24 - 3));
  const tall = (rate: number) => (rate / top) * (base - TOP);
</script>

{#snippet hours()}
  {#each [0, 6, 12, 18] as h (h)}
    <text x={x(h)} y={HEIGHT - 4} text-anchor={h ? "middle" : "start"}>{String(h).padStart(2, "0")}</text>
  {/each}
{/snippet}

<section data-testid="rhythm">
  <h3>Every day, without any shower</h3>
  <p>
    Most meteors come at about {most} and fewest at about {least} here: in the morning, this side of the Earth is the
    front one on its way around the Sun. More echoes before dawn than in the evening are no sign of a shower.
  </p>
  <h4>Height of the direction the Earth flies in <Origin of="calculated" /></h4>
  <div bind:clientWidth={width}>
    <svg {width} height={HEIGHT} role="img" aria-label="Highest at about {most}, lowest at about {least}">
      {#each [90, 0, -90] as e (e)}
        <line x1={LEFT} x2={width} y1={y(e)} y2={y(e)} />
        <text x={LEFT - 5} y={y(e) + 4} text-anchor="end">{e}°</text>
      {/each}
      <polyline points={line} />
      {@render hours()}
    </svg>
  </div>
  <h4>Your usual probable meteors per hour <Origin of="inferred" /></h4>
  {#if usual.some((u) => u)}
    <svg {width} height={HEIGHT} role="img" aria-label="Median of each hour. The History view has the numbers.">
      {#each [0, top] as rate (rate)}
        <line x1={LEFT} x2={width} y1={base - tall(rate)} y2={base - tall(rate)} />
        <text x={LEFT - 5} y={base - tall(rate) + 4} text-anchor="end">{formatRate(rate)}</text>
      {/each}
      {#each usual as u, h (h)}
        {#if u}
          <rect x={x(h) + 1} width={bar} y={base - tall(u.rate)} height={tall(u.rate)} rx="2">
            <title>{clock(h)}: {formatRate(u.rate)} per hour, the median of {u.days} days</title>
          </rect>
        {/if}
      {/each}
      {@render hours()}
    </svg>
  {:else}
    <p class="muted">Not known yet: it takes a week of listening.</p>
  {/if}
</section>

<style>
  h3,
  h4,
  p {
    margin: 0 0 6px;
  }

  h3 {
    font-size: 14px;
  }

  h4 {
    margin-top: 10px;
    font-size: 12px;
    font-weight: normal;
  }

  .muted {
    color: var(--muted);
  }

  svg {
    display: block;
  }

  line {
    stroke: var(--line);
  }

  text {
    font-size: 11px;
    fill: var(--muted);
  }

  polyline {
    fill: none;
    stroke: var(--trace);
    stroke-width: 2;
    stroke-linejoin: round;
  }

  rect {
    fill: var(--trace);
  }
</style>
