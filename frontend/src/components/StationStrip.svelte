<script lang="ts">
  /**
   * Says which FM station this is (RDS). Its height never changes, so nothing moves when a text
   * arrives. Everything in it was sent by somebody, and is only ever shown as text.
   */
  import { radio } from "../lib/radio.svelte";
  import { stationDetails, stationLine } from "../lib/rds";
  import DetailList from "./DetailList.svelte";

  const line = $derived(stationLine(radio.rds, radio.receiver?.freq ?? null));
  const receiving = $derived(radio.rds?.status === "receiving" && radio.rds.freq === radio.receiver?.freq);
  const shown = $derived(radio.receiver?.mode === "wbfm" && !radio.engine?.scanning);
  let open = $state(false);
</script>

<svelte:window onkeydown={(e) => e.key === "Escape" && (open = false)} />

{#if shown}
  <section class="strip" aria-label="Station" data-testid="station">
    {#if radio.engine?.running}
      {#if line.name}
        <b class="name" data-testid="station-name" title={line.name}>{line.name}</b>
      {/if}
      {#if line.type}<span class="type" data-testid="station-type">{line.type}</span>{/if}
      <span
        class={["text", { hint: !line.text }]}
        data-testid="station-text"
        title={line.text ?? line.hint}>{line.text ?? line.hint}</span
      >
      <button
        aria-expanded={open && receiving}
        aria-controls="station-details"
        disabled={!receiving}
        onclick={() => (open = !open)}>Details</button
      >
    {:else}
      <span class="text hint">The name of the station appears here when the radio runs.</span>
    {/if}
    {#if open && receiving && radio.rds}
      <div class="details" id="station-details" data-testid="station-details">
        <DetailList details={stationDetails(radio.rds)} rows />
        <p>All of this is what the station sends. Its clock is often wrong.</p>
      </div>
    {/if}
  </section>
{/if}

<style>
  .strip {
    position: relative;
    flex: none;
    height: 40px;
  }

  /* As wide as eight letters usually are, so the rest stays in its place while names change. */
  .name {
    flex: none;
    min-width: 9ch;
    font-size: 16px;
    white-space: pre;
  }

  .type {
    flex: none;
    color: var(--accent);
  }

  .text {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .hint,
  p {
    color: var(--muted);
  }

  /* Over the waterfall, which stays where it is. */
  .details {
    position: absolute;
    z-index: 3;
    top: calc(100% + 4px);
    right: 8px;
    width: min(360px, calc(100vw - 16px));
    padding: 10px 12px;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 6px;
    white-space: normal;
  }

  p {
    margin: 8px 0 0;
    font-size: 12px;
  }

  /* The text gets a line of its own, which is there even if there is no text. */
  @media (max-width: 700px) {
    .strip {
      display: grid;
      grid-template: "name type button" 28px "text text text" 20px / auto 1fr auto;
      gap: 2px 10px;
      height: 62px;
    }

    .name {
      grid-area: name;
    }

    .type {
      grid-area: type;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .text {
      grid-area: text;
    }

    .strip > button {
      grid-area: button;
    }
  }
</style>
