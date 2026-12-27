<script lang="ts">
  import { UNKNOWN } from "../lib/format";
  import { sensorHighlight } from "../lib/highlight.svelte";
  import type { Sensor } from "../lib/protocol";
  import {
    alarmsOf, directionOf, formatAge, formatBattery, identityOf, nameOf, orderSensors, readingsOf, TYPE_NAMES,
    warningsOf, type Sort, type SortBy,
  } from "../lib/sensors"; // prettier-ignore
  import TrackTable from "./TrackTable.svelte";

  interface Props {
    sensors: Sensor[];
    highlighted: string | null;
    psiPerBar: number;
  }
  let { sensors, highlighted, psiPerBar }: Props = $props();

  let sort = $state.raw<Sort>({ by: "type", reversed: false });

  let orderedBy: Sort | null = null;
  /** (Rows stay under the pointer, but not when another order is asked for.) */
  function order(previous: readonly string[], items: readonly Sensor[], hold: boolean): string[] {
    const same = sort === orderedBy;
    orderedBy = sort;
    return orderSensors(previous, items, sort, hold && same);
  }

  const sortBy = (by: SortBy) => (sort = { by, reversed: by === sort.by && !sort.reversed });
</script>

{#snippet sortable(by: SortBy, name: string, unit = "")}
  {const direction = $derived(sort.by === by ? directionOf(sort) : undefined)}
  <th scope="col" aria-sort={direction}>
    <button class="sort" title="Sort by this, or the other way round" onclick={() => sortBy(by)}
      >{name}<span aria-hidden="true">{direction ? (direction === "descending" ? "▼" : "▲") : ""}</span></button
    >
    {#if unit}<small>{unit}</small>{/if}
  </th>
{/snippet}

{#snippet head()}
  {@render sortable("name", "Name or model")}
  {@render sortable("type", "Type")}
  {@render sortable("id", "ID")}
  <th scope="col" class="plain">Latest readings</th>
  {@render sortable("battery", "Battery")}
  {@render sortable("signal", "Signal", "dBFS")}
  {@render sortable("times", "Heard", "times")}
  {@render sortable("heard", "Last heard", "ago")}
{/snippet}

{#snippet note(s: Sensor)}
  {#if s.mine}<span class="mine">mine</span>{/if}
  {#each [...warningsOf(s), ...alarmsOf(s)] as text (text)}<b class="warning">⚠ {text}</b>{/each}
{/snippet}

{#snippet cells(s: Sensor)}
  {const readings = $derived(readingsOf(s, psiPerBar))}
  <td class="left words">{TYPE_NAMES[s.type]}</td>
  <td class="left">
    {s.id ?? UNKNOWN}{#if s.channel !== null}{" "}<small>ch {s.channel}</small>{/if}
  </td>
  {#if s.seen_s === null}
    <td class="left none" colspan="5">Not heard since listening was started</td>
  {:else}
    <td class="left">{readings.text}{#if readings.more}{" "}<small>and {readings.more} more</small>{/if}</td>
    <td class={["words", { low: s.battery_low }]}>{formatBattery(s)}</td>
    <td>{s.signal_db === null ? UNKNOWN : s.signal_db.toFixed(0)}</td>
    <td>{s.transmissions}</td>
    <td>{formatAge(s.seen_s)}</td>
  {/if}
{/snippet}

<TrackTable
  label="Sensors"
  items={sensors}
  idOf={(s) => s.key}
  {order}
  highlight={sensorHighlight}
  {highlighted}
  attribute="data-sensor"
  name={nameOf}
  title={identityOf}
  {head}
  {note}
  {cells}
/>

<style>
  .sort {
    height: 20px;
    padding: 0 4px;
    margin: 0 -4px;
    border-color: transparent;
    background: none;
  }

  .sort span {
    display: inline-block;
    width: 12px;
    font-size: 9px;
  }

  .plain {
    line-height: 20px;
  }

  [aria-sort] .sort {
    color: var(--text);
  }

  /* (The table is aligned to the right otherwise, and more specifically so.) */
  th:nth-child(-n + 4),
  td.left.left {
    text-align: left;
  }

  .words {
    font-family: system-ui, sans-serif;
  }

  .mine {
    margin-left: 6px;
    padding: 0 5px;
    border: 1px solid var(--line);
    border-radius: 3px;
    color: var(--muted);
    font-family: system-ui, sans-serif;
    font-size: 11px;
    font-weight: normal;
  }

  .warning,
  .low {
    color: var(--bad);
  }

  .warning {
    margin-left: 8px;
    font-family: system-ui, sans-serif;
  }
</style>
