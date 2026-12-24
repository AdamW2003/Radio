<script lang="ts">
  import { SOURCE_PROBLEMS } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";

  const ADVICE: Record<string, string> = {
    no_device: "Plug it in, then press Start radio.",
    device_busy: "Close other SDR programs, then press Start radio.",
    device_lost: "Plug it back in, then press Start radio.",
  };

  const error = $derived(radio.engine?.error ?? null);
  const problem = $derived(radio.engine?.recording_problem ?? null);
</script>

{#if radio.link === "lost"}
  <div class="notice" role="alert">
    <p>
      <b>Lost the connection to radiokit.</b> Check that <code>radio ui</code> is still running. This
      page reconnects by itself.
    </p>
  </div>
{/if}
{#if radio.outdated}
  <div class="notice" role="alert">
    <p><b>radiokit was updated.</b> Reload to use the new version.</p>
    <button onclick={() => location.reload()}>Reload</button>
  </div>
{/if}
{#if error}
  <div class="notice" role="alert" data-testid="source-error">
    <p>
      <b>{SOURCE_PROBLEMS[error.code] ?? "The radio stopped"}.</b>
      {ADVICE[error.code] ?? ""}
      <span class="detail">{error.message}</span>
    </p>
    {#if radio.engine?.source.kind === "rtlsdr"}
      <button onclick={() => radio.start({ kind: "simulated" })}>Use simulated radio</button>
    {/if}
  </div>
{/if}
{#if problem && problem.id !== radio.dismissedProblem}
  <div class="notice" role="alert" data-testid="recording-problem">
    <p>{problem.message}</p>
    <button onclick={() => (radio.dismissedProblem = problem.id)}>Dismiss</button>
  </div>
{/if}
{#if radio.notice}
  <div class="notice" role="alert">
    <p>{radio.notice}</p>
    <button onclick={() => (radio.notice = null)}>Dismiss</button>
  </div>
{/if}

<style>
  .notice {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    padding: 8px 12px;
    background: var(--bad-bg);
    border-bottom: 1px solid var(--bad);
  }

  p {
    margin: 0;
  }

  .detail {
    display: block;
    color: var(--muted);
    overflow-wrap: anywhere;
  }
</style>
