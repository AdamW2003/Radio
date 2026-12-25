<script lang="ts">
  /** Choosing what to listen to, and where to put and point the antenna. */
  import { dipoleLeg, formatLeg } from "../lib/antenna";
  import { byRegion, formatFreq, quietChannels } from "../lib/echoes";
  import { compass, formatDistance, formatFreqInput, parseFreq } from "../lib/format";
  import type { Transmitter, TransmitterKind, TransmitterList } from "../lib/protocol";
  import { radio, type EchoTarget } from "../lib/radio.svelte";
  import EchoClips from "./EchoClips.svelte";
  import EchoMap from "./EchoMap.svelte";
  import LocationForm from "./LocationForm.svelte";
  import Origin from "./Origin.svelte";

  interface Props {
    list: TransmitterList | null;
    problem: string | null;
    target: EchoTarget | null;
    chosen: Transmitter | null;
  }
  let { list, problem, target, chosen }: Props = $props();

  const located = $derived(radio.passes?.location != null);
  let editing = $state(false);

  const all = $derived(list?.transmitters ?? []);
  const groups = $derived<[string, Transmitter[]][]>(located ? [["", all]] : byRegion(all));

  // -- a frequency of one's own --
  const own = $derived(typeof target === "object" ? target : null);
  let typed = $state<string | null>(null);
  let kind = $state<TransmitterKind>("fm");
  let invalid = $state(false);
  const text = $derived(typed ?? (own ? formatFreqInput(own.freq) : ""));
  $effect.pre(() => {
    if (own) kind = own.kind;
  });

  function useOwn(e: SubmitEvent) {
    e.preventDefault();
    const freq = parseFreq(text);
    invalid = freq === null || freq < 24e6 || freq > 1766e6;
    if (invalid || freq === null) return;
    typed = null;
    radio.prefs.echoTarget = { freq, kind };
  }

  function useQuiet(freq: number) {
    typed = null;
    invalid = false;
    radio.prefs.echoTarget = { freq, kind: "fm" };
  }

  const quiet = $derived(quietChannels(radio.scan));
  const freq = $derived(chosen?.freq ?? own?.freq ?? null);
  /** A quarter of the wavelength, a little shortened, as for the listed ones. */
  const leg = $derived(chosen?.leg_m ?? (own ? dipoleLeg(own.freq) : null));
</script>

