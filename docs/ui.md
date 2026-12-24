# Browser interface (`radio ui`)

`radio ui` runs a small web server on your computer and opens a page with a live waterfall.

```bash
uv sync --extra ui            # or: pip install 'radiokit[ui]'
make ui                       # source checkout only; released packages include the page
uv run radio ui --simulate    # virtual radio
uv run radio ui               # choose the source in the browser
uv run radio ui -f 145.8M     # start the dongle right away
```

## Using it

- **Click** a signal to tune to it; the frequency snaps to the tuning step (hold Shift for the
  exact spot). **Drag the highlighted channel** to tune, or **its edges** to change the
  bandwidth. Or type a frequency, or step with **←** and **→**.
- **Scroll** to zoom at the pointer, **drag** elsewhere to pan, **0** for the full band. Hover to
  read frequency and level. Press **?** for all shortcuts.
- Press **Play** to listen. The number next to the volume is the audio waiting in the buffer;
  dropouts are counted there if they happen.
- **Squelch** silences the audio below the marked signal level. It opens at that level and
  closes 3 dB lower, so it doesn't chatter.
- Frequencies are in MHz unless you add a unit: `100.1`, `7100k`, `433.92M`.
- **Auto range** keeps the noise near the bottom of the color scale. Moving *Floor* or
  *Ceiling* turns it off. Colors and range apply to the whole history, not just new rows.
- After retuning, older rows stay at their true frequencies. Parts that were not being received
  then are blank.
- The narrow line at the center frequency is the dongle's DC spike, not a signal. The hardware is
  therefore tuned to one side of what you listen to. *Center* moves the hardware; the receiver
  stays on its frequency if that is still inside the captured band. Tuning outside the band
  moves the hardware by itself.
- FFT size, speed, tuning and mode are shared by all open pages. Colors, range, averaging and volume
  belong to each browser.

### Dongle controls

- **Gain** is automatic or one of the tuner's valid steps. If *Signal is clipping* appears, lower
  it: clipping creates false signals across the whole band.
- **Correction** compensates for the dongle's frequency error, in parts per million.
- **Bias tee** puts 4.5 V on the antenna port, for an amplifier or active antenna that needs it.
  It is off by default, asks for confirmation, and is switched off when the radio stops. It can
  damage a dongle whose antenna connects the center pin to ground.

### Recording

Choose **IQ + audio**, **IQ** or **Audio** next to the **Record** button, then press it (or
**R**). The bar above the waterfall shows the time, the size and the free disk space.

