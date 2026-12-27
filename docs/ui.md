# Browser interface (`radio ui`)

`radio ui` runs a small web server on your computer and opens a page with a live waterfall. This page describes every tab in detail, and
how it works inside. New here? Start with the [user guide](user-guide.md).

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
- **Each dipole leg** says how long to make both halves of the antenna for what the page receives: the
  frequency you listen to, aircraft, balloons, ships, the next satellite, the middle of the band to scan, the
  transmitter for meteors, or the band for sensors. Below 30 MHz a dipole gets too long; use a long wire.
- FFT size, speed, tuning and mode are shared by all open pages. Colors, range, averaging and volume
  belong to each browser.

### Station names (RDS)

In WBFM a strip below the top bar shows what the station says about itself. It is always as high as this, so nothing moves when a text arrives.

- **Name, type of programme, text,** in this order. What doesn't fit is cut off, and complete under **Details** and in the tooltip.
- **A name is shown when it is confirmed:** all four parts of it without an error, and then all four again, the same. If a part differs, it starts over. So it is
  never half a name, or a mix of two.
- **Names that change.** Many stations send texts in place of the name. If it changes three times within 30 seconds, the details say *(changes)*, and the piece
  that makes up at least 40% of what was received is shown all the time. If there is none, the latest is shown.
- **A text is shown when it is complete.** While a new one is being received the old one stays, for at most 10 seconds.
- **Details:** *Reception* is the part of the blocks of data in the last 5 seconds that had no errors, in steps of 5%. *Code (PI)* tells stations apart that
  have the same name. *Types from* says whether the names of types are those of Europe (RDS) or North America (RBDS). Nothing in the signal says which are
  meant, so it follows **De-emphasis**: 75 µs is North America, 50 µs or *Off* is Europe. (South Korea, with 75 µs, gets the wrong ones.)
- **Another frequency clears it at once.** If a station can't be received any more, what is known of it stays for 30 seconds.
- **It doesn't depend on the bandwidth** chosen for listening, but needs 100 kHz of the band on both sides of the station. With a small sample rate and a narrow
  bandwidth the center can be too far away for that; the strip then says so.
- **Left out:** alternative frequencies, the name of the type (PTYN), the parts of a text that are artist and title (RT+), traffic messages (TMC) and paging.
  Only the Latin character set is known, not the Greek and Cyrillic ones.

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
- **On the map** are airports, runways, cities and lakes, depending on how close you look. Under each name is the altitude in
  hundreds of feet, with an arrow while climbing or descending. The line behind an aircraft is the last four minutes, in the color of
  the altitude there. The dashed line ahead shows the next two minutes if it goes straight on, or five for the highlighted one.
  Dotted arcs around you show the farthest distance received in each of 36 directions since tracking began.
- **Received values** come from these messages: callsign and kind (types 1 to 4), position and altitude (5 to 18), speed (19),
  squawk and emergency (28), autopilot and altimeter settings (29) and version and accuracy (31). Not every aircraft
  sends all of them. Squawk, emergency and settings disappear if they aren't repeated for a minute.
- **Inferred values** are worked out in the browser (`lib/flight.ts`) and always shown apart from received ones, with the reason
  in the tooltip:
  - *Airline*: the first three letters of a callsign like `BAW12P`. The list comes from Wikidata and has gaps.
  - *Registered*: each country has its own range of addresses. Territories count as their country. United States addresses also
    give the registration, or tell that it isn't a civil one.
  - *Airport*: a runway if the aircraft is descending in line with it at a usual height; otherwise an airport if there is only
    one it can be; for climbing aircraft, one where it was low in the last four minutes. When in doubt there is none.
  - *Closest* and the lines ahead: straight on at the same speed and altitude, which few aircraft do for long. Not for those that
    send only airspeed, as the wind is unknown.
  - *Look*: direction and angle above the horizon, for a flat horizon at sea level.
  - *GPS height*: altitude by air pressure plus the difference the aircraft sends. Above the ellipsoid, not the sea.
- **Nothing is looked up online.** The map, airports and airlines come with radiokit, are simplified and can be out of
  date. Your location is only used on this computer.
- An IQ recording made at 1090 MHz with exactly 2 MS/s shows its aircraft when it is played.
- On the command line: `radio decode adsb --preset adsb_1090`, with `--json` for all fields.

### Ships

The **Ships** tab decodes AIS on 161.975 and 162.025 MHz, both at once: messages in which ships send their number (MMSI), position,
course, speed and, less often, name, callsign, type, size, destination and draught. Opening it changes nothing.

