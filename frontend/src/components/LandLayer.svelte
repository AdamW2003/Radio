<script lang="ts">
  /**
   * Coastlines and borders. They have a canvas of their own, so that the browser doesn't paint all of
   * them again whenever something else on the map moves or is pointed at.
   */
  import type { MapView, Size } from "../lib/geo";
  import type { Land } from "../lib/land";

  let { land, view, size }: { land: Land | null; view: MapView; size: Size } = $props();

  let canvas: HTMLCanvasElement;
  let points = $state(0);

  function draw(land: Land | null, view: MapView, size: Size) {
    const ratio = window.devicePixelRatio || 1;
    const [width, height] = [Math.round(size.width * ratio), Math.round(size.height * ratio)];
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    // Drawn by the processor, which is what this really asks for. That takes 2 ms with any computer.
    // Graphics cards are slow with thousands of thin lines, and what stands in for a missing one much more so.
    const pen = canvas.getContext("2d", { willReadFrequently: true })!;
    pen.setTransform(1, 0, 0, 1, 0, 0);
    pen.clearRect(0, 0, width, height);
    canvas.dataset.view = `${view.x} ${view.y} ${view.scale}`; // for tests: what the picture shows
    if (!land) return;
    pen.setTransform(ratio, 0, 0, ratio, 0, 0);
    pen.lineWidth = 1;
    pen.lineJoin = pen.lineCap = "round";
    pen.strokeStyle = "#56707a";
    pen.setLineDash([]);
    pen.beginPath();
    points = land.coast.trace(pen, view, size);
    pen.stroke();
    pen.lineCap = "butt";
    pen.strokeStyle = "#4a5659";
    pen.setLineDash([5, 4]);
    pen.beginPath();
    land.borders.trace(pen, view, size);
    pen.stroke();
  }

  // Zooming doesn't have to wait for what is worked out beforehand, a little at a time.
  $effect(() => {
    if (!land) return;
    const [l, scale] = [land, view.scale];
    let timer = setTimeout(function next() {
      if (l.coast.prepare(scale) || l.borders.prepare(scale)) timer = setTimeout(next, 30);
    }, 150);
    return () => clearTimeout(timer);
  });

  // Once per picture on the screen, however often the map was moved until then.
  $effect(() => {
    const [l, v, s] = [land, view, size];
    const frame = requestAnimationFrame(() => draw(l, v, s));
    return () => cancelAnimationFrame(frame);
  });
</script>

<canvas bind:this={canvas} data-testid="coast" data-points={points}></canvas>

<style>
  canvas {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    pointer-events: none;
  }
</style>
