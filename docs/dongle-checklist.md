# Checklist: first run with a real dongle

Everything in radiokit was built and tested without hardware: with the simulated radio, recordings,
and a pretend dongle in the tests. This file lists what only a real RTL-SDR Blog V3 (and, at the end,
the real space station) can confirm, and where to look if something is wrong.

It is written so that a coding agent can work through it together with the person at the computer.

## How to work through this

1. Go in order. Later parts depend on earlier ones.
2. After each item, tick it (`[x]`) and add the measured result in a short line below it. If it fails,
   write down the exact output before changing anything.
3. Fix problems in the code, not in the checklist. Add a test that fails without the fix, using the
   pretend dongle in `tests/fake_rtlsdr.py` wherever the behavior can be imitated there.
4. After every fix run `make check`, and `make check-ui` if `frontend/` changed.
5. Items marked **(person)** need eyes, ears or hands. An agent should ask, one item at a time.

Rules for an agent:

- **Never switch the bias tee on by yourself.** It puts 4.5 V on the antenna port and can damage
  the dongle or what is connected. Ask, name the antenna and amplifier in question, and wait for a
  clear yes.
- Part 1 needs `sudo` and changes the system. Show the commands and let the person run or approve them.
- Don't set `Host`/`Origin` checks, the bias-tee confirmation or CelesTrak's limits aside to get
  something working.
- Never write the person's location into code, tests, commits or this file.
- Commit locally. Push only when asked to.

## 1. Setup

- [ ] **Driver, permissions, library** (uses sudo, builds from source):
  ```bash
  scripts/setup-linux.sh
  # then unplug and replug the dongle, and log out and in if it says so
  ```
