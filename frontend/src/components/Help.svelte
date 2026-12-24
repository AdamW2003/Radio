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
  const AIRCRAFT_KEYS: [string, string][] = [
    ["Scroll, + / −", "Zoom the map"],
    ["Drag, arrow keys", "Move the map (the keys, when it has the focus)"],
    ["0", "Show all aircraft"],
    ["Click", "Keep an aircraft highlighted; again to let go"],
    ["Esc", "Let go of it"],
    ["Space, M, R, ?", "As in the Receiver tab"],
  ];
  const SCANNER_KEYS: [string, string][] = [
    ["Click", "Keep a channel highlighted; again to let go"],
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
      <h3>Aircraft tab</h3>
      {@render list(AIRCRAFT_KEYS)}
      <p>
        <b>Start tracking</b> tunes the radio to 1090 MHz, where aircraft send their position.
        <b>Stop tracking</b> goes back to what you were receiving. Changing tabs doesn't change what the
        radio does.
      </p>
      <p>
        Nothing there? Put the antenna near a window or outside, upright, with each leg about 6.9 cm
        long. Not every aircraft sends its position.
      </p>
    </div>
    <div>
      <h3>Scanner tab</h3>
      {@render list(SCANNER_KEYS)}
      <p>
        <b>Start scanning</b> takes the radio through a band and lists the frequencies in use.
        <b>Listen</b> stops that and plays one of them. <b>Stop scanning</b> goes back to what you were
        receiving.
      </p>
      <p>
        “12 of 80 looks” means that the radio looked 80 times, briefly, and heard something 12 times. It
        misses short transmissions, so “not heard” doesn't mean unused.
      </p>
      <p>
        “Always on” is often a broadcast, a beacon or interference made by the dongle itself. False
        signals? Lower the gain in the Receiver tab, or move the sensitivity up.
      </p>
    </div>
  </div>
  <form method="dialog"><button>Close</button></form>
</dialog>

<style>
  .columns {
    display: flex;
    gap: 28px;
  }

  .columns > div {
    max-width: 40ch;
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
