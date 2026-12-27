<script lang="ts">
  /** The frame of the tabs with a map: a bar on top, the map, and a list with more below it. */
  import type { Snippet } from "svelte";
  import { radio } from "../lib/radio.svelte";
  import LocationForm from "./LocationForm.svelte";

  interface Props {
    /** What they are: "aircraft", "balloons", "ships", "satellites". */
    what: string;
    /** Why one may want to enter a location. */
    why: string;
    head: Snippet;
    map: Snippet;
    list: Snippet;
    /** Below the list and the location. */
    more?: Snippet;
  }
  let { what, why, head, map, list, more }: Props = $props();

  let editing = $state(false);
  const home = $derived(radio.passes?.location ?? null);
</script>

<div class={["head", what]}>{@render head()}</div>

<div class={["body", what]}>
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
          {#if !home}<span class="muted">{why}</span>{/if}
        </div>
      {/if}
    </section>
    {@render more?.()}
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

  @media (max-width: 600px) {
    .head {
      flex-wrap: wrap;
      gap: 6px 14px;
    }
  }

  /* There is more to say here. In a small window it takes a second row. */
  .head.balloons {
    flex-wrap: wrap;
    gap: 6px 14px;
  }

  .head :global(p) {
    margin: 0;
  }

  .muted {
    color: var(--muted);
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

  aside.aircraft {
    width: 500px;
  }

  /* There is much below the list. Rather scroll to that than have a list of four. */
  aside.satellites > :global(.scroll),
  aside.aircraft > :global(.scroll) {
    min-height: 246px;
  }

  /* There are never many of them. */
  aside.balloons > :global(.scroll) {
    min-height: 180px;
  }

  /* In a narrow window, the map is above the list rather than out of it. */
  @media (max-width: 760px) {
    .body {
      flex-direction: column;
      overflow-y: auto;
    }

    .body > :global(:first-child) {
      flex: none;
      height: 300px;
    }

    aside,
    aside.ships,
    aside.aircraft {
      width: auto;
      border-left: none;
      border-top: 1px solid var(--line);
      overflow-y: visible;
    }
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
