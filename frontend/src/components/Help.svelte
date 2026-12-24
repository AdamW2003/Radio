<script lang="ts">
  let dialog: HTMLDialogElement;

  export function open() {
    dialog.showModal();
  }

  const KEYS: [string, string][] = [
    ["Scroll", "Zoom at the pointer"],
    ["Click", "Tune to the nearest step (Shift: exactly there)"],
    ["Drag the channel", "Tune; drag its edges to change the bandwidth"],
    ["Drag elsewhere", "Pan"],
    ["← / →", "Tune one step down / up"],
    ["Shift + ← / →", "Pan"],
    ["+ / −", "Zoom in / out"],
    ["0", "Show the full band"],
    ["A", "Auto range on / off"],
    ["F", "Type a frequency"],
    ["Space", "Play / stop audio"],
    ["M", "Mute / unmute"],
    ["↑ / ↓", "Volume"],
    ["R", "Start / stop recording"],
    ["P", "Show / hide SSTV pictures"],
    ["S", "Start / stop the radio"],
    ["?", "Show this list"],
  ];
  const MAP_KEYS: [string, string][] = [
    ["Scroll, + / −", "Zoom the map"],
    ["Drag, arrow keys", "Move the map (the keys, when it has the focus)"],
    ["0", "Show everything"],
    ["Click", "Keep an aircraft or ship highlighted; again to let go"],
    ["Esc", "Let go of it"],
    ["Space, M, R, ?", "As in the Receiver tab"],
  ];
  const SCANNER_KEYS: [string, string][] = [
    ["Click", "Keep a frequency highlighted; again to let go"],
    ["Esc", "Let go of it"],
    ["Space, M, R, ?", "As in the Receiver tab"],
  ];
</script>

{#snippet list(keys: [string, string][])}
  <table>
    <tbody>
      {#each keys as [key, action] (key)}
        <tr><th scope="row"><kbd>{key}</kbd></th><td>{action}</td></tr>
      {/each}
    </tbody>
  </table>
{/snippet}

<dialog bind:this={dialog} aria-labelledby="help-title">
  <h2 id="help-title">Shortcuts</h2>
  <div class="columns">
    {@render list(KEYS)}
    <div>
      <h3>Aircraft and Ships tabs</h3>
      {@render list(MAP_KEYS)}
      <p>
        <b>Start tracking</b> tunes the radio to 1090 MHz, where aircraft send their position, or to 162
        MHz for ships. <b>Stop tracking</b> goes back to what you were receiving. Changing tabs doesn't
        change what the radio does.
      </p>
      <p>
        Nothing there? Put the antenna near a window or outside, upright. For aircraft, each leg is about
        6.9 cm long; for ships about 44 cm, as high as possible and with a view of the water. Ships at
        anchor report only every 3 minutes.
      </p>
      <p>
        <b>Not for navigation.</b> Not every aircraft sends its position, and many boats send nothing. What
        is missing here may still be there.
      </p>
    </div>
    <div>
      <h3>Scanner tab</h3>
      {@render list(SCANNER_KEYS)}
      <p>
        <b>Start scanning</b> tunes through a band, again and again, and lists the frequencies on which
        something was heard. <b>Stop scanning</b> goes back to what you were receiving.
        <b>Listen</b> tunes to a frequency in the list. Then <b>Resume scanning</b> goes on with the same
        list.
      </p>
      <p>
        Each look is short, so short transmissions are missed. A frequency that isn't listed may still be
        in use.
      </p>
    </div>
  </div>
  <form method="dialog"><button>Close</button></form>
</dialog>

<style>
  .columns {
    display: flex;
    gap: 36px;
  }

  .columns > div {
    max-width: 44ch;
  }

  h3 {
    margin: 4px 0;
    font-size: 13px;
  }

  p {
    margin: 10px 0 0;
    color: var(--muted);
  }

  th {
    text-align: left;
    padding: 4px 20px 4px 0;
    font-weight: normal;
  }

  kbd {
    white-space: nowrap;
    font-family: var(--mono);
    color: var(--accent);
  }

  form {
    margin-top: 12px;
    text-align: right;
  }
</style>
