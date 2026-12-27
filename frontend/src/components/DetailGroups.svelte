<script lang="ts">
  /** What was received, and apart from that what radiokit makes of it. */
  import type { Detail } from "../lib/details";
  import DetailList from "./DetailList.svelte";

  let { from, received, inferred }: { from: string; received: Detail[]; inferred: Detail[] } = $props();
</script>

<h3>Received from {from}</h3>
<div data-testid="received"><DetailList details={received} /></div>
<h3>Inferred by radiokit <span class="muted">calculated or a good guess, not received</span></h3>
<div data-testid="inferred"><DetailList details={inferred} /></div>

<style>
  h3 {
    margin: 8px 0 2px;
    font-size: 12px;
  }

  .muted {
    margin-left: 4px;
    color: var(--muted);
    font-weight: normal;
  }
</style>
