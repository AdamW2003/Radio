<script lang="ts">
  import { formatBytes, formatDuration, formatMHz, formatRate } from "../lib/format";
  import type { RecordingEntry } from "../lib/protocol";
  import { radio } from "../lib/radio.svelte";
  import { mayHaveImages } from "../lib/meteor";
  import { mayHavePackets } from "../lib/packets";
  import MeteorStatus from "./MeteorStatus.svelte";
  import PacketStatus from "./PacketStatus.svelte";
  import SearchStatus from "./SearchStatus.svelte";

  let dialog: HTMLDialogElement;
  let confirmation: HTMLDialogElement;
  let listening = $state<string | null>(null); // the audio file being played
  let doomed = $state<RecordingEntry | null>(null); // awaiting confirmation to be deleted
  let problem = $state<string | null>(null);

  const list = $derived(radio.recordings);
  const job = $derived(radio.sstv?.job ?? null);
  const packetJob = $derived(radio.packets?.job ?? null);
  const imageJob = $derived(radio.meteor?.job ?? null);
  /** The recording from which images can't be made because SatDump is missing. */
  let wanting = $state<string | null>(null);
  const inUse = $derived(radio.engine?.playback ? radio.engine.source.recording : null);

  interface Props {
    onpictures: () => void;
    /** Show the weather images of a pass. */
    onimages: (pass: string) => void;
  }
  let { onpictures, onimages }: Props = $props();

  function showPictures() {
    dialog.close();
    onpictures();
  }

  function showImages(pass: string) {
    dialog.close();
    onimages(pass);
  }

  function showStations() {
    dialog.close();
    radio.prefs.tab = "satellites";
  }

  async function makeImages(r: RecordingEntry) {
    await radio.loadWeather(); // to notice when SatDump has been installed
    wanting = radio.meteor?.satdump ? null : r.id;
    if (!wanting) await radio.makeImages(r.id);
  }

  export function open() {
    problem = wanting = null;
    dialog.showModal();
  }

  const file = (r: RecordingEntry, role: "meta" | "data" | "audio") =>
    `/api/recordings/${encodeURIComponent(r.id)}/${role}`;

  function play(r: RecordingEntry) {
    if (r.kind === "iq") {
      dialog.close();
      void radio.playRecording(r.id);
    } else {
      void radio.silence(); // not both at once
      listening = r.id;
    }
  }

  function askToDelete(r: RecordingEntry) {
    doomed = r;
    problem = null;
    confirmation.showModal();
  }

  async function confirmed() {
    const r = doomed!;
    if (listening === r.id) listening = null;
    problem = await radio.deleteRecording(r);
  }

  const date = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
</script>

<dialog
  class="list"
  bind:this={dialog}
  aria-labelledby="recordings-title"
  onclose={() => (listening = null)}
