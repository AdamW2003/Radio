<script lang="ts" generics="T extends { stale: boolean }">
  /** The table of what is tracked. Rows stay in place while someone is pointing at one. */
  import type { Snippet } from "svelte";
  import type { Highlight } from "../lib/highlight.svelte";

  interface Props {
    label: string;
    items: T[];
    idOf: (item: T) => string;
    /** Ids in the order to show, given those shown last and whether they must stay in place. */
    order: (previous: readonly string[], items: readonly T[], hold: boolean) => string[];
    highlight: Highlight;
    highlighted: string | null;
    /** The attribute of a row with its id. */
    attribute: string;
    name: (item: T) => string;
    /** Tooltip of the name. */
    title: (item: T) => string;
    head: Snippet;
    /** What follows the name in its cell. */
    note?: Snippet<[T]>;
    cells: Snippet<[T]>;
  }
  let {
    label, items, idOf, order, highlight, highlighted, attribute, name, title, head, note, cells,
  }: Props = $props(); // prettier-ignore

  /** Someone is pointing at a row, or has moved there with the keyboard. */
  let pointed = $state(false);
  // (What leaves the list takes the focus with it.)
  const focused = $derived(items.some((item) => idOf(item) === highlight.focused));

  let shown: string[] = [];
  const rows = $derived.by(() => {
    shown = order(shown, items, pointed || focused);
    const byId = new Map(items.map((item) => [idOf(item), item]));
    return shown.map((id) => ({ id, item: byId.get(id)! }));
  });

  // Pointing at the map may concern a row that is scrolled out of sight.
  // (Not `scrollIntoView`: what surrounds the table would scroll too, away from the pointer.)
  let list = $state<HTMLElement>();
  let body = $state<HTMLElement>();
  $effect(() => {
    if (!highlighted || pointed || focused || !list || !body) return;
    const row = body.querySelector(`[${attribute}="${highlighted}"]`)?.getBoundingClientRect();
    if (!row) return;
    const { top } = list.getBoundingClientRect();
    const above = row.top - top - list.querySelector("thead")!.offsetHeight;
    const below = row.bottom - top - list.clientHeight;
    if (above < 0) list.scrollTop += above;
    else if (below > 0) list.scrollTop += below;
  });
</script>

<div class="scroll" bind:this={list}>
  <table aria-label={label}>
    <thead>
      <tr>{@render head()}</tr>
    </thead>
    <tbody
      class="num"
      bind:this={body}
      onpointerenter={() => (pointed = true)}
      onpointerleave={() => (pointed = false)}
    >
      {#each rows as { id, item } (id)}
        <!-- The button in the first cell does the same from the keyboard. -->
        <!-- svelte-ignore a11y_click_events_have_key_events -->
        <tr
          class={{ stale: item.stale, highlighted: id === highlighted }}
          {...{ [attribute]: id }}
          onpointerenter={() => highlight.enter(id)}
          onpointerleave={() => highlight.leave(id)}
          onfocusin={() => (highlight.focused = id)}
          onfocusout={() => (highlight.focused = null)}
          onclick={() => highlight.toggle(id)}
        >
          <th scope="row">
            <!-- A click doesn't move the focus here: the rows would then stay in place for good. -->
            <button
              aria-pressed={highlight.pinned === id}
              title={title(item)}
              onpointerdown={(e) => e.preventDefault()}
              onmousedown={(e) => e.preventDefault()}>{name(item)}</button
            >{@render note?.(item)}
          </th>
          {@render cells(item)}
        </tr>
      {/each}
    </tbody>
  </table>
</div>

<style>
  .scroll {
    flex: 1;
    /* The heading and a few rows. If the window is lower than that, everything scrolls. */
    min-height: 150px;
    overflow: auto;
  }

  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 12px;
    white-space: nowrap;
  }

  thead :global(th) {
    position: sticky;
    z-index: 1;
    top: 0;
    padding: 6px;
    background: var(--panel);
    color: var(--muted);
    font-weight: normal;
    text-align: right;
    vertical-align: top;
  }

  table :global(small) {
    font-size: 10px;
    color: var(--muted);
    margin-left: 3px;
  }

  thead :global(small) {
    display: block;
  }

  tbody :global(td) {
    padding: 0 6px;
    text-align: right;
  }

  tr > :global(:first-child) {
    padding-left: 12px;
    text-align: left;
  }

  tr > :global(:last-child) {
    padding-right: 12px;
  }

  tbody tr {
    height: 26px;
    border-top: 1px solid var(--line);
    cursor: pointer;
  }

  tbody th {
    font-weight: normal;
  }

  button {
    height: 22px;
    padding: 0 4px;
    margin-left: -4px;
    border-color: transparent;
    background: none;
  }

  button[aria-pressed="true"] {
    border-color: var(--accent);
  }

  .stale {
    color: var(--muted);
    opacity: 0.6;
  }

  /* The bar and the weight make it recognizable without the color. */
  .highlighted {
    background: var(--raised);
    color: var(--accent);
    font-weight: 700;
    box-shadow: inset 4px 0 var(--accent);
    opacity: 1;
  }

  .highlighted button {
    font-weight: 700;
  }

  tbody :global(.none) {
    color: var(--muted);
    font-family: system-ui, sans-serif;
    font-weight: normal;
  }
</style>
