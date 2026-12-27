<script lang="ts">
  import { formatFreqInput, formatKHz, parseFreq } from "../lib/format";
  import type { Mode } from "../lib/protocol";
  import { radio, type RecordChoice, type Tab } from "../lib/radio.svelte";
  import { stepFrom, STEPS } from "../lib/view";

  let { onhelp, onrecordings }: { onhelp: () => void; onrecordings: () => void } = $props();

  const MODE_NAMES: Record<Mode, string> = {
    wbfm: "WBFM",
    nbfm: "NBFM",
    am: "AM",
    usb: "USB",
    lsb: "LSB",
  };

  const TABS: { id: Tab; label: string }[] = [
    { id: "receiver", label: "Receiver" },
    { id: "aircraft", label: "Aircraft" },
    { id: "balloons", label: "Balloons" },
    { id: "ships", label: "Ships" },
    { id: "satellites", label: "Satellites" },
    { id: "scanner", label: "Scanner" },
    { id: "meteors", label: "Meteors" },
    { id: "sensors", label: "Sensors" },
  ];

  let input = $state<HTMLInputElement>();
  let draft = $state<string | null>(null); // null = show the radio's frequency
  let invalid = $state(false);

  const current = $derived(radio.receiver ? formatFreqInput(radio.receiver.freq) : "");
  const ready = $derived(radio.link === "open" && radio.receiver !== null);

  export function focusFrequency() {
    input?.focus();
    input?.select();
  }

  export function step(by: 1 | -1) {
    if (radio.receiver) radio.receive({ freq: stepFrom(radio.receiver.freq, radio.step, by) });
  }

  function submit(e: SubmitEvent) {
    e.preventDefault();
    if (draft === null) return;
    const hz = parseFreq(draft);
    invalid = hz === null;
    if (hz !== null) {
      radio.receive({ freq: hz });
      draft = null;
    }
  }

  function reset() {
    draft = null;
    invalid = false;
  }

  /** The arrow keys move between tabs, and must not also tune the radio. */
  function onTabKey(e: KeyboardEvent & { currentTarget: HTMLElement }) {
    const at = TABS.findIndex((t) => t.id === radio.prefs.tab);
    const to = {
      ArrowLeft: (at + TABS.length - 1) % TABS.length,
      ArrowRight: (at + 1) % TABS.length,
      Home: 0,
      End: TABS.length - 1,
    }[e.key];
    if (to === undefined || e.ctrlKey || e.metaKey || e.altKey) return;
    e.preventDefault();
    e.stopPropagation();
    radio.prefs.tab = TABS[to]!.id;
    e.currentTarget.querySelectorAll<HTMLElement>('[role="tab"]')[to]!.focus();
  }

  const sound = $derived.by(() => {
    const p = radio.player;
    if (radio.audio !== "on" || !p) return "";
    if (!radio.engine?.running) return "Radio stopped";
    if (radio.engine.scanning) return "Scanning";
    return p.playing ? `Buffer ${Math.round(p.level * 1000)} ms` : "Buffering";
  });
</script>