>
  <header>
    <h2 id="recordings-title">Recordings</h2>
    <!-- svelte-ignore a11y_autofocus -->
    <button autofocus onclick={() => dialog.close()}>Close</button>
  </header>
  {#if radio.recordingsError}<p class="bad" role="alert">{radio.recordingsError}</p>{/if}
  {#if problem}<p class="bad" role="alert">{problem}</p>{/if}
  {#if list}
    <p>
      <span class="path">{list.folder}</span>, {formatBytes(list.free_bytes)} free
    </p>
    {#if list.recordings.length === 0}
      <p class="empty">Nothing recorded yet. Press Record while the radio is running.</p>
    {:else}
      <div class="scroll">
        <table>
          <thead>
            <tr><th>Name</th><th>Recorded</th><th>Length</th><th>Size</th><th>Actions</th></tr>
          </thead>
          <tbody>
            {#each list.recordings as r (r.id)}
              <tr>
                <td>
                  {r.name}
                  <span class="detail">
                    {#if r.problem}
                      <span class="bad">Can't be played: {r.problem}</span>
                    {:else if r.kind === "audio"}
                      Audio
                    {:else}
                      {#if r.pass}{r.pass.name}, pass at {date.format(new Date(r.pass.time))}<br />{/if}
                      IQ, {formatRate(r.sample_rate!)} around {formatMHz(r.center_freq!, 1000)} MHz
                    {/if}
                  </span>
                </td>
                <td>{date.format(new Date(r.started))}</td>
                <td class="num">{r.seconds === null ? "–" : formatDuration(r.seconds)}</td>
                <td class="num">{formatBytes(r.bytes)}</td>
                <td>
                  <div class="actions">
                    <button
                      aria-label="Play {r.name} ({r.kind})"
                      disabled={r.problem !== null || (r.kind === "iq" && radio.locked === "recording")}
                      onclick={() => play(r)}>Play</button
                    >
                    {#if r.kind === "audio"}
                      <a href={file(r, "audio")} download aria-label="Download {r.name}.wav">Download</a>
                    {:else}
                      <a href={file(r, "data")} download aria-label="Download {r.name}.sigmf-data">
                        Data
                      </a>
                      <a href={file(r, "meta")} download aria-label="Download {r.name}.sigmf-meta">
                        Metadata
                      </a>
                    {/if}
                    {#if mayHaveImages(r)}
                      <button
                        aria-label="Make weather images from {r.name}"
                        disabled={imageJob?.running}
                        onclick={() => makeImages(r)}>Make images</button
                      >
                    {/if}
                    {#if mayHavePackets(r)}
                      <button
                        aria-label="Read packets in {r.name}"
                        disabled={packetJob?.running || radio.packets?.receiving != null}
                        title={radio.packets?.receiving != null ? "Packets are being received" : undefined}
                        onclick={() => radio.readPackets(r.id)}>Read packets</button
                      >
                    {/if}
                    {#if !mayHaveImages(r) && r.pass?.type !== "packet"}
                      <button
                        aria-label="Find SSTV pictures in {r.name} ({r.kind})"
                        disabled={r.problem !== null || job?.running}
                        onclick={() => radio.findPictures(r.id)}>Find pictures</button
                      >
                    {/if}
                    <button
                      aria-label="Delete {r.name} ({r.kind})"
                      disabled={r.id === inUse}
                      title={r.id === inUse ? "It is being played" : undefined}
                      onclick={() => askToDelete(r)}>Delete</button
                    >
                  </div>
                </td>
              </tr>
              {#if job?.recording === r.id}
                <tr>
                  <td colspan="5"><SearchStatus onpictures={showPictures} /></td>
                </tr>
              {/if}
              {#if packetJob?.recording === r.id}
                <tr>
                  <td colspan="5"><PacketStatus onstations={showStations} /></td>
                </tr>
              {/if}
              {#if wanting === r.id || imageJob?.recording === r.id}
                <tr>
                  <td colspan="5">
                    <MeteorStatus missing={wanting === r.id} onimages={showImages} />
                  </td>
                </tr>
              {/if}
              {#if listening === r.id}
                <tr>
                  <td colspan="5">
                    <!-- svelte-ignore a11y_media_has_caption -->
                    <audio
                      controls
                      {@attach (audio: HTMLAudioElement) => void audio.play().catch(() => {})}
                      src={file(r, "audio")}
                      aria-label={r.name}
                      onerror={() => {
                        listening = null;
                        problem = "This browser can't play that file.";
                      }}
                    ></audio>
                  </td>
                </tr>
              {/if}
            {/each}
          </tbody>
        </table>
      </div>
    {/if}
  {/if}
</dialog>

<dialog class="confirm" bind:this={confirmation} aria-labelledby="delete-title">
  <h2 id="delete-title">Delete this {doomed?.kind === "audio" ? "audio" : "IQ"} recording?</h2>
  <p>
    {doomed?.name} ({formatBytes(doomed?.bytes ?? 0)}) will be deleted from the disk. This can't be
    undone.
  </p>
  <form method="dialog">
    <!-- svelte-ignore a11y_autofocus -->
    <button autofocus>Cancel</button>
    <button class="danger" onclick={confirmed}>Delete</button>
  </form>
</dialog>

<style>
  .list {
    width: min(960px, 94vw);
    max-height: 84vh;
  }

  .list[open] {
    display: flex;
    flex-direction: column;
  }

  header,
  form {
    display: flex;
    justify-content: space-between;
    gap: 8px;
  }

  p {
    margin: 0 0 10px;
    color: var(--muted);
  }

  .path {
    overflow-wrap: anywhere;
  }

  .empty {
    padding: 32px 0;
    text-align: center;
  }

  .bad {
    color: var(--bad);
  }

  .scroll {
    overflow-y: auto;
  }

  table {
    width: 100%;
    border-collapse: collapse;
  }

  th {
    position: sticky;
    top: 0;
    background: var(--panel);
    text-align: left;
    font-weight: normal;
    color: var(--muted);
  }

  th,
  td {
    padding: 6px 12px 6px 0;
    border-bottom: 1px solid var(--line);
  }

  td:not(:first-child) {
    white-space: nowrap;
  }

  td:first-child {
    overflow-wrap: anywhere;
  }

  .detail {
    display: block;
    color: var(--muted);
  }

  .actions {
    display: flex;
    align-items: center;
    gap: 10px;
  }

  .actions button:last-child {
    margin-left: auto;
  }

  a {
    color: var(--accent);
  }

  audio {
    width: 100%;
    height: 36px;
  }

  .confirm {
    max-width: 46ch;
  }

  form {
    justify-content: flex-end;
    margin-top: 16px;
  }
</style>
