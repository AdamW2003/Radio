<script lang="ts">
  /** Images of weather satellites, by pass. */
  import { formatMHz } from "../lib/format";
  import { describeImage, describePass, imageUrl } from "../lib/meteor";
  import type { MeteorPass } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import MeteorStatus from "./MeteorStatus.svelte";
  import PictureDialog, { type PictureEntry } from "./PictureDialog.svelte";

  type Entry = PictureEntry & { pass: MeteorPass };
  let dialog: PictureDialog<Entry>;
  /** Open it, with the images of one pass if its id is given. */
  export const open = (pass: string | null = null) => {
    void radio.loadWeather(); // SatDump may have been installed
    dialog.open(pass);
  };

  const date = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

  const entries = $derived(
    (radio.weather?.passes ?? []).map(
      (pass): Entry => ({
        id: pass.id,
        when: `${pass.name}, pass at ${date.format(new Date(pass.time))}`,
        details: `${formatMHz(pass.freq, 1000)} MHz, ${describePass(pass)}`,
        thumb: imageUrl(pass.id, "preview.jpg"),
        turned: pass.northbound,
        pass,
      }),
    ),
  );

  /** The image chosen for each pass, by its id. */
  let chosen = $state<Record<string, string>>({});
  const current = ({ images, id }: MeteorPass) =>
    images.find((i) => i.file === chosen[id]) ?? images.find((i) => i.channel === null) ?? images[0]!;
</script>

<PictureDialog
  bind:this={dialog}
  name="weather"
  title="Weather images"
  noun="images"
  folder={radio.weather?.folder ?? null}
  error={radio.weatherError}
  {entries}
  ondelete={(e) => radio.deleteWeather(e.id)}
>
  {#snippet head()}
    {#if radio.meteor && !radio.meteor.satdump}<div class="hint"><MeteorStatus missing onimages={open} /></div>{/if}
  {/snippet}
  {#snippet empty()}
    No images yet. Record a pass of a Meteor-M satellite, then press Make images next to its recording.
  {/snippet}
  {#snippet large(e)}
    {#each [current(e.pass)] as image (image.file)}
      <div class="choice">
        <label>
          Image
          <select value={image.file} onchange={(event) => (chosen[e.id] = event.currentTarget.value)}>
            {#each e.pass.images as i (i.file)}<option value={i.file}>{describeImage(i)}</option>{/each}
          </select>
        </label>
        <a href={imageUrl(e.id, image.file)} download="{e.id}_{image.file}">Download</a>
      </div>
      <!-- svelte-ignore a11y_no_noninteractive_tabindex (to scroll with the keyboard) -->
      <div class="scroll" tabindex="0" role="group" aria-label="The image, which can be scrolled">
        <img
          class={{ turned: e.turned }}
          src={imageUrl(e.id, image.file)}
          alt="{e.pass.name}, {describeImage(image)}"
          width={image.width}
          height={image.height}
        />
      </div>
      {#if e.turned}
        <p class="muted">Turned so that north is at the top: the satellite flew north.</p>
      {/if}
    {/each}
  {/snippet}
  {#snippet actions(e)}<span class="muted">{e.pass.images.length} images</span>{/snippet}
</PictureDialog>

<style>
  .hint {
    margin-bottom: 14px;
    padding: 8px 10px;
    border: 1px solid var(--line);
    border-radius: 4px;
  }

  .choice {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    margin-bottom: 8px;
  }

  .scroll {
    max-height: calc(88vh - 210px);
    margin-bottom: 8px;
    overflow: auto;
    background: var(--bg);
  }

  .scroll img {
    display: block;
    width: 100%;
    height: auto;
  }

  .muted {
    margin: 0 0 6px;
    color: var(--muted);
  }
</style>
