<script lang="ts">
  /** When the space station can be heard. Not when it sends pictures: that is announced. */
  import { onMount } from "svelte";
  import { compass, formatCountdown, parseDegrees } from "../lib/format";
  import { radio } from "../lib/radio.svelte";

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
  let latitude = $state("");
  let longitude = $state("");
  let altitude = $state("0");
  let invalid = $state<string | null>(null);

  function edit() {
    const l = info?.location;
    latitude = l ? String(l.latitude) : "";
    longitude = l ? String(l.longitude) : "";
    altitude = l ? String(l.altitude_m) : "0";
    invalid = null;
    editing = true;
  }

  async function save(e: SubmitEvent) {
    e.preventDefault();
    const lat = parseDegrees(latitude, 90);
    const lon = parseDegrees(longitude, 180);
    const alt = Number(altitude.trim().replace(",", ".") || "0");
    if (lat === null) invalid = "Latitude goes from -90 to 90 degrees, for example 51.5 or 51.5 N.";
    else if (lon === null) invalid = "Longitude goes from -180 to 180 degrees, for example -0.13 or 0.13 W.";
    else if (!(alt >= -500 && alt <= 9000)) invalid = "Altitude goes from -500 to 9000 meters.";
    else {
      invalid = null;
      const done = await radio.setLocation({ latitude: lat, longitude: lon, altitude_m: alt });
      if (done) editing = false;
    }
  }

  async function forget() {
    if (await radio.setLocation(null)) editing = false;
  }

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
    <form onsubmit={save}>
      <label>
        Latitude
        <input class="num" type="text" bind:value={latitude} placeholder="51.5" disabled={!ready} />
      </label>
      <label>
        Longitude
        <input class="num" type="text" bind:value={longitude} placeholder="-0.13" disabled={!ready} />
      </label>
      <label>
        Altitude (m)
        <input class="num" type="text" bind:value={altitude} disabled={!ready} />
      </label>
      {#if invalid}<p class="bad" role="alert">{invalid}</p>{/if}
      <p>
        Your location is stored only on the computer running radiokit and never sent anywhere. Saving it
        downloads the station's orbit from CelesTrak.
      </p>
      <div class="buttons">
        <button type="submit" disabled={!ready}>Save location</button>
        {#if info.location}
          <button type="button" onclick={() => (editing = false)}>Cancel</button>
          <button type="button" onclick={forget}>Forget it</button>
        {/if}
      </div>
    </form>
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
        <button onclick={edit}>Change location</button>
      </div>
    {/if}
  {/if}
</section>

<style>
  form {
    display: flex;
    flex-direction: column;
    gap: 9px;
  }

  form input {
    width: 100%;
    min-width: 0;
    text-align: right;
  }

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
