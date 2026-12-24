<script lang="ts">
  import { onMount } from "svelte";
  import Help from "./components/Help.svelte";
  import Notices from "./components/Notices.svelte";
  import Sidebar from "./components/Sidebar.svelte";
  import TopBar from "./components/TopBar.svelte";
  import WaterfallPanel from "./components/WaterfallPanel.svelte";
  import { radio } from "./lib/radio.svelte";

  let topBar = $state<TopBar>();
  let panel = $state<WaterfallPanel>();
  let help = $state<Help>();

  onMount(() => {
    radio.connect();
    return () => radio.disconnect();
  });

  $effect(() => {
    // Reading every field makes this run when any of them changes.
    void JSON.stringify(radio.prefs);
    radio.savePrefs();
  });

  function onkeydown(e: KeyboardEvent) {
    const target = e.target as HTMLElement;
    if (e.key === " " && target.closest("button")) return; // presses the button
    if (e.ctrlKey || e.metaKey || e.altKey || target.closest("input, select, textarea, dialog")) {
      return;
    }
    const action = {
      ArrowLeft: () => (e.shiftKey ? panel?.pan(-0.1) : topBar?.step(-1)),
      ArrowRight: () => (e.shiftKey ? panel?.pan(0.1) : topBar?.step(1)),
      ArrowUp: () => radio.setVolume(radio.prefs.volume + 0.05),
      ArrowDown: () => radio.setVolume(radio.prefs.volume - 0.05),
      " ": () => void (radio.audio === "off" ? radio.play() : radio.silence()),
      m: () => radio.toggleMute(),
      "+": () => panel?.zoom(0.6),
      "=": () => panel?.zoom(0.6),
      "-": () => panel?.zoom(1 / 0.6),
      "0": () => panel?.showAll(),
      a: () => (radio.prefs.autoRange = !radio.prefs.autoRange),
      f: () => topBar?.focusFrequency(),
      s: () => void (radio.engine?.running ? radio.stop() : radio.start()),
      "?": () => help?.open(),
    }[e.key];
    if (action) {
      e.preventDefault();
      action();
    }
  }
</script>

<svelte:window {onkeydown} />

<div class="app">
  <TopBar bind:this={topBar} onhelp={() => help?.open()} />
  <main>
    <Notices />
    <WaterfallPanel bind:this={panel} />
  </main>
  <Sidebar />
</div>
<Help bind:this={help} />

<style>
  .app {
    display: grid;
    grid-template: auto minmax(0, 1fr) / minmax(0, 1fr) 264px;
    grid-template-areas: "top top" "main side";
    height: 100vh;
  }

  main {
    grid-area: main;
    display: flex;
    flex-direction: column;
    min-width: 0;
    min-height: 0;
  }
</style>
