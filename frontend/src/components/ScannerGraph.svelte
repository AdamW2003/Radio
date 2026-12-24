<script lang="ts">
  /** The whole band: level now, strongest level so far, and where channels were found. */
  import { channelHighlight as highlight } from "../lib/highlight.svelte";
  import { formatMHz } from "../lib/format";
  import type { ScanChannel, ScanState } from "../lib/protocol";
  import { channelAt, formatChannel, formatLevel, formatLooks, graphRange } from "../lib/scanner";
  import { ticks } from "../lib/view";

  interface Props {
    scan: ScanState | null;
    channels: ScanChannel[];
    highlighted: string | null;
    live: boolean;
  }
  let { scan, channels, highlighted, live }: Props = $props();

  const LEFT = 44;
  const RIGHT = 12;
  const TOP = 38; // room for the marks and what they stand for
  const BOTTOM = 20;
  let width = $state(800);
  let height = $state(220);
  const right = $derived(Math.max(LEFT + 1, width - RIGHT));
  const bottom = $derived(Math.max(TOP + 1, height - BOTTOM));

  const spectrum = $derived(scan?.spectrum ?? null);
  const span = $derived(spectrum ? spectrum.high - spectrum.low : 1);
  const x = (freq: number) => LEFT + ((freq - (spectrum?.low ?? 0)) / span) * (right - LEFT);

  const range = $derived(spectrum ? graphRange(spectrum.level, spectrum.max) : ([-90, -30] as const));
  const y = (db: number) => {
    const part = (db - range[0]) / (range[1] - range[0]);
    return bottom - Math.min(1, Math.max(0, part)) * (bottom - TOP);
  };
  const rows = $derived.by(() => {
    const step = range[1] - range[0] > 40 ? 20 : 10;
    const out: number[] = [];
    for (let db = Math.ceil(range[0] / step) * step; db <= range[1]; db += step) out.push(db);
    return out;
  });
  const columns = $derived(
    spectrum
      ? ticks({ center: (spectrum.low + spectrum.high) / 2, span }, right - LEFT, 90)
      : { step: 1, freqs: [] },
  );

  /** A line for every stretch without gaps; with `filled`, areas down to the bottom. */
  function path(levels: readonly (number | null)[], filled: boolean): string {
    const step = (right - LEFT) / levels.length;
    let d = "";
    let last = 0;
    levels.forEach((db, i) => {
      const at = (LEFT + (i + 0.5) * step).toFixed(1);
      const before = i > 0 && levels[i - 1] !== null;
      if (db === null) {
        if (before && filled) d += `V${bottom}Z`;
        return;
      }
      last = i;
      if (before) d += `L${at} ${y(db).toFixed(1)}`;
      else d += filled ? `M${at} ${bottom}V${y(db).toFixed(1)}` : `M${at} ${y(db).toFixed(1)}`;
    });
    return filled && d && last === levels.length - 1 ? `${d}V${bottom}Z` : d;
  }
  const area = $derived(spectrum ? path(spectrum.level, true) : "");
  const strongest = $derived(spectrum ? path(spectrum.max, false) : "");

  const marks = $derived(
    channels.map((c) => ({ freq: c.freq, x: x(c.freq), max: c.max_db, active: c.active })),
  );
  const chosen = $derived(channels.find((c) => String(c.freq) === highlighted) ?? null);

  let pointer = $state<number | null>(null);
  /** What is under the pointer where there is no channel. */
  const readout = $derived.by(() => {
    if (pointer === null || chosen || !spectrum || pointer < LEFT || pointer > right) return null;
    const part = (pointer - LEFT) / (right - LEFT);
    const db = spectrum.level[Math.min(spectrum.level.length - 1, Math.floor(part * spectrum.level.length))];
    const freq = formatMHz(spectrum.low + part * span, Math.max(1000, span / (right - LEFT)));
    return `${freq} MHz${db === null || db === undefined ? "" : `, ${formatLevel(db)} dBFS`}`;
  });

  function onpointermove(e: PointerEvent & { currentTarget: SVGElement }) {
    pointer = e.clientX - e.currentTarget.getBoundingClientRect().left;
    const at = channelAt(marks, pointer);
    highlight.hovered = at === null ? null : String(at);
  }
  function onpointerleave() {
    pointer = null;
    highlight.hovered = null;
  }

  const label = $derived.by(() => {
    if (chosen && scan?.band) {
      const text =
        `${formatChannel(chosen.freq, scan.band)} MHz, ` +
        `${formatLevel(chosen.level_db)} dBFS, heard in ${formatLooks(chosen)}`;
      return { x: x(chosen.freq), text };
    }
    return readout && pointer !== null ? { x: pointer, text: readout } : null;
  });
  const anchor = $derived(
    !label ? "middle" : label.x < LEFT + 130 ? "start" : label.x > right - 130 ? "end" : "middle",
  );
