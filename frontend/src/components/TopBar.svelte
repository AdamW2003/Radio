<script lang="ts">
  import { formatFreqInput, formatKHz, parseFreq } from "../lib/format";
  import type { Mode } from "../lib/protocol";
  import { radio, type RecordChoice } from "../lib/radio.svelte";
  import { stepFrom } from "../lib/view";

  let { onhelp, onrecordings }: { onhelp: () => void; onrecordings: () => void } = $props();

  const MODE_NAMES: Record<Mode, string> = {
    wbfm: "WBFM",
    nbfm: "NBFM",
    am: "AM",
    usb: "USB",
    lsb: "LSB",
  };
  const STEPS = [10, 100, 1e3, 5e3, 6.25e3, 25e3 / 3, 10e3, 12.5e3, 25e3, 50e3, 100e3, 200e3, 1e6];

  let input: HTMLInputElement;
  let draft = $state<string | null>(null); // null = show the radio's frequency
  let invalid = $state(false);

  const current = $derived(radio.receiver ? formatFreqInput(radio.receiver.freq) : "");
  const ready = $derived(radio.link === "open" && radio.receiver !== null);

  export function focusFrequency() {
    input.focus();
    input.select();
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

  const sound = $derived.by(() => {
    const p = radio.player;
    if (radio.audio !== "on" || !p) return "";
    if (!radio.engine?.running) return "Radio stopped";
    return p.playing ? `Buffer ${Math.round(p.level * 1000)} ms` : "Buffering";
  });
</script>

<header>
  <strong>radiokit</strong>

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
          input.blur();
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
      <span id="freq-error" class="bad" role="alert">Try 100.1 or 7100k</span>
    {:else if draft !== null}
      <button type="submit">Tune</button>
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

  <div class="audio">
    {#if radio.audio === "off"}
      <button class="primary" disabled={!ready} onclick={() => radio.play()}>Play</button>
    {:else}
      <button onclick={() => radio.silence()}>Stop audio</button>
    {/if}
    <button aria-pressed={radio.muted} onclick={() => radio.toggleMute()}>
      {radio.muted ? "Unmute" : "Mute"}
    </button>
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
    <button
      aria-pressed={radio.prefs.sstvOpen}
      title="Pictures from the space station"
      onclick={() => (radio.prefs.sstvOpen = !radio.prefs.sstvOpen)}>SSTV</button
    >
    <button aria-label="Shortcuts" title="Shortcuts" onclick={onhelp}>?</button>
  </div>
</header>

<style>
  header {
    grid-area: top;
    display: flex;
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
  #freq-error {
    position: absolute;
    z-index: 2;
    top: calc(100% + 4px);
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

  .audio input {
    width: 80px;
  }

  .sound {
    min-width: 12ch;
  }

  button[aria-pressed="true"] {
    border-color: var(--accent);
    color: var(--accent);
  }

  .bad {
    color: var(--bad);
  }

  .end {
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
</style>
