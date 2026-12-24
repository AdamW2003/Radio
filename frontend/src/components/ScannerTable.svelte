<script lang="ts">
  import { tick } from "svelte";
  import { channelHighlight as highlight } from "../lib/highlight.svelte";
  import type { ScanBand, ScanChannel } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import {
    formatAgo, formatChannel, formatLevel, formatLooks, formatShare, orderChannels, type SortBy,
  } from "../lib/scanner"; // prettier-ignore

  interface Props {
    channels: ScanChannel[];
    band: ScanBand;
    highlighted: string | null;
    live: boolean;
    /** Time of the latest look. */
    now: number;
  }
  let { channels, band, highlighted, live, now }: Props = $props();

  let by = $state<SortBy>("heard");
  /** Someone is pointing at a row, or has moved there with the keyboard. */
  let pointed = $state(false);
  // (A channel that leaves the list takes the focus with it.)
  const focused = $derived(channels.some((c) => String(c.freq) === highlight.focused));

  let order: number[] = []; // as last shown
  let orderedBy: SortBy = "heard";
  const rows = $derived.by(() => {
    order = orderChannels(order, channels, by, (pointed || focused) && by === orderedBy);
    orderedBy = by;
    const byFreq = new Map(channels.map((c) => [c.freq, c]));
    return order.map((freq) => {
      return { c: byFreq.get(freq)!, id: String(freq), name: formatChannel(freq, band) };
    });
  });

  // Pointing at the graph may concern a row that is scrolled out of sight.
  let body = $state<HTMLElement>();
  $effect(() => {
    if (highlighted && !pointed && !focused) {
      body?.querySelector(`[data-freq="${highlighted}"]`)?.scrollIntoView({ block: "nearest" });
    }
  });

  const clock = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });
  const at = (time: number) => clock.format(time * 1000);

  /** Hide a channel. The keyboard focus moves on to the next one. */
  async function ignore(freq: number, moveOn: boolean) {
    const i = order.indexOf(freq);
    const next = order[i + 1] ?? order[i - 1];
    radio.ignore(freq);
    await tick();
    if (moveOn) body?.querySelector<HTMLElement>(`[data-freq="${next}"] .ignore`)?.focus();
  }

  // A click doesn't move the focus into a row: the rows would then stay in place for good.
  const keepFocus = (e: Event) => e.preventDefault();
</script>

