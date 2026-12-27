# User guide

How to use radiokit in your browser: listen, record, and follow aircraft, balloons, ships, satellites, meteors and
wireless sensors.
For every setting and limit see [ui.md](ui.md); for the command line, [commands.md](commands.md).

**Basics:** [Start it](#start-it) · [Your first station](#your-first-station) · [The screen](#the-screen) · [Tuning](#tuning) ·
[Antenna length](#antenna-length) · [Gain](#gain) · [Recording](#recording)

**What to receive:** [Space station](#space-station-pictures-and-passes) · [Aircraft](#aircraft) · [Weather balloons](#weather-balloons) ·
[Ships](#ships) · [Satellites](#satellites) · [Scanner](#scanner) · [Meteors](#meteors) ·
[Sensors](#sensors)

**Reference:** [Shortcuts](#shortcuts) · [Where your files are](#where-your-files-are) · [If something is wrong](#if-something-is-wrong)

## Start it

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

## Your first station

1. Connect the antenna and the dongle. For FM broadcast, set each leg of the dipole to about 71 cm.
2. Run `uv run radio ui`. On the right, set **Source** to *RTL-SDR dongle* and **Preset** to
   *fm_broadcast*. Press **Start radio** if it isn't running.
3. Type the frequency of a local station at the top, such as `104.8`, and press Enter.
4. Press **Play**. You should hear it at once.
5. If *Signal is clipping* appears, untick **Automatic gain** and set **Gain** to about 30 dB.
6. In the Americas and South Korea, use the preset *fm_broadcast_us* instead.
7. After a few seconds the [name of the station](#names-of-stations) appears below the frequency, if it sends one and the signal is good.

## The screen

- **Top bar:** the tabs *Receiver*, [*Aircraft*](#aircraft), [*Balloons*](#weather-balloons), [*Ships*](#ships), [*Satellites*](#satellites),
  [*Scanner*](#scanner), [*Meteors*](#meteors) and [*Sensors*](#sensors), then frequency, tuning step, mode, Play, volume, Record, Recordings and SSTV.
- **Station** (below the top bar, only for FM broadcast): its name, type of programme and text. See [Names of stations](#names-of-stations).
- **Spectrum** (upper graph): how strong each frequency is right now. Peaks are signals.
- **Waterfall** (below): the same over time. The newest is at the top, warm colors are strong.
- **Highlighted channel:** what you are listening to.
- **Thin line in the middle of the band:** made by the dongle itself. It isn't a signal.
- **Right side:** *Radio* (source, sample rate, gain), *Receiver* (signal level, squelch, bandwidth) and
  *Display* (colors, speed). Scroll it to see everything.
- **Bottom bar:** *Dropped samples* should stay at 0, *Rows/s* at about 30.
- **In a narrow window** the controls take several rows, and lists are below their map instead of beside it.

## Tuning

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

## Names of stations

Most FM stations send their name along with the sound, often with a text such as the song being played. This is called RDS, or RBDS in North America.
In the mode WBFM radiokit shows it by itself, also while you play a recording of IQ.

- **The name comes after 2 to 4 seconds** of good signal. radiokit waits until all of it has arrived twice without errors, so you never see half a name.
- ***No station name received* is normal** if the signal is weak: you can hear a station well before its name can be read. Some stations send none at all. Try the antenna
  in another place first.
- **Some stations send slogans or titles in place of their name,** a few seconds each. radiokit then shows the piece that comes most often, if one stands out, and otherwise
  the latest.
- **Details** has the rest: how good reception is, music or speech, traffic news, and the station's clock. **That clock is often wrong;** radiokit uses it for nothing.
- **Is the type of programme strange,** such as *Country* for a pop station? The numbers mean something else in North America. Set *De-emphasis* to what is
  usual where you are: 75 µs in the Americas, 50 µs elsewhere.
- **Too close to the edge of the band:** a whole station is needed for this, 100 kHz to each side. Move *Center* towards it.

All of it is what the station sends. Nothing is looked up online or stored.

## Antenna length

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
| Sensors (Europe), space station (packet radio, 70 cm) | 434 MHz | 16 cm |
| Sensors in the other bands | 315, 868, 915 MHz | 22.6, 8.2, 7.8 cm |
| Aircraft positions (ADS-B) | 1090 MHz | 6.5 cm |

Near a window or outside is best, away from computers. Hold it upright first, then try it flat.

## Gain

- Too little gain and weak signals disappear; too much and false signals appear everywhere.
- **Automatic gain** is a good start, but it can overload near a strong station. When *Signal is
  clipping* appears, untick it and lower the gain until the message goes away. 20–30 dB suits strong
  FM stations, 40 dB or more weak signals.
- **Correction** is only needed if every station is off by the same small amount.
- **Leave the bias tee off.** It puts 4.5 V on the antenna port, for amplifiers that need it, and can damage the
  dongle with other antennas. The antenna that comes with the V3 doesn't need it.

## Recording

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

## Space station pictures and passes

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

## Aircraft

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

## Weather balloons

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

## Ships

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
receive this, and what you may do with it, depends on where you live: see the [legal note](../README.md#legal).

## Satellites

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

## Scanner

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

What you may listen to depends on where you live: see the [legal note](../README.md#legal).

## Meteors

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

More, also about adding transmitters of your own: [meteors.md](meteors.md). The calendar is an extract from lists of the
[International Meteor Organization](https://www.imo.net) and the [IAU Meteor Data Center](https://www.iaumeteordatacenter.org).

## Sensors

Many small devices report by radio what they measure: outdoor thermometers, weather stations, soil and pool sensors, energy monitors, and the
pressure sensors in the tyres of most newer cars. The **Sensors** tab lists those it hears. They are decoded by
[rtl_433](https://github.com/merbanan/rtl_433), a free program that knows hundreds of models. Install it once:

```bash
sudo apt install rtl-433
```

1. Set each leg of the dipole to the length that the tab shows: 16 cm for 433.92 MHz. Hold it upright, near a window.
2. Open **Sensors** and choose the **Band**: 433.92 MHz in the UK and Europe, where most car tyres use it, too; 868 MHz also in Europe; 315 MHz, with many
   car tyres, and 915 MHz in North America. The radio receives one of them at a time.
3. Press **Start listening**. This retunes the radio. **Stop listening** goes back to what you were receiving.
4. Give it ten minutes. Most sensors send only every minute or so.

**An empty list is normal.** Tyre sensors are weak, usually heard over some tens of meters at most, and many are silent while the car is parked. A strong
signal doesn't mean that a sensor is near: walls, the antenna and the sensor itself matter as much.

**Which one is mine?** Click a sensor to see all that it sent, with small charts. Compare the values with the display of your thermometer, or drive your
car a little. Then give it a name and tick **This one is mine**: it stays in the list and comes first, and the tab can warn you when its battery is low
or a tyre has less pressure than you set. It only can while it listens and hears the sensor, so **don't rely on it for your safety**. Two devices
can have the same model, ID and channel, and some get a new ID with a new battery.

**Other people's sensors** are heard, too. radiokit forgets them after ten minutes and never stores or logs them. It only receives. Remote controls,
car keys, alarm systems and utility meters are left out on purpose. What you may receive and pass on depends on where you live: see the
[legal note](../README.md#legal).

**Try it without a dongle:** with `uv run radio ui --simulate`, two thermometers and two tyres send every few seconds. This needs rtl_433 as well.

## Shortcuts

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
highlighted one, and the arrow keys move the map when it has the focus. In the **Scanner**, **Meteors** and **Sensors** tabs, Space, M, R, ? and Esc
work the same way. The other keys do nothing in these tabs.

## Where your files are

| What | Where |
|---|---|
| Recordings | `recordings/` in the folder where you started it, or `--recordings DIR` |
| SSTV pictures | `sstv/` inside the recordings folder |
| Weather images | `meteor/` inside the recordings folder, one folder per pass |
| Clips of meteor echoes, if you switch that on | `echoes/` inside the recordings folder. At the limit you choose, saving stops; nothing is deleted |
| History of meteor echoes | `~/.local/share/radiokit/meteors.sqlite3`. Nothing in it is ever deleted by itself |
| Your location and settings for passes | `~/.config/radiokit/station.json` |
| Your own presets | `~/.config/radiokit/presets.toml` ([how to write them](extending.md#adding-a-preset)) |
| Your own transmitters for meteors | `~/.config/radiokit/meteors.toml` ([how to write them](meteors.md#transmitters)) |
| Sensors that you have named or marked as yours | `~/.config/radiokit/sensors.json` |
| Downloaded orbits | `~/.cache/radiokit/` |

Names of FM stations, aircraft, ships, balloons, packets, scan results and all other sensors are only kept in memory, and are gone when `radio ui` ends.

## If something is wrong

| What you see | What to do |
|---|---|
| *No dongle found* | Plug it in directly, not through a hub, then **Start radio**. Check with `uv run radio devices` |
| *The dongle driver is not installed* | Run `scripts/setup-linux.sh`, then unplug and replug the dongle |
| *Another program is using the dongle* | Close other SDR programs and any second `radio ui` |
| *The dongle was disconnected* | Plug it back in and press **Start radio** |
| *Signal is clipping* | Lower the gain |
| *No station name received* | Normal if the signal is weak, and some stations send none. See [Names of stations](#names-of-stations) |
| Only noise | Check the antenna, the mode and the gain. Try a strong FM station first |
| *Nothing heard yet* (Aircraft) | Antenna near a window or outside, upright, each leg 6.5 cm. Wait a minute |
| *Nothing heard yet* (Ships) | Each antenna leg about 44 cm, upright, as high as possible, with a view of the water. Wait several minutes |
| Nothing found (Balloons) | Try around 00 and 12 UTC. Each antenna leg 17.7 cm, upright, outside or at a window. Leave it running |
| *Nothing heard yet* (Scanner) | Try *FM broadcast* first: it is always busy. Then check the antenna, and move *Sensitivity* to the left |
| *No echoes yet* (Meteors) | Listen in the hours before dawn. Is the antenna right for the frequency, and outdoors? Try the next transmitter |
| *Nothing heard* (Sensors) | That is normal at first: give it ten minutes. Each antenna leg 16 cm for 433.92 MHz, upright, near a window. Is it the right band for where you live? |
| *This needs rtl_433* (Sensors) | `sudo apt install rtl-433`. The tab notices it by itself |
| No sound | Press **Play**; check **Mute**, the volume, and that squelch isn't *closed* |
| *Dropped samples* or *Behind* | Choose a lower sample rate, use another USB port, close heavy programs |
| *Audio dropouts* | Close heavy programs. On a laptop, plug in the charger |
| *Lost the connection to radiokit* | `radio ui` was stopped: start it again. The page reconnects by itself |
| Port already in use | Another `radio ui` is running, or use `--port 8080` |
| Anything else | `uv run radio doctor`, then [common errors](linux-setup.md#common-errors) |

**Privacy and safety:** only this computer can open the page. `--host 0.0.0.0` opens it to your whole network, and
**there is no password**: anyone there could then control the radio and see your location.

Every setting and limit, and how it works inside: [ui.md](ui.md).
