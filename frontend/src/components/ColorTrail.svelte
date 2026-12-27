<script lang="ts">
  /** Where something has been, in the color of its altitude there. */
  import type { TrailPiece } from "../lib/trail";
  import type { MapFrame } from "./TrackMap.svelte";

  interface Props {
    pieces: TrailPiece[];
    frame: MapFrame;
    stale: boolean;
    chosen: boolean;
  }
  let { pieces, frame, stale, chosen }: Props = $props();
</script>

{#each pieces as { color, points }, i (i)}
  <polyline
    class={["trail", { stale, chosen }]}
    points={points.map((p) => frame.at(p).map((n) => n.toFixed(1)).join(",")).join(" ")}
    style:stroke={color}
  />
{/each}

<style>
  polyline {
    fill: none;
    stroke-linejoin: round;
    stroke-width: 2;
    opacity: 0.75;
  }

  .stale {
    opacity: 0.3;
  }

  .chosen {
    stroke-width: 4;
    opacity: 1;
  }
</style>
