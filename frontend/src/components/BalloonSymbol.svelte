<script lang="ts">
  /** What a weather balloon looks like, around 0,0: under its balloon, or on its parachute. */
  import type { Shape } from "../lib/balloons";

  let { shape, fill }: { shape: Shape; fill?: string } = $props();
</script>

{#if shape === "balloon"}
  <path class="string" d="M0 5V11" />
  <path class="shape" data-shape="balloon" style:fill={fill} d="M0-11C5-11 7.5-7.5 7.5-3.5 7.5 1 3 5 0 6-3 5-7.5 1-7.5-3.5-7.5-7.5-5-11 0-11Z" />
  <rect class="shape" x="-2" y="10" width="4" height="4" style:fill={fill} />
{:else if shape === "parachute"}
  <path class="string" d="M-9-2 0 9 9-2M-3-2 0 9 3-2" />
  <path class="shape" data-shape="parachute" style:fill={fill} d="M-10-1.5C-10-8-5-11 0-11S10-8 10-1.5Q6.7-4 3.3-1.5 0-4-3.3-1.5-6.7-4-10-1.5Z" />
  <rect class="shape" x="-2" y="8" width="4" height="4" style:fill={fill} />
{:else}
  <path class="shape" data-shape="unknown" style:fill={fill} d="M0-7 7 0 0 7-7 0Z" />
{/if}

<style>
  .string {
    fill: none;
    stroke: var(--text);
    stroke-width: 1;
    opacity: 0.8;
  }
</style>
