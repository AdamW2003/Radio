<script lang="ts">
  import { onMount } from "svelte";
  import { colormapTable } from "../lib/colormaps";
  import { formatCount, formatMHz, formatSpan } from "../lib/format";
  import type { Row } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import { Trace } from "../lib/trace";
  import {
    bandwidthFor, clampFreq, clampView, follow, freqAt, fullView, isFull, passband, snap, ticks,
    xAt, zoomAt, type Band, type View,
  } from "../lib/view"; // prettier-ignore
  import { Waterfall } from "../lib/waterfall";

  const AXIS = 22; // height of the frequency scale, CSS px
  const DB_MARGIN = 6; // room above the ceiling
  const EDGE_PX = 5; // how close to a channel edge a drag changes the bandwidth
  const CLICK_PX = 4; // less movement than this is a click

  let panel: HTMLDivElement;
  let traceCanvas: HTMLCanvasElement;
  let waterfallCanvas: HTMLCanvasElement;
  let channel: HTMLDivElement;
  let carrier: HTMLDivElement;
  let hoverLine: HTMLDivElement;
  let readout: HTMLDivElement;

  let unsupported = $state<string | null>(null);
  let zoomed = $state(false);
  let span = $state(0);
  let fps = $state(0);
  let cursor = $state("crosshair");

  // Per-frame state is deliberately not reactive.
  const trace = new Trace();
  let waterfall: Waterfall | null = null;
  let band: Band | null = null;
  let view: View = { center: 0, span: 1 };
  let nfft = 4096;
  let pointer: { x: number; y: number } | null = null;
  /** What the pressed pointer is doing. `grab` is its distance from the carrier, Hz. */
  let drag: { kind: "pan" | "tune" | "width"; startX: number; moved: boolean; grab: number } | null =
    null;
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

  /** Channel edges and carrier on screen, CSS px. */
  function channelOnScreen(): { lo: number; hi: number; carrier: number } | null {
    const { receiver, mode } = radio;
    if (!receiver || !mode) return null;
    const [lo, hi] = passband(mode, radio.bandwidth);
    const at = (f: number) => xAt(view, f, panel.clientWidth);
    return {
      lo: at(receiver.freq + lo),
      hi: at(receiver.freq + hi),
      carrier: at(receiver.freq),
    };
  }

  /** What pressing the pointer at `x` would start. */
  function dragKind(x: number): "pan" | "tune" | "width" {
    const c = channelOnScreen();
    if (!c || !radio.mode) return "pan";
    const wide = c.hi - c.lo;
    // Edges need some room between them to be told apart from the channel itself.
    const { side } = radio.mode;
    const onLow = side <= 0 && Math.abs(x - c.lo) <= EDGE_PX;
    const onHigh = side >= 0 && Math.abs(x - c.hi) <= EDGE_PX;
    if (wide > 4 * EDGE_PX && (onLow || onHigh)) return "width";
    const near = Math.abs(x - c.carrier) <= EDGE_PX || (x >= c.lo && x <= c.hi);
    // Zoomed far into a channel, dragging pans, or there would be no way out.
    return near && wide < 0.6 * panel.clientWidth ? "tune" : "pan";
  }

  // Keep the station in view when it is changed from elsewhere (typed, stepped or a preset).
  $effect(() => {
    const freq = radio.receiver?.freq;
    if (freq === undefined || drag || !band || isFull(view, band)) return;
    if (Math.abs(freq - view.center) > view.span / 2) {
      setView(clampView({ ...view, center: freq }, band, minSpan()));
    }
  });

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

  function placeChannel() {
    const c = radio.engine?.running && !radio.engine.scanning ? channelOnScreen() : null;
    channel.hidden = carrier.hidden = c === null;
    if (!c) return;
    channel.style.transform = `translateX(${c.lo}px)`;
    channel.style.width = `${Math.max(1, c.hi - c.lo)}px`;
    carrier.style.transform = `translateX(${c.carrier}px)`;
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
      if (!panel.clientWidth) return; // another tab is shown; rows are still collected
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
      placeChannel();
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

  function track(e: PointerEvent): number {
    const rect = panel.getBoundingClientRect();
    pointer = { x: e.clientX - rect.left, y: e.clientY - rect.top };
    return pointer.x;
  }

  function onpointerdown(e: PointerEvent) {
    if (e.button !== 0) return;
    const x = track(e);
    const freq = freqAt(view, x, panel.clientWidth);
    const kind = dragKind(x);
    drag = { kind, startX: x, moved: false, grab: (radio.receiver?.freq ?? freq) - freq };
    panel.setPointerCapture(e.pointerId);
  }

  function onpointermove(e: PointerEvent) {
    const before = pointer?.x;
    const x = track(e);
    if (!drag) {
      cursor = { pan: "crosshair", tune: "grab", width: "ew-resize" }[dragKind(x)];
      return;
    }
    if (!drag.moved && Math.abs(x - drag.startX) < CLICK_PX) return;
    const from = drag.moved ? before! : drag.startX;
    drag.moved = true;
    const freq = freqAt(view, x, panel.clientWidth);
    const { receiver, mode } = radio;
    if (drag.kind === "pan") {
      cursor = "grabbing";
      pan((from - x) / panel.clientWidth);
    } else if (drag.kind === "tune" && band) {
      cursor = "grabbing";
      const wanted = freq + drag.grab;
      const to = e.shiftKey ? Math.round(wanted) : snap(wanted, radio.step);
      radio.receive({ freq: Math.round(clampFreq(to, band, radio.bandwidth)) });
    } else if (receiver && mode) {
      radio.receive({ bandwidth_hz: bandwidthFor(mode, Math.abs(freq - receiver.freq)) });
    }
  }

  function onpointerup(e: PointerEvent) {
    const clicked = drag !== null && !drag.moved;
    drag = null;
    const x = track(e);
    if (clicked) {
      const freq = freqAt(view, x, panel.clientWidth);
      radio.receive({ freq: e.shiftKey ? Math.round(freq) : snap(freq, radio.step) });
    }
    cursor = "crosshair";
  }
</script>

<!-- Everything the pointer does here is also available from the keyboard or the side panel. -->
<!-- svelte-ignore a11y_no_static_element_interactions -->
<div
  class="panel"
  style:cursor
  bind:this={panel}
  {@attach wheelZoom}
  {onpointerdown}
  {onpointermove}
  {onpointerup}
  onpointercancel={() => (drag = null)}
  onpointerleave={() => (pointer = null)}
>
  <canvas class="trace" bind:this={traceCanvas} aria-label="Spectrum"></canvas>
  <canvas class="waterfall" bind:this={waterfallCanvas} aria-label="Waterfall"></canvas>
  <div class="channel" bind:this={channel} hidden data-testid="channel"></div>
  <div class="carrier" bind:this={carrier} hidden></div>
  <div class="line" bind:this={hoverLine} hidden></div>
  <div class="readout num" bind:this={readout} hidden data-testid="readout"></div>
  {#if radio.clipping}
    <p class="clipping" role="alert">
      Signal is clipping{radio.engine?.tuner ? ": lower the gain" : ""}
    </p>
  {/if}
  {#if unsupported}
    <p class="message" role="alert">
      The waterfall needs WebGL2, which this browser doesn't provide. Turn on hardware acceleration
      or try another browser. ({unsupported})
    </p>
  {:else if radio.link === "open" && radio.engine?.scanning}
    <div class="message" data-testid="scanning-note">
      <p>
        The radio is scanning{radio.scan?.band ? `: ${radio.scan.band.label}` : ""}, so there is nothing to
        see or hear here. Tuning to something ends that.
      </p>
      <button onpointerdown={(e) => e.stopPropagation()} onclick={() => radio.stopScanning()}>
        Stop scanning
      </button>
    </div>
  {:else if radio.link === "open" && radio.engine && !radio.engine.running && !radio.engine.error}
    <p class="message">
      {radio.locked === "playback"
        ? "Playback is stopped."
        : "The radio is stopped. Choose a source, then press Start radio."}
    </p>
  {/if}
</div>
<footer class="num">
  <span data-testid="span">Showing {span ? formatSpan(span) : "–"}</span>
  {#if zoomed}<button onclick={showAll}>Show full band</button>{/if}
  <dl>
    <div class={{ bad: (radio.stats?.dropped_samples ?? 0) > 0 }}>
      <dt>Dropped samples</dt>
      <dd data-testid="dropped">{radio.stats ? formatCount(radio.stats.dropped_samples) : "–"}</dd>
    </div>
    {#if radio.player?.underruns}
      <div class="bad">
        <dt>Audio dropouts</dt>
        <dd data-testid="underruns">{radio.player.underruns}</dd>
      </div>
    {/if}
    {#if (radio.stats?.behind_s ?? 0) > 0.5}
      <div class="bad">
        <dt>Behind</dt>
        <dd>{radio.stats!.behind_s.toFixed(1)} s</dd>
      </div>
    {/if}
    <div>
      <dt>Rows/s</dt>
      <dd data-testid="rows">{radio.stats?.rows_per_s?.toFixed(0) ?? "–"}</dd>
    </div>
    <div>
      <dt>Frames/s</dt>
      <dd data-testid="fps">{fps}</dd>
    </div>
  </dl>
  <span class={{ bad: radio.link === "lost" }} role="status">
    {{ connecting: "Connecting", open: "Connected", lost: "Reconnecting" }[radio.link]}
  </span>
</footer>

<style>
  .panel {
    position: relative;
    flex: 1;
    min-height: 0;
    display: grid;
    grid-template-rows: minmax(120px, 32%) minmax(0, 1fr);
    overflow: hidden;
    touch-action: none;
    user-select: none;
  }

  canvas {
    display: block;
    width: 100%;
    height: 100%;
    min-height: 0;
  }

  .channel,
  .carrier,
  .line,
  .readout {
    position: absolute;
    top: 0;
    left: 0;
    pointer-events: none;
  }

  .channel {
    height: 100%;
    background: rgb(255 180 84 / 16%);
    border: solid rgb(255 180 84 / 60%);
    border-width: 0 1px;
  }

  .carrier {
    width: 1px;
    height: 100%;
    background: var(--accent);
  }

  .clipping {
    position: absolute;
    top: 8px;
    right: 8px;
    margin: 0;
    padding: 4px 8px;
    background: var(--bad-bg);
    border: 1px solid var(--bad);
    border-radius: 3px;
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

  .message p {
    margin: 0 0 8px;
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

  dl {
    display: flex;
    gap: 16px;
    margin: 0 0 0 auto;
  }

  dl div {
    display: flex;
    gap: 6px;
  }

  dt,
  footer [role="status"] {
    font-family: system-ui, sans-serif;
  }

  dd {
    margin: 0;
    min-width: 2ch;
    text-align: right;
    color: var(--text);
  }

  .bad,
  .bad dd {
    color: var(--bad);
  }
</style>
