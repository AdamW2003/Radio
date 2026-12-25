<script lang="ts">
  /** The spectrum around the transmitter's frequency in the last minutes, with the echoes marked. */
  import { onMount } from "svelte";
  import { colormapTable } from "../lib/colormaps";
  import { ECHO_TYPES, EchoSpectrum, formatClock, formatLength, formatShift } from "../lib/echoes";
  import { echoHighlight as highlight } from "../lib/highlight.svelte";
  import { parseEchoRows, type Echo } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";

  interface Props {
    echoes: Echo[];
    highlighted: string | null;
    live: boolean;
  }
  let { echoes, highlighted, live }: Props = $props();

  const LEFT = 64;
  const RIGHT = 10;
  const TOP = 6;
  const BOTTOM = 20;
  const MOST_S = 600;
  const HALF_WIDTHS = [
    { hz: 600, label: "±600 Hz" },
    { hz: 2000, label: "±2 kHz" },
    { hz: 6000, label: "±6 kHz" },
  ];

  let seconds = $state(120);
  let halfWidth = $state(2000);
  let width = $state(800);
  let height = $state(200);
  let canvas = $state<HTMLCanvasElement>();
  /** Time at the right edge. */
  let end = $state(0);
  let empty = $state(true);

  const plotWidth = $derived(Math.max(1, width - LEFT - RIGHT));
  const plotHeight = $derived(Math.max(1, height - TOP - BOTTOM));
  const table = $derived(colormapTable(radio.prefs.colormap));

  const spectrum = new EchoSpectrum(MOST_S);
  let waiting = 0;

  function draw() {
    waiting = 0;
    if (!canvas) return;
    const last = spectrum.rows.at(-1);
    empty = !last;
    end = last?.time ?? 0;
    const image = new ImageData(plotWidth, plotHeight);
    spectrum.draw(image.data, image, { end, seconds, halfWidth, table });
    canvas.width = plotWidth;
    canvas.height = plotHeight;
    canvas.getContext("2d")!.putImageData(image, 0, 0);
  }
  const redraw = () => (waiting ||= requestAnimationFrame(draw));

  onMount(() => {
    radio.onEchoRow = (row) => {
      spectrum.add(row);
      redraw();
    };
    void catchUp();
    return () => {
      radio.onEchoRow = null;
      cancelAnimationFrame(waiting);
    };
  });

  /** Get what was received before this page was looking. */
  async function catchUp() {
    try {
      const response = await fetch("/api/echoes/spectrum");
      if (response.ok) spectrum.addEarlier(parseEchoRows(await response.arrayBuffer()));
    } catch {
      // The spectrum then starts now.
    }
    redraw();
  }

  $effect(() => {
    void [plotWidth, plotHeight, seconds, halfWidth, table, canvas];
    redraw();
  });

  // Another transmitter, or another source: what was there before is of no use.
  // (Until the first message comes, that isn't known.)
  const what = $derived(radio.echoes && `${radio.echoes.transmitter?.freq} ${radio.echoes.source}`);
  let shown: string | null = null;
  $effect(() => {
    if (what !== null) {
      if (shown !== null && what !== shown) spectrum.rows = [];
      shown = what;
    }
    redraw();
  });

  const x = (time: number) => LEFT + (1 - (end - time) / seconds) * plotWidth;
  const y = (hz: number) => TOP + ((halfWidth - hz) / (2 * halfWidth)) * plotHeight;

  const times = $derived.by(() => {
    if (!end) return [];
    const step = seconds > 300 ? 120 : 30;
    const out: number[] = [];
    for (let t = Math.ceil((end - seconds) / step) * step; t <= end; t += step) out.push(t);
    return out;
  });
  const lines = $derived([halfWidth / 2, 0, -halfWidth / 2]);

  const marks = $derived(
    echoes
      .filter((e) => e.time + e.length_s > end - seconds && e.time <= end)
      .map((e) => {
        // (An echo without a shift, or one beyond the edge, is marked at the middle or the edge.)
        const hz = Math.max(-halfWidth, Math.min(halfWidth, e.shift_hz ?? 0));
        const from = Math.max(LEFT, x(e.time));
        const to = Math.min(width - RIGHT, x(e.time + e.length_s));
        return { e, id: String(e.id), from: from - 4, wide: Math.max(0, to - from) + 8, y: y(hz) };
      }),
  );
  const chosen = $derived(marks.find((m) => m.id === highlighted) ?? null);
  const label = $derived(
    chosen &&
      `${formatClock(chosen.e.time)}, ${ECHO_TYPES[chosen.e.type].name}, ` +
        `${formatLength(chosen.e.length_s)} s, ${chosen.e.peak_db.toFixed(0)} dB, ` +
        `${formatShift(chosen.e.shift_hz)} Hz`,
  );
</script>

