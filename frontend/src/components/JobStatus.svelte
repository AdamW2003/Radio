<script lang="ts">
  /** How work on a recording is going: a progress bar with Stop, or how it ended. */
  import type { Snippet } from "svelte";

  interface Props {
    running: boolean;
    /** 0 to 1. */
    progress: number;
    /** What is being done, for screen readers. */
    label: string;
    onstop: () => void;
    testid: string;
    children: Snippet;
    /** Shown when it has ended, e.g. a button to the results. */
    after?: Snippet;
  }
  let { running, progress, label, onstop, testid, children, after }: Props = $props();
</script>

<div class="job" data-testid={testid}>
  {#if running}<progress value={progress} aria-label={label}></progress>{/if}
  <div role="status">{@render children()}</div>
  {#if running}<button onclick={onstop}>Stop</button>{:else}{@render after?.()}{/if}
</div>

<style>
  .job {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 12px;
    white-space: normal;
  }

  progress {
    width: 160px;
    accent-color: var(--accent);
  }
</style>
