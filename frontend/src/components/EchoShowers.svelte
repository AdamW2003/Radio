<script lang="ts">
  /** The calendar of meteor showers, what it means for this place, and whether more is heard than usual. */
  import { activityOf, daysOf } from "../lib/history";
  import type { EchoHistory, ShowerCalendar } from "../lib/protocol";
  import { getJson, radio } from "../lib/radio.svelte";
  import { describeSky, describeStrength, describeWhen, formatDate, soon } from "../lib/showers";
  import EchoRhythm from "./EchoRhythm.svelte";
  import Origin from "./Origin.svelte";
  import RadiantSky from "./RadiantSky.svelte";

  /** `place`: changes with the stored location. */
  let { place }: { place: string } = $props();

  let calendar = $state.raw<ShowerCalendar | null>(null);
  let history = $state.raw<EchoHistory | null>(null);
  let problem = $state<string | null>(null);
  let everything = $state(false);
  let picked = $state<string | null>(null);

  const source = $derived(radio.engine?.live.kind === "simulated" ? "simulated" : "rtlsdr");
  $effect(() => {
    void place;
    const from = source;
    const load = () => {
      getJson<ShowerCalendar>("/api/echoes/showers").then(
        (c) => ((calendar = c), (problem = null)),
        () => (problem = "The calendar could not be loaded."),
      );
      getJson<EchoHistory>(`/api/echoes/history?source=${from}&days=32`).then(
        (h) => (history = h),
        () => (history = null),
      );
    };
    load();
    const timer = setInterval(load, 5 * 60_000);
    return () => clearInterval(timer);
  });

  const showers = $derived(calendar ? (everything ? calendar.showers : soon(calendar.showers, calendar.now)) : []);
  const shower = $derived(showers.find((s) => s.code === picked) ?? showers[0] ?? null);
  const days = $derived(history ? daysOf(history) : []);
  const activity = $derived(activityOf(days));
  /** Active showers whose meteors can be heard here at all. */
  const candidates = $derived(
    calendar?.showers.filter((s) => s.active && (!s.sky || s.sky.best)).map((s) => s.name) ?? [],
  );
</script>