<header>
  <strong>radiokit</strong>

  <div class="tabs" role="tablist" aria-label="View" tabindex="-1" onkeydown={onTabKey}>
    {#each TABS as t (t.id)}
      <button
        role="tab"
        id="tab-{t.id}"
        aria-controls="view-{t.id}"
        aria-selected={radio.prefs.tab === t.id}
        tabindex={radio.prefs.tab === t.id ? 0 : -1}
        onclick={() => (radio.prefs.tab = t.id)}>{t.label}</button
      >
    {/each}
  </div>

  {#if radio.prefs.tab === "receiver"}
    <form onsubmit={submit}>
      <label for="freq" class="hidden">Frequency</label>
      <input
        id="freq"
        class="num"
        type="text"
        inputmode="decimal"
        autocomplete="off"
        spellcheck="false"
        bind:this={input}
        value={draft ?? current}
        oninput={(e) => {
          draft = e.currentTarget.value;
          invalid = false;
        }}
        onkeydown={(e) => {
          if (e.key === "Escape") {
            reset();
            e.currentTarget.blur();
          }
        }}
        onblur={() => {
          if (draft === current || draft === "") reset();
        }}
        disabled={!ready}
        aria-invalid={invalid}
        aria-describedby={invalid ? "freq-error" : undefined}
      />
      <span class="unit">MHz</span>
      {#if invalid}
        <span id="freq-error" class="below bad" role="alert">Try 100.1 or 7100k</span>
      {:else if draft !== null}
        <button type="submit" class="below">Tune</button>
      {/if}
    </form>

    <div class="group">
      <button aria-label="One step down" disabled={!ready} onclick={() => step(-1)}>−</button>
      <select
        aria-label="Tuning step"
        value={radio.step}
        disabled={!ready}
        onchange={(e) => (radio.chosenStep = Number(e.currentTarget.value))}
      >
        {#each STEPS as s (s)}
          <option value={s}>{s < 1000 ? `${s} Hz` : formatKHz(s)}</option>
        {/each}
      </select>
      <button aria-label="One step up" disabled={!ready} onclick={() => step(1)}>+</button>
    </div>

    <select
      aria-label="Mode"
      value={radio.receiver?.mode}
      disabled={!ready}
      onchange={(e) => radio.receive({ mode: e.currentTarget.value as Mode })}
    >
      {#each radio.hello?.modes ?? [] as m (m.name)}
        <option value={m.name}>{MODE_NAMES[m.name]}</option>
      {/each}
    </select>
  {/if}

  <div class="audio">
    {#if radio.audio === "off"}
      <button class="primary" disabled={!ready} onclick={() => radio.play()}>Play</button>
    {:else}
      <button onclick={() => radio.silence()}>Stop audio</button>
    {/if}
    <button aria-pressed={radio.muted} onclick={() => radio.toggleMute()}>
      {radio.muted ? "Unmute" : "Mute"}
    </button>
    <div class="volume">
      <input
        type="range"
        aria-label="Volume"
        min="0"
        max="1"
        step="0.01"
        value={radio.muted ? 0 : radio.prefs.volume}
        oninput={(e) => radio.setVolume(Number(e.currentTarget.value))}
      />
      <span class="num sound" data-testid="audio-status">{sound}</span>
    </div>
  </div>

  <div class="group end">
    {#if !radio.engine?.recording}
      <select
        aria-label="What to record"
        value={radio.locked === "playback" ? "audio" : radio.prefs.record}
        disabled={!ready || radio.locked === "playback"}
        onchange={(e) => (radio.prefs.record = e.currentTarget.value as RecordChoice)}
      >
        <option value="both">IQ + audio</option>
        <option value="iq">IQ</option>
        <option value="audio">Audio</option>
      </select>
    {/if}
    <button
      class={["record", { recording: radio.engine?.recording }]}
      disabled={!ready || !radio.engine?.running}
      onclick={() => radio.toggleRecording()}
    >
      <span class="symbol" aria-hidden="true"></span>
      {radio.engine?.recording ? "Stop recording" : "Record"}
    </button>
    <button onclick={onrecordings}>Recordings</button>
    {#if radio.prefs.tab === "receiver"}
      <button
        aria-pressed={radio.prefs.sstvOpen}
        title="Pictures from the space station"
        onclick={() => (radio.prefs.sstvOpen = !radio.prefs.sstvOpen)}>SSTV</button
      >
    {/if}
    <button aria-label="Shortcuts" title="Shortcuts" onclick={onhelp}>?</button>
  </div>
</header>

<style>
  header {
    flex: none;
    display: flex;
    /* A second row if a wide font or a small window needs it, rather than controls out of reach. */
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
    padding: 8px 12px;
    background: var(--panel);
    border-bottom: 1px solid var(--line);
    white-space: nowrap;
  }

  strong {
    font-size: 15px;
  }

  .tabs {
    display: flex;
    /* As many rows as the tabs need in a window narrower than all of them. */
    flex-wrap: wrap;
    align-self: stretch;
    margin: -8px 0;
  }

  .tabs button {
    height: auto;
    padding: 4px 9px;
    background: none;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    color: var(--muted);
  }

  .tabs button[aria-selected="true"] {
    border-bottom-color: var(--accent);
    color: var(--text);
    font-weight: 600;
  }

  .tabs button:focus-visible {
    outline-offset: -3px;
  }

  form,
  .group,
  .audio {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  form {
    position: relative;
  }

  /* For screen readers only: the number with its unit speaks for itself. */
  .hidden {
    position: absolute;
    clip-path: inset(50%);
    width: 1px;
    height: 1px;
    overflow: hidden;
  }

  /* Below the field, where it doesn't push the other controls out of the window. */
  .below {
    position: absolute;
    z-index: 2;
    top: calc(100% + 4px);
  }

  #freq-error {
    padding: 4px 8px;
    background: var(--bad-bg);
    border: 1px solid var(--bad);
    border-radius: 4px;
  }

  .unit,
  .sound {
    color: var(--muted);
  }

  #freq {
    width: 124px;
    font-size: 16px;
    text-align: right;
  }

  #freq[aria-invalid="true"] {
    border-color: var(--bad);
  }

  .volume {
    display: flex;
    flex-direction: column;
    width: 88px;
  }

  .volume input {
    width: 100%;
    height: 15px;
    margin: 0;
  }

  .sound {
    height: 13px;
    font-size: 11px;
    line-height: 13px;
  }

  .sound:empty {
    display: none;
  }

  button[aria-pressed="true"] {
    border-color: var(--accent);
    color: var(--accent);
  }

  .bad {
    color: var(--bad);
  }

  .end {
    flex-wrap: wrap;
    justify-content: flex-end;
    margin-left: auto;
  }

  .record {
    display: flex;
    align-items: center;
    gap: 7px;
    font-weight: 600;
  }

  .symbol {
    width: 10px;
    height: 10px;
    border-radius: 50%;
    background: var(--record);
  }

  .recording {
    background: var(--record);
    border-color: var(--record);
    color: #fff;
  }

  .recording .symbol {
    border-radius: 1px;
    background: #fff;
  }

  /* Everything has to fit into a window 1280 px wide, also while audio plays. */
  @media (max-width: 1400px) {
    header {
      gap: 8px;
      padding: 8px;
    }

    /* The page's title says it, too. */
    strong {
      display: none;
    }

    .tabs button {
      padding: 4px 5px;
    }

    .volume {
      width: 80px;
    }

    form,
    .group,
    .audio {
      gap: 4px;
    }

    #freq {
      width: 116px;
    }

    header button:not([role="tab"]),
    header select {
      padding: 0 6px;
    }

    .record {
      gap: 5px;
    }
  }
</style>
