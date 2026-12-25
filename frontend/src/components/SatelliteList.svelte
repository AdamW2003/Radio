<script lang="ts">
  /** Which satellites to show and receive, on which frequency, and which comes first. */
  import { formatBytes, formatFreqInput } from "../lib/format";
  import type { SatelliteState } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import { recordingBytes } from "../lib/satellites";

  interface Props {
    info: SatelliteState;
    /** Milliseconds. */
    now: number;
  }
  let { info, now }: Props = $props();

  const ELEVATIONS = [0, 10, 20, 30, 45, 60];
  const DAY_MS = 86_400_000;

  const ready = $derived(radio.link === "open");
  const list = $derived(info.satellites);
  const next = $derived(
    info.passes.filter((p) => p.plan?.status === "planned" && Date.parse(p.rise) < now + DAY_MS),
  );
  const bytes = $derived(next.reduce((sum, p) => sum + recordingBytes(p, info), 0));
  const free = $derived(radio.recordings?.free_bytes ?? null);
</script>

<ol>
  {#each list as s, i (s.id)}
    <li data-testid="satellite-{s.id}">
      <label class="check" title={s.notes}>
        <input
          type="checkbox"
          checked={s.shown}
          disabled={!ready}
          onchange={(e) => radio.setSatellite(s, { shown: e.currentTarget.checked })}
        />
        {s.name}
      </label>
      <select
        aria-label="Frequency of {s.name}"
        value={s.downlink}
        disabled={!ready || !s.shown}
        onchange={(e) => radio.setSatellite(s, { downlink: e.currentTarget.value })}
      >
        {#each s.downlinks as d (d.id)}
          <option value={d.id}>{formatFreqInput(d.freq)} MHz, {d.name}</option>
        {/each}
      </select>
      <span class="move">
        <button
          aria-label="Move {s.name} up"
          title="Receive it first if two pass at the same time"
          disabled={!ready || i === 0}
          onclick={() => radio.moveSatellite(s.id, -1)}>↑</button
        >
        <button
          aria-label="Move {s.name} down"
          disabled={!ready || i === list.length - 1}
          onclick={() => radio.moveSatellite(s.id, 1)}>↓</button
        >
      </span>
      <div class="auto">
        <label class="check">
          <input
            type="checkbox"
            aria-label="Record passes of {s.name}"
            checked={s.auto_record}
            disabled={!ready || (!s.shown && !s.auto_record)}
            onchange={(e) => radio.setSatellite(s, { auto_record: e.currentTarget.checked })}
          />
          Record its passes
        </label>
        {#if s.auto_record}
          <span>that get above</span>
          <select
            aria-label="Lowest pass of {s.name} to record"
            value={s.min_elevation}
            disabled={!ready}
            onchange={(e) => radio.setSatellite(s, { min_elevation: Number(e.currentTarget.value) })}
          >
            <!-- (Any number can be in the settings file.) -->
            {#each [...new Set([...ELEVATIONS, s.min_elevation])].sort((a, b) => a - b) as e (e)}
              <option value={e}>{e}°</option>
            {/each}
          </select>
        {/if}
      </div>
    </li>
  {/each}
</ol>
{#if list.some((s) => s.auto_record) || next.length}
  <p data-testid="plan-summary">
    Next 24 hours: <b>{next.length} {next.length === 1 ? "recording" : "recordings"}</b>, about
    {formatBytes(bytes)}{#if free !== null}&nbsp;of {formatBytes(free)} free{/if}. radiokit has to be running and
    the computer awake. It never deletes recordings by itself.
  </p>
{/if}
<p>
  If two pass at the same time, the one further up is received. A pass means that a satellite could be
  heard, not that it sends. The space station sends pictures only during events, and satellites change
  frequency or fall silent without notice.
</p>

<style>
  ol {
    display: flex;
    flex-direction: column;
    gap: 10px;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  li {
    display: grid;
    grid-template-columns: 124px minmax(0, 1fr) auto;
    align-items: center;
    gap: 5px 8px;
  }

  .move {
    display: flex;
    gap: 3px;
  }

  .move button {
    width: 28px;
    padding: 0;
  }

  .auto {
    display: flex;
    grid-column: 1 / -1;
    align-items: center;
    gap: 6px;
    min-height: 28px;
    padding-left: 21px;
    color: var(--muted);
  }

  b {
    color: var(--text);
  }
</style>
