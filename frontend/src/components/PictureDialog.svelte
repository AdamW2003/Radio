<script lang="ts" module>
  /** Something in a gallery. */
  export interface PictureEntry {
    id: string;
    /** When it was received, in words. */
    when: string;
    details: string;
    /** Address of a small picture, or of the picture itself. */
    thumb: string;
    /** Show it upside down. */
    turned?: boolean;
  }
</script>

<script lang="ts" generics="T extends PictureEntry">
  /** A gallery: small pictures, one of them large, and deleting. */
  import type { Snippet } from "svelte";

  interface Props {
    /** Begins the ids in this dialog. */
    name: string;
    title: string;
    folder: string | null;
    error: string | null;
    entries: T[];
    /** What is deleted: "picture", "images". */
    noun: string;
    empty: Snippet;
    /** Above the small pictures. */
    head?: Snippet;
    /** The large view. */
    large: Snippet<[T]>;
    /** More to do with an entry, before Delete. */
    actions: Snippet<[T]>;
    /** Delete for good, and return any problem. */
    ondelete: (entry: T) => Promise<string | null>;
  }
  let { name, title, folder, error, entries, noun, empty, head, large, actions, ondelete }: Props = $props();

  let dialog: HTMLDialogElement;
  let confirmation: HTMLDialogElement;
  let selected = $state<string | null>(null); // shown large
  let doomed = $state<T | null>(null); // awaiting confirmation to be deleted
  let problem = $state<string | null>(null);

  const shown = $derived(entries.find((e) => e.id === selected) ?? null);

  /** Open the gallery, with one entry large if its id is given. */
  export function open(id: string | null = null) {
    problem = null;
    selected = id;
    if (!dialog.open) dialog.showModal();
  }

  export function close() {
    dialog.close();
  }

  function askToDelete(entry: T) {
    doomed = entry;
    problem = null;
    confirmation.showModal();
  }

  async function confirmed() {
    problem = await ondelete(doomed!);
  }
</script>

<dialog class="gallery" bind:this={dialog} aria-labelledby="{name}-title">
  <header>
    <h2 id="{name}-title">{title}</h2>
    <!-- svelte-ignore a11y_autofocus -->
    <button autofocus onclick={() => dialog.close()}>Close</button>
  </header>
  {#if error}<p class="bad" role="alert">{error}</p>{/if}
  {#if problem}<p class="bad" role="alert">{problem}</p>{/if}
  {#if shown}
    <figure>
      {@render large(shown)}
      <figcaption>
        <span>{shown.when}<br /><span class="muted">{shown.details}</span></span>
        <button onclick={() => (selected = null)}>Back to all {noun === "picture" ? "pictures" : noun}</button>
      </figcaption>
    </figure>
  {:else}
    {@render head?.()}
    {#if entries.length === 0}
      <div class="empty">{@render empty()}</div>
    {:else}
      <p class="path">{folder}</p>
      <ul>
        {#each entries as e (e.id)}
          <li data-testid={name === "gallery" ? "picture" : name}>
            <button class="thumb" aria-label="Show {noun} from {e.when}" onclick={() => (selected = e.id)}>
              <img class={{ turned: e.turned }} src={e.thumb} alt="" loading="lazy" />
            </button>
            <span>{e.when}</span>
            <span class="muted">{e.details}</span>
            <div class="actions">
              {@render actions(e)}
              <button aria-label="Delete {e.id}" onclick={() => askToDelete(e)}>Delete</button>
            </div>
          </li>
        {/each}
      </ul>
    {/if}
  {/if}
</dialog>

<dialog class="confirm" bind:this={confirmation} aria-labelledby="{name}-delete-title">
  <h2 id="{name}-delete-title">Delete {noun === "picture" ? "this picture" : `these ${noun}`}?</h2>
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
    max-height: 260px;
    padding: 0;
    overflow: hidden;
  }

  li img {
    display: block;
    width: 100%;
  }

  .gallery :global(img.turned) {
    transform: rotate(180deg);
  }

  figure {
    margin: 0;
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

  .gallery :global(a) {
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
