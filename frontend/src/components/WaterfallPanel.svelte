<script lang="ts">
  import { onMount } from "svelte";
  import { colormapTable } from "../lib/colormaps";
  import { formatMHz, formatSpan } from "../lib/format";
  import type { Row } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import { Trace } from "../lib/trace";
  import {
    clampView, follow, freqAt, fullView, isFull, ticks, xAt, zoomAt, type Band, type View,
  } from "../lib/view"; // prettier-ignore
  import { Waterfall } from "../lib/waterfall";

  const AXIS = 22; // height of the frequency scale, CSS px
  const DB_MARGIN = 6; // room above the ceiling

  let panel: HTMLDivElement;
  let traceCanvas: HTMLCanvasElement;
  let waterfallCanvas: HTMLCanvasElement;
  let hoverLine: HTMLDivElement;
  let readout: HTMLDivElement;

  let unsupported = $state<string | null>(null);
  let zoomed = $state(false);
  let span = $state(0);
  let fps = $state(0);
  let grabbing = $state(false);

  // Per-frame state is deliberately not reactive.
  const trace = new Trace();
  let waterfall: Waterfall | null = null;
  let band: Band | null = null;
  let view: View = { center: 0, span: 1 };
  let nfft = 4096;
  let pointer: { x: number; y: number } | null = null;
  let traceDirty = true;
  let range: [number, number] = [-90, -20];

  /** Don't zoom in further than 32 bins across the screen. */
  const minSpan = () => (band ? (band.rate / nfft) * 32 : 1);

  function setView(next: View) {
    view = next;
    traceDirty = true;
    span = next.span;
    zoomed = band !== null && !isFull(next, band);
  }

  export function showAll() {
    if (band) setView(fullView(band));
  }

  /** Pan by a fraction of the visible span. */
  export function pan(fraction: number) {
    if (!band) return;
    setView(clampView({ ...view, center: view.center + fraction * view.span }, band, minSpan()));
  }

  /** Zoom around the pointer if it is over the panel, else around the middle. */
  export function zoom(factor: number, x = pointer?.x) {
    if (!band) return;
    const freq = x === undefined ? view.center : freqAt(view, x, panel.clientWidth);
    setView(zoomAt(view, band, freq, factor, minSpan()));
  }

  function onRow(row: Row) {
    const next = { center: row.center, rate: row.rate };
    nfft = row.nfft;
    if (!band) {
      band = next;
      setView(fullView(next));
    } else if (next.center !== band.center || next.rate !== band.rate) {
      const old = band;
      band = next;
      setView(follow(view, old, next, minSpan()));
    }
    trace.add(row, radio.prefs.averaging);
    waterfall?.push(row);
    traceDirty = true;
  }

  $effect(() => {
    waterfall?.setColors(colormapTable(radio.prefs.colormap));
  });

  function autoRange() {
    const wanted = trace.suggestRange();
    if (!radio.prefs.autoRange || !wanted || !radio.engine?.running) return;
    const { floor, ceiling } = radio.prefs;
    // Move gradually, and ignore small differences so the picture doesn't breathe.
    const step = (now: number, target: number) =>
      Math.abs(target - now) < 2 ? now : Math.round(now + (target - now) * 0.5);
    const lo = step(floor, wanted[0]);
    const hi = step(ceiling, wanted[1]);
    if (lo !== floor) radio.prefs.floor = lo;
    if (hi !== ceiling) radio.prefs.ceiling = hi;
  }

  function drawTrace() {
    const ctx = traceCanvas.getContext("2d")!;
    const dpr = devicePixelRatio;
    const w = traceCanvas.width / dpr;
    const h = traceCanvas.height / dpr;
    const bottom = h - AXIS;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = "#0b0f10";
    ctx.fillRect(0, 0, w, h);
    if (!band) return;
    const [lo, hi] = range;
    const y = (db: number) => DB_MARGIN + ((hi - db) / (hi - lo)) * (bottom - DB_MARGIN);

    ctx.font = "11px ui-monospace, 'DejaVu Sans Mono', monospace";
    ctx.strokeStyle = "#1e272a";
    ctx.lineWidth = 1;
    ctx.beginPath();
    const { step, freqs } = ticks(view, w);
    for (const f of freqs) {
      const x = Math.round(xAt(view, f, w)) + 0.5;
      ctx.moveTo(x, 0);
      ctx.lineTo(x, bottom + 4);
    }
    const dbStep = (hi - lo) / (bottom / 34) > 10 ? 20 : 10;
    const levels: number[] = [];
    for (let db = Math.ceil(lo / dbStep) * dbStep; db <= hi; db += dbStep) levels.push(db);
    for (const db of levels) {
      ctx.moveTo(0, Math.round(y(db)) + 0.5);
      ctx.lineTo(w, Math.round(y(db)) + 0.5);
    }
    ctx.stroke();

    if (!trace.empty) {
      const line = new Path2D();
      let started = false;
      let first = 0;
      let last = 0;
      for (let x = 0; x < w; x++) {
        const db = trace.levelAt(view, x, w);
        if (db === null) continue;
        const py = Math.min(bottom, Math.max(0, y(db)));
        if (started) line.lineTo(x + 0.5, py);
        else {
          line.moveTo(x + 0.5, py);
          first = x + 0.5;
          started = true;
        }
        last = x + 0.5;
      }
      if (started) {
        const area = new Path2D(line);
        area.lineTo(last, bottom);
        area.lineTo(first, bottom);
        ctx.fillStyle = "rgb(165 216 221 / 12%)";
        ctx.fill(area);
        ctx.strokeStyle = "#a5d8dd";
        ctx.stroke(line);
      }
    }

    ctx.fillStyle = "#93a1a4";
    ctx.textBaseline = "bottom";
    ctx.textAlign = "left";
    for (const db of levels) if (y(db) > 14) ctx.fillText(`${db}`, 4, y(db) - 1);
    ctx.textBaseline = "middle";
    ctx.textAlign = "center";
    for (const f of freqs) {
      const x = xAt(view, f, w);
      if (x > 24 && x < w - 24) ctx.fillText(formatMHz(f, step), x, bottom + AXIS / 2 + 1);
    }
  }

  function updateReadout() {
    const visible = pointer !== null && band !== null;
    hoverLine.hidden = readout.hidden = !visible;
    if (!pointer || !band) return;
    const { x, y } = pointer;
    const w = panel.clientWidth;
    const freq = freqAt(view, x, w);
    const top = waterfallCanvas.offsetTop;
    const db = y >= top ? waterfall?.levelAt(y - top, freq) : trace.levelAt(view, x, w);
    readout.textContent =
      `${formatMHz(freq, view.span / w)} MHz` + (db == null ? "" : `  ${db.toFixed(0)} dB`);
    hoverLine.style.transform = `translateX(${x}px)`;
    const left = x + readout.offsetWidth + 14 > w ? x - readout.offsetWidth - 10 : x + 10;
    readout.style.transform = `translate(${left}px, ${Math.max(4, y - 30)}px)`;
  }

  function fit(canvas: HTMLCanvasElement) {
    const width = Math.max(1, Math.round(canvas.clientWidth * devicePixelRatio));
    const height = Math.max(1, Math.round(canvas.clientHeight * devicePixelRatio));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
      traceDirty = true;
    }
  }

  onMount(() => {
    try {
      waterfall = new Waterfall(waterfallCanvas);
      waterfall.setColors(colormapTable(radio.prefs.colormap));
    } catch (e) {
      unsupported = e instanceof Error ? e.message : String(e);
    }
    radio.onRow = onRow;

    let frame = 0;
    let previous = performance.now();
    let frames = 0;
    let marked = previous;
    const loop = (now: number) => {
      frame = requestAnimationFrame(loop);
      const dt = Math.min(0.25, (now - previous) / 1000);
      previous = now;
      frames++;
      if (now - marked >= 1000) {
        fps = Math.round((frames * 1000) / (now - marked));
        frames = 0;
        marked = now;
      }
      fit(traceCanvas);
      fit(waterfallCanvas);
      const { floor, ceiling } = radio.prefs;
      if (floor !== range[0] || ceiling !== range[1]) {
        range = [floor, ceiling];
        traceDirty = true;
      }
      waterfall?.advance(dt, radio.engine?.spectrum.rows_per_s ?? 30);
      waterfall?.draw(view, range, devicePixelRatio);
      if (traceDirty) {
        traceDirty = false;
        drawTrace();
      }
      updateReadout();
    };
    frame = requestAnimationFrame(loop);
    const ranging = setInterval(autoRange, 400);
    return () => {
      cancelAnimationFrame(frame);
      clearInterval(ranging);
      radio.onRow = null;
    };
  });

  // Registered by hand because Svelte adds wheel listeners as passive.
  function wheelZoom(node: HTMLElement) {
    const onwheel = (e: WheelEvent) => {
      e.preventDefault();
      const unit = e.deltaMode === WheelEvent.DOM_DELTA_LINE ? 30 : 1;
      if (Math.abs(e.deltaX) > Math.abs(e.deltaY)) pan((e.deltaX * unit) / panel.clientWidth);
      else zoom(Math.exp(Math.max(-200, Math.min(200, e.deltaY * unit)) * 0.002), e.offsetX);
    };
    node.addEventListener("wheel", onwheel, { passive: false });
    return () => node.removeEventListener("wheel", onwheel);
  }

  function onpointermove(e: PointerEvent) {
    const rect = panel.getBoundingClientRect();
    const x = e.clientX - rect.left;
    if (grabbing && pointer) pan((pointer.x - x) / rect.width);
    pointer = { x, y: e.clientY - rect.top };
  }
