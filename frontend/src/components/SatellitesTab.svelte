<script lang="ts">
  /** Where satellites are and when they pass. All of it is calculated, with or without a radio. */
  import { onDestroy, onMount } from "svelte";
  import { dipoleLeg, formatLeg } from "../lib/antenna";
  import { compass, formatCountdown, formatFreqInput } from "../lib/format";
  import { satelliteHighlight } from "../lib/highlight.svelte";
  import type { SatellitePass } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import {
    dopplerHz, downlinkOf, fixAt, formatClock, formatShift, formatWhen, hasRisen, highlightedPass,
    OLD_ORBIT_S, orbitAge, remaining,
  } from "../lib/satellites"; // prettier-ignore
  import DipoleLeg from "./DipoleLeg.svelte";
  import ImageControls from "./ImageControls.svelte";
  import LocationForm from "./LocationForm.svelte";
  import MapTab from "./MapTab.svelte";
  import MeteorStatus from "./MeteorStatus.svelte";
  import OrbitData from "./OrbitData.svelte";
  import PacketPanel from "./PacketPanel.svelte";
  import PassAction from "./PassAction.svelte";
  import PassTable from "./PassTable.svelte";
  import Reception from "./Reception.svelte";
  import SatelliteList from "./SatelliteList.svelte";
  import SatelliteMap, { type Placed } from "./SatelliteMap.svelte";
  import SkyView from "./SkyView.svelte";

  interface Props {
    /** Show the weather images of all passes, or of one. */
    onimages: (pass?: string) => void;
    onrecordings: () => void;
  }
  let { onimages, onrecordings }: Props = $props();

  let chart = $state<SatelliteMap>();
  export const zoom = (factor: number) => chart?.zoom(factor);
  export const reset = () => chart?.reset();

  // Nothing is pointed at in a view that is gone. What was clicked stays.
  onDestroy(() => (satelliteHighlight.hovered = satelliteHighlight.focused = null));

  let now = $state(Date.now());
  onMount(() => {
    // Often enough for an even movement on the map.
    const timer = setInterval(() => (now = Date.now()), 250);
    return () => clearInterval(timer);
  });
  /** For everything that is text. */
  const second = $derived(Math.floor(now / 1000) * 1000);

  const info = $derived(radio.satellites);
  const home = $derived(radio.passes?.location ?? null);
  const shown = $derived((info?.satellites ?? []).filter((s) => s.shown));
  const byId = $derived(new Map(shown.map((s) => [s.id, s])));
  const names = $derived(new Map((info?.satellites ?? []).map((s) => [s.id, s.name])));
  const nameOf = (p: SatellitePass) => names.get(p.satellite) ?? p.satellite;
  /** The satellite of a pass, by the id of the pass. */
  const nameOfPass = (id: string) => {
    const pass = info?.passes.find((p) => p.id === id);
    return pass ? nameOf(pass) : "another satellite";
  };

  /** The same array as long as nothing has changed, so that the table isn't worked out again every second. */
  let listed: SatellitePass[] = [];
  const passes = $derived.by(() => {
    const current = remaining(info?.passes ?? [], second);
    if (current.length !== listed.length || current.some((p, i) => p !== listed[i])) listed = current;
    return listed;
  });
  const next = $derived(passes[0] ?? null);
  const fixes = $derived(
    shown.flatMap((s): Placed[] => {
      const fix = s.track && fixAt(s.track, now / 1000);
      return fix ? [{ satellite: s, fix }] : [];
    }),
  );
  const fixOf = (p: SatellitePass) => fixes.find((f) => f.satellite.id === p.satellite)?.fix ?? null;

  const stations = $derived(radio.packets?.stations ?? []);
  const stationIds = $derived(new Set(stations.map((s) => s.id)));
  const present = $derived(new Set([...byId.keys(), ...passes.map((p) => p.id), ...stationIds]));
  const chosen = $derived(satelliteHighlight.among(present));
  /** Id of a station. */
  const station = $derived(chosen !== null && stationIds.has(chosen) ? chosen : null);
  const highlighted = $derived(highlightedPass(station ? null : chosen, passes));
  /** Packets are, or can be, received. */
  const packets = $derived(
    radio.packets && (radio.packets.from || shown.some((s) => downlinkOf(s).type === "packet"))
      ? radio.packets
      : null,
  );
  /** The one in the sky view: what is pointed at or was clicked, or else the next. */
  const selected = $derived(highlighted.pass ?? next);
  const selectedFix = $derived(selected && hasRisen(selected, now) ? fixOf(selected) : null);
  const selectedLink = $derived.by(() => {
    const satellite = selected && byId.get(selected.satellite);
    return satellite ? downlinkOf(satellite) : null;
  });

  /** What the antenna is needed for first: what is being received, or else the next pass. */
  const soonest = $derived(byId.get(info?.receiving?.satellite ?? next?.satellite ?? "") ?? shown[0] ?? null);

  const old = $derived(shown.filter((s) => s.epoch && orbitAge(s.epoch, second) > OLD_ORBIT_S));
  const seconds = (iso: string) => (Date.parse(iso) - second) / 1000;

  const MHz = (hz: number) => `${formatFreqInput(hz)} MHz`;
