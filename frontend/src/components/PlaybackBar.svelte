<script lang="ts">
  import { formatDuration } from "../lib/format";
  import { radio } from "../lib/radio.svelte";

  const source = $derived(radio.engine?.source);
  const playback = $derived(radio.engine?.playback ?? null);
  const playing = $derived(playback !== null && !playback.paused);
  let dragged = $state<number | null>(null); // while the slider is being moved
  const position = $derived(dragged ?? (playback ? radio.position : 0));

  function toggle() {
    if (playback) void radio.setPlayback({ paused: playing });
    else void radio.start(); // it had been stopped
  }
</script>

{#if source?.kind === "recording"}
  <div class="strip" data-testid="playback">
    <button class="toggle" disabled={radio.link !== "open"} onclick={toggle}>
      {playing ? "Pause" : "Resume"}
    </button>
    <span class="name" title={source.recording}>{source.recording?.replace(".sigmf-meta", "")}</span>
    <input
      type="range"
      aria-label="Position in the recording"
      aria-valuetext={formatDuration(position)}
      min="0"
      max={playback?.duration_s ?? 1}
      step="0.1"
      value={position}
      disabled={!playback}
      oninput={(e) => (dragged = Number(e.currentTarget.value))}
      onchange={(e) => {
        void radio.setPlayback({ position_s: Number(e.currentTarget.value) });
        dragged = null;
      }}
    />
    <span class="num" data-testid="position">
      {formatDuration(position)} / {playback ? formatDuration(playback.duration_s) : "–"}
    </span>
    <button
      disabled={radio.link !== "open"}
      onclick={() => radio.start({ kind: radio.engine!.live.kind })}
    >
      Back to {radio.engine?.live.kind === "rtlsdr" ? "the dongle" : "the simulated radio"}
    </button>
  </div>
{/if}

<style>
  .toggle {
    min-width: 72px;
  }

  .name {
    flex: 0 1 auto;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  input {
    flex: 1 1 200px;
    min-width: 120px;
  }
</style>
