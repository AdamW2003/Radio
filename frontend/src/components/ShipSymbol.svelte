<script lang="ts">
  /** What a sender of AIS messages looks like, around 0,0. The kinds differ in shape. */
  import type { Shape } from "../lib/ships";

  let { shape, angle = null }: { shape: Shape; angle?: number | null } = $props();
</script>

{#if shape === "ship"}
  <path
    class="shape"
    data-shape="ship"
    transform="rotate({(angle ?? 0).toFixed(1)})"
    d="M0-12C3-8 4.5-4 4.5 0V9H-4.5V0C-4.5-4-3-8 0-12Z"
  />
{:else if shape === "still"}
  <circle class="shape" r="5" data-shape="still" />
{:else if shape === "undirected"}
  <circle class="shape hollow" r="5" data-shape="undirected" />
{:else if shape === "base"}
  <path class="shape" data-shape="base" d="M0-9 7.5 6H-7.5Z" />
{:else if shape === "aid"}
  <path class="shape" data-shape="aid" d="M0-8 6.5 0 0 8-6.5 0Z" />
{:else if shape === "virtual"}
  <path class="shape hollow" data-shape="virtual" d="M0-8 6.5 0 0 8-6.5 0Z" />
{:else if shape === "sar"}
  <path class="shape" data-shape="sar" d="M-2.5-8H2.5V-2.5H8V2.5H2.5V8H-2.5V2.5H-8V-2.5H-2.5Z" />
{:else}
  <path class="shape" data-shape="beacon" d="M0-10 2.5-3 9.5-3 4 1.5 6 8.5 0 4.5-6 8.5-4 1.5-9.5-3-2.5-3Z" />
{/if}
