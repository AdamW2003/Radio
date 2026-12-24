<script lang="ts">
  import { formatMHz } from "../lib/format";
  import type { Picture } from "../lib/protocol";
  import { pictureUrl, radio } from "../lib/radio.svelte";

  let dialog: HTMLDialogElement;
  let confirmation: HTMLDialogElement;
  let selected = $state<string | null>(null); // shown large
  let doomed = $state<Picture | null>(null); // awaiting confirmation to be deleted
  let problem = $state<string | null>(null);

  const pictures = $derived(radio.gallery?.pictures ?? []);
  const shown = $derived(pictures.find((p) => p.id === selected) ?? null);

  export function open() {
    problem = null;
    selected = null;
    dialog.showModal();
  }

  const date = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "medium" });

  const SOURCES: Record<string, string> = { rtlsdr: "Dongle", simulated: "Simulated radio" };
  const source = (p: Picture) => (p.source ? (SOURCES[p.source] ?? p.source) : null);

  const details = (p: Picture) =>
    [
      p.mode,
      p.freq === null ? null : `${formatMHz(p.freq, 1000)} MHz`,
      p.complete || p.lines === null ? null : `${p.lines} of ${p.height} lines`,
      source(p),
    ]
      .filter(Boolean)
      .join(", ");

  function askToDelete(p: Picture) {
    doomed = p;
    problem = null;
    confirmation.showModal();
  }

  async function confirmed() {
    problem = await radio.deletePicture(doomed!);
  }
</script>

<dialog class="gallery" bind:this={dialog} aria-labelledby="gallery-title">
  <header>
    <h2 id="gallery-title">SSTV gallery</h2>
    <!-- svelte-ignore a11y_autofocus -->
    <button autofocus onclick={() => dialog.close()}>Close</button>
  </header>
  {#if radio.galleryError}<p class="bad" role="alert">{radio.galleryError}</p>{/if}
  {#if problem}<p class="bad" role="alert">{problem}</p>{/if}
  {#if shown}
    <figure>
      <img src={pictureUrl(shown.id)} alt="Picture received {date.format(new Date(shown.time))}" />
      <figcaption>
        <span>
          {date.format(new Date(shown.time))}<br /><span class="muted">{details(shown)}</span>
        </span>
        <button onclick={() => (selected = null)}>Back to all pictures</button>
      </figcaption>
    </figure>
  {:else if pictures.length === 0}
    <p class="empty">
      No pictures yet. They appear here when SSTV decoding receives one, or when you press Find
      pictures next to a recording.
    </p>
  {:else}
    <p class="path">{radio.gallery?.folder}</p>
    <ul>
      {#each pictures as p (p.id)}
        <li data-testid="picture">
          <button
            class="thumb"
            aria-label="Show picture from {date.format(new Date(p.time))}"
            onclick={() => (selected = p.id)}
          >
            <img src={pictureUrl(p.id)} alt="" loading="lazy" />
          </button>
          <span>{date.format(new Date(p.time))}</span>
          <span class="muted">{details(p)}</span>
          <div class="actions">
            <a href={pictureUrl(p.id)} download={p.id} aria-label="Download {p.id}">Download</a>
            <button aria-label="Delete {p.id}" onclick={() => askToDelete(p)}>Delete</button>
          </div>
        </li>
      {/each}
    </ul>
  {/if}
</dialog>

<dialog class="confirm" bind:this={confirmation} aria-labelledby="delete-picture-title">
  <h2 id="delete-picture-title">Delete this picture?</h2>
  <p class="path">{doomed?.id} will be deleted from the disk. This can't be undone.</p>
  <form method="dialog">
    <!-- svelte-ignore a11y_autofocus -->
    <button autofocus>Cancel</button>
    <button class="danger" onclick={confirmed}>Delete</button>
  </form>
</dialog>

<style>
  .gallery {
    width: min(960px, 94vw);
    max-height: 88vh;
  }

  header,
  figcaption,
  .actions {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
  }

  ul {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
    gap: 16px;
    margin: 0;
    padding: 0;
    list-style: none;
  }

  li {
    display: flex;
    flex-direction: column;
    gap: 3px;
    overflow-wrap: anywhere;
  }

  .actions {
    margin-top: auto;
  }

  .thumb {
    height: auto;
    padding: 0;
    overflow: hidden;
  }

  img {
    display: block;
    width: 100%;
  }

  figure {
    margin: 0;
  }

  figure img {
    width: auto;
    max-width: 100%;
    max-height: calc(88vh - 130px);
    margin: 0 auto 10px;
  }

  .path {
    margin: 0 0 10px;
    color: var(--muted);
    overflow-wrap: anywhere;
  }

  .muted {
    color: var(--muted);
  }

  .bad {
    color: var(--bad);
  }

  .empty {
    padding: 32px 0;
    text-align: center;
    color: var(--muted);
  }

  a {
    color: var(--accent);
  }

  .confirm {
    max-width: 46ch;
  }

  form {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    margin-top: 16px;
  }
</style>