**It isn't for navigation or avoiding collisions.** Many boats don't send AIS, and messages get lost. A ship missing from the map doesn't
mean the water is empty. Everything shown is what a transmitter claims. Names and destinations are typed in on board, positions come from
the ship's own receiver, and anybody can send anything.

- **Start tracking ships** retunes the radio (162 MHz, 288 kS/s, gain 40 dB). **Stop tracking** goes back to the source, frequency, mode,
  gain and running state from before, also after going directly from one of ship tracking, aircraft tracking, balloon tracking and scanning to another.
  Using the radio for something else also ends tracking. It can't start while something is recorded or played, and is *Paused* during an
  automatically recorded pass.
- **Messages read:** position (types 1, 2, 3, 18, 19), base station (4, 11), ship data (5, 19, 24), search and rescue aircraft (9) and aids to
  navigation, real and virtual (21). Others are only counted, by type.
- **Names come late.** Ships send them every 6 minutes. Until then the number is shown, with *name not known yet*. Values that a ship sends as
  "not available" appear as a dash, never as a number. Without a position a ship is in the table but not on the map.
- **Symbols** differ in shape: a hull that points where the bow does, or along the course if the heading isn't known; a disc for a ship that
  isn't moving; a ring if the direction isn't known; a triangle for a base station; a diamond for a buoy or light, hollow if it is virtual;
  a cross for a rescue aircraft; a star for a distress beacon. The highlighted ship also shows where it has been.
- **Fading** depends on how often something reports. Ships under way do so every 2 to 30 seconds: they fade after 2 minutes and disappear
  after 10. Ships at anchor or moored, slow class B boats and buoys report every 3 minutes: they fade after 10 and disappear after 30.
- **The table** is sorted by distance, or by name without a location, and stays in order while you point at it.
- **The coastline** has steps of about 1 km, so ships in ports and rivers can appear on land. Zoomed in on a harbor it is of no use.
- Ships are only kept in memory, never in logs or files. **Nothing is looked up online.** Your location is only used on this computer.
- An IQ recording made at 162 MHz with exactly 288 kS/s shows its ships when it is played.
- On the command line: `radio decode ais`, with `--json` for all fields or `--nmea` for AIVDM sentences, which other programs read. With
  `--file`, a recording may have any center and sample rate that include both channels.
