<script lang="ts">
  /** Everything known about the highlighted balloon. */
  import { inferredOf, receivedOf } from "../lib/balloons";
  import type { Balloon } from "../lib/protocol";
  import DetailGroups from "./DetailGroups.svelte";

  let { chosen, home }: { chosen: Balloon | null; home: boolean } = $props();
</script>

<!-- Always there and always as high, so that pointing at a row doesn't move the rows. -->
<section class="details" aria-label="Details" data-testid="details">
  {#if chosen}
    <h2>
      {chosen.serial}
      {#if chosen.encrypted}<span class="tag">encrypted</span>{/if}
      {#if chosen.stale}<span class="muted">not received any more, this is the last</span>{/if}
    </h2>
    {#if chosen.encrypted}
      <p>
        A military sonde (RS41-SGM). It encrypts its position and measurements, so only that it is there can be
        shown.
      </p>
    {/if}
    <DetailGroups from="the sonde" received={receivedOf(chosen)} inferred={inferredOf(chosen)} />
  {:else}
    <p class="muted">
      Point at a balloon to see what it sends, such as temperature and humidity, and what follows from that.
      Click to keep it.{home ? "" : " Enter your location to see how far away it is, and where to look."}
    </p>
  {/if}
</section>

<style>
  .muted {
    color: var(--muted);
    font-weight: normal;
  }

  .details {
    display: block;
    height: 410px;
    padding-top: 8px;
    padding-bottom: 8px;
    overflow-y: auto;
  }

  h2 {
    margin-bottom: 4px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  p {
    margin: 4px 0 0;
  }

  .tag {
    margin-left: 6px;
    padding: 0 6px;
    border: 1px solid var(--accent);
    border-radius: 3px;
    color: var(--accent);
    font-weight: normal;
  }
</style>
