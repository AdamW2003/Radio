<script lang="ts">
  /** The picture being received, drawn as its lines arrive. */
  import { onMount } from "svelte";
  import { PictureBuffer } from "../lib/picture";
  import { radio } from "../lib/radio.svelte";

  const image = $derived(radio.sstv?.image ?? null);
  const id = $derived(image?.id);

  let canvas = $state<HTMLCanvasElement>();
  let buffer: PictureBuffer | null = null;

  function draw(first = 0, count = buffer?.height ?? 0) {
    if (!buffer || !canvas) return;
    const { rgba, width, height } = buffer;
    const ctx = canvas.getContext("2d")!;
    ctx.putImageData(new ImageData(rgba, width, height), 0, 0, 0, first, width, count);
  }

  /** Get the lines that were received before this page was looking. */
  async function catchUp(target: PictureBuffer, lines: number) {
    try {
      const response = await fetch("/api/sstv/live");
      if (!response.ok) return;
      const bitmap = await createImageBitmap(await response.blob());
      if (target !== buffer || bitmap.width !== target.width) return;
      const ctx = new OffscreenCanvas(bitmap.width, bitmap.height).getContext("2d")!;
      ctx.drawImage(bitmap, 0, 0);
      target.fill(ctx.getImageData(0, 0, bitmap.width, bitmap.height).data, lines);
      draw();
    } catch {
      // The picture is complete in the gallery later.
    }
  }

  $effect(() => {
    if (id === undefined || !canvas) return;
    const start = radio.sstv!.image!; // read once per picture: `id` is what this depends on
    if (buffer?.id === id && buffer.width === start.width) return;
    buffer = new PictureBuffer(start.id, start.width, start.height);
    canvas.width = start.width;
    canvas.height = start.height;
    if (start.lines) void catchUp(buffer, start.lines);
  });

  onMount(() => {
    radio.onPictureLines = (lines) => {
      if (buffer?.add(lines)) draw(lines.first, lines.count);
    };
    return () => (radio.onPictureLines = null);
  });
</script>

{#if image}
  <canvas
    bind:this={canvas}
    data-testid="live-picture"
    aria-label="Picture being received"
    style:aspect-ratio="{image.width} / {image.height}"
  ></canvas>
{/if}

<style>
  canvas {
    display: block;
    width: 100%;
    background: #000;
  }
</style>
