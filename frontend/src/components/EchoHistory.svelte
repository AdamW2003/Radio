<script lang="ts">
  /** Echoes per hour: the last 24 hours, and days by hours. */
  import { formatFreq } from "../lib/echoes";
  import { daysOf, describeHourOf, ENOUGH_DAYS, usualAt, type Day, type Hour } from "../lib/history";
  import type { EchoHistory } from "../lib/protocol";
  import { getJson, radio } from "../lib/radio.svelte";
  import EchoDays from "./EchoDays.svelte";
  import EchoHours from "./EchoHours.svelte";

  let history = $state.raw<EchoHistory | null>(null);
  let problem = $state<string | null>(null);
  let days = $state(30);
  let freq = $state<number | null>(null); // null = the one listened to last

  const source = $derived(radio.engine?.live.kind === "simulated" ? "simulated" : "rtlsdr");
  const query = $derived(`source=${source}${freq === null ? "" : `&freq=${freq}`}`);
  const url = $derived(`/api/echoes/history?${query}&days=${days}`);

  // Again every minute, and when listening begins or ends.
  const status = $derived(radio.echoes?.status);
  $effect(() => {
    void status;
    const wanted = url;
    const load = () =>
      getJson<EchoHistory>(wanted).then(
        (h) => wanted === url && ((history = h), (problem = null)),
        () => (problem = "The history could not be loaded."),
      );
    void load();
    const timer = setInterval(load, 60_000);
    return () => clearInterval(timer);
  });

  const all = $derived(history ? daysOf(history) : []);
  const channel = $derived(history?.channels.find((c) => c.freq === history!.freq) ?? null);
  const file = $derived(`source=${source}&freq=${history?.freq}`);

  const dates = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short" });
  let pointed = $state.raw<{ day: Day; hour: Hour } | null>(null);
  const readout = $derived.by(() => {
    if (!pointed) return null;
    const { day, hour } = pointed;
    const at = `${String(hour.hour).padStart(2, "0")}:00 to ${String((hour.hour + 1) % 24).padStart(2, "0")}:00`;
    return `${dates.format(hour.start * 1000)}, ${at}: ${describeHourOf(hour, usualAt(all, day, hour.hour))}.`;
  });
  const point = (day: Day | null, hour?: Hour) => (pointed = day && hour ? { day, hour } : null);
</script>

<div class="history">
  <div class="controls">
    <label>
      Transmitter
      <select
        value={history?.freq ?? ""}
        disabled={!history?.channels.length}
        onchange={(e) => (freq = Number(e.currentTarget.value))}
      >
        {#each history?.channels ?? [] as c (c.freq)}
          <option value={c.freq}>{c.transmitter}, {formatFreq(c.freq)}</option>
        {:else}
          <option value="">none yet</option>
        {/each}
      </select>
    </label>
    <label>
      Show
      <select bind:value={days}>
        <option value={30}>30 days</option>
        <option value={90}>90 days</option>
        <option value={365}>a year</option>
      </select>
    </label>
    {#if channel}
      <span class="muted">
        Listened for {Math.round(channel.listened_s / 3600)} h since {dates.format(channel.first * 1000)}
      </span>
      <span class="files">
        Save as CSV:
        <a href="/api/echoes/export/echoes.csv?{file}" download>all echoes</a>
        <a href="/api/echoes/export/hours.csv?{file}" download>per hour</a>
      </span>
    {/if}
    {#if source === "simulated" && channel}<span class="tag">Simulated: none of this was received</span>{/if}
  </div>
  {#if problem}<p class="bad" role="alert">{problem}</p>{/if}
  {#if all.length}
    <EchoHours days={all} onpoint={point} />
    <p class="readout" data-testid="history-readout">
      {readout ?? "Point at an hour for its numbers. Times are those of this computer's clock."}
    </p>
    <EchoDays days={all} onpoint={point} />
    <p class="muted note">
      Only probable meteors count. Hours are compared with the median of the same hour on earlier days, once there
      are at least {ENOUGH_DAYS} of them. The numbers of different transmitters, antennas or gains can't be compared.
    </p>
  {:else if history}
    <p class="muted empty">
      Nothing yet. The history begins when radiokit listens. It stays on this computer, and nothing in it is ever
      deleted by itself.
    </p>
  {/if}
</div>

<style>
  .history {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: 8px;
    min-height: 0;
    padding: 8px 12px;
    overflow-y: auto;
  }

  .controls {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 16px;
  }

  .files {
    display: flex;
    gap: 8px;
    margin-left: auto;
  }

  a {
    color: var(--accent);
  }

  p {
    margin: 0;
  }

  .muted {
    color: var(--muted);
  }

  .bad {
    color: var(--bad);
  }

  .readout {
    min-height: 1.4em;
  }

  .note {
    max-width: 110ch;
    font-size: 12px;
  }

  .tag {
    padding: 1px 6px;
    border: 1px solid var(--line);
    border-radius: 3px;
    color: var(--muted);
  }
</style>
