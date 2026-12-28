# Command line

Run commands from the repository folder as `uv run radio …`, or as `radio …` after `source .venv/bin/activate`. Every command has
`--help` with all of its options.

| Command | What it does |
|---|---|
| `radio ui` | Opens the [browser interface](user-guide.md) |
| `radio doctor` | Checks the setup: library, kernel driver, permissions, dongle, sound |
| `radio devices` | Lists dongles, with tuner and valid gains |
| `radio listen -f 100.1M --demod wbfm` | Plays live radio, or writes a WAV with `-o` |
| `radio record -f 100.1M -t 10s -o NAME` | Records IQ to [SigMF](https://sigmf.org), or a headerless file with `--raw` |
| `radio play REC --demod wbfm` | Plays a recording, or writes a WAV with `-o` |
| `radio info REC` | Describes a recording |
| `radio spectrum -f 433.92M` | Shows spectrum and waterfall, and lists signals. `--live`, `--file REC`, `-o FILE.png` |
| `radio scan --start 88M --stop 108M` | Sweeps a band and lists signals. `--plot FILE.png`, `--csv FILE.csv` |
| `radio decode NAME` | Runs a [decoder](#decoders), live or on a recording |
| `radio decoders` | Lists decoders and their options |
| `radio meteors` | [Listens for meteors](#meteors) |
| `radio sensors` | [Receives wireless sensors](#sensors) nearby, live or from a recording. Needs rtl_433 |
| `radio presets` | Lists [presets](#presets) |

**Values:** frequencies can be written `100.1M`, `433.92e6`, `1090MHz` or `500k`, and durations `10s`, `500ms` or `1m30s`.

**Options that live commands share** (`scan`, `meteors` and `ui` have only some of them):

| Option | Meaning |
|---|---|
| `-f`, `-r`, `-g`, `-t` | Frequency, sample rate, gain in dB or `auto`, duration |
| `-p NAME` | Start from a preset. Other options override it |
| `--simulate` | A simulated radio: no dongle needed |
| `--ppm N` | Corrects the dongle's frequency error |
| `--lo-offset 250k` | Tunes beside the signal, to avoid the [DC spike](rtl-sdr-v3-notes.md#dc-spike-and-offset-tuning) |
| `--direct-sampling 2` | Shortwave below 24 MHz, on the V3 |
| `--bias-tee` | Puts 4.5 V on the antenna port. **[Read this first](rtl-sdr-v3-notes.md#bias-tee-read-before-enabling)** |
| `-d N` | Which dongle, if there are several |

## Decoders

`radio decode NAME` uses the decoder's own preset unless you give a frequency or another preset. `--file REC` decodes a recording,
`--json` prints one object per line, and `-O key=value` sets an option.

| Name | What it reads | Preset | Notes |
|---|---|---|---|
| `adsb` | Aircraft, 1090 MHz | `adsb_1090` | Needs exactly 2 MS/s |
| `ais` | Ships, 162 MHz | `ais` | `--nmea` prints AIVDM sentences for other programs |
| `rds` | Name, text and type of programme of an FM station | `fm_broadcast` | See [below](#names-of-fm-stations) |
| `rs41` | Weather balloons, 400–406 MHz | `rs41` | Every Vaisala RS41 in the received band at once |
| `sstv` | Pictures: PD120, PD180, Robot 36 | `iss_sstv` | Also reads WAV. `-O output=DIR` saves the pictures |
| `packet` | AX.25 and APRS, 1200 bit/s | `iss_packet` | Also reads WAV |
| `ook` | Pulses of simple 433 MHz sensors and remotes | `ism_433` | Prints raw bits. For particular devices, see [Sensors](#sensors) |

Decoders from other packages appear here, too: see [extending.md](extending.md).

### Names of FM stations

```bash
radio decode rds -f 100.1M              # name, text and type, whenever something new is known
radio decode rds --file REC --json      # from a recording of IQ
radio decode rds -p fm_broadcast_us     # types of programme as in North America (RBDS)
```

Each line has everything known at that moment. With `--json` it also has the number of blocks received, repaired and rejected. A station that isn't in the
middle of a recording needs `-O offset_hz=250k`, how far it is from there. The names of types follow the preset's de-emphasis, or `-O deemphasis_us=75`. WAV files don't work: RDS is
above what can be heard, and is lost in them.

## Meteors

```bash
radio meteors --list              # transmitters, those that suit your location first
radio meteors -T ID -t 1h         # listen to one of them
radio meteors -f 143.05M          # or to any steady carrier; with --fm to a distant FM station
radio meteors -T ID --file REC    # look for echoes in a recording
```

`--save NAME` keeps the narrow band around the transmitter, 230 MB per hour. How detection works: [meteors.md](meteors.md).

## Sensors

```bash
radio sensors                     # wireless sensors at 433.92 MHz, until Ctrl+C
radio sensors -b 868 -t 10m       # another band: 433, 868, 315 or 915
radio sensors -f 434.4M           # or a frequency of your choice
radio sensors --file REC --json   # a recording made in one of these bands, one JSON object per message
```

This needs [rtl_433](https://github.com/merbanan/rtl_433) (`sudo apt install rtl-433`). radiokit reads the dongle and hands it the samples, so it never
opens the dongle itself, and none of its configuration files are used. What is printed contains the IDs of other people's sensors: think before you store
or share it. The radio is tuned 250 kHz beside the band, at 1.024 MS/s and 40 dB of gain unless you set one.

## Browser interface

`radio ui` starts receiving right away with `--simulate`, `-f` or `-p`. Otherwise you choose the source in the page.

| Option | Meaning |
|---|---|
| `--port N` | 8073 unless changed; 0 for any free one |
| `--recordings DIR` | Where to record to and play from. `recordings/` unless changed |
| `--no-open` | Doesn't open a browser |
| `--host 0.0.0.0`, `--allow-host NAME` | Opens it to your network. **There is no password**: see [who can connect](ui.md#who-can-connect) |

## Presets

| Name | For |
|---|---|
| `fm_broadcast`, `fm_broadcast_us` | FM broadcasts: most of the world, or the Americas and South Korea |
| `airband` | Aircraft voice, AM |
| `ham_2m_nbfm` | Amateur radio, 2 m |
| `hf_direct` | Shortwave, 40 m amateur band, by direct sampling |
| `ism_433` | Sensors and remotes at 433.92 MHz |
| `adsb_1090`, `ais`, `rs41` | Aircraft, ships, weather balloons |
| `iss_sstv`, `iss_packet` | Space station: pictures, packet radio |
| `noaa_apt_137` | The 137 MHz weather satellite band. NOAA's satellites stopped in 2025 |

To add your own, see [extending.md](extending.md#adding-a-preset).

## Trying it without a dongle

`--simulate` has these signals:

| Frequency | Signal |
|---|---|
| 100.1 MHz | FM station *SIM ONE*, with a text that changes and a clock |
| 88.5, 94.9, 104.3 MHz | FM stations: mono without a pilot tone; accented letters; texts in place of the name |
| 99.5 MHz | FM station without RDS |
| 121.5 MHz; 119.1, 124.2, 124.2083, 129.425, 134.975 MHz | Airband: always on; now and then |
| 145.8 MHz | SSTV, repeating a test card |
| 145.825, 437.825 MHz | Packet radio |
| 146.52 MHz | NBFM |
| 162 MHz, 400–406 MHz, 1090 MHz | Ships, weather balloons, aircraft |
| 433.92 MHz | OOK sensor; two thermometers and two tyres for `radio sensors` |
| 7.1 MHz | Steady carrier |

The recordings in [`data/samples/`](../data/samples) work with every command that reads files:

```bash
radio play data/samples/fm_broadcast_synthetic.sigmf-meta -o fm.wav
radio decode ook --file data/samples/ism433_ook_synthetic.sigmf-meta
radio decode sstv --file data/samples/sstv_robot36_wikipedia.wav -O output=pictures
```