</script>

<figure class={{ old: !live }}>
  <figcaption>
    <span><i class="now" aria-hidden="true"></i>{live ? "Level now" : "Last level"}</span>
    <span><i class="max" aria-hidden="true"></i>Strongest so far</span>
    <span><b aria-hidden="true">▼</b>Heard now</span>
    <span><b aria-hidden="true">▽</b>Heard before</span>
    {#if spectrum && !live}<strong data-testid="scan-not-live">Not live</strong>{/if}
  </figcaption>
  <div class="plot" bind:clientWidth={width} bind:clientHeight={height}>
    <!-- The table offers the same from the keyboard. -->
    <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
    <svg
      {width}
      {height}
      role="img"
      aria-label="Levels in the whole band. The table lists the frequencies found."
      {onpointermove}
      {onpointerleave}
      onclick={() => highlight.hovered && highlight.toggle(highlight.hovered)}
    >
      {#each rows as db (db)}
        <line class="grid" x1={LEFT} x2={right} y1={y(db)} y2={y(db)} />
        <text class="tick" x={LEFT - 6} y={y(db) + 4} text-anchor="end">{formatLevel(db)}</text>
      {/each}
      <text class="tick" x={LEFT - 6} y={TOP - 12} text-anchor="end">dBFS</text>
      {#each columns.freqs as f (f)}
        <text class="tick" x={x(f)} y={height - 5} text-anchor="middle">{formatMHz(f, columns.step)}</text>
      {/each}
      <path class="area" d={area} />
      <path class="strongest" d={strongest} />
      {#if label}
        <line class={["cursor", { chosen }]} x1={label.x} x2={label.x} y1={TOP - 14} y2={bottom} />
      {/if}
      {#each marks as m (m.freq)}
        <path
          class={["mark", { active: m.active, chosen: String(m.freq) === highlighted }]}
          data-freq={m.freq}
          d="M{m.x - 5} {TOP - 13}h10l-5 9z"
        />
      {/each}
      {#if label}
        <text
          class={["label", { chosen }]}
          x={label.x}
          y={TOP - 21}
          text-anchor={anchor}
          data-testid="scan-label">{label.text}</text
        >
      {/if}
    </svg>
  </div>
</figure>

<style>
  figure {
    display: flex;
    flex: 0 0 38%;
    flex-direction: column;
    min-height: 190px;
    max-height: 340px;
    margin: 0;
    border-bottom: 1px solid var(--line);
  }

  figcaption {
    display: flex;
    gap: 18px;
    align-items: center;
    min-height: 26px;
    padding: 4px 12px 0;
    color: var(--muted);
    font-size: 12px;
  }

  figcaption span {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  figcaption b {
    color: var(--text);
    font-weight: normal;
  }

  i {
    width: 16px;
  }

  .now {
    height: 9px;
    background: color-mix(in srgb, var(--trace) 45%, transparent);
    border-top: 1.5px solid var(--trace);
  }

  .max {
    border-top: 1px solid var(--muted);
  }

  strong {
    margin-left: auto;
    padding: 1px 8px;
    border: 1px solid var(--accent);
    border-radius: 4px;
    color: var(--accent);
  }

  .plot {
    position: relative;
    flex: 1;
    min-height: 0;
    overflow: hidden;
  }

  svg {
    display: block;
    position: absolute;
  }

  .grid {
    stroke: var(--line);
  }

  text {
    font-size: 11px;
  }

  .tick {
    fill: var(--muted);
    font-variant-numeric: tabular-nums;
  }

  .area {
    fill: color-mix(in srgb, var(--trace) 45%, transparent);
    stroke: var(--trace);
  }

  .strongest {
    fill: none;
    stroke: var(--muted);
  }

  .old .area,
  .old .strongest {
    opacity: 0.5;
  }

  .mark {
    fill: var(--bg);
    stroke: var(--text);
    cursor: pointer;
  }

  .mark.active {
    fill: var(--text);
  }

  .mark.chosen {
    stroke: var(--accent);
    stroke-width: 2.5;
  }

  .mark.active.chosen {
    fill: var(--accent);
  }

  .cursor {
    stroke: var(--muted);
    pointer-events: none;
  }

  .cursor.chosen {
    stroke: var(--accent);
    stroke-dasharray: 4 3;
  }

  .label {
    fill: var(--text);
    paint-order: stroke;
    stroke: var(--bg);
    stroke-width: 3px;
    pointer-events: none;
  }

  .label.chosen {
    fill: var(--accent);
    font-size: 12px;
    font-weight: 700;
  }
</style>
