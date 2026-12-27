<script lang="ts">
  /** Everything about one sensor: what it sent, charts, and what the user has set for it. */
  import type { Sensor, SensorHistory } from "../lib/protocol";
  import { getJson, radio } from "../lib/radio.svelte";
  import {
    alarmsOf, detailsOf, formatAge, formatReading, nameOf, parsePressure, warningsOf,
  } from "../lib/sensors"; // prettier-ignore
  import DetailList from "./DetailList.svelte";
  import SensorChart from "./SensorChart.svelte";

  interface Props {
    sensor: Sensor;
    psiPerBar: number;
    onclose: () => void;
  }
  let { sensor, psiPerBar, onclose }: Props = $props();

  const ready = $derived(radio.link === "open");

  // Again whenever it has sent something.
  let history = $state.raw<SensorHistory[]>([]);
  const key = $derived(sensor.key);
  const received = $derived(sensor.transmissions);
  $effect(() => {
    if (!received) {
      history = [];
      return;
    }
    let wanted = true;
    getJson<SensorHistory[]>(`/api/sensors/${key}/history`).then(
      (h) => wanted && (history = h),
      () => wanted && (history = []), // it has just left the list
    );
    return () => (wanted = false);
  });
  const charts = $derived(history.filter((h) => h.points.length > 1));

  const readings = $derived(
    sensor.readings.map((r) => {
      // Weather stations send their readings in several messages.
      const old = r.seen_s - (sensor.seen_s ?? 0) > 5;
      return { name: r.name, label: r.label, value: formatReading(r, psiPerBar), age: old ? `${formatAge(r.seen_s)} ago` : "" };
    }),
  );
  const alarms = $derived([...warningsOf(sensor), ...alarmsOf(sensor)]);
  const others = $derived(Object.entries(sensor.others));

  let limit = $state<string | null>(null); // as typed; null = as stored
  const mistake = $derived(limit !== null && limit.trim() !== "" && parsePressure(limit) === null);
  const limitBar = $derived(limit === null ? sensor.min_pressure_bar : parsePressure(limit));

  async function setLimit() {
    if (limit === null || mistake) return;
    if (await radio.setSensor(sensor, { min_pressure_bar: parsePressure(limit) })) limit = null;
  }
</script>

<section aria-label="Details" data-testid="sensor-details">
  <div class="title">
    <h2 title={nameOf(sensor)}>{nameOf(sensor)}</h2>
    <button onclick={onclose}>Close</button>
  </div>

  {#if alarms.length}
    <p class="bad">⚠ {alarms.join(", ")}</p>
  {/if}

  {#if sensor.seen_s === null}
    <p>Not heard since listening was started.</p>
  {:else}
    <dl>
      {#each readings as r (r.name)}
        <div>
          <dt>{r.label}</dt>
          <dd class="num">{r.value}{#if r.age}<small>{r.age}</small>{/if}</dd>
        </div>
      {/each}
      {#each sensor.flags as f (f.label)}
        <div>
          <dt>{f.label}</dt>
          <dd class={{ bad: f.on && f.matters }}>{f.on ? "yes" : "no"}</dd>
        </div>
      {/each}
    </dl>
  {/if}

  {#if charts.length}
    <h3>Since listening was started</h3>
    {#each charts as h (h.name)}<SensorChart history={h} {psiPerBar} />{/each}
  {/if}

  <h3>Yours?</h3>
  <label>
    Name
    <input
      type="text"
      maxlength="40"
      autocomplete="off"
      value={sensor.name}
      disabled={!ready}
      onchange={(e) => void radio.setSensor(sensor, { name: e.currentTarget.value })}
    />
  </label>
  <label class="check">
    <input
      type="checkbox"
      checked={sensor.mine}
      disabled={!ready}
      onchange={(e) => void radio.setSensor(sensor, { mine: e.currentTarget.checked })}
    />
    This one is mine: keep it, first in the list
  </label>
  {#if sensor.mine}
    <label class="check">
      <input
        type="checkbox"
        checked={sensor.warn_battery}
        disabled={!ready}
        onchange={(e) => void radio.setSensor(sensor, { warn_battery: e.currentTarget.checked })}
      />
      Warn when its battery is low
    </label>
    {#if sensor.type === "tyre"}
      <label>
        Warn below
        <span class="field">
          <input
            class="num"
            type="text"
            inputmode="decimal"
            autocomplete="off"
            placeholder="never"
            aria-invalid={mistake}
            aria-describedby={mistake ? "limit-error" : undefined}
            value={limit ?? sensor.min_pressure_bar ?? ""}
            disabled={!ready}
            oninput={(e) => (limit = e.currentTarget.value)}
            onchange={() => void setLimit()}
          />
          bar{#if limitBar !== null}, {(limitBar * psiPerBar).toFixed(0)} psi{/if}
        </span>
      </label>
      {#if mistake}<p class="bad" id="limit-error" role="alert">Try a pressure like 2.1</p>{/if}
      <p>Only while you listen, and only if the sensor is heard. Don't rely on it for your safety.</p>
    {/if}
  {/if}

  <h3>The sensor</h3>
  <DetailList details={detailsOf(sensor)} rows />
  {#if others.length}
    <h3>Also sent</h3>
    <p>Shown as it came, because radiokit doesn't know what it means or in which unit it is.</p>
    <DetailList details={others.map(([name, value]) => [name, value])} rows />
  {/if}
</section>

<style>
  .title {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
  }

  h2,
  dd {
    overflow: hidden;
    text-overflow: ellipsis;
  }

  h2 {
    font-size: 15px;
    white-space: nowrap;
  }

  h3 {
    margin: 6px 0 0;
    font-size: 13px;
    font-weight: 600;
  }

  dl {
    display: grid;
    gap: 3px;
    margin: 0;
  }

  dl div {
    display: flex;
    gap: 8px;
  }

  dt {
    flex: none;
    width: 130px;
    color: var(--muted);
  }

  dd {
    margin: 0;
  }

  small {
    margin-left: 8px;
    color: var(--muted);
  }

  .bad {
    color: var(--bad);
  }

  input[type="text"] {
    color: var(--text);
  }

  .field {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .field input {
    width: 80px;
    text-align: right;
  }

  .field input[aria-invalid="true"] {
    border-color: var(--bad);
  }
</style>
