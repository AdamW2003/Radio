<script lang="ts">
  /** The user, the transmitter, and above which area both of them could see a meteor. */
  import { mapLine } from "../lib/geo";
  import { formatFreq } from "../lib/echoes";
  import { Highlight } from "../lib/highlight.svelte";
  import type { Transmitter } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import Origin from "./Origin.svelte";
  import TrackMap, { type MapItem } from "./TrackMap.svelte";

  let { transmitter }: { transmitter: Transmitter | null } = $props();

  const highlight = new Highlight(); // nothing else shows the same
  const home = $derived(radio.passes?.location ?? null);
  const area = $derived(transmitter?.prospect?.area ?? null);

  const items = $derived.by((): MapItem[] => {
    const t = transmitter;
    if (!t || t.latitude === null || t.longitude === null) return [];
    return [
      {
        id: t.id,
        name: t.name,
        position: [t.latitude, t.longitude],
        direction: null,
        trail: [],
        stale: !t.on_air,
        distance_km: t.prospect?.distance_km ?? null,
        more: formatFreq(t.freq),
      },
    ];
  });
</script>

<div class="echo-map" data-testid="echo-map">
  <TrackMap
    {items}
    {home}
    {highlight}
    highlighted={highlight.among(new Set(items.map((i) => i.id)))}
    live={true}
    noun="transmitters"
    mark="transmitter"
    attribute="data-transmitter"
    minKm={900}
    emptyKm={1000}
    faintTrail={0}
    fine
  >
    {#snippet symbol()}
      <path class="shape" d="M0-8 8 7H-8Z" />
    {/snippet}
    {#snippet under(origin)}
      {#if area}
        <path class="area" d="{mapLine([...area.outline, area.outline[0]!], origin)}Z" data-testid="echo-area" />
      {/if}
    {/snippet}
  </TrackMap>
  {#if area}
    <p class="key">
      <span class="swatch" aria-hidden="true"></span>
      Where echoes can come from <Origin of="calculated" />
      <small>Above this area, a meteor could be seen from both places. Not where any meteor was.</small>
    </p>
  {/if}
</div>

<style>
  .echo-map {
    position: relative;
    display: flex;
    flex: 1;
    min-width: 0;
    min-height: 240px;
  }

  .area {
    fill: var(--trace);
    fill-opacity: 0.12;
    stroke: var(--trace);
    stroke-width: 1.5;
    stroke-dasharray: 8 4;
    vector-effect: non-scaling-stroke;
  }

  .key {
    position: absolute;
    bottom: 30px;
    left: 12px;
    max-width: 320px;
    margin: 0;
    padding: 6px 10px;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 4px;
  }

  .key small {
    display: block;
    color: var(--muted);
    font-size: 12px;
  }

  .swatch {
    display: inline-block;
    width: 16px;
    height: 10px;
    border: 1.5px dashed var(--trace);
    background: rgb(165 216 221 / 12%);
  }
</style>
