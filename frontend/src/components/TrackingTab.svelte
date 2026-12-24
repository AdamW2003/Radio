<script lang="ts">
  /** What the tabs for aircraft and ships have in common: status, start and stop, map and list. */
  import type { Snippet } from "svelte";
  import { SOURCE_PROBLEMS, type TrackingState } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import LocationForm from "./LocationForm.svelte";

  interface Props {
    what: "aircraft" | "ships";
    info: TrackingState | null;
    /** The list has something in it, which is this. */
    count: string | null;
    /** Where the radio is tuned to, e.g. "1090 MHz". */
    frequency: string;
    startLabel: string;
    /** How long the list keeps what is no longer heard. */
    silence: string;
    /** Advice about the antenna, for when nothing is heard. */
    hint: string;
    map: Snippet;
    list: Snippet;
    /** Below the list and the location, given whether commands can be sent, and how to. */
    more: Snippet<[ready: boolean, run: (command: () => Promise<unknown>) => Promise<void>]>;
  }
  let { what, info, count, frequency, startLabel, silence, hint, map, list, more }: Props = $props();

  let editing = $state(false);
  let busy = $state(false);

  const engine = $derived(radio.engine);
  const ready = $derived(radio.link === "open" && info !== null && engine !== null && !busy);
  const live = $derived(radio.link === "open" && (info?.status === "live" || info?.status === "playback"));
  const home = $derived(radio.passes?.location ?? null);
  const simulated = $derived.by(() => {
    if (count) return info?.source === "simulated" ? `Simulated ${what}` : null;
    return engine?.source.kind === "simulated" ? "Simulated radio" : null;
  });
  const clock = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });

  /** The one status: a word for it, and what else there is to say. */
  const status = $derived.by((): { word: string; text: string; hint?: boolean } => {
    const nothing = info?.messages ? `Nothing heard for ${silence}.` : "Nothing heard yet.";
    if (radio.link !== "open") return { word: "Not connected", text: "" };
    switch (info?.status) {
      case "live":
        return count
          ? { word: "Tracking", text: `${count}.` }
          : { word: "Tracking", text: nothing, hint: engine?.source.kind === "rtlsdr" };
      case "playback":
        return { word: "Playing a recording", text: count ? `${count}.` : nothing };
      case "paused":
        return {
          word: "Paused",
          text: "The radio is recording a space station pass. Tracking goes on afterwards.",
        };
      case "stopped":
        return {
          word: engine?.error ? (SOURCE_PROBLEMS[engine.error.code] ?? "The radio stopped") : "Stopped",
          text: "",
        };
      default:
        return { word: "Connecting", text: "" };
    }
  });

  async function run(command: () => Promise<unknown>) {
    busy = true;
    await command();
    busy = false;
  }
</script>

<div class="head">
  <p data-testid="tracking-status">
    <b role="status" class={{ on: live }}>{status.word}</b>
    {status.text}
    {#if !live && count && info?.time}
      Not live: this is what was received until {clock.format(info.time * 1000)}.
    {/if}
    {#if simulated}<span class="tag">{simulated}</span>{/if}
  </p>
  {#if status.hint}<p class="muted" data-testid="hint">{hint}</p>{/if}
  <div class="action">
    {#if info?.started_here}
      <button disabled={!ready} onclick={() => run(() => radio.setTracking(what, false))}>
        Stop tracking
      </button>
    {:else if info?.status === "live"}
      <span class="muted" id="track-note">Tuned to {frequency} in the Receiver tab.</span>
      <button disabled={!ready} aria-describedby="track-note" onclick={() => run(() => radio.stop())}>
        Stop radio
      </button>
    {:else if info?.status !== "playback"}
      <span class="muted" id="track-note">Retunes the radio to {frequency}{radio.endedBy(what)}.</span>
      <button
        class="primary"
        disabled={!ready}
        aria-describedby="track-note"
        onclick={() => run(() => radio.setTracking(what, true))}>{startLabel}</button
      >
    {/if}
  </div>
</div>

<div class="body">
  {@render map()}
  <aside class={what} aria-label="List of {what}">
    {@render list()}
    <section aria-labelledby="place-title">
      <h2 id="place-title">Your location</h2>
      {#if editing}
        <LocationForm optional ondone={() => (editing = false)} />
      {:else}
        <div class="buttons">
          <button disabled={!radio.passes} onclick={() => (editing = true)}>
            {home ? "Change location" : "Enter location"}
          </button>
          {#if !home}<span class="muted">to see how far away the {what} are</span>{/if}
        </div>
      {/if}
    </section>
    {@render more(ready, run)}
  </aside>
</div>

<style>
  .head {
    display: flex;
    align-items: center;
    gap: 14px;
    min-height: 44px;
    padding: 6px 12px;
    background: var(--panel);
    border-bottom: 1px solid var(--line);
  }

  .head p {
    margin: 0;
  }

  .on {
    color: var(--accent);
  }

  .muted {
    color: var(--muted);
  }

  .tag {
    margin-left: 6px;
    padding: 1px 6px;
    border: 1px solid var(--line);
    border-radius: 3px;
    color: var(--muted);
    white-space: nowrap;
  }

  .action {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-left: auto;
    white-space: nowrap;
  }

  .body {
    display: flex;
    flex: 1;
    min-height: 0;
  }

  aside {
    display: flex;
    flex: none;
    flex-direction: column;
    width: 480px;
    background: var(--panel);
    border-left: 1px solid var(--line);
    overflow-y: auto;
  }

  /* The names and types need more room. */
  aside.ships {
    width: 520px;
  }

  aside :global(section) {
    flex: none;
    border-top: 1px solid var(--line);
  }

  aside :global(section.empty) {
    margin-bottom: auto;
    border-top: none;
  }

  aside :global(.buttons) {
    display: flex;
    align-items: center;
    gap: 8px;
  }
</style>
