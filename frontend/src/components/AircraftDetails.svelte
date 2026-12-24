<script lang="ts">
  /** Everything known about the highlighted aircraft, or else about the traffic as a whole. */
  import { inferredOf, nameOf, overviewOf, receivedOf, type Detail } from "../lib/aircraft";
  import type { Aviation } from "../lib/aviation";
  import { alertOf } from "../lib/flight";
  import type { Aircraft, Location } from "../lib/protocol";

  interface Props {
    aircraft: Aircraft[];
    chosen: Aircraft | null;
    home: Location | null;
    reach: (number | null)[] | null;
    aviation: Aviation | null;
  }
  let { aircraft, chosen, home, reach, aviation }: Props = $props();

  const place = $derived<[number, number] | null>(home && [home.latitude, home.longitude]);
  const alert = $derived(chosen && alertOf(chosen));
</script>

{#snippet list(details: Detail[], rows = false)}
  <dl>
    {#each details as [name, value, how] (name)}
      <div class={{ wide: rows || value.length > 25 }}>
        <dt>{name}</dt>
        <dd title={how ? `${value}. ${how}.` : value}>{value}</dd>
      </div>
    {/each}
  </dl>
{/snippet}

<!-- Always there and always as high, so that pointing at a row doesn't move the rows. -->
<section class="details" aria-label="Details" data-testid="details">
  {#if chosen}
    <h2>
      {nameOf(chosen)}
      {#if !chosen.callsign}<span class="muted">callsign not known yet</span>{/if}
      {#if alert}<span class="alert">{alert}</span>{/if}
    </h2>
    <h3>Received from the aircraft</h3>
    <div data-testid="received">{@render list(receivedOf(chosen))}</div>
    <h3>Inferred by radiokit <span class="muted">calculated or a good guess, not received</span></h3>
    <div data-testid="inferred">{@render list(inferredOf(chosen, place, aviation))}</div>
  {:else}
    <h2>Overview</h2>
    {@render list(overviewOf(aircraft, reach, aviation), true)}
    <p class="muted">
      Point at an aircraft to see what it sends and what follows from that: airline, country, airport and when
      it is closest to you. Click to keep it.
    </p>
  {/if}
</section>

<style>
  .muted {
    color: var(--muted);
    font-weight: normal;
  }

  .details {
    display: block;
    height: 352px;
    padding-top: 8px;
    padding-bottom: 8px;
    overflow-y: auto;
  }

  h2 {
    margin-bottom: 4px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  h3 {
    margin: 8px 0 2px;
    font-size: 12px;
  }

  p {
    margin: 8px 0 0;
  }

  h3 .muted {
    margin-left: 4px;
  }

  .alert {
    margin-left: 6px;
    padding: 1px 6px;
    background: var(--bad-bg);
    border: 1px solid var(--bad);
    border-radius: 3px;
    color: var(--bad);
  }

  dl {
    display: grid;
    grid-template-columns: 1fr 1fr;
    grid-auto-flow: dense;
    gap: 2px 14px;
    margin: 0;
    font-size: 12px;
  }

  .wide {
    grid-column: 1 / -1;
  }

  dl div {
    display: flex;
    gap: 8px;
    min-width: 0;
  }

  dt {
    flex: none;
    width: 74px;
    color: var(--muted);
  }

  dd {
    margin: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .wide dd {
    white-space: normal;
  }
</style>
