<script lang="ts">
  /** One echo: a small spectrum, and below it how strong it was, over the same time. */
  import { colormapTable } from "../lib/colormaps";
  import { formatShift, paint } from "../lib/echoes";
  import type { EchoDetails } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";

  let { echo }: { echo: EchoDetails } = $props();

  const LEFT = 46;
  const RIGHT = 8;
  const PICTURE = 120;
  const GAP = 14;
  const CURVE = 90;
  const BOTTOM = 20;
  const HEIGHT = PICTURE + GAP + CURVE + BOTTOM;
  let width = $state(300);
  const right = $derived(Math.max(LEFT + 1, width - RIGHT));

  const picture = $derived(echo.picture);
  const data = $derived(
    picture ? Uint8Array.from(atob(picture.data), (c) => c.charCodeAt(0)) : new Uint8Array(),
  );
  const rows = $derived(picture ? data.length / picture.width : 0);

  /** Seconds after the beginning. */
  const range = $derived.by(() => {
    const { start_s, step_s, db } = echo.curve;
    const ends = [start_s, start_s + step_s * Math.max(1, db.length - 1)];
    if (picture) ends.push(picture.start_s, picture.start_s + rows * picture.step_s);
    return [Math.min(...ends), Math.max(...ends)] as const;
  });
  const x = (t: number) => LEFT + ((t - range[0]) / (range[1] - range[0] || 1)) * (right - LEFT);

  const top = $derived(Math.max(10, Math.ceil(Math.max(...echo.curve.db, echo.peak_db) / 10) * 10));
  const base = PICTURE + GAP + CURVE;
  const y = (db: number) => base - (Math.max(0, Math.min(top, db)) / top) * CURVE;
  const line = $derived(
    echo.curve.db
      .map((db, i) => `${x(echo.curve.start_s + i * echo.curve.step_s).toFixed(1)},${y(db).toFixed(1)}`)
      .join(" "),
  );

  let canvas = $state<HTMLCanvasElement>();
  $effect(() => {
    if (!canvas || !picture || !rows) return;
    // The rows are times; on the screen, time goes from left to right.
    const { width: bins, floor_db, db_per_step } = picture;
    const turned = new Int16Array(data.length);
    for (let t = 0; t < rows; t++) {
      for (let f = 0; f < bins; f++) turned[(bins - 1 - f) * rows + t] = data[t * bins + f]!;
    }
    const image = new ImageData(rows, bins);
    paint(image.data, turned, floor_db, db_per_step, colormapTable(radio.prefs.colormap));
    canvas.width = rows;
    canvas.height = bins;
    canvas.getContext("2d")!.putImageData(image, 0, 0);
  });

  const times = $derived.by(() => {
    const span = range[1] - range[0];
    const power = 10 ** Math.floor(Math.log10(span / 4));
    const step = [1, 2, 5, 10].map((m) => m * power).find((s) => s >= span / 4)!;
    const out: number[] = [];
    for (let k = Math.ceil(range[0] / step); k * step <= range[1]; k++) out.push(k * step);
    return { digits: Math.max(0, -Math.floor(Math.log10(step) + 1e-9)), at: out };
  });

  let pointer = $state<number | null>(null);
  const readout = $derived.by(() => {
    if (pointer === null || pointer < LEFT || pointer > right) return null;
    const t = range[0] + ((pointer - LEFT) / (right - LEFT)) * (range[1] - range[0]);
    const { start_s, step_s, db } = echo.curve;
    const i = Math.round((t - start_s) / step_s);
    const value = db[i];
    if (value === undefined) return null;
    return { x: x(start_s + i * step_s), y: y(value), text: `${t.toFixed(2)} s: ${value.toFixed(0)} dB` };
  });
</script>

<figure bind:clientWidth={width} style:height="{HEIGHT}px">
  {#if picture}
    <canvas
      bind:this={canvas}
      data-testid="echo-picture"
      style:left="{x(picture.start_s)}px"
      style:width="{x(picture.start_s + rows * picture.step_s) - x(picture.start_s)}px"
      style:height="{PICTURE}px"
    ></canvas>
  {/if}
  <svg
    {width}
    height={HEIGHT}
    role="img"
    aria-label="Spectrum of the echo, and its strength over time, up to {echo.peak_db.toFixed(0)} dB"
    onpointermove={(e) => (pointer = e.clientX - e.currentTarget.getBoundingClientRect().left)}
    onpointerleave={() => (pointer = null)}
  >
    {#if picture}
      <text x={LEFT - 5} y="10" text-anchor="end">{formatShift(picture.high_hz)}</text>
      <text x={LEFT - 5} y={PICTURE / 2 + 4} text-anchor="end">Hz</text>
      <text x={LEFT - 5} y={PICTURE} text-anchor="end">{formatShift(picture.low_hz)}</text>
    {/if}
    {#each [0, top / 2, top] as db (db)}
      <line class="grid" x1={LEFT} x2={right} y1={y(db)} y2={y(db)} />
      <text x={LEFT - 5} y={y(db) + 4} text-anchor="end">{db}{db === top ? " dB" : ""}</text>
    {/each}
    {#each times.at as t (t)}
      <text x={x(t)} y={HEIGHT - 5} text-anchor="middle">{t.toFixed(times.digits)} s</text>
    {/each}
    <polyline class="curve" points={line} data-testid="echo-curve" />
    {#if readout}
      <line class="cross" x1={readout.x} x2={readout.x} y1="0" y2={base} />
      <circle cx={readout.x} cy={readout.y} r="4" />
      <text
        class="readout"
        x={readout.x > (LEFT + right) / 2 ? readout.x - 8 : readout.x + 8}
        y={PICTURE + GAP + 12}
        text-anchor={readout.x > (LEFT + right) / 2 ? "end" : "start"}>{readout.text}</text
      >
    {/if}
  </svg>
</figure>
<p>
  Strength over the noise in 25 Hz. The noise itself seems stronger here, because quick changes only show
  in a wider band.
</p>

<style>
  figure {
    position: relative;
    margin: 0;
  }

  canvas,
  svg {
    position: absolute;
    top: 0;
  }

  svg {
    left: 0;
  }

  canvas {
    image-rendering: pixelated;
  }

  text {
    font-size: 11px;
    fill: var(--muted);
  }

  p {
    font-size: 11px;
  }

  .grid {
    stroke: var(--line);
  }

  .curve {
    fill: none;
    stroke: var(--trace);
    stroke-width: 2;
    stroke-linejoin: round;
  }

  .cross {
    stroke: var(--muted);
  }

  circle {
    fill: var(--trace);
    stroke: var(--panel);
    stroke-width: 2;
  }

  .readout {
    fill: var(--text);
    paint-order: stroke;
    stroke: var(--panel);
    stroke-width: 4px;
  }
</style>
