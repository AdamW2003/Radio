<script lang="ts">
  import { formatFreqInput, formatMHz, parseFreq } from "../lib/format";
  import type { SstvMode } from "../lib/protocol";
  import { pictureUrl, radio } from "../lib/radio.svelte";
  import Passes from "./Passes.svelte";
  import SearchStatus from "./SearchStatus.svelte";
  import SstvPicture from "./SstvPicture.svelte";

  let { ongallery }: { ongallery: () => void } = $props();

  const sstv = $derived(radio.sstv);
  const image = $derived(sstv?.image ?? null);
  const ready = $derived(radio.link === "open" && sstv !== null);
  const pictures = $derived(radio.gallery?.pictures ?? []);
  const last = $derived(pictures.find((p) => p.id === sstv?.last) ?? null);

  // Whether the whole signal (20 kHz wide) is in the band being received.
  const inBand = $derived.by(() => {
    const source = radio.engine?.source;
    if (!source || !sstv) return true;
    return Math.abs(sstv.freq + sstv.shift_hz - source.center_freq) + 10e3 <= source.sample_rate / 2;
  });

  const status = $derived.by(() => {
    if (!sstv?.on) return "Off";
    if (!radio.engine?.running) return "Waiting for the radio to start";
    if (radio.engine.scanning) return "Waiting: the radio is scanning a band";
    if (radio.engine.playback?.paused) return "Playback is paused";
    if (!inBand) return `${formatMHz(sstv.freq, 1000)} MHz is outside the received band`;
    if (!image) return "Waiting for a picture";
    const percent = Math.floor((100 * image.lines) / image.height);
    return `Receiving ${image.mode}${image.from_vis ? "" : ", joined late"}: ${percent}%`;
  });

  function changeFreq(e: Event & { currentTarget: HTMLInputElement }) {
    const hz = parseFreq(e.currentTarget.value);
    if (hz === null) e.currentTarget.value = formatFreqInput(sstv!.freq);
    else void radio.setSstv({ freq: hz });
  }

  /** Receive a band with the signal in it, but not in the middle, where dongles have a spike. */
  function goThere() {
    void radio.setCenter(sstv!.freq - Math.min(250e3, radio.engine!.source.sample_rate / 4));
  }

  const listenHere = () => radio.receive({ freq: sstv!.freq, mode: "nbfm", squelch_db: null });
</script>

<aside aria-labelledby="sstv-title" data-testid="sstv">
  <section>
    <h2 id="sstv-title">SSTV pictures</h2>
    <label class="check">
      <input
        type="checkbox"
        checked={sstv?.on ?? false}
        disabled={!ready}
        onchange={(e) => radio.setSstv({ on: e.currentTarget.checked })}
      />
      Decode pictures
    </label>
    <label>
      Frequency
      <span class="field">
        <input
          class="num"
          type="text"
          aria-label="SSTV frequency"
          value={sstv ? formatFreqInput(sstv.freq) : ""}
          disabled={!ready}
          onchange={changeFreq}
        />
        MHz
      </span>
    </label>
    <label>
      Mode
      <select
        aria-label="SSTV mode"
        value={sstv?.mode}
        disabled={!ready}
        onchange={(e) => radio.setSstv({ mode: e.currentTarget.value as SstvMode })}
      >
        {#each radio.hello?.sstv_modes ?? [] as m (m.name)}
          <option value={m.name}>{m.label}</option>
        {/each}
      </select>
    </label>
    {#if sstv?.on && !inBand && radio.engine?.running}
      <button disabled={radio.locked !== null} onclick={goThere}>Receive that band</button>
    {:else}
      <button disabled={!ready || !radio.engine?.running} onclick={listenHere}>Listen to it</button>
    {/if}
  </section>

  <section>
    <p role="status" data-testid="sstv-status">{status}</p>
    {#if sstv?.notice}<p class="notice">{sstv.notice}</p>{/if}
    {#if image}
      <SstvPicture />
    {:else if last}
      <button class="picture" aria-label="Show the last picture in the gallery" onclick={ongallery}>
        <img src={pictureUrl(last.id)} alt="Last picture, {last.mode}" />
      </button>
    {/if}
    {#if sstv?.job?.running}<SearchStatus onpictures={ongallery} />{/if}
    <button onclick={ongallery}>Gallery ({pictures.length})</button>
  </section>

  <section class="note">
    <p data-testid="iss-note">
      The space station sends pictures on 145.800 MHz only during occasional events. Most of the
      time there is nothing to receive. <a href="https://www.ariss.org" target="_blank" rel="noreferrer"
        >ARISS</a
      > announces the next event.
    </p>
  </section>
  <Passes />
</aside>

<style>
  aside {
    width: 300px;
    flex: none;
    background: var(--panel);
    border-left: 1px solid var(--line);
    overflow-y: auto;
  }

  .field {
    display: flex;
    gap: 6px;
    align-items: center;
  }

  .field input {
    width: 100%;
    min-width: 0;
    text-align: right;
  }

  .picture {
    height: auto;
    padding: 0;
    border: 0;
    background: none;
  }

  img {
    display: block;
    width: 100%;
  }

  .notice {
    color: var(--accent);
  }

  a {
    color: var(--accent);
  }
</style>
