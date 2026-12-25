<script lang="ts">
  /** Whether short clips of probable meteors are saved, and how much of them. */
  import { radio } from "../lib/radio.svelte";

  const LIMITS = [100, 500, 1000, 5000];
  const clips = $derived(radio.echoes?.clips ?? null);
  let box = $state<HTMLInputElement>();
  let limit = $state<HTMLSelectElement>();
  /** What the controls show: the state from the server can be a second old. */
  const send = () => radio.setClips({ on: box!.checked, limit_mb: Number(limit!.value) });

  const name = (mb: number) => (mb < 1000 ? `${mb} MB` : `${mb / 1000} GB`);
  const limits = $derived(
    clips && !LIMITS.includes(clips.limit_mb) ? [...LIMITS, clips.limit_mb].sort((a, b) => a - b) : LIMITS,
  );
</script>

<section aria-labelledby="clips-title">
  <h2 id="clips-title">Sound clips</h2>
  <p>The sound of the latest echoes can be played from their details. Restarting radiokit forgets it.</p>
  {#if clips}
    <label class="check">
      <input
        type="checkbox"
        checked={clips.on}
        disabled={radio.link !== "open"}
        bind:this={box}
        onchange={send}
      />
      Save a clip of every probable meteor
    </label>
    <label>
      Keep at most
      <select
        value={clips.limit_mb}
        disabled={radio.link !== "open"}
        bind:this={limit}
        onchange={send}
      >
        {#each limits as mb (mb)}
          <option value={mb}>{name(mb)}</option>
        {/each}
      </select>
    </label>
    <p data-testid="clips">
      {clips.count} saved, {clips.used_mb} MB, in <code>{clips.folder}</code>. A clip takes about 0.1 MB. At the limit,
      saving stops and this page says so. Nothing is deleted. The files are named by time and frequency only.
    </p>
  {/if}
</section>

<style>
  label {
    display: flex;
    align-items: center;
    gap: 8px;
    color: var(--text);
  }

  code {
    overflow-wrap: anywhere;
  }
</style>
