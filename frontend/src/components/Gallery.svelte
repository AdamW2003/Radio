<script lang="ts">
  /** Received SSTV pictures. */
  import { formatMHz } from "../lib/format";
  import type { Picture } from "../lib/protocol";
  import { pictureUrl, radio } from "../lib/radio.svelte";
  import PictureDialog, { type PictureEntry } from "./PictureDialog.svelte";

  let dialog: PictureDialog<PictureEntry & { picture: Picture }>;
  export const open = () => dialog.open();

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

  const entries = $derived(
    (radio.gallery?.pictures ?? []).map((picture) => ({
      id: picture.id,
      when: date.format(new Date(picture.time)),
      details: details(picture),
      thumb: pictureUrl(picture.id),
      picture,
    })),
  );
</script>

<PictureDialog
  bind:this={dialog}
  name="gallery"
  title="SSTV gallery"
  noun="picture"
  folder={radio.gallery?.folder ?? null}
  error={radio.galleryError}
  {entries}
  ondelete={(e) => radio.deletePicture(e.picture)}
>
  {#snippet empty()}
    No pictures yet. They appear here when SSTV decoding receives one, or when you press Find pictures
    next to a recording.
  {/snippet}
  {#snippet large(e)}<img class="large" src={e.thumb} alt="Picture received {e.when}" />{/snippet}
  {#snippet actions(e)}<a href={e.thumb} download={e.id} aria-label="Download {e.id}">Download</a>{/snippet}
</PictureDialog>

<style>
  .large {
    display: block;
    max-width: 100%;
    max-height: calc(88vh - 130px);
    margin: 0 auto 10px;
  }
</style>
