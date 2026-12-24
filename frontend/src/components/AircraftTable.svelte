<script lang="ts">
  import {
    formatAltitude, formatClimb, formatDistance, formatSeen, formatSpeed, formatTrack, nameOf,
    orderRows, speedKind,
  } from "../lib/aircraft"; // prettier-ignore
  import { highlight } from "../lib/highlight.svelte";
  import type { Aircraft } from "../lib/protocol";

  let { aircraft, highlighted }: { aircraft: Aircraft[]; highlighted: string | null } = $props();

  /** Someone is pointing at a row, or has moved there with the keyboard. */
  let pointed = $state(false);
  // (An aircraft that leaves the list takes the focus with it.)
  const focused = $derived(aircraft.some((a) => a.icao === highlight.focused));

  let order: string[] = []; // as last shown
  const rows = $derived.by(() => {
    order = orderRows(order, aircraft, pointed || focused);
    const byIcao = new Map(aircraft.map((a) => [a.icao, a]));
    return order.map((icao) => byIcao.get(icao)!);
  });

  // Pointing at the map may concern a row that is scrolled out of sight.
  let body = $state<HTMLElement>();
  $effect(() => {
    if (highlighted && !pointed && !focused) {
      body?.querySelector(`[data-icao="${highlighted}"]`)?.scrollIntoView({ block: "nearest" });
    }
  });
</script>

<div class="scroll">
  <table aria-label="Aircraft">
    <thead>
      <tr>
        <th scope="col">Callsign</th>
        <th scope="col" title="Barometric altitude">Altitude<small>ft</small></th>
        <th scope="col">Speed<small>kt</small></th>
        <th scope="col">Track</th>
        <th scope="col">Climb<small>ft/min</small></th>
        <th scope="col">Distance<small>km</small></th>
        <th scope="col">Seen<small>ago</small></th>
      </tr>
    </thead>
    <tbody
      class="num"
      bind:this={body}
      onpointerenter={() => (pointed = true)}
      onpointerleave={() => (pointed = false)}
    >
      {#each rows as a (a.icao)}
        <!-- The button in the first cell does the same from the keyboard. -->
        <!-- svelte-ignore a11y_click_events_have_key_events -->
        <tr
          class={{ stale: a.stale, highlighted: a.icao === highlighted }}
          data-icao={a.icao}
          onpointerenter={() => highlight.enter(a.icao)}
          onpointerleave={() => highlight.leave(a.icao)}
          onfocusin={() => (highlight.focused = a.icao)}
          onfocusout={() => (highlight.focused = null)}
          onclick={() => highlight.toggle(a.icao)}
        >
          <th scope="row">
            <!-- A click doesn't move the focus here: the rows would then stay in place for good. -->
            <button
              aria-pressed={highlight.pinned === a.icao}
              title={a.callsign ? `Address ${a.icao}` : "The callsign isn't known yet"}
              onpointerdown={(e) => e.preventDefault()}
              onmousedown={(e) => e.preventDefault()}>{nameOf(a)}</button
            >
          </th>
          <td>{formatAltitude(a)}</td>
          <td title={speedKind(a)}>
            {formatSpeed(a)}{#if a.speed_kt !== null && a.speed_type !== "ground"}<small>air</small>{/if}
          </td>
          <td title={a.track_type === "heading" ? "Heading: where the nose points" : undefined}>
            {formatTrack(a.track_deg)}
          </td>
          <td>{formatClimb(a.vertical_rate_fpm)}</td>
          <td class={{ none: a.latitude === null }}>
            {a.latitude === null ? "no position" : formatDistance(a.distance_km)}
          </td>
          <td>{formatSeen(a.seen_s)}</td>
        </tr>
      {/each}
    </tbody>
  </table>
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
    font-size: 12px;
    white-space: nowrap;
  }

  thead th {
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

  small {
    font-size: 10px;
    color: var(--muted);
    margin-left: 3px;
  }

  thead small {
    display: block;
  }

  td {
    padding: 0 6px;
    text-align: right;
  }

  tr > :first-child {
    padding-left: 12px;
    text-align: left;
  }

  tr > :last-child {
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

  .none {
    color: var(--muted);
    font-family: system-ui, sans-serif;
    font-weight: normal;
  }
</style>
