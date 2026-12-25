<script lang="ts">
  /** Upcoming passes of all satellites, by time. */
  import { compass } from "../lib/format";
  import { satelliteHighlight } from "../lib/highlight.svelte";
  import type { SatellitePass } from "../lib/protocol";
  import { describePlan, formatClock, formatWhen, hasRisen, HIGH_DEG } from "../lib/satellites";
  import TrackTable from "./TrackTable.svelte";

  interface Props {
    passes: SatellitePass[];
    nameOf: (pass: SatellitePass) => string;
    /** The same for the id of a pass. */
    nameOfPass: (id: string) => string;
    /** Id of a pass. */
    highlighted: string | null;
    now: number;
  }
  let { passes, nameOf, nameOfPass, highlighted, now }: Props = $props();

  type Row = SatellitePass & { stale: boolean };
  const rows = $derived(passes.map((p): Row => ({ ...p, stale: false })));
</script>

{#snippet head()}
  <th scope="col">Satellite</th>
  <th scope="col">Rises</th>
  <th scope="col">Sets</th>
  <th scope="col">Highest</th>
  <th scope="col" class="plan">Recording</th>
{/snippet}

{#snippet cells(p: Row)}
  <td>
    {#if hasRisen(p, now)}<b class="tag now">now</b>{:else}{formatWhen(p.rise, now)}{/if}
  </td>
  <td>{formatClock(p.set)}</td>
  <td class={{ high: p.max_elevation >= HIGH_DEG }}>
    {#if p.max_elevation >= HIGH_DEG}<span class="tag">high</span>{/if}
    {p.max_elevation.toFixed(0)}° {compass(p.culmination_azimuth).padEnd(2, "\u00a0")}
  </td>
  {#each [describePlan(p.plan, nameOfPass)] as plan}
    <td
      class={["plan", { will: p.plan?.status === "planned", on: p.plan?.status === "receiving" }]}
      title={plan?.sentence}>{plan?.word ?? ""}</td
    >
  {/each}
{/snippet}

<TrackTable
  label="Upcoming passes"
  items={rows}
  idOf={(p) => p.id}
  order={(_, items) => items.map((p) => p.id)}
  highlight={satelliteHighlight}
  {highlighted}
  attribute="data-pass"
  name={nameOf}
  title={() => "Show this pass in the sky view"}
  {head}
  {cells}
/>

<style>
  .high {
    color: var(--text);
    font-weight: 700;
  }

  td:not(.high) {
    color: var(--muted);
  }

  .plan {
    max-width: 150px;
    padding-right: 12px;
    overflow: hidden;
    text-overflow: ellipsis;
    font-family: system-ui, sans-serif;
  }

  td.plan.will {
    color: var(--text);
  }

  td.plan.on {
    color: var(--accent);
    font-weight: 700;
  }

  .tag {
    margin-right: 4px;
    padding: 0 4px;
    border: 1px solid var(--trace);
    border-radius: 3px;
    color: var(--trace);
    font-family: system-ui, sans-serif;
    font-size: 11px;
    font-weight: 600;
  }

  .now {
    margin-right: 0;
    border-color: var(--accent);
    color: var(--accent);
  }
</style>
