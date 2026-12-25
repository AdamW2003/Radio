<script lang="ts">
  /** How reading the packets in a recording is going. */
  import { formatMHz } from "../lib/format";
  import { radio } from "../lib/radio.svelte";
  import JobStatus from "./JobStatus.svelte";

  let { onstations }: { onstations?: () => void } = $props();

  const job = $derived(radio.packets?.job ?? null);
  const packets = $derived(job?.found === 1 ? "1 packet" : `${job?.found} packets`);
</script>

{#if job}
  <JobStatus
    running={job.running}
    progress={job.progress}
    label="Reading packets"
    onstop={() => radio.stopReadingPackets()}
    testid="packet-job"
  >
    {#if job.running}
      Reading{job.freq === null ? "" : ` ${formatMHz(job.freq, 1000)} MHz`}, {packets} so far
    {:else}
      {#if job.problem}Stopped: {job.problem}.{/if}
      {#if job.found}
        Found {packets}.
      {:else}
        <b>No packets found.</b> The space station's packet radio is often switched off, or on its other frequency.
      {/if}
    {/if}
    {#snippet after()}
      {#if job.found && onstations}<button onclick={onstations}>Show who was heard</button>{/if}
    {/snippet}
  </JobStatus>
{/if}
