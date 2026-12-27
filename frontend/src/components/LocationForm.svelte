<script lang="ts">
  /** Type in, change or forget where the antenna is. Used for satellites, aircraft, balloons and ships. */
  import { untrack } from "svelte";
  import { parseDegrees } from "../lib/format";
  import { radio } from "../lib/radio.svelte";

  let { ondone, optional = false }: { ondone: () => void; optional?: boolean } = $props();

  const ready = $derived(radio.link === "open" && radio.passes !== null);
  const stored = $derived(radio.passes?.location ?? null);

  const initial = untrack(() => radio.passes?.location ?? null);
  let latitude = $state(initial ? String(initial.latitude) : "");
  let longitude = $state(initial ? String(initial.longitude) : "");
  let altitude = $state(String(initial?.altitude_m ?? 0));
  let invalid = $state<string | null>(null);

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
      if (done) ondone();
    }
  }

  async function forget() {
    if (!(await radio.setLocation(null))) return;
    latitude = longitude = "";
    altitude = "0";
    ondone();
  }
</script>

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
    downloads the orbits of satellites from CelesTrak.
  </p>
  <div class="buttons">
    <button type="submit" disabled={!ready}>Save location</button>
    {#if stored || optional}<button type="button" onclick={ondone}>Cancel</button>{/if}
    {#if stored}
      <button type="button" disabled={!ready} onclick={forget}>Forget it</button>
    {/if}
  </div>
</form>

<style>
  form {
    display: flex;
    flex-direction: column;
    gap: 9px;
  }

  input {
    width: 100%;
    min-width: 0;
    text-align: right;
  }

  .buttons {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .bad {
    color: var(--bad);
  }
</style>
