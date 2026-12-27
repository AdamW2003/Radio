<script lang="ts">
  /** One reading of a sensor over time. Pointing at it tells the values. */
  import type { SensorHistory } from "../lib/protocol";
  import { formatReading, formatValue, rangeOf } from "../lib/sensors";

  let { history, psiPerBar }: { history: SensorHistory; psiPerBar: number } = $props();

  const HEIGHT = 56;
  const PAD = 5;
  let width = $state(320);
  let pointed = $state<number | null>(null);

  const points = $derived(history.points);
  const [first, last] = $derived([points[0]![0], points.at(-1)![0]]);
  const values = $derived(points.map((p) => p[1]));
  const range = $derived(rangeOf(values, history.unit));
  const x = (time: number) => (last > first ? PAD + ((time - first) / (last - first)) * (width - 2 * PAD) : width / 2);
  const y = (value: number) => PAD + ((range[1] - value) / (range[1] - range[0])) * (HEIGHT - 2 * PAD);
  const line = $derived(points.map(([t, v]) => `${x(t).toFixed(1)},${y(v).toFixed(1)}`).join(" "));
  const [least, most] = $derived([Math.min(...values), Math.max(...values)].map((v) => formatValue(v, history.unit)));
  const extremes = $derived(least === most ? least : `${least} to ${most}`);
  const shown = $derived(pointed === null ? null : (points[pointed] ?? null));

  const clock = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });
  const short = new Intl.DateTimeFormat(undefined, { timeStyle: "short" });
  const ends = $derived(last - first < 600 ? clock : short);

  function point(e: PointerEvent & { currentTarget: Element }) {
    const at = e.clientX - e.currentTarget.getBoundingClientRect().left;
    const distance = (i: number) => Math.abs(x(points[i]![0]) - at);
    pointed = points.reduce((best, _, i) => (distance(i) < distance(best) ? i : best), 0);
  }
</script>

<figure data-testid="chart">
  <figcaption>
    <b>{history.label}</b>
    <span class="num">
      {#if shown}
        {formatReading({ value: shown[1], unit: history.unit }, psiPerBar)} at {clock.format(shown[0] * 1000)}
      {:else}
        {extremes} {history.unit}
      {/if}
    </span>
  </figcaption>
  <div bind:clientWidth={width}>
    <svg
      {width}
      height={HEIGHT}
      role="img"
      aria-label="{history.label}: {points.length} values, {extremes} {history.unit}"
      onpointermove={point}
      onpointerleave={() => (pointed = null)}
    >
      <line x1="0" x2={width} y1={HEIGHT - 0.5} y2={HEIGHT - 0.5} />
      <polyline points={line} />
      {#if points.length <= 30}
        {#each points as [t, v] (t)}<circle cx={x(t)} cy={y(v)} r="2.5" />{/each}
      {/if}
      {#if shown}
        <line class="cross" x1={x(shown[0])} x2={x(shown[0])} y1="0" y2={HEIGHT} />
        <circle class="shown" cx={x(shown[0])} cy={y(shown[1])} r="4" />
      {/if}
    </svg>
  </div>
  <div class="times num"><span>{ends.format(first * 1000)}</span><span>{ends.format(last * 1000)}</span></div>
</figure>

<style>
  figure {
    margin: 0;
  }

  figcaption,
  .times {
    display: flex;
    justify-content: space-between;
    gap: 10px;
    color: var(--muted);
    font-size: 12px;
  }

  .times {
    font-size: 11px;
  }

  b {
    color: var(--text);
    font-weight: 600;
  }

  svg {
    display: block;
  }

  line {
    stroke: var(--line);
  }

  .cross {
    stroke: var(--muted);
  }

  polyline {
    fill: none;
    stroke: var(--trace);
    stroke-width: 2;
    stroke-linejoin: round;
  }

  circle {
    fill: var(--trace);
  }

  .shown {
    fill: var(--text);
    stroke: var(--panel);
    stroke-width: 2;
  }
</style>