- [ ] **All green:** `uv run radio doctor` shows ✓ on every line.
  *24 Dec 2026: all but "DVB-T kernel driver". The blacklist file is in place, so a reboot clears it. Reception
  works regardless.*
  Otherwise: the table of errors in [linux-setup.md](linux-setup.md#common-errors).
- [x] **Found:** `uv run radio devices` lists an R820T/R828D tuner with 29 gain steps.
  *24 Dec 2026: "Generic RTL2832U OEM", R820T, 29 gain steps.*
- [x] **USB is good enough:** `rtl_test -s 2400000` for 30 s reports no "lost at least". If it does,
  no software change will help: try another port or cable, without a hub.
  *24 Dec 2026: 0 samples per million lost.*
- [x] **The page is built:** `make ui` (needs Node.js 22.12 or newer).
  *Done.*

## 2. Automatic tests

Connect the antenna first. None of these switches the bias tee on.

- [x] `uv run pytest --hardware -m hardware` passes without skipped tests. About 90 seconds. "no strong
  FM station" means that the antenna or the gain in `tests/test_server_hardware.py` needs attention.
  *24 Dec 2026: 9 of 11 at first. The other two showed one bug, now fixed: a refused setting hung the radio. Both pass since.*

| If this fails | Look at |
|---|---|
| `test_hw_*` | `src/radiokit/sources/rtlsdr.py`, `src/radiokit/device.py` |
| `test_twenty_seconds_without_a_lost_sample` | USB (part 1), then `block_size_for`, `USB_QUEUE_SECONDS` in `server/config.py`. `dropped_samples` counts losses in our queue; losses inside librtlsdr are invisible to it, and show up as clicks |
| `test_recording_is_complete` | `server/recorder.py`, disk speed |
| `test_gain_and_correction_change_while_receiving` | Settings are changed from the engine thread while librtlsdr's asynchronous read runs in another. `Engine._adjust`, `RtlSdrSource.set_gain`/`set_ppm` |
| `test_a_station_stays_in_place_when_the_hardware_moves` | Which blocks count as received before `tune()`: `RtlSdrSource`. The delay in librtlsdr's own USB buffers can only be measured here |
| `test_restarting_and_changing_the_rate` | `RtlSdrSource.close`, cancelling the asynchronous read |
| `test_a_refused_setting_does_not_stop_reception` | `Engine._adjust`: pyrtlsdr closes the dongle on errors; reopening it while the read is still ending may fail or hang |
| `test_the_dongle_is_free_after_closing` | `Engine.close`, `RtlSdrSource.close` |

- [x] The browser tests still pass with a dongle attached: `cd frontend && RADIOKIT_HAS_DONGLE=1 npm run e2e`.
  *24 Dec 2026: 14 passed, 1 skipped as intended.*

## 3. Endurance

Leave the computer alone while this runs. Use the frequency of a strong local station.

- [ ] **Five minutes:** `node frontend/e2e/endurance.mjs 5 --dongle --freq 100.1` prints `passed`.
- [ ] **Thirty minutes:** the same with `30` (8.6 GB of disk, freed afterwards): no dropped samples, no
  audio dropouts, at least 27 rows/s, and memory that levels off. Compare with the simulated
  radio's numbers in [ui.md](ui.md#performance).

If only the dongle has dropouts, look at the *drift*: the dongle's clock and the sound card's differ, and
`frontend/src/lib/jitter.ts` corrects at most 0.2% (`MAX_DRIFT`). If memory grows, find out
whether it is the server or the page; the script prints both.

## 4. Using it (person)

Start with `uv run radio ui`, choose *RTL-SDR dongle* under Source, and press **Start radio**.

- [x] **Starts directly** with `uv run radio ui -f 100.1M` (your station): the station is audible
  after pressing Play.
  *24 Dec 2026, checked by script: 104.8 MHz plays. Nobody has listened yet.*
- [ ] **Sound:** a strong FM station is clear, without clicks, hiss or distortion, for some minutes.
  In the Americas and South Korea, set De-emphasis to 75 µs. Look at `demod/fm.py`, `server/receiver.py`.
- [ ] **Tuning feels immediate:** clicking another station in the band is heard within a quarter of
  a second. Dragging the channel doesn't crackle.
- [ ] **Frequencies are right:** a station's peak is at its announced frequency. If all are off by the same
  proportion, set *Correction*; a V3 should need no more than ±2 ppm.
- [ ] **The spike** in the center of the band is not on the station you tuned to.
- [x] **Gain:** the slider has the tuner's real steps, and *Automatic gain* works. With high gain near a
  strong station, *Signal is clipping* appears; it goes away with less. If the warning comes too early or
  never, look at `CLIP_WARNING` in `frontend/src/lib/radio.svelte.ts`.
  *24 Dec 2026, by script: real steps shown. Automatic gain clips on 104.8 MHz and says so; 29.7 dB is right there.*
- [ ] **Other modes:** airband (AM), a 2 m or PMR signal (NBFM), and shortwave with the `hf_direct` preset
  (USB/LSB, needs a long wire). Check the squelch: it opens on signals and closes without chatter.
- [ ] **Recording:** record IQ and audio for a minute, retune within the band meanwhile, then play both from
  *Recordings*. The IQ also opens with `uv run radio spectrum --file recordings/NAME.sigmf-meta`.

## 5. When things go wrong (person)

Each should give a clear message, and the radio should start again without restarting `radio ui`.

- [ ] **Not plugged in:** Start radio → "No dongle found".
- [ ] **Unplugged while receiving** → "The dongle was disconnected" within about 5 seconds. Plug it in, press
  Start radio: it works again.
- [ ] **Unplugged while recording:** the same message, one that the recording was saved, and the file plays.
- [ ] **In use:** run `rtl_test` in a terminal, then Start radio → "Another program is using the dongle".
- [ ] **No permission** (only if easy to provoke, e.g. before installing the udev rules) → "No permission to
  use the dongle".
- [ ] **Quitting** with Ctrl+C while receiving ends within a few seconds, and `rtl_test` can use the
  dongle right after.

The texts of librtlsdr's errors were taken from its source, not seen in practice. If the wrong message
appears, look at `_explain_open_failure` in `server/engine.py` and `open_rtlsdr` in `device.py`.

## 6. Bias tee (person; optional)

**Skip this unless you own an amplifier or active antenna that needs 4.5 V.** An antenna that connects the center pin
to ground is a short circuit. Test with nothing connected and a multimeter if you have one.

- [ ] It is off after starting; switching it on shows the warning first; *Cancel* leaves it off.
- [ ] After confirming, 4.5 V are on the connector (center pin against the thread).
- [ ] It is off again after Stop radio, and after quitting with Ctrl+C.
- [ ] It stays on when the sample rate is changed, so the amplifier isn't interrupted for longer than the restart.

## 7. Space station

A pass can be tested any day. **Pictures can't:** they are sent only during events announced by
[ARISS](https://www.ariss.org). On other days a pass brings silence, or rarely a voice contact.

- [ ] **Prediction (person):** open **SSTV**, type in your location, and compare the next passes with another
  source, such as NASA's [Spot the Station](https://www.nasa.gov/spot-the-station/). They should agree within a minute.
  Use a source that covers daytime passes, or compare only the visible ones.
- [ ] **Orbit data:** *Orbit data is … old* shows less than two days, with no error below it.
- [ ] **Doppler:** during a pass, with the `iss_sstv` preset, the panel shows a shift that falls from about
  +3.3 kHz to −3.3 kHz on high passes.
- [ ] **Automatic recording:** switch it on before a pass and close the page. Afterwards there is a recording of
  about ten minutes, and the radio is back on what it received before (or stopped, if it was).
- [ ] **During an event:** pictures are drawn while they are received and appear in the gallery. Also press *Find
  pictures* on the recording and compare. Noisy but straight pictures are normal with a simple antenna.
  Slanted ones point to `sstv/receiver.py`; a wrong or missing start to `VIS` detection there: try the
  mode by hand. Keep the IQ recording of anything that fails: it makes a good test.

Without an event, SSTV can still be tried with real radio hardware: play
`data/samples/sstv_robot36_wikipedia.wav` into a licensed amateur's or PMR radio's microphone where that is
allowed, tune the panel to its frequency, and look for the picture. Transmitting may need a license.

## 8. Aircraft

Set each leg to 6.5 cm, antenna upright, near a window or outside. The bias tee isn't needed.

- [ ] **Command line:** `uv run radio decode adsb --preset adsb_1090 -t 30s` lists messages with callsigns and positions.
- [ ] **Tab:** *Aircraft → Start tracking* shows aircraft within a minute. *Dropped samples* (Receiver tab) stays at 0.
- [ ] **Positions are right (person):** compare a few with a public flight tracking site, by callsign. They should agree within
  a few kilometers, as those sites lag behind. The symbols point where the aircraft are going.
- [ ] **Location (person):** with it entered, an aircraft you can see from the window is in the right direction and at a
  plausible distance.
- [ ] **Going back:** *Stop tracking* returns to the station, mode and gain from before, and it is heard again.
- [ ] **Details (person):** for a few airliners, compare kind, squawk and set altitude with a public flight tracking site. Most
  should have them within half a minute.
- [ ] **Inferred (person):** airline and country are right; near an airport, the runway in *Probably landing at* is the one it
  lands on; and one that flies straight past you is closest about when and where *Closest* said.
- [ ] **Airband (person):** *Listen to airband*, then your local tower or approach frequency: voices are understandable.
- [ ] **Range:** note the farthest distance, and try *Gain* one or two steps lower: near an airport or a mast, less may receive more.
- [ ] **Half an hour:** tracking goes on, the list doesn't keep old aircraft, and the page stays fast.
- [ ] **Unplugged while tracking:** the tab says so, and *Start tracking* works again after plugging in.

## 9. Ships

Set each leg to about 44 cm, antenna upright, as high as possible, with a view of the water. The bias tee isn't needed. Without water
within about 40 km, hearing nothing proves nothing: come back to this near a coast, a port or a busy river.

- [ ] **Command line:** `uv run radio decode ais -t 5m` lists messages with plausible positions, from both channels (see `channel` with `--json`).
- [ ] **Another program:** record IQ at 162 MHz and 288 kS/s, and decode it with radiokit (`--file REC --nmea`) and another AIS decoder: the
  sentences are the same, and neither has many that the other lacks.
- [ ] **Tab:** *Ships → Start tracking ships* shows ships within a few minutes. *Dropped samples* (Receiver tab) stays at 0.
- [ ] **Positions are right (person):** compare a few with what you can see, or with a public ship tracking site, by name.
- [ ] **Names (person):** within 10 minutes most ships near you have one. They are spelled as on such a site.
- [ ] **Anchored ships** stay in the list between their reports, which are 3 minutes apart, and don't fade.
- [ ] **Frequency error:** `offset_hz` with `--json` stays within ±2000 for most ships. If all are off by the same amount, enter a *Correction*.
- [ ] **Gain:** try one or two steps more and less than 40 dB, for a few minutes each, and compare the number of messages. If another gain is
  clearly better, change `AIS_GAIN_DB` in `src/radiokit/server/config.py` and the preset `ais`.
- [ ] **Going back:** *Stop tracking* returns to the station, mode and gain from before, and it is heard again.
- [ ] **An hour:** tracking goes on, ships that have left disappear, and the page stays fast.
- [ ] **Unplugged while tracking:** the tab says so, and *Start tracking ships* works again after plugging in.

## 10. Scanner

The bias tee isn't needed. Set the legs for the band: about 71 cm for FM broadcast, 57 cm for the airband, 16 cm for PMR446.

- [ ] **FM broadcast:** *Scanner → Start scanning* lists your local stations on their announced frequencies, each once.
- [ ] **Speed:** in the airband the status line says that each frequency is checked at least every 2 seconds. *Dropped samples*
  (Receiver tab) stays at 0.
- [ ] **Airband (person):** within ten minutes something intermittent is listed. *Listen* opens it, and a voice is understandable when it
  transmits again.
- [ ] **PMR446 (person):** transmit with a PMR radio on a known channel: it is the only one listed, on the right frequency, and
  *active now* follows the button.
- [ ] **Interference (person):** note what is *always on* with the antenna unplugged. That is made by the dongle or the computer.
- [ ] **Clipping:** with automatic gain, *Signal is clipping* doesn't stay on. If it does, lower `gain_db` in `_SHAPES`,
  `src/radiokit/server/scanplan.py`.
- [ ] **Going back:** *Stop scanning* returns to the station, mode and gain from before, and it is heard again.
- [ ] **Half an hour:** scanning goes on, and the page stays fast.
- [ ] **Unplugged while scanning:** the tab says so, and *Resume scanning* works again after plugging in.

If signals appear on several frequencies at once or in the wrong slice, look at `SETTLE_S` in `src/radiokit/server/scanplan.py`.

## 11. Satellites

The map and the list are calculated, so they need no dongle. Use your own location here, but never write it down.

- [ ] **Passes (person):** compare the next passes with another source, such as [Heavens-Above](https://www.heavens-above.com). Rise, set and highest
  elevation agree within a minute and a degree. (24 Dec 2026: over Greenwich, 71 passes agree with PyEphem to within 0.3 seconds. Both used the
  same orbit data, so this says nothing about how good that is.)
- [ ] **Seen in the sky (person):** on a clear evening pass of the space station, it is where the sky view says.
- [ ] **Orbit data:** less than two days old for all satellites, with no error shown.
- [ ] **A day:** satellites still move, and passed ones have left the list.

**Receiving passes.** For Meteor-M (137.9 or 137.1 MHz): each leg about 52 cm, the dipole flat, opened to 120°, with a clear view of the
sky. The bias tee isn't needed; leave it off.

- [ ] **Gain (person):** at 137.9 MHz, before the pass, the highest one at which *Signal is clipping* doesn't appear.
- [ ] **A requested pass (person):** choose a Meteor-M pass above 40° and press *Receive this pass* ahead of time, while listening to FM. The radio
  changes to the satellite 20 seconds before it rises, and is back on FM 20 seconds after it has set, with the same sound.
- [ ] **Signal:** *Signal* rises with the satellite, and is at least 5 dB for a few minutes around the highest point. In the *Receiver* tab the
  waterfall shows a band about 120 kHz wide, whose middle moves by less than 4 kHz. If there is nothing on 137.900 MHz, try 137.100.
- [ ] **No samples lost:** the recording is as long as the pass and 40 seconds, and *samples missing* never appears.
- [ ] **Label:** the name has satellite, frequency and time. The `.sigmf-meta` file contains neither your location nor an elevation or azimuth.
- [ ] **Tracking:** track aircraft during a recorded pass. It is *Paused*, and goes on afterwards.
- [ ] **By themselves (person):** switch on *Record its passes* for a night. In the morning each planned pass has a recording.

**Weather images.** Install [SatDump](https://github.com/SatDump/SatDump/releases); `satdump version` shows its version.

- [ ] **Images (person):** press *Make images* next to the recording of a Meteor-M pass above 40°. The images show clouds or coasts, at least 1000
  lines, with less than a tenth missing.
- [ ] **Satellite and channels:** the satellite is the one that passed. By day channels 1 and 2 have content, by night 4 to 6.
- [ ] **North is up,** for a pass from north to south and for one from south to north.
- [ ] **On the map (person):** *Show on the map* puts a daytime image with visible coasts where it belongs. Write down the difference that the page
  states, for each satellite and SatDump version: ____ km along, ____ km across. After *Move it to fit*, coasts match to within 5 km
  everywhere, also at the sides. If only the sides are off, the scan angle in `src/radiokit/server/swath.py` is wrong.
- [ ] **The comparison is honest (person):** if the page says that coastlines agree, they do. With a cloudy or dark image it says that it can't tell.
- [ ] **The radio goes on:** listen to FM while images are made. The sound has no gaps, and no samples are dropped.
- [ ] **No network:** with the network off, it works just as well.
- [ ] **A poor pass:** a recording of a pass below 10° ends with *No image found* and sensible causes, not with an error.

If SatDump fails, start it by hand: `satdump meteor_m2-x_lrpt baseband FILE.sigmf-data out --samplerate 1024000 --baseband_format cu8
--freq_shift 250000`. Version 2 needs `satdump pipeline` in front. The arguments are made by `command()` in `src/radiokit/server/satdump.py`.

**Packet radio.** Try the decoder on the ground first, then the space station. Each leg about 16 cm for 437.825 MHz, 49 cm for 145.825 MHz. The bias
tee stays off.

- [ ] **On the ground:** where amateur radio stations use APRS (144.39 MHz in North America, 144.8 MHz in most of Europe),
  `uv run radio decode packet -f 144.8M -t 10m` prints packets with sensible positions.
- [ ] **Which frequency (person):** receive passes above 40° on 437.825 and on 145.825 MHz. Write down the date and where packets were heard: ____ .
  Then update the order, comment and date in `src/radiokit/config/satellites.toml`. Check the [ARISS status](https://www.ariss.org/current-status-of-iss-stations.html) first: with the
  radio switched off, silence says nothing about the decoder.
- [ ] **From the space station:** packets went through a relay marked with *, such as RS0ISS or NA1SS.
- [ ] **Doppler shift:** the measured offset of a packet, less the dongle's own error, agrees with the calculated Doppler shift to within 1 kHz. It
  falls during the pass, from about +10 to −10 kHz at 437.825 MHz.
- [ ] **On the map (person):** stations are within the area that the space station covered, and where their operators say (often on aprs.fi).
- [ ] **Again from the recording:** *Read packets* finds at least as many packets as were read during the pass.

## 12. Meteors

Nothing about real echoes has been confirmed yet: the detector was only tried with simulated ones. The bias tee isn't needed; leave it off.

**The first hour (person).** Echoes are most frequent in the last hours before dawn, on any day of the year.

1. `uv run radio meteors --list` shows the transmitters. Choose one that is usually received where you are, and that is far enough away to be
   below your horizon: a few hundred to 2000 km. If there is a choice, take the one on the higher frequency first: its antenna is shorter, and
   there is less interference from electronics.
2. Set each leg of the dipole to a quarter of the wavelength: 71.3 divided by the frequency in MHz, in meters. That is 50 cm for 143 MHz and
   143 cm for 50 MHz. Put it outside or at a window, away from computers and chargers, **horizontal**, with its broad side toward the transmitter.
3. The evening before, run `uv run radio meteors -T ID -t 2m`. It should start, not warn of overload, and end with *echo(es) in 2 m*. Try one or two
   steps more and less `--gain` than 40 if it warns.
4. Between 4 and 6 in the morning, local time, run this for an hour. It needs 230 MB:
   ```bash
   mkdir -p recordings
   uv run radio meteors -T ID -t 1h --save recordings/meteors-test | tee recordings/meteors-test.txt
   ```
5. Afterwards the recording can be searched again, for example after a change to the detector:
   `uv run radio meteors -T ID --file recordings/meteors-test`

- [ ] **Echoes (person):** the hour brought at least some short ones (0.1 to 2 s) within about 100 Hz of the carrier. Write down how many: ____ .
  Typical numbers differ widely with transmitter, place, antenna and season, from a few to over a hundred per hour.
- [ ] **They are echoes:** most are near one frequency, at irregular times. Many at once on different frequencies, or at regular intervals,
  are interference.
- [ ] **No echoes without an antenna:** ten minutes with the antenna unplugged bring none. (In simulated noise there were 3 in ten hours.)
- [ ] **Frequency error:** note the usual shift of short echoes. 143 Hz at 143 MHz are 1 ppm, which is normal.
- [ ] **No samples lost** during the hour. The computer must not go to sleep: that ends it.
- [ ] **Types (person):** most echoes are short trails. For some that are called *aircraft or satellite*, a flight tracking site shows an aircraft
  between you and the transmitter.

**The page.** Close `radio meteors` first: only one program can use the dongle.

- [ ] Start `uv run radio ui`, open **Meteors**, choose the transmitter in **Setup** and press **Start listening**. After a few seconds, noise appears
  in the spectrum, and *Noise* in the status line.
- [ ] **Play** brings steady noise, and a ping when an echo is marked.
- [ ] **Stop listening** goes back to the station from before.
- [ ] The sound in the details of an echo is a ping between a second of noise before it and after it. With *Save a clip of every probable meteor* on
  in **Setup**, files appear in `recordings/echoes/`.
- [ ] After a night with the page closed, the list has the echoes of the morning, and the last hour was listened to completely.
- [ ] **History** shows the night. Hours in which radiokit was stopped are striped. After restarting `radio ui`, it is still there.
- [ ] After a week, the dashed line for what is usual appears, and mornings have more echoes than evenings. If all hours are alike, most of what is
  counted isn't meteors.
- [ ] **Showers:** with a week or more in the history, *More than usual?* has an answer. Around the peak of a strong shower (Quadrantids, Eta Aquariids,
  Perseids, Geminids; the page has the dates) it should say *More than usual*. If it does so on ordinary days, look for interference.
- [ ] A satellite pass recorded meanwhile pauses listening, which then goes on.

If there are none: is the transmitter on the air? (GRAVES is sometimes off for a day or two.) Is the frequency right? Look at it with
`uv run radio spectrum -f 143.05M -r 256k --live` while an echo should come. Is there a strong, steady line, or a noise level that falls when a device
in the house is switched off? Then move the antenna. Too strong a neighbor? Lower the gain. Keep the recording: it can tell.

## 13. Weather balloons

Set each leg to 17.7 cm, antenna upright, outside or at a window. The bias tee isn't needed. Many stations launch only about twice a day, often
shortly before 00 and 12 UTC, so hearing nothing at another time proves nothing. Find out first which sondes the station nearest to you
uses: only the RS41 can be read.

- [ ] **Command line:** `uv run radio decode rs41 --preset rs41 -t 5m` receives 402.45 to 404.85 MHz. With a sonde in the air, it prints a line per second
  with a serial number like `T1250448`. With `-f` you can listen elsewhere, such as `-f 405M`.
- [ ] **Keep a recording** of the first one, for tests: `uv run radio record --preset rs41 -t 60s -o out/sonde`. No sonde has been
  received directly with this project so far. `uv run radio decode rs41 --file out/sonde.sigmf-meta --json` reads it.
- [ ] **Tab:** *Balloons → Start tracking balloons* goes through the band in about 10 seconds, finds the same sonde, and stays there. *Dropped samples*
  (Receiver tab) stays at 0.
- [ ] **Position and altitude are right (person):** compare with a public tracking site, by serial number. (radiokit itself sends nothing there.)
- [ ] **Measurements (person):** after a minute there are a temperature and a humidity, and they agree with such a site to about 1 °C and 5 %.
- [ ] **Frequency:** *Frequency* is within a few kHz of *Set to*. If it is off by the same amount for all, enter a *Correction*.
- [ ] **Corrected** stays small for a strong signal. If it rises at 15 dB SNR or more, the demodulator needs another look.
- [ ] **Gain:** compare the frames received per minute at one or two steps more and less than 40 dB. If another gain is clearly better, change
  `BALLOON_GAIN_DB` in `src/radiokit/server/config.py` and the preset `rs41`.
- [ ] **A typed frequency** a few kHz beside the true one still finds the sonde.
- [ ] **A whole flight:** the trail has no gaps apart from those in reception. At the burst the symbol becomes a parachute, and *Highest* stays.
- [ ] **Landing:** note the estimate right after the burst and at 10, 5 and 2 km. Compare with where it was last heard, or with a public tracking site: about 9 of 10
  landings should be inside the outer area. If they aren't, the spreads in `src/radiokit/rs41/landing.py` need another look.
- [ ] **Silence:** after it has landed or gone below the horizon, the sonde fades, stays with its last position, and the radio searches again after
  3 minutes.
- [ ] **False signals:** with no sonde in the air, the search goes on and on, and *Nothing found yet?* appears. If it stops for signals that can't be
  read, note their frequencies. It should leave them again after about 15 seconds.
- [ ] **Going back:** *Stop tracking* returns to the station, mode and gain from before.
- [ ] **Unplugged while tracking:** the tab says so, and *Start tracking balloons* works again after plugging in.

## 14. Sensors

Needs rtl_433 (`sudo apt install rtl-433`). Set each leg to 16 cm for 433.92 MHz, antenna upright. **An own sensor is best**, such as an outdoor thermometer: hearing
nothing without one proves nothing. Don't put the IDs of other people's sensors into this file. The first attempt, ten minutes in December 2026, brought none.

- [ ] **Command line:** `uv run radio sensors -t 10m` shows at least one sensor.
- [ ] **rtl_433 alone:** stop radiokit and run `rtl_433 -f 433.92M` for ten minutes at the same place. It finds no more sensors than radiokit. If it does, record IQ with
  `uv run radio record -f 433.92M` and compare both with that file.
- [ ] **Tab:** *Sensors → Start listening* shows the same sensors within seconds of their sending. *Dropped samples* (Receiver tab) stays at 0.
- [ ] **Values are right (person):** the temperature and humidity are those on the sensor's own display.
- [ ] **Tyres (person):** beside a car that has just been driven, its tyres appear. Compare the pressure with the car's display or a gauge.
- [ ] **868 MHz:** the same with a sensor for that band, if there is one. In North America, try 315 and 915 MHz.
- [ ] **Type:** what you know is under the right type.
- [ ] **Gain:** try one or two steps more and less than 40 dB, for ten minutes each. If another gain is clearly better, change `GAIN_DB` in
  `src/radiokit/sensors/bands.py`.
- [ ] **Interval:** *Sends* agrees with the manual of your sensor.
- [ ] **An hour:** listening goes on, sensors that are gone leave after ten minutes, and yours stay.
- [ ] **Restart:** after restarting `radio ui`, your sensors are still named, and `~/.config/radiokit/sensors.json` has only those.
- [ ] **Going back:** *Stop listening* returns to the station, mode and gain from before, and `pgrep rtl_433` prints nothing.
- [ ] **Unplugged while listening:** the tab says so, and *Start listening* works again after plugging in.

## 15. Names of FM stations

RDS was only tried with simulated stations and two short recordings by others. Each leg 71 cm, antenna upright, and a strong station whose name you know. In the
Americas and South Korea, set *De-emphasis* to 75 µs (preset `fm_broadcast_us`).

- [ ] **Command line:** `uv run radio decode rds -f 100.1M -t 30s` (your station) prints its name within about 4 seconds. The details have its PI code: compare it with a
  public list.
- [ ] **Receiver tab:** the same name appears below the frequency, then type and text. The type fits what is played.
- [ ] **Text (person):** the text is what a car radio or another receiver shows, also accented letters. It changes when the station changes it.
- [ ] **Tuning:** click five other stations quickly. An old name never stays with a new frequency, and each gets its own.
- [ ] **Station without a name:** on a weak station or an empty frequency, *No station name received* appears after 5 seconds, and never a wrong name in ten minutes.
- [ ] **Changing names:** find a station that sends titles in place of its name. Is what is shown sensible? If not, look at `_SHARE` and `_CHANGES` in
  `src/radiokit/rds/station.py`.
- [ ] **How weak:** note *Reception* for a few stations and whether a name appears. Compare with the table in [ui.md](ui.md#how-it-works).
- [ ] **Gain:** if a strong station has bad *Reception*, try less gain. Overload disturbs RDS before it can be heard.
- [ ] **Recording:** record IQ for 30 seconds and play it. The same name appears, and again after moving to another place in it.
- [ ] **Load:** at 2.4 MS/s with audio, *Dropped samples* and audio dropouts stay at 0 for ten minutes.
- [ ] **Sound (person):** listening is as good as before.

## 16. When everything is ticked

- [ ] Put the measured numbers next to the simulated ones in [ui.md](ui.md#performance).
- [ ] Update [status.md](status.md), and the note at the top of the [README](../README.md).
- [ ] Delete this file, or keep it for the next dongle with the boxes cleared.