</script>

{#if info && radio.passes && !home}
  <aside class="ask" aria-label="Your location">
    <section>
      <h2>Where is your antenna?</h2>
      <p>
        When a satellite rises, how high it gets and in which direction to look depend on where you are, so
        radiokit needs to know. Without it, nothing is calculated and nothing is downloaded.
      </p>
      <LocationForm ondone={() => {}} />
    </section>
  </aside>
{:else if home}
  <MapTab what="satellites" why="">
    {#snippet head()}
      <p data-testid="next">
        {#if next && hasRisen(next, second)}
          <b class="on">{nameOf(next)} is above your horizon</b> for another
          {formatCountdown(seconds(next.set))}, highest {next.max_elevation.toFixed(0)}° in the
          {compass(next.culmination_azimuth)} at {formatClock(next.culmination)}.
        {:else if next}
          Next pass: <b>{nameOf(next)}</b> in <b class="on">{formatCountdown(seconds(next.rise))}</b>, highest
          {next.max_elevation.toFixed(0)}° in the {compass(next.culmination_azimuth)}.
        {:else if info?.orbit.updating}
          Downloading orbit data…
        {:else if !shown.length}
          Choose at least one satellite.
        {:else if shown.every((s) => !s.epoch)}
          There is no orbit data yet, so nothing can be calculated.
        {:else}
          No passes in the next three days.
        {/if}
      </p>
      {#if old.length}
        <p class="bad" role="alert" data-testid="old-orbit">
          Old orbit data ({old.map((s) => s.name).join(", ")}): times and positions may be far off.
        </p>
      {/if}
      {#if soonest}<DipoleLeg freq={downlinkOf(soonest).freq} of={soonest.name} />{/if}
      <span class="tag" title="From orbit data. It doesn't mean that anything is received.">
        {stations.some((s) => s.latitude !== null) ? "Satellites: calculated. ◇ Stations: received" : "Calculated, not received"}
      </span>
    {/snippet}

    {#snippet map()}
      <SatelliteMap
        bind:this={chart}
        placed={fixes}
        {stations}
        {home}
        highlighted={station ?? highlighted.satellite}
        {now}
      />
    {/snippet}

    {#snippet list()}
      {#if info?.receiving}
        <Reception
          receiving={info.receiving}
          {info}
          pass={info.passes.find((p) => p.id === info.receiving?.pass) ?? null}
          now={second}
        />
      {/if}
      {#if info?.notice}
        <section class="notice">
          <p class="bad" role="alert" data-testid="pass-notice">
            {names.get(info.notice.satellite)}: {info.notice.message}
          </p>
        </section>
      {/if}
      {#if passes.length}
        <PassTable
          {passes}
          {nameOf}
          {nameOfPass}
          highlighted={highlighted.pass?.id ?? null}
          now={second}
        />
      {:else}
        <section class="empty"><p>Passes appear here once there is orbit data.</p></section>
      {/if}
      {#if selected && info}
        <!-- Always there and always as high, so that pointing at a row doesn't move the rows. -->
        <section class="sky" aria-label="Sky view" data-testid="sky-view">
          <SkyView pass={selected} name={nameOf(selected)} fix={selectedFix} />
          <div>
            <h2>{nameOf(selected)}</h2>
            <dl>
              <dt>Rises</dt>
              <dd>{formatWhen(selected.rise, second)} in the {compass(selected.rise_azimuth)}</dd>
              <dt>Highest</dt>
              <dd>
                {formatClock(selected.culmination)}, {selected.max_elevation.toFixed(0)}° in the
                {compass(selected.culmination_azimuth)}
              </dd>
              <dt>Sets</dt>
              <dd>{formatClock(selected.set)} in the {compass(selected.set_azimuth)}</dd>
              {#if selectedLink}
                <dt>Antenna</dt>
                <dd>each leg {formatLeg(dipoleLeg(selectedLink.freq))}</dd>
              {/if}
            </dl>
            {#if selectedFix && selectedLink}
              <dl class="live" data-testid="now">
                <dt>Now</dt>
                <dd>{selectedFix.elevation.toFixed(0)}° up, {selectedFix.azimuth.toFixed(0)}°
                  {compass(selectedFix.azimuth)}</dd>
                <dt>Distance</dt>
                <dd>{selectedFix.range_km.toFixed(0)} km</dd>
                <dt>Doppler</dt>
                <dd>
                  {formatShift(dopplerHz(selectedFix, selectedLink.freq))}
                </dd>
                <dt>at</dt>
                <dd>{MHz(selectedLink.freq)}</dd>
              </dl>
            {:else}
              <p class="muted">○ rises, × sets. The edge is the horizon, the middle is overhead.</p>
            {/if}
          </div>
          <div class="action"><PassAction pass={selected} {info} nameOf={nameOfPass} /></div>
        </section>
      {/if}
      {#if packets}
        <section aria-labelledby="packets-title">
          <h2 id="packets-title">Packet radio</h2>
          {#if !packets.from}
            <p class="muted">
              Stations relayed by the space station appear here and on the map during its passes. If nothing is
              heard in a high pass, choose its other frequency below: sources disagree on which one is used.
            </p>
          {/if}
          <PacketPanel info={packets} highlighted={station} />
        </section>
      {/if}
      {#if radio.meteor && radio.weather}
        <section aria-labelledby="weather-title">
          <h2 id="weather-title">Weather images</h2>
          <ImageControls />
          {#if radio.meteor.job}<MeteorStatus {onimages} />{/if}
          <p class="buttons">
            <button onclick={() => onimages()}>Gallery ({radio.weather.passes.length})</button>
            <button onclick={onrecordings}>Make them from a recording…</button>
          </p>
        </section>
      {/if}
      <section aria-labelledby="satellites-title">
        <h2 id="satellites-title">Satellites</h2>
        {#if info}<SatelliteList {info} now={second} />{/if}
      </section>
      {#if info && shown.length}
        <section aria-labelledby="orbit-title">
          <h2 id="orbit-title">Orbit data</h2>
          <OrbitData orbits={shown} {...info.orbit} now={second} />
        </section>
      {/if}
    {/snippet}
  </MapTab>
{:else}
  <p class="wait">{radio.link === "open" ? "Connecting…" : "Not connected."}</p>
{/if}

<style>
  /* There is a lot below the list. It keeps its place, and everything scrolls. */
  :global(aside.satellites > .scroll) {
    min-height: 250px;
  }

  .on {
    color: var(--accent);
  }

  .bad {
    color: var(--bad);
  }

  .muted {
    color: var(--muted);
  }

  .tag {
    margin-left: auto;
    padding: 1px 6px;
    border: 1px solid var(--line);
    border-radius: 3px;
    color: var(--muted);
    white-space: nowrap;
  }

  .ask {
    align-self: center;
    width: 420px;
    max-width: 100%;
    margin-top: 40px;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 6px;
  }

  .wait {
    margin: 40px auto;
  }

  .notice {
    flex: none;
  }

  .buttons {
    display: flex;
    gap: 8px;
    margin: 6px 0 0;
  }

  .sky {
    display: grid;
    grid-template-columns: auto 1fr;
    grid-template-rows: 190px 36px;
    flex: none;
    gap: 6px 14px;
    padding-top: 8px;
    padding-bottom: 8px;
  }

  .action {
    grid-column: 1 / -1;
  }

  .sky h2 {
    margin: 4px 0 6px;
  }

  dl {
    display: grid;
    grid-template-columns: 62px 1fr;
    gap: 1px 6px;
    margin: 0 0 8px;
    font-size: 12px;
  }

  dt {
    color: var(--muted);
  }

  dd {
    margin: 0;
  }

  .live dd {
    color: var(--accent);
    font-family: var(--mono);
  }
</style>
