# What is confirmed

radiokit was built and tested mostly with simulated signals. This page says what has been checked against something independent, and
what hasn't. The [checklist](dongle-checklist.md) has a test for every open point.

**As of 27 December 2026:**

| Part | Checked against | With a real signal |
|---|---|---|
| FM reception, recording, playback | Simulated radio; automatic tests with a dongle | **Received.** Nobody has judged the sound yet |
| Names of FM stations (RDS) | Examples in the standard, data that real stations sent, one recording of a real station | **Not yet** |
| Aircraft (ADS-B) | Published messages | **Received** for some minutes. Positions not compared with another source |
| Scanner | Simulated signals | **Ran** for some minutes: a strong FM station appeared in the right place. The rest wasn't compared |
| Ships (AIS) | Published sentences | None heard in four minutes. Perhaps none was in range |
| Weather balloons (RS41) | One real frame, one set of real measurements, one sound recording of a real sonde | None heard in some minutes of searching |
| Landing estimate | 30 real flights, published by others | Not yet |
| SSTV | Recordings and an encoder made by others | Not from the space station yet |
| Satellite passes | Another program (PyEphem), to within a second | Not compared with observations |
| Weather images (Meteor-M) | A stand-in for SatDump, written after its source code | Neither the real SatDump nor a real pass used yet |
| Packet radio | Examples in the APRS specification | None received yet |
| Meteors | Simulated echoes | None received yet |
| Sensors (rtl_433) | Simulated signals, and recordings of real sensors made by others | **None heard** in ten minutes on three bands |
| Bias tee, shortwave (direct sampling) | A pretend dongle | Not yet |

## Details

**Names of FM stations (RDS).** What was tested how:

- *Simulated:* stations made by radiokit, at every sample rate, with noise, a clock that is off by 100 ppm, a wrong phase, without a pilot tone, and with lost samples. How
  strong a station has to be is in [ui.md](ui.md#how-it-works).
- *Against published data:* the examples of checkwords, offset words and dates in the standard (NRSC-4, which contains EN 50067:1998), and groups that stations in seven
  countries sent, quoted in the tests of [redsea](https://github.com/windytan/redsea).
- *Real recordings by others:* 4 seconds of IQ of a station in the USA, from [PySDR](https://pysdr.org), and 0.7 seconds of the multiplex of one in Finland, turned back into a radio signal.
  Name, text and type of the first came out, and code and type of the second. All groups that both read are the same in redsea (development version of 1.4). The license of these recordings isn't clear, so they
  aren't among the tests.
- *Received for real:* **nothing yet.** The [checklist](dongle-checklist.md#15-names-of-fm-stations) says how.

**Ships.** The demodulator was only tried with simulated signals: no recording by others was found whose license allows using it.

**Weather balloons.**
- The frame and the measurements were published with [ra-firmware](https://github.com/einergehtnochrein/ra-firmware). Position, serial number,
  temperature, humidity and pressure come out as they should.
- In a sound recording of a real, encrypted sonde ([RS41_Decoding](https://github.com/bazjo/RS41_Decoding)), turned back into a radio signal, all 41
  frames were read. It has no license, so it isn't among the tests.
- With simulated sondes, every frame is read at an Eb/N0 of 9 dB and nearly all at 8 dB.
- The newer blocks for position (0x82, 0x83) follow descriptions by others and haven't been checked against real data.
- The estimate of the landing was tested with flights from northern Germany and the Netherlands
  ([MiRadOr](https://doi.org/10.5281/zenodo.24111862), CC BY 4.0), whose balloons burst at about 20 km. In mountains, and in stronger or more changeable
  winds, it will be worse. The numbers are in [ui.md](ui.md#how-it-works).

**Weather images.** The stand-in imitates SatDump 1.2.2 and 2. Places on the map agree with SatDump's formulas to within 100 m, and errors put into
simulated images are measured to within 3 km. How large the error of real images is remains to be seen.

**Packet radio.** With simulated signals, nearly every packet is read from 10 dB above the noise, and none at 7 dB.

**Meteors.** Of simulated echoes of 0.2 s, 96% are found at 10 dB over the noise in 25 Hz. That says nothing about how many real ones an
antenna receives.

**Sensors.** What was tested how:

- *Simulated:* thermometers (Nexus) and tyres (Ford) made by radiokit are decoded by the real rtl_433, versions 23.11 and 25.12, in all
  four bands with the right values. Most
  automatic tests use a stand-in that imitates rtl_433 25.12; one CI job uses the real program. Tyres of other makes, and all other models, were never simulated.
- *Real recordings by others:* of 53 files from [rtl_433_tests](https://github.com/merbanan/rtl_433_tests), rtl_433 alone finds something that
  radiokit counts as a sensor in 30. Through radiokit it is 26. Of these recordings, 6 with sensors were made at 868 or 915 MHz. They have no license, so they
  aren't among the tests.
- *Received for real:* **nothing yet.** With a dongle, 6.5 minutes at 433.92 MHz, 2.5 at 868 and half a minute at 315 brought no sensor. That may be the
  place, the antenna or the time of day, or a mistake that only shows with real signals. Tuning, going back to the station from before and ending rtl_433
  worked, without lost samples. 915 MHz wasn't tried.

**Orbits.** The download has been tried against CelesTrak.
