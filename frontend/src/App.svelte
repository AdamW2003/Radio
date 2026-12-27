<script lang="ts">
  import { onMount } from "svelte";
  import AircraftTab from "./components/AircraftTab.svelte";
  import BalloonsTab from "./components/BalloonsTab.svelte";
  import Gallery from "./components/Gallery.svelte";
  import MeteorsTab from "./components/MeteorsTab.svelte";
  import MeteorGallery from "./components/MeteorGallery.svelte";
  import Help from "./components/Help.svelte";
  import Notices from "./components/Notices.svelte";
  import PlaybackBar from "./components/PlaybackBar.svelte";
  import RecordingBar from "./components/RecordingBar.svelte";
  import ScannerTab from "./components/ScannerTab.svelte";
  import ScanStrip from "./components/ScanStrip.svelte";
  import SatellitesTab from "./components/SatellitesTab.svelte";
  import SensorsTab from "./components/SensorsTab.svelte";
  import ShipsTab from "./components/ShipsTab.svelte";
  import Recordings from "./components/Recordings.svelte";
  import Sidebar from "./components/Sidebar.svelte";
  import SstvPanel from "./components/SstvPanel.svelte";
  import StationStrip from "./components/StationStrip.svelte";
  import TopBar from "./components/TopBar.svelte";
  import WaterfallPanel from "./components/WaterfallPanel.svelte";
  import { balloonHighlight, channelHighlight, echoHighlight, highlight, satelliteHighlight, sensorHighlight, shipHighlight, type Highlight } from "./lib/highlight.svelte";
  import { radio, type Tab } from "./lib/radio.svelte";

  let topBar = $state<TopBar>();
  let panel = $state<WaterfallPanel>();
  let help = $state<Help>();
  let recordings = $state<Recordings>();
  let gallery = $state<Gallery>();
  let weather = $state<MeteorGallery>();
  let aircraft = $state<AircraftTab>();
  let balloons = $state<BalloonsTab>();
  let ships = $state<ShipsTab>();
  let satellites = $state<SatellitesTab>();

  onMount(() => {
    radio.connect();
    return () => radio.disconnect();
  });

  $effect(() => {
    // Reading every field makes this run when any of them changes.
    void JSON.stringify(radio.prefs);
    radio.savePrefs();
  });

  function toggleRadio() {
    if (radio.engine?.recording) radio.notice = "Stop the recording before stopping the radio.";
    else void (radio.engine?.running ? radio.stop() : radio.start());
  }

  function onkeydown(e: KeyboardEvent) {
    const target = e.target as HTMLElement;
    if (e.key === " " && target.closest("button")) return; // presses the button
    if (document.querySelector("dialog[open]")) return;
    if (e.ctrlKey || e.metaKey || e.altKey || target.closest("input, select, textarea, audio")) {
      return;
    }
    const common = {
      " ": () => void (radio.audio === "off" ? radio.play() : radio.silence()),
      m: () => radio.toggleMute(),
      r: () => void radio.toggleRecording(),
      "?": () => help?.open(),
    };
    const receiver: Record<string, () => void> = {
      ArrowLeft: () => (e.shiftKey ? panel?.pan(-0.1) : topBar?.step(-1)),
      ArrowRight: () => (e.shiftKey ? panel?.pan(0.1) : topBar?.step(1)),
      ArrowUp: () => radio.setVolume(radio.prefs.volume + 0.05),
      ArrowDown: () => radio.setVolume(radio.prefs.volume - 0.05),
      "+": () => panel?.zoom(0.6),
      "=": () => panel?.zoom(0.6),
      "-": () => panel?.zoom(1 / 0.6),
      "0": () => panel?.showAll(),
      a: () => (radio.prefs.autoRange = !radio.prefs.autoRange),
      f: () => topBar?.focusFrequency(),
      p: () => (radio.prefs.sstvOpen = !radio.prefs.sstvOpen),
      s: toggleRadio,
    };
    const map = (tab: AircraftTab | BalloonsTab | ShipsTab | SatellitesTab | undefined, highlight: Highlight) => ({
      "+": () => tab?.zoom(1.6),
      "=": () => tab?.zoom(1.6),
      "-": () => tab?.zoom(1 / 1.6),
      "0": () => tab?.reset(),
      Escape: () => highlight.clear(),
    });
    const scanner = { Escape: () => channelHighlight.clear() };
    // Only what can be seen reacts.
    const byTab: Record<Tab, Record<string, () => void>> = {
      receiver,
      aircraft: map(aircraft, highlight),
      balloons: map(balloons, balloonHighlight),
      ships: map(ships, shipHighlight),
      satellites: map(satellites, satelliteHighlight),
      scanner,
      meteors: { Escape: () => echoHighlight.clear() },
      sensors: { Escape: () => sensorHighlight.clear() },
    };
    const keys: Record<string, () => void> = { ...common, ...byTab[radio.prefs.tab] };
    const action = keys[e.key];
    if (action) {
      e.preventDefault();
      action();
    }
  }
