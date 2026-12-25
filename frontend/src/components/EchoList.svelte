<script lang="ts">
  /** What is heard: the spectrum, the list, and details of the echo that was clicked. */
  import { onDestroy } from "svelte";
  import { ECHO_TYPES, listEchoes } from "../lib/echoes";
  import { echoHighlight as highlight } from "../lib/highlight.svelte";
  import type { EchoType } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import EchoDetails from "./EchoDetails.svelte";
  import EchoTable from "./EchoTable.svelte";
  import EchoWaterfall from "./EchoWaterfall.svelte";
  import Origin from "./Origin.svelte";

  let { live }: { live: boolean } = $props();

  // Nothing is pointed at in a view that is gone. What was clicked stays.
  onDestroy(() => (highlight.hovered = highlight.focused = null));

  const all = $derived(radio.echoes?.echoes ?? []);
  const listed = $derived(listEchoes(all, !radio.prefs.onlyMeteors));
  const hidden = $derived(all.length - listed.length);
  const highlighted = $derived(highlight.among(new Set(all.map((e) => String(e.id)))));
  const chosen = $derived(all.find((e) => String(e.id) === highlight.pinned) ?? null);
</script>

<div class="body">
  <div class="results">
    <EchoWaterfall echoes={all} {highlighted} {live} />
    <div class="filter">
      <label>
        <input type="checkbox" bind:checked={radio.prefs.onlyMeteors} />
        Only probable meteors
      </label>
      {#if hidden}<span class="muted" data-testid="hidden-echoes">{hidden} others hidden</span>{/if}
    </div>
    {#if listed.length}
      <EchoTable echoes={listed} {highlighted} />
    {:else}
      <p class="empty">
        {#if hidden}
          No probable meteors yet. {hidden} other {hidden === 1 ? "signal is" : "signals are"} hidden.
        {:else if live}
          No echoes yet. Before dawn there are most, and in the evening fewest: an hour without any is normal
          then. If none come in the morning either, see <b>Setup</b> and the help (?).
        {:else}
          Echoes appear here while radiokit listens.
        {/if}
      </p>
    {/if}
  </div>
  <aside aria-label="About the echoes">
    {#if chosen}
      <EchoDetails echo={chosen} onclose={() => highlight.clear()} />
    {:else}
      <section aria-labelledby="types-title">
        <h2 id="types-title">What it probably was <Origin of="inferred" /></h2>
        <p>Click an echo for its reason and measurements.</p>
        <dl>
          {#each Object.entries(ECHO_TYPES) as [type, { name, sign, explained }] (type)}
            <dt><b class="num">{sign}</b> {name}</dt>
            <dd>{explained}{(["short", "long", "head"] as EchoType[]).includes(type as EchoType) ? "" : ", not counted"}</dd>
          {/each}
        </dl>
      </section>
      <section aria-labelledby="echo-limits-title">
        <h2 id="echo-limits-title">What this can tell</h2>
        <p>
          How many echoes there were, and what they probably were. One receiver <b>can't tell</b> where a
          meteor was, where it came from, how bright it was, or which shower it belongs to.
        </p>
      </section>
    {/if}
  </aside>
</div>

<style>
  .body {
    display: flex;
    flex: 1;
    min-height: 0;
  }

  .results {
    display: flex;
    flex: 1;
    flex-direction: column;
    min-width: 0;
  }

  .filter {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 6px 12px;
  }

  .filter label {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .muted {
    color: var(--muted);
  }

  .empty {
    margin: 0;
    padding: 10px 12px;
    color: var(--muted);
  }

  aside {
    flex: none;
    width: 340px;
    background: var(--panel);
    border-left: 1px solid var(--line);
    overflow-y: auto;
  }

  aside b {
    color: var(--text);
  }

  dl {
    display: grid;
    grid-template-columns: auto 1fr;
    gap: 3px 12px;
    margin: 0;
  }

  dd {
    margin: 0;
    color: var(--muted);
  }
</style>
