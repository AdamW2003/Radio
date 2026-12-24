<script lang="ts">
  import { radio } from "../lib/radio.svelte";

  let dialog: HTMLDialogElement;
  const tuner = $derived(radio.engine?.tuner ?? null);
</script>

<div class="row">
  <span id="bias-label">Bias tee</span>
  {#if tuner?.bias_tee}
    <button class="danger" aria-labelledby="bias-label" onclick={() => radio.setBiasTee(false)}>
      On: 4.5 V. Switch off
    </button>
  {:else}
    <button aria-describedby="bias-label" disabled={!tuner} onclick={() => dialog.showModal()}>
      Off
    </button>
  {/if}
</div>

<dialog bind:this={dialog} aria-labelledby="bias-title" aria-describedby="bias-text">
  <h2 id="bias-title">Put 4.5 V on the antenna port?</h2>
  <p id="bias-text">
    Only do this to power an amplifier or active antenna made for it. If the antenna connects the
    center pin to ground, as many loops and some other antennas do, it short-circuits the supply and
    can damage the dongle. Other equipment on the same cable can be damaged too.
  </p>
  <form method="dialog">
    <!-- svelte-ignore a11y_autofocus -->
    <button autofocus>Cancel</button>
    <button class="danger" onclick={() => radio.setBiasTee(true, true)}>Switch on 4.5 V</button>
  </form>
</dialog>

<style>
  .row {
    display: grid;
    grid-template-columns: 88px minmax(0, 1fr);
    align-items: center;
    color: var(--muted);
  }

  button {
    color: var(--text);
  }

  dialog {
    max-width: 46ch;
    border-color: var(--bad);
  }

  form {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    margin-top: 16px;
  }
</style>
