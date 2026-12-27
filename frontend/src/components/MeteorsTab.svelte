<script lang="ts">
  /** Listening for meteors: status, start and stop, and the views. */
  import {
    chosenTransmitter, describeHour, describeListening, formatFreq,
  } from "../lib/echoes"; // prettier-ignore
  import { SOURCE_PROBLEMS, type TransmitterList } from "../lib/protocol";
  import { getJson, radio, type EchoView } from "../lib/radio.svelte";
  import DipoleLeg from "./DipoleLeg.svelte";
  import EchoHistory from "./EchoHistory.svelte";
  import EchoList from "./EchoList.svelte";
  import EchoSetup from "./EchoSetup.svelte";
  import EchoShowers from "./EchoShowers.svelte";

  const VIEWS: { id: EchoView; label: string }[] = [
    { id: "echoes", label: "Echoes" },
    { id: "history", label: "History" },
    { id: "showers", label: "Showers" },
    { id: "setup", label: "Setup" },
  ];

  let list = $state.raw<TransmitterList | null>(null);
  let listProblem = $state<string | null>(null);
  let busy = $state(false);

  // Sorted by the location, so a new one needs a new list.
  const place = $derived(JSON.stringify(radio.passes?.location ?? null));
  $effect(() => {
    void place;
    if (radio.link !== "open") return;
    getJson<TransmitterList>("/api/echoes/transmitters").then(
      (l) => ((list = l), (listProblem = null)),
      () => (listProblem = "The transmitters could not be loaded."),
    );
  });

  const echoes = $derived(radio.echoes);
  const connected = $derived(radio.link === "open");
  const status = $derived(echoes?.status ?? "stopped");
  const live = $derived(connected && status === "live");
  const running = $derived(status === "stopped" ? null : (echoes?.transmitter ?? null));

  const chosen = $derived(chosenTransmitter(radio.prefs.echoTarget, list?.transmitters ?? []));
  const target = $derived(chosen?.id ?? (typeof radio.prefs.echoTarget === "object" ? radio.prefs.echoTarget : null));
  const targetName = $derived(
    chosen ? `${chosen.name}, ${formatFreq(chosen.freq)}` : target && typeof target === "object" ? formatFreq(target.freq) : null,
  );
  /** The radio already listens to what is chosen. */
  const same = $derived(
    running !== null &&
      (typeof target === "string" ? target === running.id : target?.freq === running.freq && target.kind === running.kind),
  );

  const freq = $derived(running?.freq ?? chosen?.freq ?? (target && typeof target === "object" ? target.freq : null));

  const summary = $derived.by(() => {
    if (!connected) return { word: "Not connected", text: "" };
    if (!echoes) return { word: "Connecting", text: "" };
    const error = radio.engine?.error;
    if (status === "stopped" && error) return { word: SOURCE_PROBLEMS[error.code] ?? "The radio stopped", text: "" };
    return describeListening(echoes);
  });

  async function run(command: () => Promise<unknown>) {
    busy = true;
    await command();
    busy = false;
  }

  async function start() {
    if (target === null) return;
    const wanted = target;
    await run(async () => {
      if (await radio.startEchoes(wanted)) radio.prefs.echoView = "echoes";
    });
  }

  /** The arrow keys move between the views. */
  function onViewKey(e: KeyboardEvent & { currentTarget: HTMLElement }) {
    const at = VIEWS.findIndex((v) => v.id === radio.prefs.echoView);
    const to = { ArrowLeft: at - 1, ArrowRight: at + 1, Home: 0, End: VIEWS.length - 1 }[e.key];
    if (to === undefined || e.ctrlKey || e.metaKey || e.altKey) return;
    e.preventDefault();
    e.stopPropagation();
    const next = (to + VIEWS.length) % VIEWS.length;
    radio.prefs.echoView = VIEWS[next]!.id;
    e.currentTarget.querySelectorAll<HTMLElement>('[role="tab"]')[next]!.focus();
  }
</script>