- **IQ** is everything in the captured band, as the dongle delivered it, in a
  [SigMF](https://sigmf.org) file pair. You can tune around in it later. It takes 4.8 MB per
  second at 2.4 MS/s, or 17 GB per hour.
- **Audio** is what you hear, as a 48 kHz WAV file (0.35 GB per hour). Volume and mute don't
  affect it; squelch, tuning and mode do. Nobody has to be listening.
- **While recording IQ, source, sample rate, center, gain and correction are locked**, because one
  file has one set of them. You can still tune and change mode inside the band. The bias tee can
  still be switched, so that power can always be cut. Recording only audio locks nothing.
- Recording goes on when you close the page. It ends when you press **Stop recording**, stop the
  radio or quit `radio ui`; the files are completed in each case, and also if the dongle is
  unplugged. After a crash or power failure, what was written up to then is still playable.
- Recording doesn't start, and stops by itself, with less than 0.5 GB of free disk space.
- If the disk stalls for more than 5 seconds, IQ samples are lost. The bar then shows how many are
  missing, and the gap is annotated in the file.

Files go to `recordings/` in the folder where you started `radio ui`, like those of `radio record`.
Use `--recordings DIR` for another place.

### Playing recordings

**Recordings** lists the SigMF and WAV files in that folder (not in subfolders), with download and
delete. Deleting asks first and is final.

- **IQ recordings** play as if they were being received: the waterfall, tuning, modes and audio all
  work, and you can pause and move around. They are also offered under *Source*. Playback starts
  with the frequency and mode in use when recording started. **Back to …** returns to the radio as
  you left it.
- **Audio recordings** play in the list.

### SSTV pictures

**SSTV** (or **P**) opens a panel that decodes slow-scan television, as sent by the
International Space Station: PD120, PD180 and Robot 36.

> The space station sends pictures only during occasional events, usually a few days long. At all
> other times there is nothing to receive, however good the pass.
> [ARISS](https://www.ariss.org) announces the events.

- The `iss_sstv` preset sets everything up: 145.800 MHz, narrow FM, decoding on. With
  `--simulate`, a virtual station there repeats a test card.
- Decoding is separate from listening. It has its own frequency and demodulator, so you can tune
  elsewhere in the band, change the squelch or mute.
- The picture is drawn as it arrives. The mode is recognized from the code at the start of
  a transmission (VIS), or from the timing of the sync pulses if you tune in late. If the start is too
  noisy, choose the mode yourself.
- When it ends, the picture is decoded once more with the slant and line positions measured over all
  of it, and saved. Pictures that break off are kept as far as they came.
- **Gallery** shows what was received, with time, mode and frequency, which are also stored in the PNG
  files. They are in the `sstv` folder inside the recordings folder.
- **Recordings → Find pictures** searches an IQ or WAV recording, faster than real time. IQ is searched
  at the frequency set in the panel or, if the recording doesn't cover that, at the frequency
  that was being listened to. To decode a WAV file from elsewhere, copy it into the recordings
  folder, or use `radio decode sstv --file pass.wav`.

### Space station passes

The same panel shows when the station is above your horizon: a countdown, the highest elevation, the
direction it moves in and the Doppler shift. **A pass doesn't mean pictures**; see above.

- **Type in your location** (`51.48`, or `0.13 W`). It is stored in
  `~/.config/radiokit/station.json`, readable only by you, and never sent anywhere or written into
  recordings. **Forget it** removes it. If you open radiokit to your network with `--host`,
  others there can see it in the page.
- **Orbit data** comes from [CelesTrak](https://celestrak.org). It is downloaded once you have
  entered a location, then about twice a day while `radio ui` runs, and never more often than every
  two hours, as their [usage policy](https://celestrak.org/usage-policy.php) asks. After
  a refusal nothing more is requested until you press **Update orbit**.
- Without a connection the stored data is used. Its age is shown; after a week, times may be off
  by minutes.
- **Doppler:** the signal arrives up to 3.4 kHz high at the start of a pass and as much too low at the end.
  With a dongle on 145.800 MHz, SSTV decoding follows it by itself. Listening doesn't need to: the
  shift fits in the 20 kHz channel of the `iss_sstv` preset.
- **Record passes automatically** records IQ at 1.024 MS/s (about 1.3 GB per pass) from just before
  the station rises until just after it sets. It uses the radio that is running, or else the
  dongle, and afterwards goes back to what you were receiving. It never interrupts a recording of
  yours. `radio ui` has to be running and the computer awake; the page may be closed.

### Aircraft

The **Aircraft** tab decodes ADS-B on 1090 MHz: messages in which aircraft send their address, callsign, position,
altitude and speed. Changing tabs never changes what the radio does.

- **Start tracking** retunes the radio (2 MS/s, gain 49.6 dB). **Stop tracking** goes back to the source,
  frequency, mode and gain from before. Using the radio for something else, such as a preset, also ends tracking. Neither works
  while IQ is recorded.
- One dongle does one thing at a time. **Listen to airband** therefore ends tracking and opens the receiver; the map then
  shows the last picture, marked *Not live*. During an automatically recorded pass tracking is *Paused*.
- Voice carries neither a position nor an identity, so nothing connects a transmission with an aircraft on the map.
- **Positions** need two messages, or one if an earlier position is known, so an aircraft is often listed before it is on the
  map. Some never send one: they are marked *no position*. Positions on the ground need your location.
- **The table** is sorted by distance and stays in order while you point at it. Altitude is barometric. Speed is over
  the ground, unless marked *air*.
- An aircraft fades 15 seconds after its last message and disappears after 60.
- **The map** is centered on your location, and on the aircraft if you haven't entered one or if they are far from it, as the
  simulated ones may be. If a highlighted aircraft is outside the view, an arrow at the edge points to it.
- **Nothing is looked up online.** Coastlines and borders come with radiokit and are rough. Your location is only used
  on this computer.
- An IQ recording made at 1090 MHz with exactly 2 MS/s shows its aircraft when it is played.
- On the command line: `radio decode adsb --preset adsb_1090`, with `--json` for all fields.

### Scanner

The **Scanner** tab sweeps a band and lists the channels on which it heard something. Laws on listening differ by
country: see the [legal note](../README.md#radiokit).

| Band | Range | Channels | Mode, bandwidth |
|---|---|---|---|
| Airband | 118–137 MHz | 8.33 and 25 kHz | AM, 8 kHz |
| FM broadcast | 87.5–108 MHz | Every 100 kHz, stations 200 kHz apart | WBFM, 200 kHz |
| 2 m amateur | 144–148 MHz | 12.5 kHz apart, on a 2.5 kHz raster | NBFM, 12.5 kHz |
| Marine VHF | 156–162.05 MHz | 25 kHz | NBFM, 16 kHz |
| PMR446 | 446.0–446.2 MHz | 12.5 kHz | NBFM, 12.5 kHz |
| Custom | up to 60 MHz | from the mode | AM, NBFM or WBFM |

- **Start scanning** retunes the radio. **Stop scanning** goes back to the source, frequency, mode and gain from before.
  Using the radio for something else, such as a preset, also ends it. Scanning is refused while something is recorded or a
  recording is played. During an automatically recorded pass it is *Paused*.
- **Heard: 15% (12 of 80 looks)** means what it says. Each look lasts about 50 ms, so this isn't the share of time in which the
  channel is used. Short transmissions are missed, and *not heard* doesn't mean unused.
- **Airband names aren't frequencies.** The 8.33 kHz channel called 124.360 is at 124.3583 MHz. The list shows the
  frequency to tune to first, and the name beside it.
- **Always on** means heard in at least 95% of 20 or more looks: often a broadcast, a beacon or interference made by the
  dongle itself. radiokit can't tell which.
- **Sensitivity** is how far above the noise a signal must be. With 10 dB, noise alone gives no false signals.
  *Signal is clipping* does: lower the gain in the Receiver tab, which doesn't stop scanning. Scanning
  starts with 30 dB (FM broadcast: 20 dB), and remembers your change for each band.
- **Listen** ends scanning, tunes to the channel and plays it. The results stay, marked *Not live*, until you clear them or
  scan another band. They are kept in memory only.
- A band narrower than what the dongle receives at once, such as PMR446, is watched without a pause.
- There is no SSB in a custom range: it has no carrier from which to measure the frequency.

### Status

The bottom bar shows **Dropped samples** (lost between the dongle and radiokit, so missing for
everything) and **Rows/s**. *Behind* appears if this computer cannot process the signal in real
time; choose a lower sample rate.

## Who can connect

By default only this computer can. Requests from other websites are refused, even though they
run in the same browser: the server checks that the `Host` and `Origin` headers are its own.

`--host 0.0.0.0` opens it to your network. **There is no password**, so anyone who can reach the
port can control the radio. Browsers can then connect by IP address; to use a name as well, add
it with `--allow-host shack.local`.

## How it works

```mermaid
flowchart LR
    SRC["SampleSource"] --> ENG["Engine thread<br/>applies commands<br/>between blocks"]
    ENG -->|"bounded queue"| SPEC["Spectrum thread<br/>WaterfallBuilder → uint8 rows"]
    ENG -->|"bounded queue (5 s)"| REC["Recording thread<br/>SigMF and WAV files"]
    AUD -->|"bounded queue"| REC
    ENG -->|"bounded queue (3.5 s)"| TV["SSTV thread<br/>FM → lines → PNG"]
    TV --> HUB
    ENG -->|"bounded queue"| AIR["Aircraft thread<br/>PPM → messages → tracks"]
    AIR --> HUB
    ENG -->|"bounded queue"| SCAN["Scanner thread<br/>looks → channels"]
    SCAN --> HUB
    ENG -->|"bounded queue"| AUD["Audio thread<br/>Demodulator → 48 kHz"]
    SPEC --> HUB["Hub"]
    AUD --> HUB
    HUB -->|"audio first; rows bounded,<br/>acknowledged"| WS["WebSocket<br/>in a Web Worker"]
    WS -->|rows| TEX["Ring-buffer texture<br/>shader: placement, dB range, colors"]
    WS -->|audio| JIT["AudioWorklet<br/>jitter buffer"]
```

- **The engine is the only reader of the source** and never waits for anything downstream.
  Blocks are about 14 ms. The dongle's USB queue holds 3 s.
- **Nothing is unbounded.** A slow spectrum thread skips old blocks; a slow browser skips old
  rows. Browsers acknowledge rows and at most 32 are in flight, so a slow one doesn't build up
  a delay in network buffers either.
- **Recording comes first.** It gets each block before the other consumers, has the longest
  queue and is the only thread that writes to disk, so a slow disk delays nothing else.
- **SSTV lines keep their place.** If samples are lost, the decoder is given silence of the same
  length, so a gap costs the lines it falls in and nothing after them.
- **Aircraft messages must be right.** Only messages whose 24-bit checksum fits are used; none are repaired. A
  position that would need an impossible speed is dropped. At most 300 aircraft are kept, and browsers get one picture per second.
- **A look is taken only when the tuner has settled.** Scanning retunes in steps narrower than the received band, and skips
  25 ms after the first block labelled with the new frequency: on one dongle (R820T, 2.4 MS/s, 60 retunes), samples from
  before turned up for as long as 13.7 ms after it. Then 54 ms are measured. Every channel belongs to exactly one step, so
  overlaps don't count twice, and the DC spike is put between channels. A sweep of the airband takes 0.8 s simulated and 1.2 s
  with that dongle.
- **Scanning isn't tuning.** The rest of the interface keeps seeing the settings from before, audio is silent, and the
  waterfall gets nothing. Browsers get at most two updates per second, with at most 300 channels.
- **Channel spacings** come from CAA [CAP 1573](https://caa.co.uk/publication/download/16199) (airband),
  [ITU-R BS.412](https://www.itu.int/rec/R-REC-BS.412/en) (FM), the band plans of
  [IARU Region 1](https://www.irts.ie/dnloads/IARU-R1-Bandplan-VHF-2020.pdf) and the [ARRL](http://www.arrl.org/band-plan)
  (2 m), 47 CFR 80.371 (marine) and [ECC/DEC/(15)05](https://docdb.cept.org/document/448) (PMR446).
- **Files are found, never addressed.** The names a browser sends are looked up among the files
  in the recordings folder, so a request can't reach anything outside it. Links are ignored.
- **Every block carries the frequency it was received at.** After a retune, blocks still in the
  USB queue are drawn at the old frequency, and no row mixes the two.
- **Audio never passes through the page.** The worker that owns the WebSocket hands it straight
  to the audio thread, so slow drawing cannot interrupt it. The buffer there holds about 80 ms
  and adds 30 ms after each dropout. The dongle's clock and the sound card's differ slightly;
  playback speed is adjusted by up to 0.5% to keep the buffer level.
- **Tuning doesn't rebuild anything.** Only the oscillator changes, without a phase jump. A new
  mode or bandwidth needs new filters; they are warmed up on the last 40 ms of signal and
  cross-faded in.
- **Lost samples become silence** of the same length, so the sound stays in step with time.
- **A refused setting isn't fatal.** The engine reopens the dongle with the settings that worked.
- **No digital offset tuning.** `lo_offset_hz` shifts a whole stream circularly, which would
  draw one edge of the band at the wrong frequency. The engine converts it into a hardware
  tuning offset instead (see `radiokit/server/config.py`).
- **Passes are calculated locally** with [Skyfield](https://rhodesmill.org/skyfield/), once an hour.
- The message format is documented in `radiokit/server/protocol.py`.

## Working on the frontend

```bash
uv run radio ui --simulate --no-open    # terminal 1
cd frontend && npm install && npm run dev   # terminal 2: hot reload, forwards /ws and /api
make check-ui                           # type check, unit tests, browser smoke test
```

`frontend/src/assets/map.json` is made by `scripts/make_map.py` from [Natural Earth](https://www.naturalearthdata.com)
data, which is in the public domain. The page loads it when the Aircraft tab is first opened.
