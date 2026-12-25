<script lang="ts">
  /** How making weather images from a recording is going, or what is needed for it. */
  import { describeJob, whyNoImage } from "../lib/meteor";
  import { radio } from "../lib/radio.svelte";
  import JobStatus from "./JobStatus.svelte";

  interface Props {
    /** Show the images of a pass. */
    onimages: (pass: string) => void;
    /** Without a job, say how to install SatDump. */
    missing?: boolean;
  }
  let { onimages, missing = false }: Props = $props();

  const job = $derived(radio.meteor?.job ?? null);
</script>

{#if missing}
  <p class="muted" role="status" data-testid="satdump-missing">
    Images are made by <b>SatDump</b>, a free program that is not installed on radiokit's computer. Get it from
    <a href="https://github.com/SatDump/SatDump/releases" target="_blank" rel="noreferrer">its releases page</a>,
    where there are packages for Linux, Windows and macOS. When <code>satdump version</code> works in a terminal,
    radiokit finds it too. Receiving and recording work without it.
  </p>
{:else if job}
  <JobStatus
    running={job.running}
    progress={job.progress}
    label="Making weather images"
    onstop={() => radio.stopMakingImages()}
    testid="meteor-job"
  >
    {#if job.running}
      {describeJob(job)}
    {:else if job.found}
      Images found.
    {:else if job.cancelled}
      Stopped.
    {:else if job.problem}
      <span class="bad">{job.problem}</span>
    {:else}
      <b>No image found.</b> That happens often. Likely causes:
      <ul>
        {#each whyNoImage(job.snr_db) as cause (cause)}<li>{cause}</li>{/each}
      </ul>
    {/if}
    {#snippet after()}
      {#if job.found}<button onclick={() => onimages(job.found!)}>Show images</button>{/if}
    {/snippet}
  </JobStatus>
{/if}

<style>
  .muted {
    margin: 0;
    color: var(--muted);
    white-space: normal;
  }

  a {
    color: var(--accent);
  }

  .bad {
    color: var(--bad);
  }

  ul {
    margin: 4px 0 0;
    padding-left: 18px;
  }
</style>
