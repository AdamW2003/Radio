<script lang="ts">
  /** How the search for pictures in a recording is going. */
  import { formatMHz } from "../lib/format";
  import { radio } from "../lib/radio.svelte";
  import JobStatus from "./JobStatus.svelte";

  let { onpictures }: { onpictures: () => void } = $props();

  const job = $derived(radio.sstv?.job ?? null);
  const pictures = $derived(job?.found === 1 ? "1 picture" : `${job?.found} pictures`);
</script>

{#if job}
  <JobStatus
    running={job.running}
    progress={job.progress}
    label="Searching for pictures"
    onstop={() => radio.stopFindingPictures()}
    testid="search"
  >
    {#if job.running}
      Searching{job.freq === null ? "" : ` ${formatMHz(job.freq, 1000)} MHz`}, {pictures} so far
    {:else}
      {#if job.problem}Stopped: {job.problem}.{/if}
      {job.found ? `Found ${pictures}.` : "No SSTV pictures found."}
      {#if !job.found && job.freq !== null}
        Searched at {formatMHz(job.freq, 1000)} MHz; the SSTV panel sets the frequency.
      {/if}
    {/if}
    {#snippet after()}
      {#if job.found}<button onclick={onpictures}>Show pictures</button>{/if}
    {/snippet}
  </JobStatus>
{/if}
