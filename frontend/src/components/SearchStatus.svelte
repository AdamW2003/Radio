<script lang="ts">
  /** How the search for pictures in a recording is going. */
  import { formatMHz } from "../lib/format";
  import { radio } from "../lib/radio.svelte";

  let { onpictures }: { onpictures: () => void } = $props();

  const job = $derived(radio.sstv?.job ?? null);
  const pictures = $derived(job?.found === 1 ? "1 picture" : `${job?.found} pictures`);
</script>

{#if job}
  <div class="search" data-testid="search">
    {#if job.running}
      <progress value={job.progress} aria-label="Searching for pictures"></progress>
      <span role="status">
        Searching{job.freq === null ? "" : ` ${formatMHz(job.freq, 1000)} MHz`}, {pictures} so far
      </span>
      <button onclick={() => radio.stopFindingPictures()}>Stop</button>
    {:else}
      <span role="status">
        {#if job.problem}Stopped: {job.problem}.{/if}
        {job.found ? `Found ${pictures}.` : "No SSTV pictures found."}
        {#if !job.found && job.freq !== null}
          Searched at {formatMHz(job.freq, 1000)} MHz; the SSTV panel sets the frequency.
        {/if}
      </span>
      {#if job.found}<button onclick={onpictures}>Show pictures</button>{/if}
    {/if}
  </div>
{/if}

<style>
  .search {
    display: flex;
    align-items: center;
    gap: 12px;
    white-space: normal;
  }

  progress {
    width: 160px;
    accent-color: var(--accent);
  }
</style>
