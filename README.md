# radiokit

Receive radio with an **RTL-SDR Blog V3** on Linux: listen, record, and decode what is in the air, in your browser, on the
command line or from Python.

![The Receiver tab with the simulated radio: spectrum on top, waterfall below, controls on the right](docs/images/ui.png)

| | What you can do |
|---|---|
| **Listen and record** | FM, NBFM, AM and SSB, with a live waterfall. FM stations are shown with name and text (RDS). Record the whole band and tune around in it later |
| **Aircraft** | Live map from ADS-B, and airband voice |
| **Ships** | Live map from AIS |
| **Weather balloons** | Track RS41 radiosondes, with an estimate of where they will land |
| **Satellites** | Predict and record passes. SSTV pictures and packet radio from the space station, weather images from Meteor-M (with [SatDump](https://github.com/SatDump/SatDump)) |
| **Scanner** | Sweep a band and list the frequencies in use |
| **Meteors** | Count the echoes of meteors, and compare them with the calendar of showers |
| **Sensors** | Thermometers, weather stations and tyre pressure sensors nearby (with [rtl_433](https://github.com/merbanan/rtl_433)) |

**No dongle?** Nearly all of it can be tried with a simulated radio.

> **Mostly tested with simulated signals so far.** FM and aircraft have been received with a real dongle. Ships, balloons, meteors,
> satellites, sensors and the names of FM stations (RDS) have not. See [what is confirmed](docs/status.md).

![The Aircraft tab with simulated aircraft: a map, a table, and the details of one aircraft](docs/images/aircraft.png)

## Quick start

You need Linux, [uv](https://docs.astral.sh/uv/) and Node.js 22.12 or newer (to build the page).

**Without a dongle:**

```bash
make setup                   # install the Python packages
make ui                      # build the page: once, and after each update
uv run radio ui --simulate
```

**With a dongle:**

```bash
scripts/setup-linux.sh       # driver, permissions, uv and Python packages. Uses sudo
# unplug the dongle and plug it in again
uv run radio doctor          # checks that everything is in order
make ui
uv run radio ui -f 100.1M    # the frequency of a strong FM station near you
```

Your browser opens <http://127.0.0.1:8073>. Press **Play** to listen, and **Ctrl+C** in the terminal to quit. The
[user guide](docs/user-guide.md) goes on from here: antenna, gain, and each of the tabs.

Something isn't working? See [common problems](docs/user-guide.md#if-something-is-wrong) and
[driver errors](docs/linux-setup.md#common-errors).

## Command line

```bash
uv run radio listen -f 100.1M --demod wbfm                   # listen
uv run radio record -f 100.1M -t 10s -o recordings/fm        # record IQ as SigMF
uv run radio play recordings/fm.sigmf-meta --demod wbfm      # play it back
uv run radio scan --start 88M --stop 108M                    # list the stations in a band
uv run radio decode adsb                                     # aircraft; also ais, rds, rs41, sstv, packet, ook
uv run radio meteors --list                                  # transmitters for listening to meteors
uv run radio sensors                                         # wireless sensors nearby; needs rtl_433
```

Add `--simulate` to try a live command without a dongle. All commands, decoders and presets: [docs/commands.md](docs/commands.md).

## Python

```python
from radiokit.demod import make_demodulator
from radiokit.pipeline import DemodSink, run_pipeline
from radiokit.sinks import WavSink
from radiokit.sources import RtlSdrSource

with RtlSdrSource(100.1e6, 2.4e6, gain=30) as src:
    wav = DemodSink(make_demodulator("wbfm", src.sample_rate), [WavSink("fm.wav", 48_000)])
    run_pipeline(src, [wav], duration_s=10)
```

See [`examples/`](examples) for more, and [docs/extending.md](docs/extending.md) to write a decoder of your own.

## Documentation

| | |
|---|---|
| **Using it** | [User guide](docs/user-guide.md) · [Commands](docs/commands.md) · [Browser interface in detail](docs/ui.md) · [Meteors](docs/meteors.md) |
| **Hardware** | [Linux setup](docs/linux-setup.md) · [RTL-SDR V3 notes](docs/rtl-sdr-v3-notes.md) · [First run with a dongle](docs/dongle-checklist.md) |
| **Developing** | [Architecture](docs/architecture.md) · [Extending](docs/extending.md) · [DSP primer](docs/dsp-primer.md) · [What is confirmed](docs/status.md) |

## Development

```bash
make check           # lint, types and Python tests; no dongle needed
make check-ui        # type check, unit tests and browser tests of the page
make test-hardware   # Python tests, with those that need a dongle
```

## Future work

- Stereo for FM broadcasts
- Decoders for pagers (POCSAG, FLEX), and a Meteor-M decoder that doesn't need SatDump
- More SSTV modes (Scottie, Martin), and Doppler correction for recorded passes
- A scanner that stops on activity, or records it
- `rtl_tcp` as a source, and several dongles at once
- SigMF archives, and recordings that go on while retuning
- `radio listen` following the clock of the sound card in long sessions, as the browser interface does

## Legal

radiokit only receives. Laws on receiving and decoding differ by country: listening to encrypted, cellular, private pager or other
non-public traffic, or passing on what you hear, may be illegal where you live. You are responsible for how you use it. The maps aren't
for navigation or for avoiding collisions.

[MIT License](LICENSE).
