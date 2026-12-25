<script lang="ts">
  /** What will become of a pass, and a button to have it recorded or not. */
  import { formatBytes } from "../lib/format";
  import type { SatellitePass, SatelliteState } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import { describePlan, isWanted, recordingBytes } from "../lib/satellites";

  interface Props {
    pass: SatellitePass;
    info: SatelliteState;
    nameOf: (passId: string) => string;
  }
  let { pass, info, nameOf }: Props = $props();

  const plan = $derived(describePlan(pass.plan, nameOf));
  const wanted = $derived(isWanted(pass.plan));
  const bytes = $derived(recordingBytes(pass, info));
  const free = $derived(radio.recordings?.free_bytes ?? null);
</script>

<div class="action" data-testid="pass-action">
  {#if wanted}
    <button disabled={radio.link !== "open"} onclick={() => radio.receivePass(pass.id, false)}>
      {pass.plan?.status === "receiving" ? "Stop receiving" : "Don't receive it"}
    </button>
  {:else}
    <button
      class="primary"
      disabled={radio.link !== "open"}
      title="Tunes the radio when it rises, records until it sets, then goes back"
      onclick={() => radio.receivePass(pass.id, true)}>Receive this pass</button
    >
  {/if}
  <p>
    {#if plan}{plan.sentence}{/if}
    {#if free !== null && free < bytes}
      <span class="bad">It needs {formatBytes(bytes)}, but only {formatBytes(free)} are free.</span>
    {:else}
      About {formatBytes(bytes)}.
    {/if}
  </p>
</div>

<style>
  .action {
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 36px;
  }

  p {
    font-size: 12px;
    line-height: 1.3;
  }

  .bad {
    color: var(--bad);
  }
</style>
