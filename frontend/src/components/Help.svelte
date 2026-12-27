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
    ["Esc", "Close the details of a station"],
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
    ["Click", "Keep an aircraft, ship or pass highlighted; again to let go"],
    ["Esc", "Let go of it"],
    ["Space, M, R, ?", "As in the Receiver tab"],
  ];
  const SCANNER_KEYS: [string, string][] = [
    ["Click", "Keep a frequency highlighted; again to let go"],
    ["Esc", "Let go of it"],
    ["Space, M, R, ?", "As in the Receiver tab"],
  ];
  const METEOR_KEYS: [string, string][] = [
    ["Click", "Select an echo, in the spectrum or the list; again to let go"],
    ["Esc", "Let go of it"],
    ["Space, M, R, ?", "As in the Receiver tab"],
  ];
  const SENSOR_KEYS: [string, string][] = [
    ["Click", "Show the details of a sensor; again to close them"],
    ["Esc", "Close them"],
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
    <div>
      {@render list(KEYS)}
      <h3 class="next">Names of stations</h3>
      <p>
        Most FM stations send their name, and often a text, along with the sound (RDS). In WBFM they appear below the
        frequency after 2 to 4 seconds, once they have arrived without errors. <b>No station name received</b> is normal if the
        signal is weak, and some stations send none.
      </p>
      <p>
        If the type of programme is strange, set <b>De-emphasis</b> to what is usual where you are: 75 µs in the Americas, 50 µs
        elsewhere. The types have other names there. The station's clock, in the <b>Details</b>, is often wrong.
      </p>
    </div>
    <div>
      <h3>Aircraft, Balloons, Ships and Satellites tabs</h3>
      {@render list(MAP_KEYS)}
      <p>
        <b>Start tracking</b> tunes the radio to 1090 MHz, where aircraft send their position, or to 162
        MHz for ships. For balloons it searches 400 to 406 MHz. <b>Stop tracking</b> goes back to what you were receiving. Changing tabs doesn't
        change what the radio does.
      </p>
      <p>
        Nothing there? Put the antenna near a window or outside, upright. For ships, as high as
        possible and with a view of the water. <b>Each dipole leg</b> at the top of every page says how long
        to make both halves of the antenna for what that page receives. Ships at anchor report only every 3 minutes.
        Weather balloons are often launched only twice a day, shortly before 00 and 12 UTC, and only the Vaisala
        RS41 can be read.
      </p>
      <p>
        On the aircraft map, shapes are kinds of aircraft and colors are altitudes. A weather balloon has the shape of a
        balloon while it rises and of a parachute while it falls, and a cross marks where it will probably land; <b>What the map shows</b>
        below the list explains them. In the details, <b>Received</b> is what an aircraft or balloon sends.
        <b>Inferred</b> is what radiokit makes of it, such as airline, airport and closest approach, and can be
        wrong.
      </p>
      <p>
        <b>Not for navigation.</b> Not every aircraft sends its position, and many boats send nothing. What
        is missing here may still be there.
      </p>
    </div>
    <div>
      <h3>Satellites tab</h3>
      <p>
        Shows where satellites are and when they pass over you. This is <b>calculated</b> from orbit data, so it
        works with the radio stopped, and it doesn't mean that anything is received.
      </p>
      <p>
        On the map, dots show where a satellite goes during its next orbit. The line around it is the area in
        which it is above the horizon: dashed, or solid while you are inside. In the round sky view the edge is
        the horizon and the middle is overhead. Passes above 30° are the good ones.
      </p>
      <p>
        <b>Receive this pass</b> waits until the satellite rises, records until it sets, and goes back to what
        you were receiving. <b>Record its passes</b> does that by itself. If two pass at the same time, the
        satellite further up is recorded; the arrows change the order.
      </p>
      <p>
        For the weather satellites each leg of the antenna is about 52 cm long: flat, opened to 120°, with a
        clear view of the sky.
      </p>
      <p>
        <b>Make images,</b> next to a recording of a weather satellite, uses <b>SatDump</b>, a free program that you
        install yourself. <i>No image found</i> happens often: with a low pass, a poor antenna or the wrong gain.
        <b>Show on the map</b> lays an image under the coastlines. Its place is calculated, so it can be off by some
        kilometers; <b>Move it to fit</b> uses the coastlines to correct that.
      </p>
      <p>
        <b>Packet radio</b> is a choice under the frequency of the ISS: its radio repeats short messages of amateur
        radio stations. Those that send a position appear on the map as ◇. It isn't certain which of the two
        frequencies is in use, and the radio is often off. <b>Read packets</b> does the same with a recording. Anybody
        can send anything, so don't rely on it.
      </p>
      <h3 class="next">Scanner tab</h3>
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
    <div>
      <h3>Meteors tab</h3>
      {@render list(METEOR_KEYS)}
      <p>
        When a meteor burns up about 100 km high, its trail reflects radio waves for a moment. A distant
        transmitter, which the horizon hides, is then heard as a short echo. <b>Start listening</b> retunes the
        radio, and goes on when you leave the page.
      </p>
      <p>
        <b>What it sounds like.</b> Press <b>Play</b>. Most echoes are a short <i>ping</i>, a tone of about 1 kHz
        that fades within a second. Long trails sound like a tone that wavers for several seconds. A whistle
        that falls quickly is the meteor itself. Aircraft make a tone that slides slowly. The details of an echo
        play it again.
      </p>
      <p>
        <b>The antenna.</b> <b>Setup</b> shows how long each leg of the dipole should be, and which way its broad
        side should face. Lay it level, outdoors or at a window, with a free view, and far from computers,
        chargers and LED lamps. This is calculated, so try other positions, too.
      </p>
      <p>
        <b>History</b> shows the echoes per hour. Striped hours are gaps in which nobody listened, not hours
        without meteors. It is kept on this computer.
      </p>
      <p>
        <b>Showers</b> are times of the year in which many meteors come from one direction. The calendar is calculated from
        published lists. If there are more echoes than usual, an active shower is a possible reason, but not a
        proven one.
      </p>
      <p><b>No echoes?</b></p>
      <ul>
        <li>In the evening there are few. Most come in the hours before dawn, all year.</li>
        <li>The transmitter may be off, or too near or far. Try the next one in the list.</li>
        <li>
          Steady lines or a high noise level come from electronics nearby. Move the antenna, and switch
          things off one by one.
        </li>
        <li>The gain may be too low, or so high that the receiver is overloaded. Try 30 to 45 dB.</li>
        <li>The computer went to sleep. Switch off automatic sleep.</li>
      </ul>
      <p>
        <b>What it can't tell:</b> where a meteor was, how bright it was, or which shower it belongs to. It only
        counts echoes and says what each probably was.
      </p>
      <h3 class="next">Sensors tab</h3>
      {@render list(SENSOR_KEYS)}
      <p>
        Lists thermometers, weather stations, tyre pressure sensors and the like. They are decoded by <b>rtl_433</b>, a
        free program that you install yourself. <b>Start listening</b> retunes the radio to one band; <b>Stop
        listening</b> goes back to what you were receiving.
      </p>
      <p>
        <b>Nothing there?</b> That is normal. Most sensors send only every minute or so. Those in tyres are weak, usually
        heard over some tens of meters at most, and many are silent while parked. Try the band that is used where you live.
      </p>
      <p>
        Click a sensor for its details. Name it, or mark it as yours, to keep it in the list. All others are forgotten after ten
        minutes. A strong signal doesn't mean that a sensor is near.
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

  h3.next {
    margin-top: 16px;
  }

  p {
    margin: 10px 0 0;
    color: var(--muted);
  }

  ul {
    margin: 4px 0 0;
    padding-left: 18px;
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