<div class="head">
  <p data-testid="echo-status">
    <b role="status" class={{ on: live }}>{summary.word}</b>
    {#if running}to {running.name}, {formatFreq(running.freq)}.{/if}
    {summary.text}
    {#if echoes && (live || echoes.echoes.length)}
      <span data-testid="echo-hour">{describeHour(echoes)}.</span>
    {/if}
    {#if live && echoes?.noise_db != null}
      <span class="muted" title="How strong the noise is, relative to the most the receiver can take. If it jumps, something nearby interferes.">
        Noise {echoes.noise_db.toFixed(0)} dBFS/Hz.
      </span>
    {/if}
    {#if (echoes?.source ?? radio.engine?.source.kind) === "simulated"}
      <span class="tag">Simulated radio</span>
    {/if}
  </p>
  {#if live && echoes?.overloaded}
    <p class="bad" role="alert">The receiver is overloaded: lower the gain (Receiver tab)</p>
  {/if}
  <DipoleLeg {freq} />
  <div class="action">
    {#if !same}
      <span class="muted" id="echo-note">
        {#if targetName === null}
          Choose a transmitter in Setup.
        {:else if status === "stopped"}
          {targetName}. Retunes the radio{radio.endedBy("meteors")}.
        {:else}
          Chosen: {targetName}
        {/if}
      </span>
      <button
        class="primary"
        disabled={!connected || busy || target === null || status === "paused" || !radio.engine}
        aria-describedby="echo-note"
        onclick={start}
      >
        {status === "stopped" ? "Start listening" : "Listen to it instead"}
      </button>
    {/if}
    {#if status !== "stopped"}
      <button disabled={!connected || busy} onclick={() => run(() => radio.stopEchoes())}>Stop listening</button>
    {/if}
  </div>
</div>

{#if echoes?.history_problem}
  <p class="problem bad" role="alert">{echoes.history_problem}</p>
{/if}

{#if echoes?.clips.problem}
  <p class="problem bad" role="alert">{echoes.clips.problem} You can raise the limit in Setup, or delete some yourself.</p>
{/if}

<div class="views" role="tablist" aria-label="Meteors view" tabindex="-1" onkeydown={onViewKey}>
  {#each VIEWS as v (v.id)}
    <button
      role="tab"
      id="echo-tab-{v.id}"
      aria-controls="echo-view"
      aria-selected={radio.prefs.echoView === v.id}
      tabindex={radio.prefs.echoView === v.id ? 0 : -1}
      onclick={() => (radio.prefs.echoView = v.id)}>{v.label}</button
    >
  {/each}
</div>

<div class="view" role="tabpanel" id="echo-view" aria-labelledby="echo-tab-{radio.prefs.echoView}">
  {#if radio.prefs.echoView === "echoes"}
    <EchoList {live} />
  {:else if radio.prefs.echoView === "history"}
    <EchoHistory />
  {:else if radio.prefs.echoView === "showers"}
    <EchoShowers {place} />
  {:else if radio.prefs.echoView === "setup"}
    <EchoSetup {list} problem={listProblem} {target} {chosen} />
  {/if}
</div>

<style>
  .head {
    display: flex;
    align-items: center;
    gap: 14px;
    min-height: 44px;
    padding: 6px 12px;
    background: var(--panel);
  }

  @media (max-width: 600px) {
    .head {
      flex-wrap: wrap;
      gap: 6px 14px;
    }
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

  .bad {
    color: var(--bad);
  }

  .problem {
    margin: 0;
    padding: 0 12px 6px;
    background: var(--panel);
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

  .views {
    display: flex;
    gap: 2px;
    padding: 0 8px;
    background: var(--panel);
    border-bottom: 1px solid var(--line);
  }

  .views button {
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    background: none;
    color: var(--muted);
  }

  .views button[aria-selected="true"] {
    border-bottom-color: var(--accent);
    color: var(--text);
  }

  .view {
    display: flex;
    flex: 1;
    flex-direction: column;
    min-height: 0;
  }
</style>
