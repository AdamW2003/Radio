<script lang="ts">
  import { formatCount, formatFreqInput, parseFreq } from "../lib/format";
  import { radio } from "../lib/radio.svelte";

  let { onhelp }: { onhelp: () => void } = $props();

  let input: HTMLInputElement;
  let draft = $state<string | null>(null); // null = show the radio's frequency
  let invalid = $state(false);

  const current = $derived(
    radio.engine ? formatFreqInput(radio.engine.source.center_freq) : "",
  );

  export function focusFrequency() {
    input.focus();
    input.select();
  }

  async function submit(e: SubmitEvent) {
    e.preventDefault();
    if (draft === null) return;
    const hz = parseFreq(draft);
    invalid = hz === null;
    if (hz !== null && (await radio.tune(hz))) draft = null;
  }

  function reset() {
    draft = null;
    invalid = false;
  }

  const link = $derived(
    { connecting: "Connecting", open: "Connected", lost: "Reconnecting" }[radio.link],
  );
  const lagging = $derived((radio.stats?.behind_s ?? 0) > 0.5);
</script>

<header>
  <strong>radiokit</strong>

  <form onsubmit={submit}>
    <label for="center">Center</label>
    <input
      id="center"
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
      disabled={!radio.engine || radio.link !== "open"}
      aria-invalid={invalid}
      aria-describedby={invalid ? "center-error" : undefined}
    />
    <span class="unit">MHz</span>
    <button type="submit" disabled={draft === null}>Tune</button>
    {#if invalid}<span id="center-error" class="bad" role="alert">Try 100.1 or 7100k</span>{/if}
  </form>

  <dl class="num">
    <div class={{ bad: (radio.stats?.dropped_samples ?? 0) > 0 }}>
      <dt>Dropped samples</dt>
      <dd data-testid="dropped">{radio.stats ? formatCount(radio.stats.dropped_samples) : "–"}</dd>
    </div>
    <div>
      <dt>Rows/s</dt>
      <dd data-testid="rows">{radio.stats?.rows_per_s?.toFixed(0) ?? "–"}</dd>
    </div>
    {#if lagging}
      <div class="bad">
        <dt>Behind</dt>
        <dd>{radio.stats!.behind_s.toFixed(1)} s</dd>
      </div>
    {/if}
  </dl>

  <span class={["link", { lost: radio.link === "lost" }]} role="status">{link}</span>
  <button onclick={onhelp}>Shortcuts</button>
</header>

<style>
  header {
    grid-area: top;
    display: flex;
    align-items: center;
    gap: 16px;
    padding: 8px 12px;
    background: var(--panel);
    border-bottom: 1px solid var(--line);
  }

  strong {
    font-size: 15px;
  }

  form {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  label,
  .unit,
  dt {
    color: var(--muted);
  }

  #center {
    width: 128px;
    font-size: 16px;
    text-align: right;
  }

  #center[aria-invalid="true"] {
    border-color: var(--bad);
  }

  dl {
    display: flex;
    gap: 18px;
    margin: 0 0 0 auto;
  }

  dl div {
    display: flex;
    gap: 6px;
  }

  dt {
    font-family: system-ui, sans-serif;
  }

  dd {
    margin: 0;
    min-width: 2ch;
    text-align: right;
  }

  .bad,
  .bad dt,
  .lost {
    color: var(--bad);
  }

  .link:not(.lost) {
    color: var(--muted);
  }
</style>
