<script lang="ts">
  /** Wireless sensors nearby, such as thermometers and those in tyres, decoded by rtl_433. */
  import { onDestroy } from "svelte";
  import { formatFreqInput, parseFreq } from "../lib/format";
  import { sensorHighlight } from "../lib/highlight.svelte";
  import { SOURCE_PROBLEMS } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import { describeListening, formatListened, isShown, TYPE_NAMES, TYPES, type Filter } from "../lib/sensors";
  import DipoleLeg from "./DipoleLeg.svelte";
  import SensorDetails from "./SensorDetails.svelte";
  import SensorTable from "./SensorTable.svelte";

  /** The limits of the dongle, less what the radio is tuned to the side. */
  const LOWEST_HZ = 24e6;
  const HIGHEST_HZ = 1765.75e6;

  let busy = $state(false);

  // Nothing is pointed at in a view that is gone. What was clicked stays.
  onDestroy(() => (sensorHighlight.hovered = sensorHighlight.focused = null));

  const info = $derived(radio.sensors);
  const engine = $derived(radio.engine);
  const options = $derived(radio.hello?.sensors ?? null);
  const psiPerBar = $derived(options?.psi_per_bar ?? NaN);
  const connected = $derived(radio.link === "open");
  const ready = $derived(connected && info !== null && engine !== null && options !== null && !busy);
  const status = $derived(info?.status ?? "stopped");
  const live = $derived(connected && (status === "live" || status === "playback"));
  const started = $derived(info?.started_here ?? false);
  const missing = $derived(info !== null && !info.installed);

  // -- where to listen --
  const prefs = radio.prefs;
  const custom = $derived(prefs.sensorBand === "custom");
  const preset = $derived(
    custom ? null : (options?.bands.find((b) => b.id === prefs.sensorBand) ?? options?.bands[0] ?? null),
  );
  let typed = $state<string | null>(null); // null = as stored
  const own = $derived(typed === null ? prefs.sensorFreq : parseFreq(typed));
  const mistake = $derived(custom && (own === null || own < LOWEST_HZ || own > HIGHEST_HZ));
  const freq = $derived(custom ? (mistake ? null : own) : (preset?.freq ?? null));
  /** The radio is where the user has chosen. */
  const same = $derived(info !== null && freq === info.band.freq);

  // Follow what is received, perhaps started from another window.
  const running = $derived(started && info ? `${info.band.id} ${info.band.freq}` : null);
  $effect(() => {
    if (!running) return;
    const [id, hz] = running.split(" ");
    prefs.sensorBand = id!;
    if (id === "custom") {
      prefs.sensorFreq = Number(hz);
      typed = null;
    }
  });

  async function run(command: () => Promise<unknown>) {
    busy = true;
    await command();
    busy = false;
  }

  function start() {
    if (freq === null) return;
    if (custom) {
      prefs.sensorFreq = freq;
      typed = null;
    }
    void run(() => radio.listenForSensors(custom ? freq : preset!.id));
  }

  // -- the list --
  let filter = $state<Filter>({ show: "all", text: "" });
  const sensors = $derived(info?.sensors ?? []);
  const shown = $derived(sensors.filter((s) => isShown(s, filter)));
  const count = (show: Filter["show"]) => sensors.filter((s) => isShown(s, { show, text: "" })).length;
  // By a click only: the details have fields, and would change on the way to them.
  const chosen = $derived(sensors.find((s) => s.key === sensorHighlight.pinned) ?? null);

  // -- status --
  const clock = new Intl.DateTimeFormat(undefined, { timeStyle: "medium" });
  /** The one status: a word for it, and what else there is to say. */
  const summary = $derived.by((): { word: string; text: string } => {
    if (!connected) return { word: "Not connected", text: "" };
    if (!info || !engine) return { word: "Connecting", text: "" };
    switch (status) {
      case "live":
        return { word: `Listening on ${info.band.name}`, text: describeListening(info) };
      case "playback":
        return { word: "Playing a recording", text: `${info.band.name}. ${describeListening(info)}` };
      case "paused":
        return {
          word: "Paused",
          text: "The radio is recording a space station pass. Listening goes on afterwards.",
        };
      default:
        return { word: engine.error ? (SOURCE_PROBLEMS[engine.error.code] ?? "The radio stopped") : "Stopped", text: "" };
    }
  });
</script>

