# radiokit

A clean, tested Python foundation for working with an **RTL-SDR Blog V3** on Linux:
**acquire** IQ from the dongle, **record** it to SigMF without dropping samples, **play it back**
as if it were live, **look at it** (spectrum, waterfall, band scan), **demodulate** it
(WBFM, NBFM, AM, USB/LSB) and **decode** it with plug-in decoders, including ADS-B from
aircraft, AIS from ships, weather balloons (RS41 radiosondes), and SSTV pictures and packet radio (APRS) as sent by the International Space Station. All of it works from the command line, from Python, and
most of it in a [browser interface](#browser-interface).

It is also a base to build on (weather satellites, ISM sensors, pagers, scanners…). Hardware is just one interchangeable source, so every part works on a machine without a
dongle: there is a synthetic "virtual radio" and there are sample recordings.

**Just want to use the radio?** Go to [Browser interface](#browser-interface).

> **Receive only.** radiokit never transmits (the V3 can't). **Legal note:** laws on receiving
> and decoding transmissions vary by country. Decoding encrypted, cellular, private pager or
> other non-public traffic, or disclosing what you hear, may be illegal where you live. You are
> responsible for how you use this software.

---

## Quickstart (≈10 minutes)

You need Linux, an RTL-SDR Blog V3 and its antenna, and an FM broadcast station you can
receive. Commands are run from the repository root.

```bash
# 1. One-time system setup: blacklists the DVB-T driver, installs udev rules, builds the
#    rtl-sdr-blog librtlsdr, installs uv + Python deps, and PortAudio for sound.
#    Uses sudo. See docs/linux-setup.md for the manual steps.
scripts/setup-linux.sh
#    → unplug and replug the dongle (log out/in if you were added to 'plugdev')

# 2. Check everything is in order, then list the dongle
uv run radio doctor
uv run radio devices

# 3. Record 10 s of an FM station (use a strong local station's frequency)
uv run radio record --preset fm_broadcast --freq 100.1M --duration 10s -o recordings/fm

# 4. Play it back through the speakers (or write a WAV with -o fm.wav)
uv run radio play recordings/fm.sigmf-meta --demod wbfm
#    Americas/South Korea: add --deemph 75

# 5. See its spectrum and waterfall (a window; or -o fm.png to save a picture)
uv run radio spectrum --file recordings/fm.sigmf-meta

# 6. Or do all of this in the browser: see "Browser interface" below
make ui                      # once, and after each update
uv run radio ui -f 100.1M

# 7. Run the test suite
make test            # or: uv run pytest
```

Tip: `source .venv/bin/activate` lets you type `radio …` instead of `uv run radio …`.

**First time with a real dongle?** Go through [docs/dongle-checklist.md](docs/dongle-checklist.md)
once. It has the commands, the expected results, and what has been confirmed so far.

**No dongle?** Every live command accepts `--simulate`, which uses a virtual radio with FM
stations at 88.5, 94.9, 99.5, 100.1 and 104.3 MHz, AM airband at 121.5 MHz, NBFM at
146.52 MHz, five more airband stations that transmit now and then (119.1, 124.2, 124.2083, 129.425 and
134.975 MHz), an SSTV station that repeats a test card at 145.8 MHz, packet radio at 145.825 and 437.825 MHz, an OOK sensor at 433.92 MHz
and a CW carrier at 7.1 MHz. The bundled recordings
in [`data/samples/`](data/samples) work with every file-based command:

```bash
uv run radio listen --preset fm_broadcast --simulate
uv run radio play data/samples/fm_broadcast_synthetic.sigmf-meta -o fm.wav
uv run radio decode ook --file data/samples/ism433_ook_synthetic.sigmf-meta
uv run radio decode sstv --file data/samples/sstv_robot36_wikipedia.wav -O output=pictures
uv run radio scan --start 88M --stop 108M --step 2M --simulate --plot scan.png
```

## Browser interface

A complete receiver in your browser: see a whole band at once, click a signal to hear it, record it,
and decode pictures from the space station.

![The browser interface receiving a real FM station on 104.8 MHz: spectrum on top, waterfall below,
and the radio's controls on the right](docs/images/ui.png)

**Contents:** [Start it](#start-it) · [Your first station](#your-first-station) ·
[The screen](#the-screen) · [Tuning](#tuning) · [Antenna length](#antenna-length) ·
[Gain](#gain) · [Recording](#recording) · [Space station](#space-station-pictures-and-passes) · [Satellites](#satellites) ·
[Shortcuts](#shortcuts) · [Where your files are](#where-your-files-are) ·
[If something is wrong](#if-something-is-wrong)

### Start it

Once, and again after updating radiokit (needs Node.js 22.12 or newer):

```bash
make ui
```

Then, each time, from the repository folder:

| Command | What happens |
|---|---|
| `uv run radio ui -f 100.1M` | Uses the dongle and tunes to 100.1 MHz right away |
| `uv run radio ui` | Opens the page; choose the source there |
| `uv run radio ui --preset airband` | Uses the dongle with a ready-made setup |
| `uv run radio ui --simulate` | A virtual radio: works without a dongle |

Your browser opens <http://127.0.0.1:8073>. If it doesn't, open that address yourself. It has
been tested in Chromium (the base of Chrome and Edge); Firefox should work but hasn't been tested. **Closing the page doesn't stop the radio**; press **Ctrl+C** in the
terminal to quit.

Only one program can use the dongle at a time, so close other SDR programs first.

### Your first station

1. Connect the antenna and the dongle. For FM broadcast, set each leg of the dipole to about 71 cm.
2. Run `uv run radio ui`. On the right, set **Source** to *RTL-SDR dongle* and **Preset** to
   *fm_broadcast*. Press **Start radio** if it isn't running.
3. Type the frequency of a local station at the top, such as `104.8`, and press Enter.
4. Press **Play**. You should hear it at once.
5. If *Signal is clipping* appears, untick **Automatic gain** and set **Gain** to about 30 dB.
6. In the Americas and South Korea, use the preset *fm_broadcast_us* instead.

### The screen

- **Top bar:** the tabs *Receiver*, [*Aircraft*](#aircraft), [*Balloons*](#weather-balloons), [*Ships*](#ships), [*Satellites*](#satellites), [*Scanner*](#scanner) and [*Meteors*](#meteors), frequency, tuning step, mode, Play, volume, Record,
  Recordings and SSTV.
- **Spectrum** (upper graph): how strong each frequency is right now. Peaks are signals.
- **Waterfall** (below): the same over time. The newest is at the top, warm colors are strong.
- **Highlighted channel:** what you are listening to.
- **Thin line in the middle of the band:** made by the dongle itself. It isn't a signal.
- **Right side:** *Radio* (source, sample rate, gain), *Receiver* (signal level, squelch, bandwidth) and
  *Display* (colors, speed). Scroll it to see everything.
- **Bottom bar:** *Dropped samples* should stay at 0, *Rows/s* at about 30.

### Tuning

- **Click a signal** to tune to it, or **drag the highlighted channel**. Drag its edges to change the bandwidth.
- **Scroll** to zoom in, **drag** the background to move sideways, press **0** to see everything again.
- **← / →** move one step. The step is chosen next to the frequency.
- You can type `100.1` (MHz), `7100k` or `433.92M`.
- You see 2.4 MHz at a time. Tuning further away moves the whole view by itself.

Choose the **mode** that fits the signal; the wrong one sounds like noise or garble:

| Mode | For | Preset |
|---|---|---|
| WBFM | Broadcast radio, 88–108 MHz | *fm_broadcast* |
| AM | Aircraft, 118–137 MHz | *airband* |
| NBFM | Amateur radio, walkie-talkies, the space station | *ham_2m_nbfm*, *iss_sstv* |
| USB / LSB | Shortwave voice, below 30 MHz (V3 only, with a long wire) | *hf_direct* |

**Squelch** silences the noise between transmissions, which helps on airband and amateur radio. Tick it and
move the slider just above the level shown when nobody is talking. Leave it off for broadcast radio.

### Antenna length

Set **each leg** of the dipole to 7130 ÷ frequency in MHz, in centimeters. A few centimeters
don't matter, except for aircraft. Every page of the browser interface shows the length for what it receives, as
*Each dipole leg*.

| Receiving | Frequency | Each leg |
|---|---|---|
| FM broadcast | 100 MHz | 71 cm |
| Airband (voice) | 125 MHz | 57 cm |
| Amateur radio (2 m), space station | 146 MHz | 49 cm |
| Ships (AIS), marine radio | 162 MHz | 44 cm |
| Weather balloons | 403 MHz | 17.7 cm |
| Sensors, remote controls, space station (packet radio, 70 cm) | 434 MHz | 16 cm |
| Aircraft positions (ADS-B) | 1090 MHz | 6.5 cm |

Near a window or outside is best, away from computers. Hold it upright first, then try it flat.

### Gain

- Too little gain and weak signals disappear; too much and false signals appear everywhere.
- **Automatic gain** is a good start, but it can overload near a strong station. When *Signal is
  clipping* appears, untick it and lower the gain until the message goes away. 20–30 dB suits strong
  FM stations, 40 dB or more weak signals.
- **Correction** is only needed if every station is off by the same small amount.
- **Leave the bias tee off.** It puts 4.5 V on the antenna port, for amplifiers that need it, and can damage the
  dongle with other antennas. The antenna that comes with the V3 doesn't need it.

### Recording

Choose what to record next to **Record**, then press it, or **R**. Press again to stop.

| Choice | What you get | Size per hour |
|---|---|---|
| Audio | What you hear, as WAV | 0.35 GB |
| IQ | The whole band. You can tune around in it later | 17 GB at 2.4 MS/s |
| IQ + audio | Both | |

- While IQ is recorded, sample rate, center and gain are locked. You can still tune inside the band.
- Recording continues when you close the page. It stops by itself when the disk is nearly full (0.5 GB left).
- **Recordings** lists everything, to play, download or delete. An IQ recording plays like a live radio, with
  pause and rewind; **Back to the dongle** returns to live reception.

### Space station pictures and passes

> The International Space Station sends pictures (SSTV) **only during occasional events**. On all other days
> a pass brings nothing to see, and that isn't a fault. [ARISS](https://www.ariss.org) announces the events.

**To receive pictures:** set each leg to 49 cm, put the antenna outside with a clear view of the sky, and choose the
preset *iss_sstv*. The **SSTV** panel opens, and pictures appear there line by line. They are saved in the
**Gallery**. To try it now, use `--simulate`: a virtual station sends a test card.

**To see when the station passes:** open **SSTV** and type in your location (such as `51.5` and `-0.13`). You get a
countdown, the highest elevation and the direction. Passes above 30° are the good ones. Your location is
stored only on this computer and never sent anywhere.

**To record passes without being there:** tick **Record passes automatically**. `radio ui` must be running and the
computer awake. Each pass takes about 1.3 GB, and afterwards the radio goes back to what it was receiving.

**To look for pictures in a recording:** **Recordings → Find pictures**. This also works for WAV files that you copy
into the recordings folder.

### Aircraft

Most airliners, and many smaller aircraft, send their position on 1090 MHz (ADS-B). The **Aircraft** tab shows them on
a map and in a table.

1. Set each leg of the dipole to about 6.5 cm. Hold it upright, near a window or outside: these signals don't pass
   through buildings well.
2. Open **Aircraft** and press **Start tracking**. This retunes the radio. **Stop tracking** goes back to what you were
   receiving.
3. Enter your location if you want range rings and distances. It is stored only on this computer.

Point at an aircraft in the table to see it on the map, or the other way around. Click to keep it highlighted. A dash means
that the aircraft hasn't sent the value. To try it without a dongle, use `--simulate`.

The map also shows airports, runways, cities and lakes, more of them the closer you zoom in. The color of an aircraft and
of the line behind it is its altitude, and the shape is its kind. *What the map shows*, at the bottom of the list, explains
all of it.

Below the table are the details of the highlighted aircraft, in two parts:

- **Received from the aircraft:** what it sends, including its kind, squawk, what the autopilot is set to, and emergencies.
- **Inferred by radiokit:** what follows from that. Its airline, country and, for aircraft from the United States,
  registration; whether it is climbing or turning; which airport or runway it is probably going to; where to look for
  it; and when it will be closest to you if it goes straight on. These are calculations and guesses, and can be wrong.

With none highlighted there is an overview instead: the nearest, highest and fastest, and how far you receive.

**Listen to airband** stops tracking and switches to aircraft voice: the radio can do only one at a time, so the map
stops updating. Type in the frequency of your local tower or approach; the preset's 121.5 MHz is the emergency channel
and usually silent. Nothing in a voice transmission tells which aircraft on the map it comes from.

The map is rough, works offline and isn't meant for navigation.

### Weather balloons

Weather services launch balloons that carry a radiosonde: a small transmitter that sends its position, altitude, temperature and humidity
every second. The **Balloons** tab shows them on a map and in a table, for the whole flight of about two hours: up to 30 km or more, where the
balloon bursts, and back down on a parachute. Only the Vaisala RS41 can be read. It is the most common one, but some countries use other types.

1. Set each leg of the dipole to 17.7 cm. Hold it upright, outside or at a window. High up, a balloon can be received from more than 200 km away.
2. Open **Balloons** and press **Start tracking balloons**. This retunes the radio. **Stop tracking** goes back to what you were receiving.
3. The radio first searches the band from 400.15 to 406 MHz, which takes about 10 seconds, and then stays where most balloons are. If it finds none,
   it goes on searching. If you know the frequency, type it in next to **Only at**.
4. Enter your location if you want distances, and the direction to look in. It is stored only on this computer.

**Nothing there?** That is normal for most of the day. Many stations launch only about twice, often shortly before 00 and 12 UTC. Leave it running.

Point at a balloon to see everything it sends, and apart from that what radiokit infers: whether it is rising, has burst or is falling,
the highest altitude, and where it will probably land. Temperature and humidity can take most of a minute to appear, because the sonde sends the calibration for them in 51
pieces. A balloon that isn't received any more stays for 3 hours at its last position. Military sondes encrypt what they send: they are listed as
*encrypted*, without a position. To try it without a dongle, use `--simulate`: one of the balloons bursts within a minute.

**Where will it land?** The cross on the map is an estimate, and the areas around it show how sure that is: half of 1000 simulated flights end in the inner
one, 9 of 10 in the outer one. They use the winds that the balloon has measured itself, and nothing from the internet. In a test with 30 real flights,
the estimate was typically 4 km off right after the burst, and 1 km when the sonde was down to 6 km. Before the burst it is only a rough guess, tens of km off,
because nobody knows when the balloon will burst. It works best if you receive the balloon from low altitude on. Don't climb, trespass or go near roads,
rails or power lines for a sonde, and don't rely on the estimate for anybody's safety.

### Ships

Larger ships, and some smaller boats, send their position, course and name on two channels near 162 MHz (AIS). The **Ships** tab
shows them on a map and in a table.

> **Not for navigation or avoiding collisions.** Many boats don't send AIS, and a receiver misses messages. A ship missing from the
> map doesn't mean the water is empty. What is shown is what the ships sent: it is typed in or set up on board, and can be wrong or faked.

1. Set each leg of the dipole to about 44 cm. Hold it upright, as high as possible and with a view of the water: hills and houses
   in between block these signals.
2. Open **Ships** and press **Start tracking ships**. This retunes the radio. **Stop tracking** goes back to what you were receiving.
3. Be patient. Ships at anchor report only every 3 minutes, and names come every 6 minutes. Until then the table shows the ship's
   number (MMSI) and *name not known yet*.
4. Enter your location if you want range rings and distances. It is stored only on this computer.

Point at a ship to see its callsign, destination, status, size and draught. **What the symbols mean** explains the shapes: ships under
way, ships that aren't moving, buoys and lights, base stations and rescue aircraft. To try it without a dongle, use `--simulate`.

The coastline is simplified, so ships in ports and rivers can appear on land. Far from the sea, a port or a busy river there is nothing to receive. Whether you may
receive this, and what you may do with it, depends on where you live: see the [legal note](#radiokit) at the top.

### Satellites

The **Satellites** tab shows where the space station and the weather satellites Meteor-M N2-3 and N2-4 are, when they pass over you, and
records their passes.

> **Positions are calculated, not received.** They come from orbit data, so the map works without a dongle. A pass means that a satellite
> could be heard, not that it sends anything.

1. Open **Satellites** and type in your location (such as `51.5` and `-0.13`). It is stored only on this computer and never sent anywhere.
   radiokit then downloads the orbits from [CelesTrak](https://celestrak.org), about twice a day.
2. The bar at the top counts down to the next pass. The list has the following ones; those above 30° are marked *high* and are the ones
   worth waiting for.
3. Point at a pass to see its way across the sky, and the satellite on the map. The edge of the round plot is the horizon, the middle is
   overhead. North is up and east is right, as on the map.

On the map, dots show the path of the next orbit. The line around a satellite is the area in which it is above the horizon: dashed, or
solid while you are inside. Directions from *You* are true, so the map tells where to point an antenna.

**To receive a pass:**

1. Prepare the antenna. For Meteor-M (137 MHz), each leg of the dipole is about 52 cm long. Lay it flat, open it to 120°, and give it a clear
   view of the sky. For the space station (145.8 MHz) each leg is about 49 cm.
2. Start the radio and set the [gain](#gain): it can't be changed during the pass.
3. Choose the pass in the list and press **Receive this pass**. radiokit waits until the satellite rises, records until it sets, and goes
   back to what you were receiving. Next to the button is the size: about 1.8 GB for 15 minutes.
4. During the pass, watch **Signal**. *Nothing above the noise* in the middle of a high pass means that the antenna, the frequency or the
   satellite is silent.

**To record passes by themselves,** tick **Record its passes** for a satellite and choose how high they have to get. radiokit must be
running and the computer awake. If two satellites pass at the same time, the one further up in the list of satellites is recorded; the
arrows change the order. radiokit never deletes recordings, so look at the free space now and then.

**To make images from a recording,** radiokit uses [SatDump](https://github.com/SatDump/SatDump), a free program that you install
yourself: get it from [its releases page](https://github.com/SatDump/SatDump/releases). radiokit finds it when `satdump version` works in a
terminal. Everything else works without it.

1. Open **Recordings** and press **Make images** next to a recording of a Meteor-M satellite. The radio can go on meanwhile.
2. Press **Show images**. Each channel sees something else, such as visible light or heat, and SatDump combines some of them into colors. All
   images are kept under **Weather images** in the *Satellites* tab.
3. Press **Show on the map** to lay an image under the coastlines. The page measures how far its coastlines are from those of the map, and
   **Move it to fit** corrects that.

*No image found* happens often, above all at the beginning. The usual causes are a low pass, the antenna or the gain.

**To see who talks through the space station,** choose **Packet radio** as the frequency of the ISS and receive a pass. Its radio repeats short
messages (packets) of amateur radio stations. They are listed under **Packet radio**, and stations that send their position appear on the map
as ◇. **Read packets,** in *Recordings*, does the same with a recording.

> **Which frequency?** In December 2026 sources disagree: [ARISS](https://www.ariss.org/current-status-of-iss-stations.html) lists 437.825 MHz as
> active while the radio is being tested, others the usual 145.825 MHz. If you hear nothing in a high pass, try the other one. Often the radio
> is switched off altogether. Each leg of the antenna is about 16 cm long for 437.825 MHz and 49 cm for 145.825 MHz.

Anybody can send anything under any name, so don't rely on these positions and messages.

A recording doesn't contain your location, but its times tell somebody who knows about orbits roughly where it was made.

### Scanner

The **Scanner** tab sweeps a band and lists the frequencies on which it heard something, and how often.

1. Open **Scanner** and choose a **Band**: airband, FM broadcast, the 2 m amateur band, marine VHF, PMR446 or a range of your
   own, up to 60 MHz wide.
2. Press **Start scanning**. This retunes the radio, again and again, so there is no sound meanwhile. **Stop scanning** goes back
   to what you were receiving.
3. Press **Listen** next to a frequency to hear it. **Resume scanning** then goes on with the same list; stopping after that goes
   back to the frequency you listened to.

**What it can't tell:** it looks at each frequency for a twentieth of a second, about once a second, and misses short
transmissions. *12 of 80 looks* means exactly that, not 15% of the time, and a frequency that isn't listed may still be in use.
*Always on* is often a broadcast, a beacon or interference made by the dongle itself. The scanner doesn't know who is transmitting.

**Too many entries?** If *Signal is clipping* appears, lower the gain first: overload invents signals. Then move **Sensitivity**
to the right. **Ignore** hides an entry until you close the page.

What you may listen to depends on where you live: see the [legal note](#radiokit) at the top.

### Meteors

The **Meteors** tab listens for meteors. When one burns up, its trail reflects a distant transmitter for a moment, and radiokit detects that
short echo, a *ping*. This works day and night, and through clouds.

1. Open **Meteors**, then **Setup**, and choose a **transmitter**. With your location, they are sorted by how well they suit you. Where there is no
   beacon, a distant FM station can take its place.
2. Set up the antenna as shown there: how long each leg of the dipole is, and which way its broad side should face.
3. Press **Start listening**. This retunes the radio. **Stop listening** goes back to what you were receiving. **Play** lets you hear the pings.
4. Leave it running overnight, with automatic sleep switched off. Most echoes come before dawn, and fewest in the evening.

**What it can't tell:** where a meteor was, where it came from, how bright it was, or which shower it belongs to. It counts echoes and infers what each
probably was. Click one to see why. **History** shows the echoes per hour, compares them with other days, and marks when nobody was listening.
The details of an echo have its sound, and **Setup** can save a clip of every probable meteor.
**Showers** is a calendar of the meteor showers, with the best hours where you are, and says whether there were more echoes than usual.

**Try it without a dongle:** with `uv run radio ui --simulate`, simulated echoes of all kinds repeat every two minutes.

More, also about adding transmitters of your own: [docs/meteors.md](docs/meteors.md). The calendar is an extract from lists of the
[International Meteor Organization](https://www.imo.net) and the [IAU Meteor Data Center](https://www.iaumeteordatacenter.org).

### Shortcuts

| Key | Action | Key | Action |
|---|---|---|---|
| Space | Play / stop audio | ← / → | Tune one step |
| M | Mute | Shift + ← / → | Move the view |
| ↑ / ↓ | Volume | + / − | Zoom |
| F | Type a frequency | 0 | Show the full band |
| R | Start / stop recording | A | Automatic color range |
| S | Start / stop the radio | P | Show / hide SSTV |
| ? | Show this list | | |

In the **Aircraft**, **Balloons**, **Ships** and **Satellites** tabs, Space, M, R and ? work the same. **+ / −** zoom the map, **0** shows everything, **Esc** lets go of the
highlighted one, and the arrow keys move the map when it has the focus. In the **Scanner** and **Meteors** tabs, Space, M, R, ? and Esc work the
same way. The other keys do nothing in these tabs.

### Where your files are

| What | Where |
|---|---|
| Clips of meteor echoes, if you switch that on | `recordings/echoes/`. At the limit you choose, saving stops; nothing is deleted |
| History of meteor echoes | `~/.local/share/radiokit/meteors.sqlite3`. Nothing in it is ever deleted by itself |
| Recordings | `recordings/` in the folder where you started it, or `--recordings DIR` |
| Pictures | `sstv/` inside the recordings folder |
| Your location | `~/.config/radiokit/station.json` |
| Your own presets | `~/.config/radiokit/presets.toml` ([how to write them](docs/extending.md#adding-a-preset)) |

### If something is wrong

| What you see | What to do |
|---|---|
| *No dongle found* | Plug it in directly, not through a hub, then **Start radio**. Check with `uv run radio devices` |
| *The dongle driver is not installed* | Run `scripts/setup-linux.sh`, then unplug and replug the dongle |
| *Another program is using the dongle* | Close other SDR programs and any second `radio ui` |
| *The dongle was disconnected* | Plug it back in and press **Start radio** |
| *Signal is clipping* | Lower the gain |
| Only noise | Check the antenna, the mode and the gain. Try a strong FM station first |
| *Nothing heard yet* (Aircraft) | Antenna near a window or outside, upright, each leg 6.5 cm. Wait a minute |
| *Nothing heard yet* (Ships) | Each antenna leg about 44 cm, upright, as high as possible, with a view of the water. Wait several minutes |
| Nothing found (Balloons) | Try around 00 and 12 UTC. Each antenna leg 17.7 cm, upright, outside or at a window. Leave it running |
| *Nothing heard yet* (Scanner) | Try *FM broadcast* first: it is always busy. Then check the antenna, and move *Sensitivity* to the left |
| *No echoes yet* (Meteors) | Listen in the hours before dawn. Is the antenna right for the frequency, and outdoors? Try the next transmitter |
| No sound | Press **Play**; check **Mute**, the volume, and that squelch isn't *closed* |
| *Dropped samples* or *Behind* | Choose a lower sample rate, use another USB port, close heavy programs |
| *Audio dropouts* | Close heavy programs. On a laptop, plug in the charger |
| *Lost the connection to radiokit* | `radio ui` was stopped: start it again. The page reconnects by itself |
| Port already in use | Another `radio ui` is running, or use `--port 8080` |
| Anything else | `uv run radio doctor`, then [common errors](docs/linux-setup.md#common-errors) |

**Privacy and safety:** only this computer can open the page. `--host 0.0.0.0` opens it to your whole network, and
**there is no password**: anyone there could then control the radio and see your location.

More detail and how it works inside: [docs/ui.md](docs/ui.md).

## Commands

| Command | What it does |
|---|---|
| `radio devices` | List dongles: tuner type, valid gain steps |
| `radio doctor` | Diagnose the setup (library, DVB driver, udev, device, audio) |
| `radio presets` | List named presets (built-in + `~/.config/radiokit/presets.toml`) |
| `radio info REC` | Summarize a recording's metadata and annotations |
| `radio record -f 100.1M -r 2.4M -g 30 -t 10s [--bias-tee] [--format cu8\|cf32] [--preset NAME] -o out` | Record IQ to SigMF (or `--raw`) |
| `radio play REC --demod wbfm [-o out.wav]` | Demodulate a recording to speakers / WAV |
| `radio listen -f 100.1M --demod wbfm` | Live demodulation |
| `radio spectrum -f 433.92M [--live] [--file REC] [-o img.png]` | PSD + waterfall, detected signals, clipping |
| `radio scan --start 88M --stop 108M --step 2M [--plot p.png] [--csv s.csv]` | Sweep a band; list signals above the noise floor |
| `radio decode NAME -f … \| --file REC [-O key=value] [--json]` | Run a decoder plugin: `ook`, `sstv` (also reads WAV; `-O output=DIR` saves pictures), `adsb`, `packet` (AX.25 and APRS at 1200 baud; also reads WAV), `ais` (`--nmea` prints AIVDM sentences for other programs) or `rs41` (weather balloons, all in the band received; `--preset rs41`) |
| `radio decoders` | List decoders and their options |
| `radio meteors --list` | List transmitters whose echoes meteors cause, the most suitable for your location first |
| `radio meteors -T ID \| -f 143.05M [-t 1h] [--save band] [--json]` | Listen for meteors: print echoes of a distant transmitter and what each probably was. `--fm` with a distant FM station; `--save` keeps the narrow band around it (230 MB per hour); `--file REC` looks for echoes in a recording |
| `radio ui [--simulate] [--preset NAME] [--port 8073] [--recordings DIR]` | Receiver, recorder, aircraft, balloon and ship maps, scanner, meteors and SSTV in the browser (needs the `ui` extra); `--host`, `--allow-host` for network access |

Frequencies accept `100.1M`, `433.92e6`, `1090MHz`, `500k`; durations accept `10s`, `500ms`,
`1m30s`. Every command has `--help`.

## Architecture

Everything is a **source → processing → sink** pipeline of `complex64` blocks.

```mermaid
flowchart LR
    subgraph Sources["sources/ (SampleSource)"]
        RTL["RtlSdrSource<br/>librtlsdr async read → queue"]
        FILE["FileSource<br/>SigMF / raw, optional realtime"]
        SYN["SyntheticSource<br/>virtual radio"]
    end
    subgraph DSP["dsp/ (pure or explicitly stateful)"]
        CONV["cu8→cf32 · DC block"]
        NCO["Nco (freq shift)"]
        FIR["FIR / Resampler / Decimator"]
        PSD["PSD · waterfall · power/SNR · AGC"]
    end
    subgraph Proc["processing"]
        DEM["demod/<br/>WBFM · NBFM · AM · USB · LSB"]
        DEC["decoders/<br/>plugin registry (ook, sstv, packet, adsb, ais, rs41, …)"]
        ANA["analysis/<br/>spectrum · detection · scanner"]
    end
    subgraph Sinks["sinks/ (Sink)"]
        SIGMF["SigMFRecorder"]
        RAW["RawRecorder"]
        AUD["AudioSink / WavSink"]
        NULL["NullSink"]
    end
    VIZ["viz/<br/>static plots · live view"]

    RTL & FILE & SYN -->|"complex64 blocks"| PIPE(("run_pipeline"))
    PIPE --> SIGMF & RAW & NULL
    PIPE --> DEM -->|"float32 audio"| AUD
    PIPE --> DEC -->|"Detection"| OUT["console / JSON"]
    PIPE --> ANA --> VIZ
    DEM -.uses.-> DSP
    DEC -.uses.-> DSP
    ANA -.uses.-> DSP
    CFG["config/<br/>pydantic models · TOML presets"] -.-> RTL
    CFG -.-> DEM
```

Key interfaces:

```python
class SampleSource(ABC):                       # sources/base.py
    sample_rate: float; center_freq: float; stats: StreamStats   # drops are counted here
    def stream(self, block_size=262_144) -> Generator[ComplexArray, None, None]
    async def astream(self, block_size=...) -> AsyncIterator[ComplexArray]
    def info(self) -> SourceInfo               # feeds SigMF metadata
    # context manager: open() / close() (USB released, bias tee off, even on Ctrl+C)

class Sink(ABC, Generic[T]):                   # sinks/base.py
    def write(self, block: T) -> None
    def on_dropped(self, sample_index: int, dropped_samples: int) -> None   # gap notification

class Demodulator(ABC):                        # demod/base.py
    def process(self, iq: ComplexArray) -> FloatArray      # audio at .output_rate

class Decoder(ABC):                            # decoders/base.py
    name: ClassVar[str]
    def process(self, iq: ComplexArray) -> list[Detection]
    def flush(self) -> list[Detection]
```

**Stateful DSP pattern.** Blocks that need memory across chunks (`Nco`, `FirFilter`,
`Resampler`, `DcBlocker`, `DeEmphasis`, `Agc`, the demodulators and decoders) hold that
state explicitly and expose `process(block)` and `reset()`. Pure functions such as
`freq_shift(x, f, fs, phase) -> (y, next_phase)` sit underneath. Tests check that processing
a signal in one block and in many small random blocks gives the same output.

**No dropped samples.** `RtlSdrSource` uses librtlsdr's asynchronous read API. The USB
callback only copies bytes into a bounded queue; conversion and disk writes happen in the
consumer. If the consumer can't keep up, whole blocks are dropped *at the producer*, counted,
and reported to sinks as `on_dropped`. `SigMFRecorder` turns each gap into a SigMF
annotation, so no gap is ever spliced silently.

Using the library directly:

```python
from radiokit.sources import RtlSdrSource
from radiokit.sinks import SigMFRecorder, WavSink
from radiokit.demod import make_demodulator
from radiokit.pipeline import DemodSink, run_pipeline

with RtlSdrSource(100.1e6, 2.4e6, gain=30) as src:
    rec = SigMFRecorder.from_source_info("recordings/fm", src.info())
    wav = DemodSink(make_demodulator("wbfm", src.sample_rate), [WavSink("fm.wav", 48_000)])
    run_pipeline(src, [rec, wav], duration_s=10)     # record IQ and audio at the same time
```

## Repository layout

```
src/radiokit/
  sources/    SampleSource, RtlSdrSource, FileSource, SyntheticSource (+ emitters)
  sinks/      SigMFRecorder, RawRecorder, AudioSink, WavSink, NullSink
  dsp/        convert, dc, mixer, filters, resample, agc, spectrum, power, window
  demod/      WBFM/NBFM (de-emphasis 50/75 µs), AM, USB/LSB + registry
  decoders/   Decoder base, registry (+ entry points), OOK/PWM/PPM, SSTV, packet radio, ADS-B, AIS, RS41
  sstv/       SSTV modes (PD120, PD180, Robot 36), receiver, encoder for tests
  adsb/       Mode S demodulator, ADS-B messages, positions (CPR), encoder for simulation
  ais/        two-channel GMSK demodulator, framing, AIS messages, AIVDM sentences, encoder for simulation
  rs41/       weather balloons: GFSK demodulator for all of the band received, Reed-Solomon code, frames,
              calibration, estimate of the landing, encoder for simulation
  packet/     1200 baud AFSK demodulator, AX.25 frames, APRS reports, encoder for simulation
  meteors/    echoes of meteors: narrow band, detector, transmitters, history, showers, clips,
              simulated echoes
  hdlc.py     frames with flags, stuffed bits and a checksum, for AIS and packet radio
  analysis/   spectrum/waterfall of a source, signal detection, band scanner
  viz/        static matplotlib plots, live spectrum/waterfall
  config/     pydantic models, presets.toml, satellites.toml, meteors.toml, showers.toml
  cli/        `radio` (typer)
  server/     `radio ui`: engine, recorder, SSTV, satellites, weather images (SatDump), packet radio,
              aircraft, ships, balloons, scanner, meteors (echoes),
              WebSocket protocol, web server
              (optional `ui` extra)
  device.py   discovery, capabilities, safe open/close, `radio doctor` checks
  pipeline.py run_pipeline, DemodSink, DecoderSink
tests/        unit, round-trip, chunk-boundary, mocked-dongle, CLI, examples, @hardware
frontend/     browser interface (TypeScript, Svelte, WebGL2)
examples/     record_fm, demod_to_wav, waterfall_from_file, scan_fm_band, run_decoder,
              custom_decoder_plugin, async_stream
data/samples/ two tiny synthetic cu8 SigMF recordings (FM station, 433 MHz OOK sensor) and an
              SSTV picture as WAV
docs/         linux-setup, rtl-sdr-v3-notes, dsp-primer, extending, ui, dongle-checklist
scripts/      setup-linux, blacklist-dvb-driver, install-udev-rules,
              build-librtlsdr-blog, make_fixtures, make_map
```

## Development

```bash
make setup        # uv sync
make test         # pytest, no hardware needed
make test-hardware  # also runs @pytest.mark.hardware tests (dongle attached)
make lint fmt typecheck
make ui           # build the browser interface (needs Node.js)
make check-ui     # its type check, unit tests and browser smoke test
make fixtures     # regenerate data/samples/
```

The coastlines and borders of the maps are simplified from [Natural Earth](https://www.naturalearthdata.com)
(public domain) by `scripts/make_map.py`. Cities and lakes on the aircraft map come from there, too, airports and runways from
[OurAirports](https://ourairports.com/data/) (public domain) and names of airlines from [Wikidata](https://www.wikidata.org)
(CC0), by `scripts/make_aviation.py`.

CI (GitHub Actions) runs lint, `mypy --strict` and the tests on Python 3.11 and 3.13, without
librtlsdr or PortAudio installed; the tests without the `ui` packages; and the browser interface's own
tests, including one of the built package.

## Documentation

- [docs/linux-setup.md](docs/linux-setup.md): driver blacklist, udev, building the
  rtl-sdr-blog librtlsdr, `rtl_test`, common errors and fixes
- [docs/rtl-sdr-v3-notes.md](docs/rtl-sdr-v3-notes.md): hardware facts, direct sampling,
  bias-tee safety, gain strategy, DC spike/offset tuning, antennas
- [docs/dsp-primer.md](docs/dsp-primer.md): IQ, sample rate vs bandwidth, mixing, filtering,
  decimation, demodulation, linked to the code
- [docs/dongle-checklist.md](docs/dongle-checklist.md): what to check, once, with a real dongle
- [docs/extending.md](docs/extending.md): writing a decoder plugin and a preset
- [docs/ui.md](docs/ui.md): the browser interface: use, network access, how it works, performance
- [docs/meteors.md](docs/meteors.md): meteors by radio: transmitters, detection and its limits

## Verified vs. needs hardware

Everything is tested on synthetic signals and the bundled recordings, including the
`RtlSdrSource` threading, drop accounting, offset tuning and bias-tee shutdown (against a fake
device). What can **only be confirmed with a real V3** is the end-to-end behaviour of
librtlsdr itself: actual drop-free throughput at 2.4 MS/s on your machine, gain/AGC behaviour,
bias-tee switching, direct sampling, and real-station audio quality.

SSTV decoding has also been checked against recordings and an encoder made by others, but not yet
against a signal received from the space station. The orbit download has been tried against
CelesTrak; the passes have not been compared with observations. For three days over Greenwich, those of all three satellites agree
with another program (PyEphem) to within a second.

ADS-B decoding has been checked against published messages and, for a few minutes, with a dongle: aircraft appeared in the
command line and in the browser. Their positions have not been compared with another source.

Making weather images has only been tried with a stand-in for SatDump, written after the source code of versions 1.2.2 and 2: neither the
real program nor a real pass of a weather satellite has been used yet. The places of images on the map agree with SatDump's formulas to within
100 m, and errors put into simulated images are measured to within 3 km. How large the error of real images is remains to be seen.

Packet radio has been checked against the examples in the APRS specification, and its demodulator only against simulated signals: there it
reads nearly every packet from 10 dB above the noise, and none at 7 dB. No packet from the space station or any other real station has
been received yet.

AIS decoding has been checked against published sentences with known contents, and its demodulator only against simulated signals:
no recording by others was found whose license allows using it. A dongle received on 162 MHz for four
minutes without errors but heard no ship, which may only mean that none was in range. Receiving real ships is unconfirmed.

RS41 decoding has been checked against one real frame and one set of raw measurements with known results, published with
[ra-firmware](https://github.com/einergehtnochrein/ra-firmware): position, serial number, temperature, humidity and pressure come out as they
should. In a sound recording of a real, encrypted sonde
([RS41_Decoding](https://github.com/bazjo/RS41_Decoding)), turned back into a radio signal, all 41 frames were read; it has no license, so it isn't
among the tests. Everything else about the demodulator was tried with simulated sondes made by this project: it reads every frame at an Eb/N0 of 9 dB
and nearly all at 8 dB. The newer blocks for position (0x82, 0x83) follow descriptions by others and have not been
checked against real data. A dongle has searched the band for some minutes without losing samples, but heard no sonde. A simulated sonde
added to a recording of the interference there was read. The estimate of the landing has been tested with 30 real flights published by others
([MiRadOr](https://doi.org/10.5281/zenodo.24111862), CC BY 4.0), all from two places in northern Germany and the Netherlands and from balloons that burst at
about 20 km. In mountains, and in stronger or more changeable winds, it will be worse. **No real balloon has been received yet.**

The scanner in the browser has run for a few minutes with a dongle: a sweep of the airband took 1.2 seconds, and the
strong FM station at 104.8 MHz appeared where it belongs. The rest of what it listed has not been compared with another source.

Listening for meteors has only been tried with simulated echoes: of those of 0.2 s, 96% are found at 10 dB over the noise in 25 Hz. That says nothing about
how many real ones an antenna receives. No real echo has been received yet.

[docs/dongle-checklist.md](docs/dongle-checklist.md) lists every open point with commands and
expected results. `make test-hardware` runs the automatic part with the dongle attached.

## Future work

Deliberately out of scope for the foundation:

- WBFM **stereo** (19 kHz pilot, 38 kHz L-R) and **RDS** decoding
- Decoders: POCSAG/FLEX pagers, **Meteor-M
  LRPT** (QPSK; NOAA APT ended in 2025), device-specific ISM protocols (or bridge to `rtl_433`)
- Adaptive resampling to lock audio to the sound card clock on long `listen` sessions (the
  browser interface already does this)
- Scanning that **stops on activity**, or records it by itself
- `rtl_tcp` network source; multi-dongle coherent capture
- SigMF archives (`.sigmf` tar) and multi-capture recordings with retuning
- More SSTV modes (Scottie, Martin), and Doppler correction for recorded passes
