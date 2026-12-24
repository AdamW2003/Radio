<script lang="ts">
  /** The whole band: levels now, the strongest so far, and the channels found. */
  import { formatMHz } from "../lib/format";
  import { channelHighlight as highlight } from "../lib/highlight.svelte";
  import type { ScanBand, ScanChannel, ScanState } from "../lib/protocol";
  import { formatChannel, levelRange, nearestChannel } from "../lib/scanner";
  import { ticks, xAt, type View } from "../lib/view";

  interface Props {
    band: ScanBand;
    spectrum: NonNullable<ScanState["spectrum"]>;
    channels: ScanChannel[];
    highlighted: number | null;
    live: boolean;
  }
  let { band, spectrum, channels, highlighted, live }: Props = $props();

  const AXIS = 22;
  const TOP = 24; // room for the marks and the label above the strongest signal
  const REACH = 10; // px from a mark that still count as pointing at it

  let width = $state(0);
  let height = $state(0);
  let element = $state<SVGSVGElement>();

  const bottom = $derived(height - AXIS);
  const view = $derived<View>({
    center: (band.start_hz + band.stop_hz) / 2,
    span: band.stop_hz - band.start_hz,
  });
  const x = (freq: number) => xAt(view, freq, width);
  const range = $derived(levelRange(spectrum.now, spectrum.peak));
  const y = (db: number) =>
    TOP + ((range[1] - Math.min(range[1], Math.max(range[0], db))) / (range[1] - range[0])) * (bottom - TOP);

  const scale = $derived(ticks(view, width));
  const levels = $derived.by(() => {
    const step = (range[1] - range[0]) / Math.max(1, bottom - TOP) > 0.35 ? 20 : 10;
    const out: number[] = [];
    for (let db = Math.ceil(range[0] / step) * step; db <= range[1]; db += step) out.push(db);
    return out;
  });

  /** A line through all known levels, with gaps where there are none. */
  function line(db: (number | null)[], closed = false): string {
    let path = "";
    let from: number | null = null; // where the current piece starts
    const at = (k: number) => (((k + 0.5) * width) / db.length).toFixed(1);
    const end = () => {
      if (closed && from !== null) path += `V${bottom}H${at(from)}Z`;
      from = null;
    };
    db.forEach((level, k) => {
      if (level === null) return end();
      path += `${from === null ? "M" : "L"}${at(k)} ${y(level).toFixed(1)}`;
      from ??= k;
    });
    end();
    return path;
  }

  const chosen = $derived(channels.find((c) => c.freq === highlighted) ?? null);
  /** On the side of the line where it doesn't meet the legend or the edge. */
  const labelLeft = $derived(chosen !== null && x(chosen.freq) > width - 480 && x(chosen.freq) > 140);

  function pointAt(e: PointerEvent): ScanChannel | null {
    const left = element!.getBoundingClientRect().left;
    return nearestChannel(channels, e.clientX - left, x, REACH);
  }
  function onpointermove(e: PointerEvent) {
    const found = pointAt(e);
    highlight.hovered = found ? String(found.freq) : null;
  }
  function onpointerup(e: PointerEvent) {
    const found = pointAt(e);
    if (found && e.button === 0) highlight.toggle(String(found.freq));
  }
</script>