<div class="showers">
  {#if problem}<p class="bad" role="alert">{problem}</p>{/if}
  <section data-testid="activity">
    <h3>
      {#if !activity}
        More than usual? Not known yet
      {:else if activity.above}
        <span aria-hidden="true">▲</span> More than usual
      {:else}
        Nothing unusual
      {/if}
      <Origin of="inferred" />
    </h3>
    {#if activity}
      <p>
        In the last 24 hours there were more probable meteors than in the same hours of {activity.fewer} of
        {activity.days} earlier days, {activity.ratio.toFixed(1)} times the median.
        {#if activity.above && candidates.length}
          Active showers could be a reason: {candidates.join(", ")}. So could interference, or changes to the receiver.
          Your echoes can't tell which.
        {:else if activity.above}
          No shower of the calendar explains it. Look for interference, and at what changed in the receiver.
        {/if}
      </p>
    {:else}
      <p class="muted">
        This takes a week of listening for at least six hours a day at about the same time, to one transmitter.
      </p>
    {/if}
    {#if source === "simulated" && days.length}<span class="tag">Simulated: none of this was received</span>{/if}
  </section>

  {#if calendar}
    <div class="columns">
      <section class="calendar">
        <h3>{everything ? "Showers of the year" : "Active and coming showers"} <Origin of="calculated" /></h3>
        <div class="table">
          <table aria-label="Showers">
            <thead>
              <tr>
                <th scope="col">Shower</th>
                <th scope="col">When</th>
                <th scope="col">Peak</th>
                <th scope="col" title="Meteors per hour that one would see under a perfect sky with the radiant overhead (ZHR). Not the number of radio echoes.">
                  Strength<small>ZHR</small>
                </th>
                <th scope="col">Speed<small>km/s</small></th>
              </tr>
            </thead>
            <tbody>
              {#each showers as s (s.code)}
                <tr class={{ active: s.active, picked: s === shower }} data-shower={s.code}>
                  <th scope="row">
                    <button aria-pressed={s === shower} onclick={() => (picked = s.code)}>{s.name}</button>
                  </th>
                  <td>{describeWhen(s, calendar.now)}</td>
                  <td>{formatDate(s.peak)}</td>
                  <td>{describeStrength(s)}</td>
                  <td>{s.speed_km_s.toFixed(0)}</td>
                </tr>
              {:else}
                <tr><td colspan="5" class="muted">None is active, and none begins in the next weeks.</td></tr>
              {/each}
            </tbody>
          </table>
        </div>
        <label><input type="checkbox" bind:checked={everything} /> Show the whole year</label>
      </section>

      {#if shower}
        <section class="one" data-testid="shower">
          <h3>{shower.name} <Origin of="calculated" /></h3>
          <p>
            {formatDate(shower.begin)} to {formatDate(shower.end)}, peak {formatDate(shower.peak)}.
            {#if shower.daytime}Its radiant is close to the Sun, so it is known from radio and hardly ever seen.{/if}
            {#if shower.variable}Usually there is nothing, and rarely a lot.{/if}
          </p>
          {#if shower.sky}
            <div class="sky">
              <RadiantSky {shower} now={calendar.now} />
              <div>
                <p>{describeSky(shower.sky)}</p>
                <p class="muted">
                  {shower.active ? "The next 24 hours" : "The day of the peak"}, by this computer's clock. The line is the
                  way of the radiant, the point its meteors seem to come from, thick during the best hours. Meteors
                  themselves can be anywhere. With the radiant overhead there can be a dip, as trails then rarely lie
                  the right way to reflect the transmitter.
                </p>
              </div>
            </div>
          {/if}
        </section>
      {/if}

      {#if calendar.rhythm}
        <EchoRhythm rhythm={calendar.rhythm} {days} />
      {:else}
        <section>
          <p class="muted">Store your location in Setup to see the best hours here.</p>
        </section>
      {/if}
    </div>
    <p class="muted sources">
      An extract from the IMO Meteor Shower Calendar 2027 and the IAU list of December 23, 2026. Dates and hours are
      calculated by radiokit.
      {#each calendar.credits as c (c.url)}
        <a href={c.url} target="_blank" rel="noreferrer">{c.text}</a>
      {/each}
    </p>
  {/if}
</div>

<style>
  .showers {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: 14px;
    min-height: 0;
    padding: 10px 12px;
    overflow-y: auto;
  }

  .columns {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(480px, 1fr));
    gap: 18px 28px;
  }

  .calendar {
    grid-row: span 2;
  }

  h3 {
    margin: 0 0 6px;
    font-size: 14px;
  }

  p {
    max-width: 90ch;
    margin: 0 0 6px;
  }

  .muted {
    color: var(--muted);
  }

  .bad {
    color: var(--bad);
  }

  .tag {
    padding: 1px 6px;
    border: 1px solid var(--line);
    border-radius: 3px;
    color: var(--muted);
  }

  .table {
    max-height: 560px;
    margin-bottom: 6px;
    overflow-y: auto;
  }

  table {
    width: 100%;
    border-collapse: collapse;
  }

  th,
  td {
    padding: 3px 8px 3px 0;
    border-bottom: 1px solid var(--line);
    font-weight: normal;
    text-align: left;
  }

  td {
    white-space: nowrap;
  }

  thead th {
    position: sticky;
    top: 0;
    background: var(--bg);
    color: var(--muted);
    font-size: 12px;
  }

  small {
    margin-left: 4px;
  }

  th button {
    padding: 2px 6px;
    border-color: transparent;
    background: none;
    text-align: left;
  }

  .active th button {
    font-weight: bold;
  }

  .picked {
    background: var(--raised);
  }

  .sky {
    display: flex;
    gap: 14px;
  }

  .sources {
    max-width: none;
    font-size: 12px;
  }

  a {
    margin-left: 6px;
    color: var(--accent);
  }
</style>
