<script lang="ts">
  /** Who is heard by packet radio, and what they send. Never as HTML: anybody can send anything. */
  import { formatDistance, formatFreqInput, UNKNOWN } from "../lib/format";
  import { satelliteHighlight } from "../lib/highlight.svelte";
  import { describePacket, describeStation } from "../lib/packets";
  import type { PacketState, PacketStation } from "../lib/protocol";
  import { formatShift } from "../lib/satellites";
  import PacketStatus from "./PacketStatus.svelte";
  import TrackTable from "./TrackTable.svelte";

  interface Props {
    info: PacketState;
    /** Id of a station. */
    highlighted: string | null;
  }
  let { info, highlighted }: Props = $props();

  const clock = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });
  const date = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
  const at = (time: string) => clock.format(new Date(time));

  type Row = PacketStation & { stale: boolean };
  const rows = $derived(info.stations.map((s): Row => ({ ...s, stale: false })));
</script>

{#snippet head()}
  <th scope="col">Station</th>
  <th scope="col">Distance <small>km</small></th>
  <th scope="col">Packets</th>
  <th scope="col">Last</th>
{/snippet}

{#snippet cells(s: Row)}
  <td title={describeStation(s)}>
    {s.latitude === null ? "no position" : s.distance_km === null ? UNKNOWN : formatDistance(s.distance_km)}
  </td>
  <td>{s.packets}</td>
  <td>{at(s.time)}</td>
{/snippet}

<div data-testid="packets">
  {#if info.from}
    <p role="status">
      {#if info.receiving !== null}
        Listening on {formatFreqInput(info.receiving)} MHz{info.count ? "." : ". Nothing heard yet."}
      {:else}
        From {info.from.recording ? "the recording of" : "the pass at"} {date.format(new Date(info.from.started))}.
      {/if}
      {#if info.from.simulated}<b>Simulated, not real.</b>{/if}
    </p>
  {/if}
  <PacketStatus />
  {#if info.count}
    <div class="stations">
      <TrackTable
        label="Stations heard"
        items={rows}
        idOf={(s) => s.id}
        order={(before, items, hold) => {
          const ids = items.map((s) => s.id);
          const kept = hold ? before.filter((id) => ids.includes(id)) : [];
          return [...kept, ...ids.filter((id) => !kept.includes(id))];
        }}
        highlight={satelliteHighlight}
        {highlighted}
        attribute="data-station"
        name={(s) => s.name}
        title={(s) => (s.latitude === null ? "It has sent no position" : "Show it on the map")}
        {head}
        {cells}
      />
    </div>
    <h3>Latest of {info.count} {info.count === 1 ? "packet" : "packets"}</h3>
    <!-- svelte-ignore a11y_no_noninteractive_tabindex (it scrolls) -->
    <ol tabindex="0" aria-label="Latest packets">
      {#each info.packets as p (p.id)}
        <li>
          <span class="head">
            <b>{p.source}</b>
            <span title="Relayed by the stations before *">{p.path && `via ${p.path}`}</span>
            <span class="time" title={p.offset_hz === null ? undefined : "How far the signal was from its frequency"}>
              {p.offset_hz === null ? "" : formatShift(p.offset_hz)}
              {at(p.time)}
            </span>
          </span>
          {describePacket(p)}
        </li>
      {/each}
    </ol>
    <p class="muted">Anybody can send anything under any name. Nothing here has been checked.</p>
  {/if}
</div>

<style>
  p {
    margin: 0 0 6px;
  }

  .muted {
    margin: 6px 0 0;
    color: var(--muted);
    font-size: 12px;
  }

  .stations {
    display: flex;
    flex-direction: column;
    max-height: 200px;
    margin: 0 -12px;
  }

  /* (Otherwise a table with few rows, or in little room, would lie over what follows.) */
  .stations > :global(.scroll) {
    flex: 0 1 auto;
    min-height: 0;
  }

  h3 {
    margin: 8px 0 4px;
    font-size: 12px;
    font-weight: 600;
  }

  ol {
    max-height: 190px;
    margin: 0;
    padding: 0;
    overflow-y: auto;
    list-style: none;
    font-size: 12px;
  }

  li {
    padding: 4px 0;
    border-top: 1px solid var(--line);
    overflow-wrap: anywhere;
  }

  .head {
    display: flex;
    gap: 8px;
    color: var(--muted);
  }

  .head b {
    color: var(--text);
  }

  .time {
    margin-left: auto;
    white-space: nowrap;
    font-family: var(--mono);
  }
</style>