</script>

<svelte:window {onkeydown} />

<div class="app">
  <TopBar bind:this={topBar} onhelp={() => help?.open()} onrecordings={() => recordings?.open()} />
  <Notices />
  <RecordingBar />
  <PlaybackBar />
  {#if radio.prefs.tab === "receiver"}<ScanStrip /><StationStrip />{/if}
  <!-- Hidden, not removed: the waterfall goes on collecting rows. -->
  <div
    class="receiver"
    role="tabpanel"
    id="view-receiver"
    aria-labelledby="tab-receiver"
    hidden={radio.prefs.tab !== "receiver"}
  >
    <div class="column"><WaterfallPanel bind:this={panel} /></div>
    {#if radio.prefs.sstvOpen}<SstvPanel ongallery={() => gallery?.open()} />{/if}
    <Sidebar />
  </div>
  <div
    class="aircraft"
    role="tabpanel"
    id="view-aircraft"
    aria-labelledby="tab-aircraft"
    hidden={radio.prefs.tab !== "aircraft"}
  >
    {#if radio.prefs.tab === "aircraft"}<AircraftTab bind:this={aircraft} />{/if}
  </div>
  <div
    class="balloons"
    role="tabpanel"
    id="view-balloons"
    aria-labelledby="tab-balloons"
    hidden={radio.prefs.tab !== "balloons"}
  >
    {#if radio.prefs.tab === "balloons"}<BalloonsTab bind:this={balloons} />{/if}
  </div>
  <div
    class="ships"
    role="tabpanel"
    id="view-ships"
    aria-labelledby="tab-ships"
    hidden={radio.prefs.tab !== "ships"}
  >
    {#if radio.prefs.tab === "ships"}<ShipsTab bind:this={ships} />{/if}
  </div>
  <div
    class="satellites"
    role="tabpanel"
    id="view-satellites"
    aria-labelledby="tab-satellites"
    hidden={radio.prefs.tab !== "satellites"}
  >
    {#if radio.prefs.tab === "satellites"}<SatellitesTab
        bind:this={satellites}
        onimages={(pass) => weather?.open(pass)}
        onrecordings={() => recordings?.open()}
      />{/if}
  </div>
  <div
    class="scanner"
    role="tabpanel"
    id="view-scanner"
    aria-labelledby="tab-scanner"
    hidden={radio.prefs.tab !== "scanner"}
  >
    {#if radio.prefs.tab === "scanner"}<ScannerTab />{/if}
  </div>

  <div
    class="meteors"
    role="tabpanel"
    id="view-meteors"
    aria-labelledby="tab-meteors"
    hidden={radio.prefs.tab !== "meteors"}
  >
    {#if radio.prefs.tab === "meteors"}<MeteorsTab />{/if}
  </div>
  <div
    class="sensors"
    role="tabpanel"
    id="view-sensors"
    aria-labelledby="tab-sensors"
    hidden={radio.prefs.tab !== "sensors"}
  >
    {#if radio.prefs.tab === "sensors"}<SensorsTab />{/if}
  </div>
</div>
<Help bind:this={help} />
<Recordings
  bind:this={recordings}
  onpictures={() => gallery?.open()}
  onimages={(pass) => weather?.open(pass)}
/>
<Gallery bind:this={gallery} />
<MeteorGallery bind:this={weather} />

<style>
  .app {
    display: flex;
    flex-direction: column;
    height: 100vh;
  }

  .receiver,
  .aircraft,
  .balloons,
  .ships,
  .satellites,
  .scanner,
  .meteors,
  .sensors,
  .column {
    display: flex;
    flex: 1;
    min-width: 0;
    min-height: 0;
  }

  .aircraft,
  .balloons,
  .ships,
  .satellites,
  .scanner,
  .meteors,
  .sensors,
  .column {
    flex-direction: column;
  }

  [hidden] {
    display: none;
  }
</style>