{#snippet sortable(key: SortBy, name: string)}
  <th scope="col" aria-sort={by === key ? (key === "heard" ? "descending" : "ascending") : undefined}>
    <button class="sort" title="Sort by this" onclick={() => (by = key)}>
      {name}<span aria-hidden="true">{by === key ? (key === "heard" ? "▼" : "▲") : ""}</span>
    </button>
  </th>
{/snippet}

<div class="scroll">
  <table aria-label="Frequencies heard">
    <thead>
      <tr>
        {@render sortable("freq", "MHz")}
        <th scope="col">{live ? "Level now" : "Last level"} <small>dBFS</small></th>
        <th scope="col">Strongest <small>dBFS</small></th>
        {@render sortable("heard", "Heard")}
        <th scope="col">Last heard</th>
        <th scope="col" class="left">Activity</th>
        <th scope="col"><span class="hidden">Actions</span></th>
      </tr>
    </thead>
    <tbody
      bind:this={body}
      onpointerenter={() => (pointed = true)}
      onpointerleave={() => (pointed = false)}
    >
      {#each rows as { c, id, name } (id)}
        <!-- The button in the first cell does the same from the keyboard. -->
        <!-- svelte-ignore a11y_click_events_have_key_events -->
        <tr
          class={{ highlighted: id === highlighted }}
          data-freq={c.freq}
          onpointerenter={() => highlight.enter(id)}
          onpointerleave={() => highlight.leave(id)}
          onfocusin={() => (highlight.focused = id)}
          onfocusout={() => (highlight.focused = null)}
          onclick={() => highlight.toggle(id)}
        >
          <th scope="row" class="num">
            <button
              class="name"
              aria-pressed={highlight.pinned === id}
              onpointerdown={keepFocus}
              onmousedown={keepFocus}>{name}</button
            >
          </th>
          <td class="num">{formatLevel(c.level_db)}</td>
          <td class="num">{formatLevel(c.max_db)}</td>
          <td class="num" title="Heard in {formatLooks(c)} looks. First heard at {at(c.first_heard)}.">
            {formatShare(c)} <small>{formatLooks(c)} looks</small>
          </td>
          <td class="num" title={at(c.last_heard)}>
            {c.active ? "now" : live ? formatAgo(now - c.last_heard) : at(c.last_heard)}
          </td>
          <td class="left">
            {#if c.active}<b class="active">● active now</b>{/if}
            {#if c.always_on}<span class="tag">always on</span>{/if}
          </td>
          <td class="actions">
            <button
              aria-label="Listen to {name} MHz"
              title="Stops scanning and tunes to {name} MHz"
              disabled={radio.link !== "open"}
              onpointerdown={keepFocus}
              onmousedown={keepFocus}
              onclick={(e) => {
                e.stopPropagation();
                void radio.listenTo(c, band);
              }}>Listen</button
            >
            <button
              class="ignore"
              aria-label="Ignore {name} MHz"
              title="Hide it until the page is closed"
              onpointerdown={keepFocus}
              onmousedown={keepFocus}
              onclick={(e) => {
                e.stopPropagation();
                void ignore(c.freq, e.detail === 0);
              }}>Ignore</button
            >
          </td>
        </tr>
      {/each}
    </tbody>
  </table>
  {#if radio.scan?.dropped}
    <p>There were too many frequencies to keep. Those heard least are missing.</p>
  {/if}
</div>

<style>
  .scroll {
    flex: 1;
    min-height: 0;
    overflow: auto;
  }

  table {
    width: 100%;
    border-collapse: collapse;
    white-space: nowrap;
  }

  thead th {
    position: sticky;
    z-index: 1;
    top: 0;
    padding: 4px 10px;
    background: var(--panel);
    color: var(--muted);
    font-weight: normal;
  }

  th,
  td {
    padding: 0 10px;
    text-align: right;
  }

  .left {
    text-align: left;
  }

  tr > :first-child {
    padding-left: 12px;
    text-align: left;
  }

  tr > :last-child {
    width: 1%;
    padding-right: 12px;
  }

  small {
    color: var(--muted);
  }

  td small {
    display: inline-block;
    min-width: 15ch;
    font-size: 12px;
  }

  p {
    margin: 0;
    padding: 10px 12px;
    color: var(--muted);
  }

  tbody tr {
    height: 32px;
    border-top: 1px solid var(--line);
    cursor: pointer;
  }

  tbody th {
    font-weight: normal;
  }

  .sort,
  .name {
    height: 24px;
    padding: 0 4px;
    margin: 0 -4px;
    border-color: transparent;
    background: none;
  }

  .sort span {
    display: inline-block;
    width: 14px;
    font-size: 9px;
  }

  [aria-sort] .sort {
    color: var(--text);
  }

  .name {
    font-size: 14px;
  }

  .name[aria-pressed="true"] {
    border-color: var(--accent);
  }

  .actions button {
    height: 24px;
    font-weight: normal;
    color: var(--text);
  }

  .active {
    color: var(--accent);
  }

  .tag {
    padding: 1px 6px;
    border: 1px solid var(--line);
    border-radius: 3px;
    color: var(--muted);
    font-weight: normal;
  }

  /* The bar and the weight make it recognizable without the color. */
  .highlighted {
    background: var(--raised);
    box-shadow: inset 4px 0 var(--accent);
  }

  .highlighted th,
  .highlighted .name {
    color: var(--accent);
    font-weight: 700;
  }

  .hidden {
    position: absolute;
    clip-path: inset(50%);
    width: 1px;
    height: 1px;
    overflow: hidden;
  }
</style>