- What may be received, and passed on, differs by country: see the [legal note](../README.md#legal).

### Balloons

The **Balloons** tab receives weather balloons with a Vaisala RS41 radiosonde: one frame per second with position, speed, temperature, humidity and
more. Other types, such as Graw DFM or Meteomodem M10 and M20, can't be read. Opening the tab changes nothing.

- **Start tracking balloons** retunes the radio (2.4 MS/s, gain 40 dB). There is no fixed frequency, so it first listens to each of three parts of
  400.15 to 406 MHz for 3 seconds and then stays where the most sondes are. All of those inside the window are read at once. The window is placed so that
  none is on the dongle's DC spike.
- **The status line always says what the radio is doing:** *Searching* and where, or *Receiving* and on which frequencies, or *Listening* where nothing
  is heard, and when it will search again.
- **It searches again** after 3 minutes without a frame, but never while a sonde is received. A signal that is recognized but too weak gets a minute; one that is
  only as wide as a sonde 15 seconds, and is then left out for 10 minutes. **Search again** does it at once, for sondes that started elsewhere in the band.
- **Only at** listens around one frequency and never searches. The frequency may be some kHz off.
- **Stop tracking** goes back to the source, frequency, mode, gain and running state from before, like tracking ships. It can't start while something is
  recorded or played, and is *Paused* during an automatically recorded pass. An IQ recording can start while the radio stays, but not while it is searching.
- **Symbols:** a balloon while it rises, a parachute while it falls, a diamond otherwise. The color of the symbol and of the trail is the altitude.
  The trail covers the whole flight, with at most 240 points: when it is full, every other one is dropped.
- **Received** is what the sonde sends. A dash means that it wasn't received, or isn't in this type. **Inferred** is what follows: rising or falling, the burst,
  the highest altitude, distance, bearing and elevation, and, without a pressure sensor, a pressure estimated from the altitude in a standard atmosphere.
- **The landing** is estimated every 10 seconds by simulating the rest of the flight 1000 times (a Monte Carlo simulation), see below. The cross is the middle.
  For the highlighted balloon there are also the areas with 50% and 90% of the simulated landings, and 50 of these as dots. The details give the place, the radius,
  the time, and which part of the way has a measured wind. If the sonde falls silent, the last estimate stays. On the ground it is called *landed*.
- **Temperature and humidity** need the calibration, which comes in 51 pieces, one per frame. So does the exact type. *Pressure* is only measured by some.
- **Time** is GPS time, 18 seconds ahead of UTC, or UTC with sondes that send the newer blocks. **Altitude** is above the WGS84 ellipsoid, which differs from
  sea level by up to about 100 m, depending on where you are.
- **Silent ones** fade after 30 seconds and disappear after 3 hours. This includes those left behind in another part of the band.
- **Encrypted ones** (RS41-SGM, military) are in the table with their serial number, frequency and battery. Nothing tries to decrypt them.
- **XDATA** from attached instruments, such as ozone sensors, is shown as it was sent.
- An IQ recording of a part of the band shows its sondes when it is played.
- On the command line: `radio decode rs41 --preset rs41`, with `--json` for all fields. `--file` reads a recording.
- Balloons are only kept in memory. **Nothing is looked up online, and nothing is uploaded.** Your location is only used on this computer.
- What may be received, and passed on, differs by country: see the [legal note](../README.md#legal).

### Satellites

The **Satellites** tab shows the space station and Meteor-M N2-3 and N2-4 on a map, lists their passes, and records them. Positions and
times are **calculated from orbit data**. They need no radio and don't mean that anything is received. Opening the tab changes nothing.

- **Your location** is needed first. Without it nothing is calculated and nothing is downloaded. It is the same one as for the other tabs.
- **The map** is centered on you, and directions from there are true. Farther out it stretches, up to the edge, which is the point on the other
  side of the Earth. There is therefore no scale bar; the rings show distances from you.
- **The area a satellite covers**, in which it is above the horizon, reaches about 2250 km around the space station and 3050 km around
  Meteor-M. It is a circle on the ground, but on the map only if it is centered on you. The line is dashed, and solid while you are inside.
- **Dots** show the path of the next orbit.
- **The list** has up to 40 passes of the next three days, by time. Those that reach 30° are marked *high*. Pointing at one shows its way
  across the sky and highlights the satellite on the map. Pointing at a satellite shows its next pass.
- **The sky view** has the horizon at the edge and overhead in the middle, north up and east to the right. ○ is where it rises, × where it sets.
  During a pass it shows the satellite, and next to it elevation, azimuth, distance and Doppler shift on the chosen frequency.
- **Satellites** chooses which ones are shown, and their frequency. Orbit data is only downloaded for those, and always for the space
  station, whose passes the SSTV panel shows.
- **Orbit data** follows [CelesTrak's rules](https://celestrak.org/usage-policy.php), for each satellite as described
  [above](#space-station-passes). If CelesTrak refuses a request, nothing more is requested for *any* satellite until you press **Update
  orbit**, because they ask for that. If the data of one satellite is no use, or it wasn't reached, the others aren't affected. Data older than a week
  brings a warning.
- **Receive this pass** tunes the radio 20 seconds before the satellite rises, records until 20 seconds after it has set, and goes back to
  what was being received. A later pass is waited for, until radiokit is closed, and can be called off. The running radio is used, or
  else the dongle, with the gain and correction last set. Set the gain beforehand: it is locked during the recording.
- **Record its passes** does the same by itself for all passes of a satellite that get high enough. radiokit has to be running and the computer
  awake.
- **One radio receives one satellite at a time.** If two passes overlap, a pass already being recorded is finished. Then come the ones you asked
  for, and then the order of the satellites, which the arrows change. The list says which are skipped, and why. If one satellite rises just
  after another has set, both are recorded.
- **It takes the radio only if it is free:** never during another recording, or while one is played. There is one attempt per pass. Tracking and
  scanning are *Paused* and go on afterwards. If you stop the recording and use the radio for something else, it stays there.
- **During a pass** the tab shows the frequency, the calculated Doppler shift, the time left, the size, and how far the signal is above the noise.
  The last one is measured: it compares the signal's channel with the rest of the band. Interference counts as a signal, too.
- **Size:** 1.024 million samples per second in 8 bits are 2 MB per second, so 1.8 GB for 15 minutes. The tab states the size before each
  pass and for the next 24 hours. radiokit never deletes recordings by itself; it stops recording when the disk is almost full.
- **Recordings are labeled** with satellite, frequency and time, such as `meteor-m2-3_137.9MHz_20261225T085441Z`. The metadata also has the
  published orbit data, to place images on a map later. Your location isn't in them, nor elevation or azimuth. But **whoever knows orbits can work
  out roughly where a complete pass was recorded** from when it begins and ends. That can't be avoided; keep it in mind before you share one.
- **Make images,** next to a recording in *Recordings*, has [SatDump](https://github.com/SatDump/SatDump) decode it. SatDump is a separate program
  that you install; if it is missing, the page says how to get it. Versions 1.2 and 2 are supported.
  - It runs in the background with the lowest priority, so the radio isn't disturbed, and can be stopped. After 30 minutes it is stopped anyway.
  - The satellites send 72 or 80 kbit/s, which is changed now and then. 72 is tried first, and then 80.
  - It gets the recording and the orbit data stored in it, but not your location. It normally downloads orbit data at every start; radiokit
    prevents that, and gives it an empty folder for its settings. What it leaves besides the images is deleted.
  - **No image found** is a normal result. The page lists likely causes, starting from how strong the signal was during the recording.
- **Weather images** has the images of each pass: the channels that were sent, and the color composites that SatDump makes from them. If the
  satellite flew north, they are turned so that north is at the top. They are in `meteor/` in the recordings folder, one folder per pass.
  Decoding a recording again replaces its images.
- **Show on the map,** next to a weather image, lays it under the coastlines, with adjustable **opacity** and a switch to hide it. Lost lines are
  transparent. The image is *received*, but its place is *calculated*: from the time of each line, the orbit stored with the recording, and the way
  the instrument looks at the ground, with the same model as SatDump and the numbers that it stores with the images.
  - **How well it fits** is measured: coastlines in the image are compared with those of the map, and the difference is shown in km, along the
    satellite's path and across it. Expect up to some ten km, since SatDump's numbers for Meteor-M N2-3 differ by 45 km between its versions.
    **Move it to fit** moves the whole image by the measured difference. If clouds hide the coasts, or at sea or at night, nothing can be
    measured, and the page says so.
  - An image has no place if the recording has no orbit (because it wasn't recorded as a pass), if another satellite was received than the
    planned one, or if its times are lost.
- **Packet radio** appears when it is chosen as the frequency of the space station. Its radio repeats packets that amateur radio stations send
  up, many of them with a position (APRS). They are read during the pass, or later with **Read packets** in *Recordings*.
  - **Which frequency** is in use is uncertain: ARISS named 437.825 MHz on 22 December 2026, while testing, and AMSAT the usual 145.825 MHz. Hence
    the choice. The radio is often switched off, so hearing nothing is normal.
  - **Stations** that sent a position are on the map as ◇, and satellites as before. Stations are *received*, satellites *calculated*. If a
    station leaves out digits of its position on purpose, the label says how exact it is.
  - **The list** has the latest 60 packets: sender, the relays (* marks the one that repeated it last), how far the signal was from its
    frequency, time and content. That distance is Doppler shift plus the dongle's own error. It is measured, not calculated.
  - **Nothing is verified.** The checksum shows that a packet arrived as it was sent, not that its content or its sender is true.
    Control characters are taken out, the length is limited, and everything is shown as plain text.
  - The packets themselves aren't stored, only the recording. They are forgotten when radiokit is closed.
- Digital signals such as Meteor's are silent, since they sound like noise. They are 150 kHz wide and are received 250 kHz away from the center,
  clear of the spike that dongles have there.
- The satellites and their frequencies are in `src/radiokit/config/satellites.toml`, with sources and the date they were checked.

### Scanner

The **Scanner** tab sweeps a band, lists the frequencies in use, and counts how often each was heard. Opening it changes nothing.

- **Start scanning** retunes the radio several times a second. Audio is silent, and the waterfall stands still. **Stop scanning** goes back
  to the source, frequency, mode, gain and running state from before. Going back and forth between scanning and tracking aircraft, balloons or ships doesn't lose
  them. After **Listen**, *Resume* and *Stop* lead back to the frequency listened to.
- Using the radio for anything else ends scanning. Changing gain or correction doesn't. Scanning isn't possible during a recording or
  while one is played. During an automatically recorded pass it is *Paused*.
- **Bands.** Each detection counts for the nearest channel:

  | Band | MHz | Channels every | Mode |
  |---|---|---|---|
  | Airband | 118–137 | 8.33 kHz | AM |
  | FM broadcast | 87.5–108 | 100 kHz | WBFM |
  | 2 m amateur | 144–148 | 12.5 kHz | NBFM |
  | Marine VHF | 156–162.05 | 25 kHz, from 156.025 | NBFM |
  | PMR446 | 446.0–446.2 | 12.5 kHz, from 446.00625 | NBFM |
  | Custom | up to 60 MHz wide, within 24–1766 | chosen, from the start of the range | AM, NBFM, WBFM |

  In the airband the frequency to tune to is shown. The names of 8.33 kHz channels differ: "118.010" is on 118.0083 MHz. In the Americas, 2 m
  repeaters are 15 or 20 kHz apart, so the frequency shown can be up to about 6 kHz off; use a custom range with that spacing.
- **Heard** is a number of looks. A look takes 0.05 s, and the status line says how often each frequency gets one, as measured. A band narrower
  than about 2 MHz, such as PMR446, is watched all the time. *Always on* means heard in at least 95% of 20 looks or more.
- **Sensitivity** is how far a signal must rise above the noise around it: 10 dB unless changed. That gave no false signals on simulated noise.
  Real interference is another matter: strong signals nearby, computers and the dongle itself make signals of their own.
- **Gain.** Yours is used if you set one. Automatic gain is replaced by 29.7 dB (19.7 for FM broadcast) while scanning: it needs time
  to settle and would make levels incomparable. If *Signal is clipping* appears, lower it: overload invents signals.
- **The graph** shows the latest level, the strongest so far, and a mark for each frequency found: filled if heard in the latest look.
  Pointing at a mark highlights the row, and the other way around. A click keeps it, **Esc** lets go.
- **The table** is sorted by how often or by frequency, and stays in order while you point at it. The 200 frequencies heard most are kept.
- **Clear results** starts counting again. Scanning another band starts a new list. **Ignore** hides a frequency until the page is closed.
- Results are only kept in memory, never in logs or files, and are gone when `radio ui` ends.
- Nothing says who is transmitting. What may be received differs by country: see the [legal note](../README.md#legal).

### Meteors

The **Meteors** tab listens for echoes of a distant transmitter from the trails of meteors. How detection works, and how well, is in
[meteors.md](meteors.md). Opening the tab changes nothing.

- **Received, inferred, calculated.** Every value is one of these, and marked. Received: time, length, strength, frequency. Inferred, with its
  reason: what caused it. Calculated from positions: which transmitter suits you, the antenna and the map. The page never says where a meteor
  was, nor which shower it belonged to, because one receiver can't know.
- **Setup** lists the transmitters. With a stored location they are sorted, and the best is suggested. Without one, choose by region: nothing is
  suggested then. Listening works in both cases. **Another frequency** is for a distant FM station, or a beacon that isn't listed. After a scan of
  the FM band in the **Scanner** tab, it offers the quietest frequencies.
- **The map** shows the area above which a meteor can be seen both from you and from the transmitter: *where echoes can come from*. It isn't
  where any meteor was.
- **Start listening** retunes the radio, 60 kHz beside the transmitter, at 256 kS/s. **Stop listening** goes back to the source, frequency, mode,
  gain and running state from before. Meteors, aircraft, balloons, ships, sensors and scanning exclude each other: the note beside a start button says what it ends.
  Tuning elsewhere in the *Receiver* tab ends it, too. It isn't possible during a recording or while one is played. While a satellite pass is
  received it is *Paused*, and goes on afterwards.
- **Gain.** Yours is used if you set one. Automatic gain is replaced by 40 dB, as it would turn down in an echo.
- **Sound.** An echo exactly on the transmitter's frequency is a tone of 1 kHz. Trails sound like short pings, and head echoes like a falling whistle.
- **The spectrum** shows the last 2 or 10 minutes, each frequency compared with its own noise. Echoes are framed: solid for probable meteors,
  dashed for others, with the letter of the type. A click on a frame selects the echo in the list, and the other way around. **Esc** lets go.
- **The list** has the latest 150 echoes. Those from before a restart have no spectrum anymore. Clear *Only probable meteors* to see the rest.
- **The last hour** says how many minutes of it were listened to, if it wasn't all. The first seconds, in which the noise is measured, don't count,
  and neither does lost signal.
- **History** has the echoes per hour of the last 24 hours, and a table of days by hours for 30 days, 90 days or a year. Striped fields are gaps, in which
  nobody listened. A dashed line shows what is usual for the hour, once there are 7 earlier days with it. **Save as CSV** exports it without the
  location. The file, its size and how rates are calculated are in [meteors.md](meteors.md#history).
- **Showers** has three parts. *More than usual?* compares the last 24 hours with the same hours of earlier days, and is inferred from the counts.
  The calendar lists active and coming showers, and for each the way of its radiant across your sky and the best hours: all calculated. *Every
  day, without any shower* shows the usual rhythm, so that the morning isn't mistaken for a shower. Without a location, there is only the calendar.
  How it is worked out and where the lists come from: [meteors.md](meteors.md#showers).
- **Sound.** The details of an echo play it again, from a second before it to a second after, at most 20 s. An echo exactly on the transmitter's
  frequency is a tone of 1 kHz. This is kept in memory for the latest few hundred echoes. *Save it* downloads one.
- **Clips.** In *Setup*, *Save a clip of every probable meteor* is off until you switch it on. Clips go to `recordings/echoes/` as WAV files of
  about 0.1 MB, named by time (UTC) and frequency only. At the limit, or when the disk is almost full, saving stops and the page says so:
  **nothing is deleted**. After you have made room or raised the limit, it goes on. Clips of simulated echoes go to `simulated/` in that folder.
- **A known satellite** (space station, Meteor-M) is named as the cause if an echo moved in frequency as calculated from its orbit. This is only
  shown and never stored.
- With the simulated radio, the history is invented, kept in memory only, and marked *Simulated*.
- Listening goes on with the page closed. It ends if the radio is unplugged or the computer goes to sleep, and doesn't start again by itself.

### Sensors

The **Sensors** tab lists wireless sensors that rtl_433 decodes. Opening the tab changes nothing.

- **rtl_433** is looked for every few seconds, so the tab notices when you have installed it (`sudo apt install rtl-433`). Versions 23.11 and 25.12 were tried.
  Without it the tab says what to do, and all other tabs work as usual.
- **Bands:** 433.92, 868, 315 and 915 MHz, or another frequency from 24 to 1765 MHz. One at a time: the bar on top says which. 256 kHz around the frequency
  are received, 512 kHz at 868 and 915 MHz.
- **Start listening** retunes the radio, 250 kHz beside the band, at 1.024 MS/s with a gain of 40 dB. **Stop listening** goes back to the source, frequency,
  mode, gain and running state from before. It can't start during a recording or while one is played. While a satellite pass is received it is *Paused*.
  Choosing another band changes nothing until you press **Listen to this band**; the gain you have set meanwhile is kept.
- **Recordings:** an IQ recording that contains one of the four bands shows its sensors when it is played.
- **The table** is sorted by any column with a heading to click, and the other way round by a second click. Yours always come first. Rows stay in place while
  you point at one. The list shows one type, yours only, or what contains the words you type.
- **Types** (tyre, weather, home, energy and water, other) are inferred from the model and from what is sent.
- **Identity:** model, ID and channel together. Two devices can have the same, and some get a new ID with a new battery.
- **Units:** °C, bar and psi for tyres, hPa for other pressure, km/h, mm. radiokit converts only where rtl_433 names the unit. Everything else is under *Also
  sent*, exactly as it came.
- **Heard** counts transmissions: repetitions within two seconds are one. **Sends** is the usual interval, known from the fourth transmission on.
- **Checked** says whether the sensor sends a checksum. Without one, a value can be wrong now and then, and so can a sensor that appears only once.
- **Fading:** after three of its usual intervals of silence, at most 5 minutes. After 10 minutes it leaves the list, unless you have named or marked it.
- **Starting again**, also on another band, begins a new list. Yours stay in it, as *not heard* until they send.
- **The Receiver tab** can do it, too: while it is tuned so that one of the four bands is received, sensors appear here.
- **Charts** show up to eight readings per sensor since listening was started. With more than 120 values, every other one is left out.
- **Warnings** for a low battery or a tyre below your limit are only for sensors marked as yours. An alert that the sensor sends itself, such as a fast leak,
  is shown for all.
- **What is stored:** model, ID, channel, name and limits of the sensors that you have named or marked (at most 100), in `~/.config/radiokit/sensors.json`, which
  only you can read. No readings. Everything else is only kept in memory, never in logs or files. **Nothing is looked up online.**
- **Left out on purpose:** remote controls, car keys, doorbells, alarm systems and utility meters, and any raw codes. Nothing is decrypted or sent.
- At most 200 sensors are kept, with 40 fields each.

### Narrow windows

Everything can be reached in a window 420 px wide. The bars at the top then take several rows, and below 760 px the lists of aircraft,
balloons, ships and satellites are under their map instead of beside it. The details of a sensor are under the list.

### Status

The bottom bar shows **Dropped samples** (lost between the dongle and radiokit, so missing for
everything), **Rows/s** of the waterfall and **Frames/s** of the page. *Behind* appears if this computer cannot process the signal in real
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
    ENG -->|"bounded queue"| AIS["Ships thread<br/>GMSK → messages → tracks"]
    AIS --> HUB
    ENG -->|"bounded queue"| SON["Balloons thread<br/>spectra → GFSK → frames → tracks"]
    SON --> HUB
    SON -->|"where to tune"| ENG
    ENG -->|"bounded queue"| SEN["Sensors thread<br/>shift, filter → messages → list"]
    SEN -->|"samples"| R433["rtl_433<br/>separate process"]
    R433 -->|"JSON lines"| SEN
    SEN --> HUB
    ENG -->|"bounded queue"| PKT["Packet thread<br/>FM → tones → AX.25 → stations"]
    PKT --> HUB
    ENG -->|"bounded queue (0.9 s)<br/>settled samples only"| SCN["Scanner thread<br/>PSD → signals → counts"]
    SCN --> HUB
    ENG -->|"bounded queue"| AUD["Audio thread<br/>Demodulator → 48 kHz"]
    ENG -->|"bounded queue (0.9 s)"| RDS["RDS thread<br/>FM → 57 kHz → bits → name, text"]
    RDS --> HUB
    ENG -->|"bounded queue (4 s)"| ECH["Echoes thread<br/>narrow band → spectra → echoes"]
    ECH --> HUB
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
- **So must ship messages.** Only those whose 16-bit checksum, length and sender fit are used; none are repaired. A position that would
  need more than 100 knots (300 for aircraft) is dropped, unless the next one agrees with it: then the earlier ones were wrong. At most 300
  ships with 40 earlier positions each are kept. What tracking aircraft, ships and balloons has in common is in `server/tracking.py`.
- **Both AIS channels come from one capture.** 288 kS/s around 162 MHz puts them 25 kHz to each side of the DC spike, outside the filters, and
  is 30 samples per bit. A message is found by its training sequence and start flag, which also give the timing and the frequency error.
- **Balloons are looked for in the spectrum.** One FFT per 10 ms finds what is as wide as a sonde, and only those places get a receiver, at most 24. So the
  work hardly depends on how many there are: on a laptop with a Core i7 of 2021, 2.4 MS/s took 11% of one core without a sonde and 14% with eight.
  Interference is often a comb of lines. Lines are narrower than a sonde, so they come last when receivers are handed out, and don't stop the search.
  Bytes are repaired with the Reed-Solomon code, and then each block's checksum must fit as well. Impossible positions and jumps are dropped.
  Which part of the band comes next is decided in `server/balloonplan.py`, from seconds of signal, without a thread or the radio.
- **The landing is a Monte Carlo simulation** (`radiokit/rs41/landing.py`). The sonde measures the wind in layers of 250 m on its way up, and drifts through them
  again on its way down. Drawn at random are the altitude of the burst (28 ± 5 km, but above where it is), the speed of fall and how that changes, how the wind
  has changed since it was measured, the wind in layers that weren't heard, and the ground (±100 m; terrain isn't known). It takes about 10 ms per balloon.
  The random numbers are always the same, so the estimate doesn't jump about.

  The spreads were set with 26 real flights and tested with 30 others ([MiRadOr](https://doi.org/10.5281/zenodo.24111862): RS41-SG, northern Germany in November 2025 and the
  Netherlands in March 2026, CC BY 4.0). Distances are in km, to where the sonde was last heard below 1.5 km:

  | Estimated | Still to drift | Typical error | 9 of 10 within | Landings inside the 90% area |
  |---|---|---|---|---|
  | rising, at 10 km | 32 | 53 | 99 | 97% |
  | rising, at 15 km | 25 | 19 | 36 | 100% |
  | 45 s after the burst | 20 | 4.2 | 22 | 100% |
  | falling, at 15 km | 19 | 3.2 | 5.9 | 90% |
  | falling, at 10 km | 13 | 2.4 | 4.4 | 90% |
  | falling, at 6 km | 7 | 0.9 | 1.8 | 100% |
  | falling, at 4 km | 4 | 0.8 | 1.4 | 100% |

  These balloons burst at about 20 km, lower than most, so the estimates before the burst were worse than usual. If the flight was only heard from 8 km on, the error at the
  burst was 9 km instead of 4. The weather was mostly calm: with fast changes, mountains or a parachute that fails, expect more.
- **Packets are found without knowing the Doppler shift.** Receivers 3 kHz apart cover 11 kHz to each side, which is enough for the space station at
  437.825 MHz and for the dongle's error. The one that fits best is used, and the frequency measured from it. So this needs neither an orbit nor a
  location. At most 200 stations are kept. AIS uses the same framing (`radiokit/hdlc.py`).
- **Scanning never uses samples from before a retune.** Blocks labelled with the old frequency are ignored, and so are the first 25 ms after the
  new one appears: with a dongle (R820T) the samples were right 3 ms after tuning at the latest, in 120 retunes. A look that lost
  samples is repeated, and one that was skipped in the queue isn't counted.
- **Slices of a band overlap, channels don't.** Each channel belongs to one slice, so what is received twice counts once. The spike in the
  middle of a slice falls between two channels. The parts shared with `radio scan` are in `radiokit/analysis/scanner.py`, bands and slices in
  `server/scanplan.py`, and the counting in `server/scan.py`.
- **Listening for meteors leaves gaps out.** A block that was skipped or lost ends the echoes going on, and its time isn't counted as listened to.
  Detection is in `radiokit/meteors/`, which `radio meteors` uses as well. The part of the server is called *echoes* (`server/echoes.py`), because
  `server/meteor.py` is about the Meteor-M satellites.
- **rtl_433 gets samples, never the dongle.** It is started with a list of arguments, without a shell, and reads from its standard input. An empty configuration file is
  named, so none on this computer is used: such a file could make it send data elsewhere. Only the sensors thread waits for it, never the engine: if it stops
  reading, blocks are skipped and counted as lost, and after 5 seconds it is ended. After a crash it is started again after 1, 5 and 30 seconds, and then no more
  until you press **Try again**. What it prints is made by strangers' transmitters, so types, lengths and the number of fields are limited.
- **Two habits of rtl_433 are worked around.** Above 800 MHz it ignores a sample rate of exactly 250 kS/s, so it is given 250 001. And it would use another
  detector there, which misses simulated thermometers at 512 kS/s, so radiokit asks for the usual one (`-Y classic`). See `radiokit/sensors/rtl433.py`.
- **Sensors are received beside the center.** The dongle's DC spike would hide weak ones. With simulated signals, shifting and filtering them before rtl_433 finds
  sensors about 8 dB weaker than handing it the band as it is. This takes about 15% of one core on a Core i7-11800H, and rtl_433 itself under 1%.
- **RDS has a receiver of its own.** The filters for listening would remove it, so it has its own from the same blocks: 200 kHz wide, then FM, then the part around
  57 kHz. It doesn't need the pilot tone, which mono stations may not send. The clock and the phase are measured from the data itself, so a dongle that is 100 ppm off doesn't
  matter. It runs only while the receiver is in WBFM, and not during passes of Meteor-M, whose data uses the same mode. See `radiokit/rds/` and `server/rds.py`.
- **How sensitive RDS is,** measured with simulated stations (2 kHz of deviation for RDS, six runs of 12 seconds for each row). The first column is how far the station is above the
  noise in 200 kHz:

  | Signal | Blocks without errors | Name after |
  |---|---|---|
  | 20 dB and more | 93% and more | 2 to 4 s |
  | 18 dB | 77% | 3 to 4 s |
  | 17 dB | 62% | 4 to 7 s |
  | 16 dB | 44% | 4 to 11 s, in half of the runs |
  | 15 dB and less | 27% and less | not within 12 s |

  No wrong name or text appeared in any of them, nor in half an hour of random bits. At most two wrong bits next to each other are repaired, and never while looking for where blocks begin. Names, types and
  flags are only taken from blocks that needed no repair.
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
- **Satellites move without messages.** Every ten minutes browsers get the path of each satellite for the next orbit, one point per minute, and
  calculate the positions between (`frontend/src/lib/satellites.ts`). These are within 1 km and 0.1° of the server's own. The place as seen by the
  user is sent in km east, north and up, because angles change too abruptly when a satellite passes overhead.
- **Which pass is received** is decided in `server/passplan.py`, once a second, from what is asked for at that moment. A pass that can't be
  recorded is taken out, so that another one gets its turn.
- **Settings survive changes of the program.** A part of `station.json` that isn't understood is left out; the location is kept.
- The message format is documented in `radiokit/server/protocol.py`.

## Performance

Measured on 27 December 2026 for one minute with `node frontend/e2e/endurance.mjs 1`, on a laptop with a Core i7-11800H: the simulated radio at
2.4 MS/s, a 4096-point waterfall, FM audio, and IQ and audio being recorded.

| | Simulated radio | Dongle |
|---|---|---|
| Processor, in % of one core | 114 to 119, including the making of the signals. About 21 of it is RDS | not measured yet |
| Memory of the server | 174 MB, steady | |
| Memory of the page | 40 MB, steady | |
| Waterfall | 30 rows/s, 60 frames/s | |
| Samples dropped, audio dropouts | 0, 0 | |

Longer runs, and those with a dongle, are in the [checklist](dongle-checklist.md#3-endurance).

## Working on the frontend

```bash
uv run radio ui --simulate --no-open    # terminal 1
cd frontend && npm install && npm run dev   # terminal 2: hot reload, forwards /ws and /api
make check-ui                           # type check, unit tests, browser smoke test
```

`frontend/src/assets/map.json` is made by `scripts/make_map.py` from [Natural Earth](https://www.naturalearthdata.com)
data, which is in the public domain. The page loads it when a tab with a map is first opened. `map-fine.json`, from the same
script, has more points; the aircraft map uses it when you look closely. `aviation.json` is made by `scripts/make_aviation.py` from
OurAirports, Natural Earth and Wikidata. `lib/countries.ts` has the ranges of addresses from ICAO Annex 10.
