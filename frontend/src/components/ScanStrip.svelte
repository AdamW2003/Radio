<script lang="ts">
  /** Says in the Receiver tab why nothing is received there. */
  import { radio } from "../lib/radio.svelte";
</script>

{#if radio.engine?.scanning}
  <div class="strip" data-testid="scan-strip">
    <span>
      <b>The radio is scanning{radio.scan?.band ? `: ${radio.scan.band.name}` : ""}.</b>
      There is no sound, and the waterfall stands still. Tuning ends the scan.
    </span>
    <button disabled={radio.link !== "open"} onclick={() => radio.stopScanning()}>Stop scanning</button>
    <button onclick={() => (radio.prefs.tab = "scanner")}>Show scanner</button>
  </div>
{/if}

<style>
  span {
    margin-right: auto;
  }
</style>