<div class="graph" bind:clientWidth={width} bind:clientHeight={height}>
  <!-- The table does the same from the keyboard. -->
  <svg
    bind:this={element}
    {width}
    {height}
    role="img"
    aria-label="Levels from {formatMHz(band.start_hz, 1000)} to {formatMHz(band.stop_hz, 1000)} MHz, with {channels.length} channels marked"
    class={{ dim: !live, pointing: chosen }}
    data-testid="scan-graph"
    {onpointermove}
    {onpointerup}
    onpointerleave={() => (highlight.hovered = null)}
  >
    {#if width && height}
      <g class="grid">
        {#each scale.freqs as f (f)}<path d="M{x(f)} {TOP}V{bottom + 4}" />{/each}
        {#each levels as db (db)}<path d="M0 {y(db)}H{width}" />{/each}
      </g>
      <path class="area" d={line(spectrum.now, true)} />
      <path class="peak" d={line(spectrum.peak)} data-testid="peak-line" />
      <path class="now" d={line(spectrum.now)} data-testid="now-line" />
      <g class="labels num">
        {#each levels as db (db)}<text x="4" y={y(db) - 3}>{db}</text>{/each}
        {#each scale.freqs as f (f)}
          {#if x(f) > 24 && x(f) < width - 24}
            <text class="middle" x={x(f)} y={bottom + 16}>{formatMHz(f, scale.step)}</text>
          {/if}
        {/each}
      </g>
      {#each channels as c (c.freq)}
        <path
          class={["mark", { active: live && c.active }]}
          data-freq={c.freq}
          transform="translate({x(c.freq)} {y(c.peak_db) - 3})"
          d="M0 0L-4.5 -8H4.5Z"
        />
      {/each}
      {#if chosen}
        <g class="chosen" data-testid="scan-highlight" data-freq={chosen.freq}>
          <path d="M{x(chosen.freq)} 0V{bottom}" />
          <text
            class="num"
            x={x(chosen.freq) + (labelLeft ? -7 : 7)}
            y="13"
            text-anchor={labelLeft ? "end" : "start"}
          >
            {formatChannel(chosen.freq)} MHz
          </text>
        </g>
      {/if}
    {/if}
  </svg>
  <ul class="legend">
    <li><svg width="22" height="8" aria-hidden="true"><path class="now" d="M0 4H22" /></svg>Now</li>
    <li>
      <svg width="22" height="8" aria-hidden="true"><path class="peak" d="M0 4H22" /></svg>Strongest so far
    </li>
    <li>
      <svg width="10" height="9" aria-hidden="true"><path class="mark" d="M5 9L.5 1H9.5Z" /></svg>Heard
    </li>
    <li>
      <svg width="10" height="9" aria-hidden="true"><path class="mark active" d="M5 9L.5 1H9.5Z" /></svg>Active
      now
    </li>
  </ul>
  {#if !live}<p class="badge" data-testid="scan-not-live">Not live</p>{/if}
</div>

<style>
  .graph {
    position: relative;
    flex: 0 1 34%;
    min-height: 170px;
    overflow: hidden;
    border-bottom: 1px solid var(--line);
  }

  .graph > svg {
    position: absolute;
    inset: 0;
    display: block;
    touch-action: none;
  }

  .pointing {
    cursor: pointer;
  }

  path {
    fill: none;
  }

  .grid path {
    stroke: var(--raised);
  }

  .area {
    fill: var(--trace);
    opacity: 0.12;
  }

  .now {
    stroke: var(--trace);
  }

  .peak {
    stroke: var(--muted);
    stroke-dasharray: 3 2;
  }

  .dim .area,
  .dim .now {
    opacity: 0.5;
  }

  .dim .area {
    opacity: 0.06;
  }

  /* Filled or not: the difference doesn't depend on the color. */
  .mark {
    fill: var(--bg);
    stroke: var(--text);
  }

  .mark.active {
    fill: var(--accent);
    stroke: var(--accent);
  }

  .chosen path {
    stroke: var(--accent);
  }

  .chosen text {
    fill: var(--accent);
    font-size: 12px;
    font-weight: 700;
    paint-order: stroke;
    stroke: var(--bg);
    stroke-width: 4px;
  }

  .labels text {
    fill: var(--muted);
    font-size: 11px;
  }

  .middle {
    text-anchor: middle;
  }

  .legend {
    position: absolute;
    top: 4px;
    right: 10px;
    display: flex;
    gap: 14px;
    margin: 0;
    padding: 1px 6px;
    background: rgb(11 15 16 / 75%);
    color: var(--muted);
    font-size: 11px;
    list-style: none;
    pointer-events: none;
  }

  .legend li {
    display: flex;
    align-items: center;
    gap: 5px;
  }

  .badge {
    position: absolute;
    top: 26px;
    right: 10px;
    margin: 0;
    padding: 2px 8px;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 3px;
  }
</style>
