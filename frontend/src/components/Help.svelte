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
    ["S", "Start / stop the radio"],
    ["?", "Show this list"],
  ];
</script>

<dialog bind:this={dialog} aria-labelledby="help-title">
  <h2 id="help-title">Shortcuts</h2>
  <table>
    <tbody>
      {#each KEYS as [key, action] (key)}
        <tr><th scope="row"><kbd>{key}</kbd></th><td>{action}</td></tr>
      {/each}
    </tbody>
  </table>
  <form method="dialog"><button>Close</button></form>
</dialog>

<style>
  dialog {
    background: var(--panel);
    color: var(--text);
    border: 1px solid var(--line);
    border-radius: 6px;
    padding: 16px 20px;
  }

  dialog::backdrop {
    background: rgb(0 0 0 / 55%);
  }

  h2 {
    margin: 0 0 8px;
    font-size: 15px;
  }

  th {
    text-align: left;
    padding: 4px 20px 4px 0;
    font-weight: normal;
  }

  kbd {
    font-family: var(--mono);
    color: var(--accent);
  }

  form {
    margin-top: 12px;
    text-align: right;
  }
</style>
