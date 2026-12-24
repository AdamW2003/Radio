<script lang="ts">
  /** What an aircraft looks like, around 0,0. The kinds differ in shape, not only in color. */
  import type { Look } from "../lib/flight";

  interface Props {
    look: Look;
    /** Clockwise from up, or null if its direction isn't known. */
    angle?: number | null;
    /** Large and heavy ones are drawn larger. */
    heavy?: boolean;
    fill?: string;
  }
  let { look, angle = null, heavy = false, fill }: Props = $props();

  const SHAPES: Partial<Record<Look, string>> = {
    airliner:
      "M0-12C1.2-12 1.6-10 1.6-8V-3.5L11 3.5V5.5L1.6 2.5V7.5L4.6 10V11.5L0 10.2-4.6 11.5V10L-1.6 7.5V2.5L-11 5.5V3.5L-1.6-3.5V-8C-1.6-10-1.2-12 0-12Z",
    light: "M-1.2-8H1.2L1.6-4H10V-.8L1.5.2 1 6H4V8H-4V6H-1L-1.5.2-10-.8V-4H-1.6Z",
    helicopter:
      "M-9-10.4-7.6-11.8 0-4.4 7.6-11.8 9-10.4 2.6-3.6V0L9 6.4 7.6 7.8 1.2 2V9H3.4V11H-3.4V9H-1.2V2L-7.6 7.8-9 6.4-2.6 0V-3.6Z",
    glider: "M-.8-7H.8L1.2-3H13V-1.2L1 0 .7 6H3.2V7.4H-3.2V6H-.7L-1 0-13-1.2V-3H-1.2Z",
    fast: "M0-12 2-5 9 6.5V8.5L2.5 7.5 1.6 10.5H-1.6L-2.5 7.5-9 8.5V6.5L-2-5Z",
    unknown: "M0-10 7.5 8.5 0 5-7.5 8.5Z",
  };
  /** These have no front. */
  const ROUND: Partial<Record<Look, string>> = {
    balloon: "M0-10A7 7 0 0 1 2.5 3.4V8H-2.5V3.4A7 7 0 0 1 0-10Z",
    drone: "M-8-8H-3V-3H3V-8H8V-3H3V3H8V8H3V3H-3V8H-8V3H-3V-3H-8Z",
    ground: "M-5-5H5V5H-5Z",
  };
  const directed = $derived(SHAPES[look]);
</script>

{#if ROUND[look]}
  <path class="shape" data-shape={look} d={ROUND[look]} style:fill />
{:else if angle === null || !directed}
  <circle class="shape" r="5" data-shape="round" style:fill />
{:else}
  <path
    class="shape"
    data-shape={look}
    transform="rotate({angle.toFixed(1)}) scale({heavy ? 1.2 : 0.95})"
    d={directed}
    style:fill
  />
{/if}
