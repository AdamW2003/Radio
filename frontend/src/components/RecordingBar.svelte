<script lang="ts">
  import { formatBytes, formatCount, formatDuration } from "../lib/format";
  import { radio } from "../lib/radio.svelte";

  const what = $derived(radio.engine?.recording);
  const pass = $derived.by(() => {
    const { receiving, satellites } = radio.satellites ?? {};
    if (!receiving?.recording) return null;
    return satellites?.find((s) => s.id === receiving.satellite)?.name ?? null;
  });
  const progress = $derived(radio.stats?.recording);
</script>

{#if what}
  <div class="strip" data-testid="recording">
    <span class="dot" aria-hidden="true"></span>
    <b>
      Recording {pass ? `${pass}: ` : ""}{what.iq && what.audio ? "IQ and audio" : what.iq ? "IQ" : "audio"}
    </b>
    <span class="num time" data-testid="recorded">{formatDuration(progress?.seconds ?? 0)}</span>
    <span class="num">{formatBytes(progress?.bytes ?? 0)}</span>
    {#if progress}
      <span class="muted">{formatBytes(progress.free_bytes)} free on disk</span>
      {#if progress.lost_samples}
        <span class="bad">{formatCount(progress.lost_samples)} samples missing</span>
      {/if}
    {/if}
    {#if radio.engine?.playback?.paused}<span class="muted">Waiting for playback</span>{/if}
  </div>
{/if}

<style>
  .strip {
    border-bottom-color: var(--record);
  }

  .dot {
    width: 10px;
    height: 10px;
    border-radius: 50%;
    background: var(--record);
    animation: blink 1.6s ease-in-out infinite;
  }

  @keyframes blink {
    50% {
      opacity: 0.25;
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .dot {
      animation: none;
    }
  }

  .time {
    font-size: 16px;
  }

  .muted {
    color: var(--muted);
  }

  .bad {
    color: var(--bad);
  }
</style>