<div class="head">
  <p data-testid="sensor-status">
    <b role="status" class={{ on: live }}>{summary.word}</b>
    {summary.text}
    {#if !live && info?.time && sensors.some((s) => s.seen_s !== null)}
      Not live: this is what was received until {clock.format(info.time * 1000)}.
    {/if}
    {#if (sensors.length ? info?.source : engine?.source.kind) === "simulated"}
      <span class="tag">Simulated radio</span>
    {/if}
  </p>
  {#if live && radio.clipping}
    <p class="bad" role="alert">Signal is clipping: lower the gain (Receiver tab)</p>
  {/if}
  <DipoleLeg {freq} />
  <div class="action">
    {#if status !== "playback"}
      <span class="muted" id="sensor-note">
        {#if status === "live" && !started && same}
          Tuned to this band in the Receiver tab.
        {:else if !started}
          Retunes the radio{radio.endedBy("sensors")}.
        {/if}
      </span>
      <label>
        Band
        <select
          value={custom ? "custom" : (preset?.id ?? "")}
          disabled={!options}
          onchange={(e) => (prefs.sensorBand = e.currentTarget.value)}
        >
          {#each options?.bands ?? [] as b (b.id)}<option value={b.id}>{b.name}</option>{/each}
          <option value="custom">Other frequency</option>
        </select>
      </label>
      {#if custom}
        <label>
          <input
            class="num"
            type="text"
            inputmode="decimal"
            autocomplete="off"
            spellcheck="false"
            aria-label="Frequency for sensors"
            aria-invalid={mistake}
            title="From 24 to 1765 MHz"
            value={typed ?? formatFreqInput(prefs.sensorFreq)}
            oninput={(e) => (typed = e.currentTarget.value)}
            onkeydown={(e) => e.key === "Enter" && ready && !missing && status !== "paused" && start()}
          />
          MHz
        </label>
      {/if}
      {#if !started || !same || info?.gave_up}
        <button
          class="primary"
          disabled={!ready || missing || mistake || status === "paused"}
          aria-describedby="sensor-note"
          onclick={start}
        >
          {!started ? "Start listening" : same ? "Try again" : "Listen to this band"}
        </button>
      {/if}
    {/if}
    {#if started}
      <button disabled={!connected || busy} onclick={() => run(() => radio.setTracking("sensors", false))}>
        Stop listening
      </button>
    {/if}
  </div>
</div>

<div class="body">
  <div class="results">
    {#if missing}
      <div class="missing" role="status" data-testid="rtl433-missing">
        <h2>This needs rtl_433</h2>
        <p>
          Sensors are decoded by <b>rtl_433</b>, a free program that knows hundreds of models and isn't installed on
          radiokit's computer. On Debian and Ubuntu, this installs it:
        </p>
        <p><code>sudo apt install rtl-433</code></p>
        <p>
          For other systems, see
          <a href="https://github.com/merbanan/rtl_433" target="_blank" rel="noreferrer">its page</a>. Afterwards you
          can start here at once. All the other tabs work without it.
        </p>
      </div>
    {:else if live && info?.problem}
      <p class="problem bad" role="alert">{info.problem}{info.gave_up ? "" : " Trying again shortly."}</p>
    {/if}

    {#if sensors.length}
      <div class="filter" role="group" aria-label="Filter">
        <select aria-label="Show" bind:value={filter.show}>
          <option value="all">All types ({sensors.length})</option>
          <option value="mine">Mine ({count("mine")})</option>
          {#each TYPES as type (type)}<option value={type}>{TYPE_NAMES[type]} ({count(type)})</option>{/each}
        </select>
        <input
          type="text"
          aria-label="Find"
          placeholder="Find a name, model or ID"
          autocomplete="off"
          spellcheck="false"
          bind:value={filter.text}
        />
        {#if shown.length < sensors.length}
          <span class="muted">{shown.length} of {sensors.length} shown</span>
          <button onclick={() => (filter = { show: "all", text: "" })}>Show all</button>
        {/if}
      </div>
    {/if}
    {#if shown.length}
      <SensorTable sensors={shown} highlighted={chosen?.key ?? null} {psiPerBar} />
    {:else if sensors.length}
      <p class="empty">None of the sensors in the list are like that.</p>
    {:else if !missing}
      <div class="empty" data-testid="sensors-empty">
        {#if live && info}
          <p>
            <b>Nothing heard {info.listened_s ? `in ${formatListened(info.listened_s)}` : "yet"} on {info.band.name}.</b>
            That is normal.
          </p>
        {:else}
          <p>Thermometers, weather stations, tyre pressure sensors and the like appear here when they send.</p>
        {/if}
        <p>
          Most sensors send only every minute or so. Those in tyres are weak, usually heard over some tens of meters at
          most, and many are silent while the car is parked. A road nearby or a drive is a better test than a
          parked car.
        </p>
      </div>
    {/if}
  </div>

  <aside aria-label="About sensors">
    {#if chosen}
      {#key chosen.key}
        <SensorDetails sensor={chosen} {psiPerBar} onclose={() => sensorHighlight.clear()} />
      {/key}
    {:else if sensors.length}
      <section><p>Click a sensor to see all that it sent, to name it, or to mark it as yours.</p></section>
    {/if}
    <section aria-labelledby="bands-title">
      <h2 id="bands-title">Bands</h2>
      <p>The radio receives one of them at a time.</p>
      <dl>
        {#each options?.bands ?? [] as b (b.id)}
          <div>
            <dt>{b.name}</dt>
            <dd>{b.where}</dd>
          </div>
        {/each}
      </dl>
    </section>
    <section aria-labelledby="expect-title">
      <h2 id="expect-title">What to expect</h2>
      <p>
        An empty list is normal: sensors send rarely, and those in tyres are weak and often silent while parked. Put the
        antenna upright and near a window, and give it ten minutes.
      </p>
      <p>
        A strong signal doesn't mean that a sensor is near. Model, ID and channel tell sensors apart as well as
        possible, but two can have the same, and some get a new ID with a new battery.
      </p>
      <p>Remote controls, car keys, alarm systems and utility meters are left out on purpose.</p>
    </section>
    <section aria-labelledby="privacy-title">
      <h2 id="privacy-title">Other people's sensors</h2>
      <p>
        You will hear your neighbors' sensors, too. radiokit only receives, sends nothing over the network, and
        forgets a sensor after ten minutes. It stores only those that you name or mark as yours, on its own computer.
      </p>
      <p>
        What you may receive and pass on depends on where you are: see the
        <a href="https://github.com/AdamW2003/Radio#legal" target="_blank" rel="noreferrer">legal note in the README</a>.
      </p>
    </section>
  </aside>
</div>

<style>
  .head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 14px;
    min-height: 44px;
    padding: 6px 12px;
    background: var(--panel);
    border-bottom: 1px solid var(--line);
  }

  .head p {
    margin: 0;
  }

  .on {
    color: var(--accent);
  }

  .muted {
    color: var(--muted);
  }

  .bad {
    color: var(--bad);
  }

  .tag {
    margin-left: 6px;
    padding: 1px 6px;
    border: 1px solid var(--line);
    border-radius: 3px;
    color: var(--muted);
    white-space: nowrap;
  }

  .action {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: flex-end;
    gap: 6px 10px;
    margin-left: auto;
  }

  .action label {
    display: flex;
    align-items: center;
    gap: 6px;
    color: var(--muted);
  }

  .action input,
  .action select {
    color: var(--text);
  }

  .action input {
    width: 96px;
    text-align: right;
  }

  .action input[aria-invalid="true"] {
    border-color: var(--bad);
  }

  .body {
    display: flex;
    flex: 1;
    min-height: 0;
  }

  .results {
    display: flex;
    flex: 1;
    flex-direction: column;
    min-width: 0;
  }

  .filter {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
  }

  .filter input {
    width: 210px;
  }

  .missing,
  .empty,
  .problem {
    max-width: 640px;
    margin: 0;
    padding: 16px 12px;
  }

  .empty {
    color: var(--muted);
  }

  .empty b {
    color: var(--text);
  }

  .missing h2 {
    margin: 0;
    font-size: 15px;
  }

  .empty p:first-child {
    margin-top: 0;
  }

  code {
    padding: 3px 7px;
    background: var(--raised);
    border-radius: 4px;
    font-family: var(--mono);
    user-select: all;
  }

  a {
    color: var(--accent);
  }

  aside {
    flex: none;
    width: 340px;
    background: var(--panel);
    border-left: 1px solid var(--line);
    overflow-y: auto;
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
    width: 84px;
  }

  dd {
    margin: 0;
    color: var(--muted);
  }

  /* In a narrow window, the rest is below the list rather than beside it. */
  @media (max-width: 760px) {
    .body {
      flex-direction: column;
      overflow-y: auto;
    }

    .results {
      flex: none;
      max-height: 60%;
    }

    aside {
      width: auto;
      border-left: none;
      border-top: 1px solid var(--line);
      overflow-y: visible;
    }
  }
</style>
