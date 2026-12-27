<script lang="ts">
  /** Weather balloons, from what their sondes send between 400 and 406 MHz: a map and a table. */
  import { onDestroy } from "svelte";
  import { BAND, doingOf, foundNothing, MIDDLE_MHZ, SHAPES } from "../lib/balloons";
  import { formatFreqInput, parseFreq } from "../lib/format";
  import { balloonHighlight } from "../lib/highlight.svelte";
  import { radio } from "../lib/radio.svelte";
  import BalloonDetails from "./BalloonDetails.svelte";
  import BalloonMap from "./BalloonMap.svelte";
  import BalloonSymbol from "./BalloonSymbol.svelte";
  import BalloonTable from "./BalloonTable.svelte";
  import TrackingTab from "./TrackingTab.svelte";

  let chart = $state<BalloonMap>();

  // Nothing is pointed at in a view that is gone. What was clicked stays.
  onDestroy(() => (balloonHighlight.hovered = balloonHighlight.focused = null));

  export const zoom = (factor: number) => chart?.zoom(factor);
  export const reset = () => chart?.reset();

  const info = $derived(radio.balloons);
  const balloons = $derived(info?.balloons ?? []);
  const live = $derived(radio.link === "open" && (info?.status === "live" || info?.status === "playback"));
  const home = $derived(radio.passes?.location ?? null);
  const highlighted = $derived(balloonHighlight.among(new Set(balloons.map((b) => b.serial))));
  const chosen = $derived(balloons.find((b) => b.serial === highlighted) ?? null);
  const nothing = $derived(info !== null && foundNothing(info.search, live));

  const count = $derived.by(() => {
    if (!balloons.length) return null;
    const heard = balloons.filter((b) => !b.stale).length;
    const silent = balloons.length - heard;
    const all = `${balloons.length} balloon${balloons.length === 1 ? "" : "s"}`;
    return silent ? `${all}, ${silent} not received any more` : all;
  });

  let typed = $state("");
  let wrong = $state(false);

  /** Search, or listen at the frequency that was typed in. */
  async function begin() {
    const freq = typed.trim() ? parseFreq(typed) : null;
    wrong = typed.trim() !== "" && (freq === null || freq < BAND[0] || freq > BAND[1]);
    if (!wrong) await radio.trackBalloons(freq);
  }
</script>

<TrackingTab
  what="balloons"
  {info}
  {count}
  mhz={MIDDLE_MHZ}
  band="between 400 and 406 MHz"
  doing={info && doingOf(info)}
  onstart={begin}
  startLabel="Start tracking balloons"
  againLabel={typed.trim() ? "Listen there" : "Search again"}
  silence="a while"
  hint="Put the antenna upright, outside or at a window."
>
  {#snippet options(ready, start)}
    <form
      onsubmit={(e) => {
        e.preventDefault();
        start();
      }}
    >
      <label for="sonde-freq">Only at</label>
      <input
        id="sonde-freq"
        class="num"
        type="text"
        inputmode="decimal"
        autocomplete="off"
        spellcheck="false"
        placeholder={info?.search.freq ? formatFreqInput(info.search.freq) : "any"}
        title="Leave this empty to search the whole band"
        disabled={!ready}
        aria-invalid={wrong}
        aria-describedby={wrong ? "sonde-freq-error" : undefined}
        bind:value={typed}
        oninput={() => (wrong = false)}
      />
      <span>MHz</span>
      {#if wrong}
        <span id="sonde-freq-error" class="wrong" role="alert">Balloons are between 400.15 and 406 MHz</span>
      {/if}
    </form>
  {/snippet}

  {#snippet map()}
    <BalloonMap bind:this={chart} {balloons} {home} {highlighted} {live} />
  {/snippet}

  {#snippet list()}
    {#if info?.problem}<section class="problem" role="alert">{info.problem}</section>{/if}
    {#if balloons.length}
      <BalloonTable {balloons} {highlighted} />
      <BalloonDetails {chosen} home={home !== null} />
    {:else}
      <section class="empty">
        <p>
          Weather balloons with a Vaisala RS41 appear here, often from more than 200 km away once they are high up.
          Which frequency they use isn't known beforehand, so the radio searches the band for them.
        </p>
        {#if nothing}
          <div data-testid="nothing-found">
            <h2>Nothing found yet?</h2>
            <p>
              Many weather stations launch only about twice a day, often shortly before 00 and 12 UTC. A flight takes
              about two hours. The radio goes on searching, so you can leave this running.
            </p>
            <p>
              Put the antenna upright, outside or at a window, with each leg about 17.7 cm long. Buildings in the
              way matter more than distance. Near a launch site, the first minutes can be hidden behind houses.
            </p>
            <p>Some countries use sondes of other types (Graw, Meteomodem), which can't be read here.</p>
          </div>
        {/if}
      </section>
    {/if}
  {/snippet}

  {#snippet more()}
    <details>
      <summary>What the map shows</summary>
      <ul>
        {#each SHAPES as [shape, meaning] (shape)}
          <li>
            <svg width="28" height="30" viewBox="-14 -13 28 30" aria-hidden="true"><BalloonSymbol {shape} /></svg>
            {meaning}
          </li>
        {/each}
      </ul>
      <p>
        <b>12.3 km ↑</b> under a name: its altitude, and that it rises. The line is the whole flight as far as it was
        received, in the color of the altitude there. A faded balloon isn't received any more, and is shown at its last
        position. It stays for about three hours.
      </p>
      <p>
        <b>The cross</b> is where it will probably land. Point at a balloon to see how sure that is: the dots are some of
        1000 simulated flights. Half of them end in the inner area, and 9 of 10 in the outer one. They use the winds that
        the balloon has measured on its way, and nothing from the internet. Before the burst this is only a rough guess,
        because nobody knows when that will be. Hills aren't taken into account.
      </p>
      <p>
        A sonde that has landed can often only be heard from close by. Don't climb, trespass or go near roads,
        rails or power lines for one.
      </p>
    </details>
  {/snippet}
</TrackingTab>

<style>
  form {
    position: relative;
    display: flex;
    align-items: center;
    gap: 6px;
    color: var(--muted);
  }

  input {
    width: 78px;
    text-align: right;
  }

  input[aria-invalid="true"] {
    border-color: var(--bad);
  }

  .wrong {
    position: absolute;
    z-index: 2;
    top: calc(100% + 4px);
    right: 0;
    padding: 4px 8px;
    background: var(--bad-bg);
    border: 1px solid var(--bad);
    border-radius: 4px;
    color: var(--bad);
  }

  .problem {
    background: var(--bad-bg);
    color: var(--bad);
  }

  h2 {
    margin-top: 12px;
  }

  [data-testid="nothing-found"] p {
    margin-bottom: 8px;
  }

  details {
    flex: none;
    padding: 8px 12px;
    border-top: 1px solid var(--line);
  }

  summary {
    cursor: pointer;
    font-weight: 600;
  }

  ul {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 2px 12px;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  li {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  li svg {
    flex: none;
  }

  li :global(.shape) {
    fill: var(--trace);
  }
</style>
