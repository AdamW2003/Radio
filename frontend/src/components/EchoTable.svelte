<script lang="ts">
  import { ECHO_TYPES, formatClock, formatLength, formatShift } from "../lib/echoes";
  import { UNKNOWN } from "../lib/format";
  import { echoHighlight } from "../lib/highlight.svelte";
  import type { Echo } from "../lib/protocol";
  import TrackTable from "./TrackTable.svelte";

  let { echoes, highlighted }: { echoes: Echo[]; highlighted: string | null } = $props();

  const items = $derived(echoes.map((e) => ({ ...e, stale: false })));

  /** The latest first. Nothing moves while someone is pointing at a row. */
  function order(previous: readonly string[], items: readonly Echo[], hold: boolean): string[] {
    const ids = items.map((e) => String(e.id));
    if (!hold) return ids;
    const kept = previous.filter((id) => ids.includes(id));
    return kept.length ? kept : ids;
  }
</script>

{#snippet head()}
  <th scope="col">Time</th>
  <th scope="col">Length<small>s</small></th>
  <th scope="col" title="Over the noise in 25 Hz">Strength<small>dB</small></th>
  <th scope="col" title="From the transmitter's frequency">Shift<small>Hz</small></th>
  <th scope="col" title="How fast the frequency changed">Drift<small>Hz/s</small></th>
  <th scope="col" class="type">Probably<small>inferred</small></th>
{/snippet}

{#snippet cells(e: Echo)}
  <td>{formatLength(e.length_s)}</td>
  <td>{e.peak_db.toFixed(0)}</td>
  <td>{formatShift(e.shift_hz)}</td>
  <td>{e.drift_hz_s === null ? UNKNOWN : formatShift(e.drift_hz_s)}</td>
  <td class={["type", { other: !e.probable }]} title={e.reason}>
    <b aria-hidden="true">{ECHO_TYPES[e.type].sign}</b>
    {ECHO_TYPES[e.type].name}
  </td>
{/snippet}

<TrackTable
  label="Echoes"
  {items}
  idOf={(e) => String(e.id)}
  {order}
  highlight={echoHighlight}
  {highlighted}
  attribute="data-echo"
  name={(e) => formatClock(e.time)}
  title={(e) => new Date(e.time * 1000).toISOString().replace("T", " ").replace("Z", " UTC")}
  {head}
  {cells}
/>

<style>
  .type {
    width: 45%;
    font-family: system-ui, sans-serif;
    text-align: left;
  }

  .type b {
    display: inline-block;
    width: 18px;
    font-family: var(--mono);
    text-align: center;
  }

  .other {
    color: var(--muted);
  }
</style>
