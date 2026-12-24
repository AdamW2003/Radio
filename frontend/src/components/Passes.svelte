<script lang="ts">
  /** When the space station can be heard. Not when it sends pictures: that is announced. */
  import { onMount } from "svelte";
  import { compass, formatCountdown } from "../lib/format";
  import { radio } from "../lib/radio.svelte";
  import LocationForm from "./LocationForm.svelte";

  const ELEVATIONS = [0, 10, 20, 30, 45, 60];

  const info = $derived(radio.passes);
  const ready = $derived(radio.link === "open" && info !== null);
  const orbit = $derived(info?.orbit ?? null);

  let now = $state(Date.now());
  onMount(() => {
    const timer = setInterval(() => (now = Date.now()), 1000);
    return () => clearInterval(timer);
  });

  const passes = $derived((info?.passes ?? []).filter((p) => Date.parse(p.set) > now));
  const next = $derived(passes[0] ?? null);
  const inProgress = $derived(next !== null && Date.parse(next.rise) <= now);

  let editing = $state(false);

  const time = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" });
  const day = new Intl.DateTimeFormat(undefined, { weekday: "short" });
  const today = $derived(new Date(now).toDateString());
  const label = (iso: string) => {
    const d = new Date(iso);
    return (d.toDateString() === today ? "" : `${day.format(d)} `) + time.format(d);
  };
  const kHz = (hz: number) => `${hz > 0 ? "+" : ""}${(hz / 1000).toFixed(1)} kHz`;

  const age = $derived(orbit?.epoch ? (now - Date.parse(orbit.epoch)) / 1000 : 0);
  const STALE_S = 7 * 86400;
</script>

<section aria-labelledby="passes-title" data-testid="passes">
  <h2 id="passes-title">Space station passes</h2>
  {#if info && (editing || !info.location)}
    <LocationForm ondone={() => (editing = false)} />
  {:else if info}
    {#if info.notice}<p class="bad" role="alert">{info.notice}</p>{/if}
    {#if next}
      <p class="next" data-testid="next-pass">
        {#if inProgress}
          <b>Above the horizon</b> for {formatCountdown((Date.parse(next.set) - now) / 1000)}
        {:else}
          Next in <b>{formatCountdown((Date.parse(next.rise) - now) / 1000)}</b>
        {/if}
      </p>
      {#if info.position && inProgress}
        <p class="num" data-testid="position-now">
          {info.position.elevation.toFixed(0)}° up in the {compass(info.position.azimuth)},
          {info.position.range_km} km, Doppler {kHz(info.position.doppler_hz)}
        </p>
      {/if}
      <div class="scroll">
        <table>
          <thead>
            <tr><th>Rises</th><th>Max</th><th>Path</th><th>Doppler</th></tr>
          </thead>
          <tbody class="num">
            {#each passes as p (p.rise)}
              <tr class={{ low: info.auto_record && p.max_elevation < info.min_elevation }}>
                <td title="Sets at {time.format(new Date(p.set))}">{label(p.rise)}</td>
                <td>{p.max_elevation.toFixed(0)}°</td>
                <td>{compass(p.rise_azimuth)}–{compass(p.set_azimuth)}</td>
                <td>±{(p.max_doppler_hz / 1000).toFixed(1)} kHz</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    {:else if orbit?.updating}
      <p>Downloading the orbit…</p>
    {:else if orbit?.epoch}
      <p>No passes in the next three days at this location.</p>
    {/if}

    <label class="check">
      <input
        type="checkbox"
        checked={info.auto_record}
        disabled={!ready}
        onchange={(e) => radio.setAutoRecord(e.currentTarget.checked, info.min_elevation)}
      />
      Record passes automatically
    </label>
    {#if info.auto_record}
      <label>
        If above
        <select
          aria-label="Lowest pass to record"
          value={info.min_elevation}
          disabled={!ready}
          onchange={(e) => radio.setAutoRecord(true, Number(e.currentTarget.value))}
        >
          {#each ELEVATIONS as e (e)}<option value={e}>{e}°</option>{/each}
        </select>
      </label>
      <p data-testid="auto-note">
        {#if info.recording}
          <b>Recording this pass.</b>
        {/if}
        Records IQ (about 1.3 GB per pass) with the running radio or the dongle, then goes back to what
        you were receiving. radiokit has to be running and the computer awake. A recording holds
        pictures only if there was an event.
      </p>
    {/if}

    {#if orbit}
      {#if orbit.problem}<p class="bad" data-testid="orbit-problem">{orbit.problem}</p>{/if}
      <p data-testid="orbit-age" class={{ bad: age > STALE_S }}>
        {#if orbit.epoch}
          Orbit data is {formatCountdown(age)} old{age > STALE_S ? ": times may be off by minutes" : ""}.
        {:else if !orbit.updating}
          No orbit data yet.
        {/if}
        Source: <a href="https://celestrak.org" target="_blank" rel="noreferrer">CelesTrak</a>
      </p>
      <div class="buttons">
        <button
          disabled={!ready ||
            orbit.updating ||
            (orbit.next_update !== null && Date.parse(orbit.next_update) > now)}
          title="At most every two hours, as CelesTrak asks"
          onclick={() => radio.updateOrbit()}>Update orbit</button
        >
        <button onclick={() => (editing = true)}>Change location</button>
      </div>
    {/if}
  {/if}
</section>

<style>
  .buttons {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .next {
    color: var(--text);
  }

  .scroll {
    max-height: 132px;
    overflow-y: auto;
  }

  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 12px;
  }

  th {
    position: sticky;
    top: 0;
    background: var(--panel);
    color: var(--muted);
    font-weight: normal;
    text-align: left;
  }

  td {
    padding: 2px 0;
  }

  .low {
    opacity: 0.45;
  }

  .bad {
    color: var(--bad);
  }

  a {
    color: var(--accent);
  }
</style>
