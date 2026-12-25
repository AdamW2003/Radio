<script lang="ts">
  /** The weather image on the map: which one, how strong, and how well it fits. */
  import { describeImage } from "../lib/meteor";
  import { describeMatch, fits } from "../lib/overlay";
  import { overlay } from "../lib/overlay.svelte";

  const date = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
</script>

{#if overlay.pass}
  {#each [overlay.pass] as pass (pass.id)}
    <div class="image" role="group" aria-label="Image on the map" data-testid="image-controls">
      <p><b>On the map:</b> {pass.name}, {date.format(new Date(pass.time))}</p>
      <label>
        Image
        <select
          value={overlay.file}
          onchange={(e) => overlay.show(pass, e.currentTarget.value)}
        >
          {#each pass.images.filter((i) => i.on_map) as i (i.file)}
            <option value={i.file}>{describeImage(i)}</option>
          {/each}
        </select>
      </label>
      <label>
        Opacity
        <input
          type="range"
          min="0.1"
          max="1"
          step="0.05"
          aria-valuetext="{Math.round(overlay.opacity * 100)}%"
          bind:value={overlay.opacity}
          disabled={!overlay.visible}
        />
      </label>
      <div class="switches">
        <label class="check"><input type="checkbox" bind:checked={overlay.visible} /> Visible</label>
        {#if overlay.match && !fits(overlay.match)}
          <label class="check" title="Move the whole image by that much">
            <input type="checkbox" bind:checked={overlay.fitted} /> Move it to fit
          </label>
        {/if}
        <button onclick={() => overlay.clear()}>Remove</button>
      </div>
      {#if overlay.problem}
        <p class="bad" role="alert">{overlay.problem}</p>
      {:else}
        <p class="muted" role="status" data-testid="match">
          Its place is calculated from the orbit.
          {overlay.match === undefined ? "Comparing coastlines…" : describeMatch(overlay.match)}
        </p>
      {/if}
    </div>
  {/each}
{/if}

<style>
  .image {
    display: grid;
    gap: 6px;
    margin: 6px 0 10px;
    padding: 8px 10px;
    border: 1px solid var(--line);
    border-radius: 4px;
  }

  p {
    margin: 0;
  }

  label:not(.check) {
    display: grid;
    grid-template-columns: 56px 1fr;
    align-items: center;
  }

  select {
    min-width: 0;
  }

  .switches,
  .check {
    display: flex;
    align-items: center;
    gap: 6px 14px;
  }

  .check {
    gap: 6px;
  }

  button {
    margin-left: auto;
  }

  .muted {
    color: var(--muted);
  }

  .bad {
    color: var(--bad);
  }
</style>
