<script lang="ts">
  /** How old the orbit data is, what went wrong with it, and a button to renew it. */
  import type { Snippet } from "svelte";
  import { formatCountdown } from "../lib/format";
  import { radio } from "../lib/radio.svelte";
  import { OLD_ORBIT_S, orbitAge } from "../lib/satellites";

  interface Props {
    orbits: { name: string; epoch: string | null; problem: string | null }[];
    next_update: string | null;
    updating: boolean;
    now: number;
    /** More buttons. */
    children?: Snippet;
  }
  let { orbits, next_update, updating, now, children }: Props = $props();

  const several = $derived(orbits.length > 1);
  const known = $derived(orbits.flatMap((o) => (o.epoch ? [{ ...o, age: orbitAge(o.epoch, now) }] : [])));
  const missing = $derived(orbits.filter((o) => !o.epoch));
  const old = $derived(known.some((o) => o.age > OLD_ORBIT_S));
  const early = $derived(next_update !== null && Date.parse(next_update) > now);
</script>

{#each orbits as o (o.name)}
  {#if o.problem}
    <p class="bad" data-testid="orbit-problem">{several ? `${o.name}: ` : ""}{o.problem}</p>
  {/if}
{/each}
<p data-testid="orbit-age" class={{ bad: old }}>
  {#if updating}
    Downloading orbit data…
  {:else if known.length}
    {#if several}
      Orbit data: {known.map((o) => `${o.name} ${formatCountdown(o.age)}`).join(", ")} old{old
        ? ". Times may be off by minutes"
        : ""}.
    {:else}
      Orbit data is {formatCountdown(known[0]!.age)} old{old ? ": times may be off by minutes" : ""}.
    {/if}
  {/if}
  {#if missing.length && !updating}
    No orbit data yet{several ? ` for ${missing.map((o) => o.name).join(", ")}` : ""}.
  {/if}
  Source: <a href="https://celestrak.org" target="_blank" rel="noreferrer">CelesTrak</a>
</p>
<div class="buttons">
  <button
    disabled={radio.link !== "open" || updating || early}
    title="At most every two hours, as CelesTrak asks"
    onclick={() => radio.updateOrbit()}>Update orbit</button
  >
  {@render children?.()}
</div>

<style>
  .buttons {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .bad {
    color: var(--bad);
  }

  a {
    color: var(--accent);
  }
</style>
