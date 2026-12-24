<script lang="ts">
  import { channelHighlight as highlight } from "../lib/highlight.svelte";
  import type { ScanChannel } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import {
    channelName, formatAgo, formatChannel, formatLevel, formatLooks, formatShare, orderChannels,
    type ScanSort,
  } from "../lib/scanner"; // prettier-ignore

  interface Props {
    channels: ScanChannel[];
    highlighted: number | null;
    live: boolean;
    /** When the results were right, in seconds since 1970. */
    time: number | null;
    disabled: boolean;
    onlisten: (freq: number) => void;
  }
  let { channels, highlighted, live, time, disabled, onlisten }: Props = $props();

  let sort = $state<ScanSort>("heard");

  /** Someone is pointing at a row, or has moved there with the keyboard. */
  let pointed = $state(false);
  // (A channel that leaves the list takes the focus with it.)
  const focused = $derived(channels.some((c) => String(c.freq) === highlight.focused));

  let order: number[] = []; // as last shown
  let sorted: ScanSort | null = null; // by what
  const rows = $derived.by(() => {
    // Asking for another order is a reason to move the rows; new results aren't.
    order = orderChannels(order, channels, sort, (pointed || focused) && sort === sorted);
    sorted = sort;
    const byFreq = new Map(channels.map((c) => [c.freq, c]));
    return order.map((freq) => byFreq.get(freq)!);
  });

  // Pointing at the graph may concern a row that is scrolled out of sight.
  let body = $state<HTMLElement>();
  $effect(() => {
    if (highlighted !== null && !pointed && !focused) {
      body?.querySelector(`[data-freq="${highlighted}"]`)?.scrollIntoView({ block: "nearest" });
    }
  });

  const clock = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });
  function lastHeard(c: ScanChannel): string {
    if (live) return formatAgo(c.last_s);
    return time === null ? "" : clock.format((time - c.last_s) * 1000);
  }

  function ignore(e: Event & { currentTarget: HTMLElement }, freq: number) {
    // From the keyboard, go on with the row that takes its place.
    if (document.activeElement === e.currentTarget) {
      const row = e.currentTarget.closest("tr")!;
      const next = row.nextElementSibling ?? row.previousElementSibling;
      next?.querySelector<HTMLElement>("button.ignore")?.focus();
    }
    radio.ignored.add(freq);
  }

  /** A click doesn't move the focus into a row: the rows would then stay in place for good. */
  const keepFocus = (e: Event) => e.preventDefault();
</script>

{#snippet sortable(by: ScanSort, label: string)}
  <th scope="col" aria-sort={sort !== by ? "none" : by === "heard" ? "descending" : "ascending"}>
    <button class="sort" onclick={() => (sort = by)}>
      {label}<span aria-hidden="true">{sort !== by ? "" : by === "heard" ? " ▼" : " ▲"}</span>
    </button>
  </th>
{/snippet}

<table aria-label="Frequencies in use">
  <thead>
    <tr>
      {@render sortable("freq", "Frequency")}
      <th scope="col">Level</th>
      <th scope="col">Strongest</th>
      {@render sortable("heard", "Heard")}
      <th scope="col">Last heard</th>
      <th scope="col">Now</th>
      <th scope="col"><span class="unseen">Actions</span></th>
    </tr>
  </thead>
  <tbody
    bind:this={body}
    onpointerenter={() => (pointed = true)}
    onpointerleave={() => (pointed = false)}
  >
    {#each rows as c (c.freq)}
      <!-- The button in the first cell does the same from the keyboard. -->
      <!-- svelte-ignore a11y_click_events_have_key_events -->
      <tr
        class={{ highlighted: c.freq === highlighted }}
        data-freq={c.freq}
        onpointerenter={() => highlight.enter(String(c.freq))}
        onpointerleave={() => highlight.leave(String(c.freq))}
        onfocusin={() => (highlight.focused = String(c.freq))}
        onfocusout={() => (highlight.focused = null)}
        onclick={() => highlight.toggle(String(c.freq))}
      >
        <th scope="row">
          <button
            class="num name"
            aria-pressed={highlight.pinned === String(c.freq)}
            title="Keep it highlighted"
            onpointerdown={keepFocus}
            onmousedown={keepFocus}>{formatChannel(c.freq)} MHz</button
          >
          {#if channelName(c.freq)}
            <small title="The name of an 8.33 kHz channel isn't its frequency">
              channel {channelName(c.freq)}
            </small>
          {/if}
        </th>
        <td class="num">{formatLevel(c.level_db)}</td>
        <td class="num">{formatLevel(c.peak_db)}</td>
        <td>
          <span class="num share">{formatShare(c)}</span>
          <span class="count">{formatLooks(c)}</span>
          {#if c.always}
            <span
              class="tag"
              title="Heard in nearly every look. Often a broadcast, a beacon or interference made by the dongle itself."
              >always on</span
            >
          {/if}
        </td>
        <td>{lastHeard(c)}</td>
        <td>{#if live && c.active}<span class="active"><span aria-hidden="true">●</span> Active now</span>{/if}</td>
        <td class="actions">
          <button
            aria-label="Listen to {formatChannel(c.freq)} MHz"
            {disabled}
            onpointerdown={keepFocus}
            onmousedown={keepFocus}
            onclick={(e) => {
              e.stopPropagation();
              onlisten(c.freq);
            }}>Listen</button
          >
          <button
            class="ignore"
            aria-label="Ignore {formatChannel(c.freq)} MHz"
            title="Hide it until this page is closed"
            onpointerdown={keepFocus}
            onmousedown={keepFocus}
            onclick={(e) => {
              e.stopPropagation();
              ignore(e, c.freq);
            }}>Ignore</button
          >
        </td>
      </tr>
    {/each}
  </tbody>
</table>

<style>
  table {
    width: 100%;
    border-collapse: collapse;
    white-space: nowrap;
  }

  thead th {
    position: sticky;
    z-index: 1;
    top: 0;
    padding: 6px 10px;
    background: var(--panel);
    color: var(--muted);
    font-weight: normal;
    text-align: left;
  }

  td,
  tbody th {
    padding: 0 10px;
    text-align: left;
  }

  tr > :first-child {
    padding-left: 12px;
  }

  tr > :last-child {
    padding-right: 12px;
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
    margin-left: -6px;
    padding: 0 5px;
    border-color: transparent;
    background: none;
  }

  .name[aria-pressed="true"] {
    border-color: var(--accent);
  }

  small {
    margin-left: 6px;
    font-size: 11px;
    color: var(--muted);
  }

  .share {
    display: inline-block;
    min-width: 5ch;
  }

  .count {
    color: var(--muted);
  }

  .tag {
    margin-left: 8px;
    padding: 1px 6px;
    border: 1px solid var(--line);
    border-radius: 3px;
    color: var(--muted);
  }

  .active {
    color: var(--accent);
  }

  .actions {
    width: 1%;
    text-align: right;
  }

  .actions button {
    height: 24px;
  }

  .unseen {
    position: absolute;
    clip-path: inset(50%);
    width: 1px;
    height: 1px;
    overflow: hidden;
  }

  /* The bar and the weight make it recognizable without the color. */
  .highlighted {
    background: var(--raised);
    box-shadow: inset 4px 0 var(--accent);
  }

  .highlighted .name {
    color: var(--accent);
    font-weight: 700;
  }
</style>