</script>

<!-- Everything the pointer does here is also available from the keyboard (see Help). -->
<!-- svelte-ignore a11y_no_static_element_interactions -->
<div
  class={["panel", { grabbing }]}
  bind:this={panel}
  {@attach wheelZoom}
  {onpointermove}
  onpointerdown={(e) => {
    if (e.button !== 0) return;
    onpointermove(e);
    grabbing = true;
    panel.setPointerCapture(e.pointerId);
  }}
  onpointerup={() => (grabbing = false)}
  onpointercancel={() => (grabbing = false)}
  onpointerleave={() => (pointer = null)}
>
  <canvas class="trace" bind:this={traceCanvas} aria-label="Spectrum"></canvas>
  <canvas class="waterfall" bind:this={waterfallCanvas} aria-label="Waterfall"></canvas>
  <div class="line" bind:this={hoverLine} hidden></div>
  <div class="readout num" bind:this={readout} hidden data-testid="readout"></div>
  {#if unsupported}
    <p class="message" role="alert">
      The waterfall needs WebGL2, which this browser doesn't provide. Turn on hardware acceleration
      or try another browser. ({unsupported})
    </p>
  {:else if radio.link === "open" && radio.engine && !radio.engine.running && !radio.engine.error}
    <p class="message">The radio is stopped. Choose a source, then press Start.</p>
  {/if}
</div>
<footer class="num">
  <span data-testid="span">Showing {span ? formatSpan(span) : "–"}</span>
  {#if zoomed}<button onclick={showAll}>Show full band</button>{/if}
  <span class="fps"><span data-testid="fps">{fps}</span> fps</span>
</footer>

<style>
  .panel {
    position: relative;
    flex: 1;
    min-height: 0;
    display: grid;
    grid-template-rows: minmax(120px, 32%) minmax(0, 1fr);
    overflow: hidden;
    cursor: crosshair;
    touch-action: none;
    user-select: none;
  }

  .panel.grabbing {
    cursor: grabbing;
  }

  canvas {
    display: block;
    width: 100%;
    height: 100%;
    min-height: 0;
  }

  .line,
  .readout {
    position: absolute;
    top: 0;
    left: 0;
    pointer-events: none;
  }

  .line {
    width: 1px;
    height: 100%;
    background: rgb(255 255 255 / 45%);
  }

  .readout {
    padding: 2px 6px;
    background: rgb(11 15 16 / 88%);
    border: 1px solid var(--line);
    border-radius: 3px;
    white-space: pre;
  }

  .message {
    position: absolute;
    inset: auto 0 40%;
    margin: auto;
    width: fit-content;
    max-width: 44ch;
    padding: 10px 14px;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 4px;
    text-align: center;
  }

  footer {
    display: flex;
    align-items: center;
    gap: 12px;
    height: 32px;
    padding: 0 12px;
    background: var(--panel);
    border-top: 1px solid var(--line);
    color: var(--muted);
  }

  footer button {
    height: 22px;
    color: var(--text);
  }

  .fps {
    margin-left: auto;
  }
</style>
