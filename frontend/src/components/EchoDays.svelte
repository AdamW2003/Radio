<script lang="ts">
  /** Echoes per hour as a table: a row for each day, a column for each hour, darker for fewer. */
  import { describeHourOf, formatRate, rateOf, scaleFor, usualAt, type Day, type Hour } from "../lib/history";

  let { days, onpoint }: { days: Day[]; onpoint: (day: Day | null, hour?: Hour) => void } = $props();

  const HOURS = Array.from({ length: 24 }, (_, i) => i);
  /** What was listened to for less than this is marked. */
  const PART_S = 2700;
  const dates = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short" });

  const rows = $derived(
    days.toReversed().map((day) => ({ day, cells: day.hours.map((hour) => ({ hour, rate: rateOf(hour) })) })),
  );
  const top = $derived(scaleFor(days.flatMap((d) => d.hours.map(rateOf))));
  /** Percent of the brightest. The root shows differences among small numbers better. */
  const shade = (rate: number) => Math.round(100 * Math.sqrt(Math.min(1, rate / top)));
  const color = (percent: number) => `color-mix(in oklab, var(--trace) ${percent}%, var(--raised))`;
</script>

<figure>
  <figcaption>
    <b>Probable meteors per hour, by day and hour</b>
    <span class="scale" aria-hidden="true">
      0
      <i style:background="linear-gradient(to right, {[0, 25, 50, 75, 100].map((p) => color(p)).join(', ')})"></i>
      {top}
    </span>
    <span><i class="none" aria-hidden="true"></i>nobody listened</span>
    <span><u>12</u> less than 45 minutes were listened to</span>
  </figcaption>
  <table aria-label="Probable meteors per hour, by day and hour">
    <thead>
      <tr>
        <th scope="col">Day</th>
        {#each HOURS as h (h)}<th scope="col">{String(h).padStart(2, "0")}</th>{/each}
      </tr>
    </thead>
    <tbody>
      {#each rows as { day, cells } (day.id)}
        <tr data-day={day.id}>
          <th scope="row">{dates.format(day.start * 1000)}</th>
          {#each cells as { hour, rate }, h (h)}
            {#if !hour}
              <td class="outside"></td>
            {:else if rate === null}
              <td class="none" onpointerenter={() => onpoint(day, hour)} onpointerleave={() => onpoint(null)}>
                <span class="hidden">not listened</span>
              </td>
            {:else}
              <td
                class={{ part: hour.listened_s < PART_S, bright: shade(rate) > 45 }}
                style:background={color(shade(rate))}
                title={describeHourOf(hour, usualAt(days, day, h))}
                onpointerenter={() => onpoint(day, hour)}
                onpointerleave={() => onpoint(null)}
              >
                {formatRate(Math.round(rate))}
              </td>
            {/if}
          {/each}
        </tr>
      {/each}
    </tbody>
  </table>
</figure>

<style>
  figure {
    margin: 0;
  }

  figcaption {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px 18px;
    margin-bottom: 4px;
    color: var(--muted);
  }

  figcaption b {
    color: var(--text);
  }

  .scale {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .scale i {
    width: 90px;
    height: 10px;
    border-radius: 2px;
  }

  i.none {
    display: inline-block;
    width: 18px;
    height: 12px;
    margin-right: 6px;
    vertical-align: middle;
  }

  table {
    width: 100%;
    border-collapse: separate;
    border-spacing: 2px;
    table-layout: fixed;
    font-family: var(--mono);
    font-size: 11px;
  }

  th {
    font-weight: normal;
    color: var(--muted);
  }

  th:first-child {
    width: 92px;
    font-family: system-ui, sans-serif;
    text-align: left;
    white-space: nowrap;
  }

  td {
    height: 19px;
    padding: 0;
    border-radius: 2px;
    text-align: center;
  }

  td:hover {
    outline: 2px solid var(--accent);
  }

  .bright {
    color: #0b0f10;
  }

  .part {
    text-decoration: underline;
  }

  /* The stripes say that something is missing. They look like no number. */
  .none {
    background: repeating-linear-gradient(135deg, var(--line) 0 1.5px, transparent 1.5px 5px);
  }

  .outside:hover {
    outline: none;
  }

  .hidden {
    position: absolute;
    clip-path: inset(50%);
    width: 1px;
    height: 1px;
    overflow: hidden;
  }
</style>
