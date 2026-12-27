<script lang="ts">
  /** What the tabs for aircraft, ships and balloons have in common: status, start and stop, map and list. */
  import type { Snippet } from "svelte";
  import { SOURCE_PROBLEMS, type Tracked, type TrackingState } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import DipoleLeg from "./DipoleLeg.svelte";
  import MapTab from "./MapTab.svelte";

  interface Props {
    what: Tracked;
    info: TrackingState | null;
    /** The list has something in it, which is this. */
    count: string | null;
    /** Where the radio is tuned to, MHz. For a band, its middle. */
    mhz: number;
    /** The same in words, if it isn't a single frequency. */
    band?: string;
    /** What there is to say while receiving, if it is more than the count. */
    doing?: { word: string; text: string } | null;
    /** What starting does, if it is more than tuning to `mhz`. It is then also possible later. */
    onstart?: () => Promise<unknown>;
    /** Before the button that starts, given whether commands can be sent, and how to start. */
    options?: Snippet<[ready: boolean, start: () => void]>;
    /** Name of that button while tracking. */
    againLabel?: string;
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
  let {
    what, info, count, mhz, band, doing = null, onstart, options, againLabel, startLabel, silence, hint, map,
    list, more: below,
  }: Props = $props(); // prettier-ignore

  let busy = $state(false);

  const frequency = $derived(band ?? `${mhz} MHz`);

  const engine = $derived(radio.engine);
  const ready = $derived(radio.link === "open" && info !== null && engine !== null && !busy);
  const live = $derived(radio.link === "open" && (info?.status === "live" || info?.status === "playback"));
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
        if (doing) return { ...doing, hint: !count && engine?.source.kind === "rtlsdr" };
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

  const start = () => run(onstart ?? (() => radio.setTracking(what, true)));

  async function run(command: () => Promise<unknown>) {
    busy = true;
    await command();
    busy = false;
  }
</script>

<MapTab {what} why="to see how far away the {what} are" {map} {list}>
  {#snippet head()}
    <p data-testid="tracking-status">
      <b role="status" class={{ on: live }}>{status.word}</b>
      {status.text}
      {#if !live && count && info?.time}
        Not live: this is what was received until {clock.format(info.time * 1000)}.
      {/if}
      {#if simulated}<span class="tag">{simulated}</span>{/if}
    </p>
    {#if status.hint}<p class="muted" data-testid="hint">{hint}</p>{/if}
    <DipoleLeg freq={mhz * 1e6} exact={what === "balloons"} />
    <div class={["action", what]}>
      {#if info?.started_here}
        {@render options?.(ready, start)}
        {#if againLabel}<button disabled={!ready} onclick={start}>{againLabel}</button>{/if}
        <button disabled={!ready} onclick={() => run(() => radio.setTracking(what, false))}>
          Stop tracking
        </button>
      {:else if info?.status === "live"}
        <span class="muted" id="track-note">
          Tuned to {band ? "this band" : frequency} in the Receiver tab.
        </span>
        {#if onstart}<button disabled={!ready} onclick={start}>{startLabel}</button>{/if}
        <button disabled={!ready} aria-describedby="track-note" onclick={() => run(() => radio.stop())}>
          Stop radio
        </button>
      {:else if info?.status !== "playback"}
        <span class="muted" id="track-note">Retunes the radio to {frequency}{radio.endedBy(what)}.</span>
        {@render options?.(ready, start)}
        <button
          class="primary"
          disabled={!ready}
          aria-describedby="track-note"
          onclick={start}>{startLabel}</button
        >
      {/if}
    </div>
  {/snippet}

  {#snippet more()}{@render below(ready, run)}{/snippet}
</MapTab>

<style>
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

  /* The note and the buttons are too long for one line of a narrow window. */
  @media (max-width: 900px) {
    .action {
      flex-wrap: wrap;
      justify-content: flex-end;
    }

    .action .muted {
      white-space: normal;
    }
  }

  /* With a field in it, this is too long for one line of a narrow window. */
  .action.balloons {
    flex-wrap: wrap;
    justify-content: flex-end;
  }

  .action.balloons .muted {
    white-space: normal;
  }
</style>
