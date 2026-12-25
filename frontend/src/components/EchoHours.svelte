<script lang="ts">
  /** Echoes per hour in the last 24 hours, compared with what is usual. */
  import { describeHourOf, formatRate, lastHours, rateOf, scaleFor, usualAt, type Day, type Hour } from "../lib/history";

  let { days, onpoint }: { days: Day[]; onpoint: (day: Day | null, hour?: Hour) => void } = $props();

  const LEFT = 34;
  const TOP = 8;
  const BOTTOM = 18;
  const HEIGHT = 150;
  const base = HEIGHT - BOTTOM;
  let width = $state(800);

  const slots = $derived(
    lastHours(days).map(({ day, hour }) => ({ day, hour, rate: rateOf(hour), usual: usualAt(days, day, hour.hour) })),
  );
  const top = $derived(scaleFor(slots.flatMap((s) => [s.rate, s.usual?.rate ?? null])));
  const slot = $derived((width - LEFT) / 24);
  const bar = $derived(Math.min(24, slot - 4));
  const x = (i: number) => LEFT + slot * (i + 24 - slots.length);
  const y = (rate: number) => base - (rate / top) * (base - TOP);
  const compared = $derived(slots.map((s) => s.usual?.days ?? 0).filter((n) => n > 0));
  const based = $derived.by(() => {
    const [least, most] = [Math.min(...compared), Math.max(...compared)];
    return least === most ? `${most}` : `${least} to ${most}`;
  });

  /** A column with a rounded top. */
  function column(left: number, rate: number): string {
    const height = base - y(rate);
    const r = Math.min(4, height, bar / 2);
    return `M${left} ${base}v${r - height}q0 ${-r} ${r} ${-r}h${bar - 2 * r}q${r} 0 ${r} ${r}V${base}Z`;
  }
</script>

<figure>
  <figcaption>
    <b>Probable meteors per hour, last 24 hours</b>
    <span><i class="now" aria-hidden="true"></i>heard</span>
    {#if compared.length}
      <span><i class="usual" aria-hidden="true"></i>usual for this hour (median of {based} earlier days)</span>
    {/if}
    <span><i class="gap" aria-hidden="true"></i>nobody listened</span>
  </figcaption>
  <div class="plot" bind:clientWidth={width}>
    <svg {width} height={HEIGHT} role="group" aria-label="Echoes per hour. The table below has the same numbers.">
      <defs>
        <pattern id="gap" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
          <path d="M0 0V6" />
        </pattern>
      </defs>
      {#each [0, top / 2, top] as rate (rate)}
        <line class="grid" x1={LEFT} x2={width} y1={y(rate)} y2={y(rate)} />
        <text x={LEFT - 6} y={y(rate) + 4} text-anchor="end">{formatRate(rate)}</text>
      {/each}
      {#each slots as s, i (s.hour.start)}
        <!-- The numbers are in the table as well, where the keyboard reaches them. -->
        <!-- svelte-ignore a11y_no_static_element_interactions -->
        <g
          class="hour"
          data-hour={s.hour.hour}
          onpointerenter={() => onpoint(s.day, s.hour)}
          onpointerleave={() => onpoint(null)}
        >
          <title>{describeHourOf(s.hour, s.usual)}</title>
          <rect class="hit" x={x(i)} y={TOP} width={slot} height={HEIGHT - TOP} />
          {#if s.rate === null}
            <rect class="nobody" x={x(i) + 1} y={TOP} width={slot - 2} height={base - TOP} />
          {:else if s.rate > 0}
            <path class="bar" d={column(x(i) + (slot - bar) / 2, s.rate)} />
          {/if}
          {#if s.usual}
            <line class="usual" x1={x(i) + 1} x2={x(i) + slot - 1} y1={y(s.usual.rate)} y2={y(s.usual.rate)} />
          {/if}
          {#if s.hour.hour % 3 === 0}
            <text x={x(i) + slot / 2} y={HEIGHT - 4} text-anchor="middle">{String(s.hour.hour).padStart(2, "0")}</text>
          {/if}
        </g>
      {/each}
    </svg>
  </div>
</figure>

<style>
  figure {
    margin: 0;
  }

  figcaption {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 18px;
    margin-bottom: 4px;
    color: var(--muted);
  }

  figcaption b {
    color: var(--text);
  }

  i {
    display: inline-block;
    margin-right: 6px;
    vertical-align: middle;
  }

  i.now {
    width: 10px;
    height: 10px;
    border-radius: 2px;
    background: var(--trace);
  }

  i.usual {
    width: 18px;
    border-top: 2px dashed var(--accent);
  }

  i.gap {
    width: 14px;
    height: 10px;
    background: repeating-linear-gradient(135deg, var(--line) 0 1.5px, transparent 1.5px 4px);
    border: 1px solid var(--line);
  }

  svg {
    display: block;
  }

  .grid {
    stroke: var(--line);
  }

  text {
    font-size: 11px;
    fill: var(--muted);
  }

  .hit {
    fill: transparent;
  }

  .hour:hover .hit {
    fill: var(--raised);
  }

  .bar {
    fill: var(--trace);
  }

  .hour:hover .bar {
    fill: var(--text);
  }

  .usual {
    stroke: var(--accent);
    stroke-width: 1.5;
    stroke-dasharray: 6 4;
  }

  pattern path {
    stroke: var(--line);
    stroke-width: 3;
  }

  .nobody {
    fill: url(#gap);
  }
</style>