<div class="setup">
  <aside aria-label="Transmitter and antenna">
    <section aria-labelledby="transmitter-title">
      <h2 id="transmitter-title">Transmitter</h2>
      <p>
        You listen to a distant transmitter that the horizon hides. It is only heard while a meteor's trail
        reflects it.
        {#if located}
          The most suitable is first, by where you and the transmitters are. <Origin of="calculated" />
          How strong a transmitter is, and what surrounds you, isn't known: if one brings nothing, try the
          next.
        {:else}
          Choose one that isn't much more than 1500 km away. With your location, radiokit can sort them.
        {/if}
      </p>
      {#if problem}<p class="bad" role="alert">{problem}</p>{/if}
      {#if list?.problem}
        <p class="bad" role="alert">Your own transmitters can't be read. {list.problem}</p>
      {/if}
      <div role="radiogroup" aria-labelledby="transmitter-title">
        {#each groups as [region, transmitters] (region)}
          {#if region}<h3>{region}</h3>{/if}
          {#each transmitters as t (t.id)}
            <label class={["choice", { chosen: chosen?.id === t.id }]}>
              <input
                type="radio"
                name="transmitter"
                value={t.id}
                checked={chosen?.id === t.id}
                onchange={() => (radio.prefs.echoTarget = t.id)}
              />
              <span>
                <b>{t.name}</b> <span class="num">{formatFreq(t.freq)}</span>
                {#if t.own}<span class="tag">yours</span>{/if}
                {#if !t.on_air}<span class="tag">switched off</span>{/if}
                <small>{t.prospect?.sentence ?? t.coverage}</small>
              </span>
            </label>
          {/each}
        {/each}
      </div>
    </section>

    {#if chosen}
      <section aria-label="About {chosen.name}">
        <h2>{chosen.name}</h2>
        {#if chosen.notes}<p>{chosen.notes}</p>{/if}
        {#if chosen.coverage}<p>Usually received: {chosen.coverage}</p>{/if}
        {#if chosen.source}
          <p class="source">Source: {chosen.source}{chosen.checked ? `. Checked on ${chosen.checked}` : ""}</p>
        {/if}
      </section>
    {/if}

    <section aria-labelledby="antenna-title">
      <h2 id="antenna-title">Antenna <Origin of="calculated" /></h2>
      {#if leg !== null && freq !== null}
        <dl data-testid="antenna">
          <dt>Each leg of a dipole</dt>
          <dd><b>{formatLeg(leg)}</b> for {formatFreq(freq)}</dd>
          {#if chosen?.prospect}
            <dt>Broad side toward</dt>
            <dd>
              {#if chosen.prospect.face_deg === null}
                any direction: echoes come from all around
              {:else}
                <b>{compass(chosen.prospect.face_deg)}</b>, {chosen.prospect.face_deg}°
              {/if}
            </dd>
            {#if chosen.prospect.distance_km !== null}
              <dt>Transmitter</dt>
              <dd>
                {formatDistance(chosen.prospect.distance_km)} km away{chosen.prospect.bearing_deg === null
                  ? ""
                  : `, in the ${compass(chosen.prospect.bearing_deg)}`}
              </dd>
            {/if}
          {/if}
        </dl>
        <p>
          These are starting points: try others. Set the dipole up level and outdoors, with a free view, and
          away from computers and power supplies.
        </p>
      {:else}
        <p>Choose a transmitter first.</p>
      {/if}
    </section>

    <section aria-labelledby="location-title">
      <h2 id="location-title">Your location</h2>
      {#if editing || !located}
        <LocationForm ondone={() => (editing = false)} />
      {:else}
        <p>Stored on this computer only. It is used to sort the transmitters and to draw the map.</p>
        <div><button onclick={() => (editing = true)}>Change location</button></div>
      {/if}
    </section>

    <EchoClips />

    <section aria-labelledby="own-title">
      <h2 id="own-title">Another frequency</h2>
      <p>
        No suitable transmitter in the list? A strong <b>FM broadcast station</b> 500 to 1500 km away also
        works, on a frequency where you usually hear nothing. This is <b>less reliable</b>: echoes must be
        stronger to be found, aircraft can't be told from trails, and in some places no frequency is empty.
      </p>
      <ol>
        <li>
          Scan the FM band for a few minutes in the
          <button class="link" onclick={() => (radio.prefs.tab = "scanner")}>Scanner tab</button>.
        </li>
        <li>
          Choose a frequency on which nothing is heard.
          {#if quiet.length}
            The quietest in the last scan:
            <span class="quiet">
              {#each quiet as f (f)}
                <button onclick={() => useQuiet(f)}><span class="num">{(f / 1e6).toFixed(1)}</span></button>
              {/each}
            </span>
          {/if}
        </li>
        <li>Find out whether a strong station far away transmits there, for example in a list of stations.</li>
        <li>Listen before dawn. If nothing comes in an hour, try the next one.</li>
      </ol>
      <form onsubmit={useOwn}>
        <label>
          Frequency
          <span class="field">
            <input
              class="num"
              type="text"
              inputmode="decimal"
              autocomplete="off"
              spellcheck="false"
              value={text}
              aria-invalid={invalid}
              aria-describedby={invalid ? "own-error" : undefined}
              oninput={(e) => {
                typed = e.currentTarget.value;
                invalid = false;
              }}
            />
            MHz
          </span>
        </label>
        <label>
          It is
          <select bind:value={kind}>
            <option value="fm">an FM broadcast station</option>
            <option value="carrier">a steady carrier (beacon)</option>
          </select>
        </label>
        {#if invalid}
          <p class="bad" id="own-error" role="alert">Type a frequency from 24 to 1766 MHz, such as 89.3.</p>
        {/if}
        <div>
          <button type="submit" disabled={text === ""}>Use this frequency</button>
          {#if own}<b data-testid="own-chosen">✓ {formatFreq(own.freq)} is chosen</b>{/if}
        </div>
      </form>
      {#if list}
        <p>
          To keep transmitters of your own, with a position, write them to <code>{list.file}</code>. The
          documentation in <code>docs/meteors.md</code> shows how.
        </p>
      {/if}
    </section>
  </aside>
  <EchoMap transmitter={chosen} />
</div>

<style>
  .setup {
    display: flex;
    flex: 1;
    min-height: 0;
  }

  aside {
    flex: none;
    width: 400px;
    background: var(--panel);
    border-right: 1px solid var(--line);
    overflow-y: auto;
  }

  aside b {
    color: var(--text);
  }

  h3 {
    margin: 6px 0 2px;
    font-size: 12px;
    color: var(--muted);
  }

  .choice {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    padding: 6px 8px;
    border-left: 4px solid transparent;
    color: var(--text);
    cursor: pointer;
  }

  .choice input {
    margin-top: 3px;
  }

  .choice small {
    display: block;
    color: var(--muted);
    font-size: 12px;
  }

  .choice.chosen {
    border-left-color: var(--accent);
    background: var(--raised);
  }

  .tag {
    padding: 0 6px;
    border: 1px solid var(--line);
    border-radius: 3px;
    color: var(--muted);
    font-size: 11px;
  }

  .source,
  code {
    overflow-wrap: anywhere;
  }

  .source {
    font-size: 11px;
  }

  dl {
    display: grid;
    grid-template-columns: auto 1fr;
    gap: 3px 12px;
    margin: 0;
  }

  dt {
    color: var(--muted);
  }

  dd {
    margin: 0;
  }

  ol {
    display: flex;
    flex-direction: column;
    gap: 4px;
    margin: 0;
    padding-left: 18px;
    color: var(--muted);
  }

  .quiet {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 4px;
  }

  .link {
    height: auto;
    padding: 0;
    border: none;
    background: none;
    color: var(--accent);
    text-decoration: underline;
  }

  form {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .field {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .field input {
    width: 110px;
    color: var(--text);
    text-align: right;
  }

  .bad {
    color: var(--bad);
  }
</style>