<figure class={{ old: !live && !empty }}>
  <figcaption>
    <span>Signals around the transmitter's frequency</span>
    {#if !live && !empty}<strong data-testid="echoes-not-live">Not live</strong>{/if}
    <span class="controls">
      <label>
        Shows
        <select bind:value={seconds}>
          <option value={120}>2 minutes</option>
          <option value={600}>10 minutes</option>
        </select>
      </label>
      <label>
        Frequencies
        <select bind:value={halfWidth}>
          {#each HALF_WIDTHS as { hz, label } (hz)}<option value={hz}>{label}</option>{/each}
        </select>
      </label>
    </span>
  </figcaption>
  <div class="plot" bind:clientWidth={width} bind:clientHeight={height}>
    <canvas
      bind:this={canvas}
      data-testid="echo-spectrum"
      style:left="{LEFT}px"
      style:top="{TOP}px"
      style:width="{plotWidth}px"
      style:height="{plotHeight}px"
    ></canvas>
    <!-- The table offers the same from the keyboard. -->
    <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
    <svg {width} {height} role="img" aria-label="Spectrum of the last minutes. The table lists the echoes.">
      {#each lines as hz (hz)}
        <line class="grid" x1={LEFT} x2={width - RIGHT} y1={y(hz)} y2={y(hz)} />
        <text x={LEFT - 6} y={y(hz) + 4} text-anchor="end">{formatShift(hz)} Hz</text>
      {/each}
      {#each times as t (t)}
        <line class="tick" x1={x(t)} x2={x(t)} y1={TOP + plotHeight} y2={TOP + plotHeight + 4} />
        {#if x(t) > LEFT + 24 && x(t) < width - 34}
          <text x={x(t)} y={height - 5} text-anchor="middle">{formatClock(t)}</text>
        {/if}
      {/each}
      {#each marks as m (m.id)}
        <g
          class={["mark", { chosen: m.id === highlighted, other: !m.e.probable }]}
          data-mark={m.id}
          onpointerenter={() => highlight.enter(m.id)}
          onpointerleave={() => highlight.leave(m.id)}
          onclick={() => highlight.toggle(m.id)}
        >
          <rect class="hit" x={m.from - 4} y={m.y - 16} width={m.wide + 8} height="32" />
          <rect class="frame" x={m.from} y={m.y - 9} width={m.wide} height="18" rx="3" />
          <text x={m.from + m.wide / 2} y={m.y > TOP + 26 ? m.y - 13 : m.y + 21} text-anchor="middle">
            {ECHO_TYPES[m.e.type].sign}
          </text>
        </g>
      {/each}
    </svg>
    {#if label}<p class="label" data-testid="echo-label">{label}</p>{/if}
    {#if empty}<p class="empty">The spectrum appears here while radiokit listens.</p>{/if}
  </div>
</figure>

<style>
  figure {
    display: flex;
    flex: 0 1 260px;
    flex-direction: column;
    min-height: 150px;
    margin: 0;
    border-bottom: 1px solid var(--line);
  }

  figcaption {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 5px 12px;
    color: var(--muted);
  }

  figcaption strong {
    color: var(--accent);
  }

  .controls {
    display: flex;
    gap: 14px;
    margin-left: auto;
  }

  .plot {
    position: relative;
    flex: 1;
    min-height: 0;
    overflow: hidden;
  }

  canvas,
  svg {
    position: absolute;
  }

  /* Where nothing was received, there is nothing. That isn't the same as only noise. */
  canvas {
    background: var(--panel);
  }

  .old canvas {
    opacity: 0.55;
  }

  .grid {
    stroke: var(--text);
    opacity: 0.16;
    pointer-events: none;
  }

  .tick {
    stroke: var(--muted);
  }

  text {
    font-size: 11px;
    fill: var(--muted);
  }

  .mark {
    cursor: pointer;
  }

  .hit {
    fill: transparent;
  }

  .frame {
    fill: none;
    stroke: var(--text);
    stroke-width: 1.5;
  }

  .mark.other .frame {
    stroke-dasharray: 3 3;
    opacity: 0.7;
  }

  .mark text {
    font-family: var(--mono);
    font-weight: 700;
    fill: var(--text);
    paint-order: stroke;
    stroke: #000014;
    stroke-width: 3px;
  }

  .mark.chosen .frame {
    stroke: var(--accent);
    stroke-width: 3;
    opacity: 1;
  }

  .mark.chosen text {
    fill: var(--accent);
  }

  .label,
  .empty {
    position: absolute;
    margin: 0;
    padding: 3px 8px;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 4px;
    pointer-events: none;
  }

  .label {
    top: 10px;
    right: 16px;
  }

  .empty {
    top: 45%;
    left: 50%;
    transform: translate(-50%, -50%);
    color: var(--muted);
  }
</style>
