<script lang="ts">
  /** Ships nearby, from what they send on two channels near 162 MHz: a map and a table. */
  import { onDestroy } from "svelte";
  import { shipHighlight } from "../lib/highlight.svelte";
  import { radio } from "../lib/radio.svelte";
  import { awaitsName, detailsOf, nameOf, otherTypes, SHAPES } from "../lib/ships";
  import ShipMap from "./ShipMap.svelte";
  import ShipSymbol from "./ShipSymbol.svelte";
  import ShipTable from "./ShipTable.svelte";
  import TrackingTab from "./TrackingTab.svelte";

  let chart = $state<ShipMap>();

  // Nothing is pointed at in a view that is gone. What was clicked stays.
  onDestroy(() => (shipHighlight.hovered = shipHighlight.focused = null));

  export const zoom = (factor: number) => chart?.zoom(factor);
  export const reset = () => chart?.reset();

  const info = $derived(radio.ships);
  const ships = $derived(info?.ships ?? []);
  const live = $derived(radio.link === "open" && (info?.status === "live" || info?.status === "playback"));
  const home = $derived(radio.passes?.location ?? null);
  const highlighted = $derived(shipHighlight.among(new Set(ships.map((s) => s.mmsi))));
  const chosen = $derived(ships.find((s) => s.mmsi === highlighted) ?? null);
  const others = $derived(otherTypes(info?.types ?? {}));

  const count = $derived.by(() => {
    if (!ships.length) return null;
    const real = ships.filter((s) => s.kind === "ship").length;
    const rest = ships.length - real;
    const positions = ships.filter((s) => s.latitude !== null).length;
    const also = rest ? ` and ${rest} other${rest === 1 ? "" : "s"}` : "";
    return `${real} ship${real === 1 ? "" : "s"}${also}, ${positions} with a position`;
  });
</script>

<TrackingTab
  what="ships"
  {info}
  {count}
  frequency="162 MHz"
  startLabel="Start tracking ships"
  silence="a while"
  hint="Put the antenna upright, with each leg about 44 cm long, as high as possible and with a view of the water."
>
  {#snippet map()}
    <ShipMap bind:this={chart} {ships} {home} {highlighted} {live} />
  {/snippet}

  {#snippet list()}
    {#if ships.length}
      <ShipTable {ships} {highlighted} />
      <!-- Always there and always as high, so that pointing at a row doesn't move the rows. -->
      <section class="details" aria-label="Details" data-testid="details">
        {#if chosen}
          <h2>
            {nameOf(chosen)}
            {#if awaitsName(chosen)}<span class="muted">name not known yet</span>{/if}
          </h2>
          <dl>
            {#each detailsOf(chosen) as [name, value] (name)}
              <div>
                <dt>{name}</dt>
                <dd title={value}>{value}</dd>
              </div>
            {/each}
          </dl>
        {:else}
          <p class="muted">Point at a ship to see its callsign, destination, status and size.</p>
        {/if}
      </section>
    {:else}
      <section class="empty">
        <p>
          Ships that send AIS appear here, often from 20 to 40 km away if the antenna has a view of the
          water. Ships at anchor report only every 3 minutes, and names come every 6 minutes.
        </p>
      </section>
    {/if}
  {/snippet}

  {#snippet more()}
    <section aria-labelledby="care-title">
      <h2 id="care-title">Not for navigation</h2>
      <p>
        Nor for avoiding collisions. Many boats don't send AIS: a ship missing here doesn't mean the water
        is empty. What you see is what ships sent, which can be wrong or faked. The coastline is
        simplified, so ships in ports and rivers can appear on land.
      </p>
      {#if others}<p class="muted">Also received, but not shown: {others}.</p>{/if}
    </section>
    <details>
      <summary>What the symbols mean</summary>
      <ul>
        {#each SHAPES as [shape, meaning] (shape)}
          <li>
            <svg width="24" height="26" viewBox="-12 -13 24 26" aria-hidden="true"><ShipSymbol {shape} /></svg>
            {meaning}
          </li>
        {/each}
      </ul>
    </details>
  {/snippet}
</TrackingTab>

<style>
  .muted {
    color: var(--muted);
    font-weight: normal;
  }

  .details {
    height: 146px;
    padding-top: 8px;
    padding-bottom: 8px;
    overflow-y: auto;
  }

  h2 {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  dl {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 2px 16px;
    margin: 0;
    font-size: 12px;
  }

  dl div {
    display: flex;
    gap: 8px;
    min-width: 0;
  }

  dt {
    flex: none;
    width: 76px;
    color: var(--muted);
  }

  dd {
    margin: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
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

  li :global(.shape.hollow) {
    fill: none;
    stroke: var(--trace);
    stroke-width: 2;
  }
</style>
