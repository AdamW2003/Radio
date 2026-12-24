# radiokit

A clean, tested Python foundation for working with an **RTL-SDR Blog V3** on Linux:
**acquire** IQ from the dongle, **record** it to SigMF without dropping samples, **play it back**
as if it were live, **look at it** (spectrum, waterfall, band scan), **demodulate** it
(WBFM, NBFM, AM, USB/LSB) and **decode** it with plug-in decoders.

It is a base to build on (ADS-B, weather satellites, ISM sensors, pagers, scanners…), not a
finished application. Hardware is just one interchangeable source, so every part works on a
machine without a dongle: there is a synthetic "virtual radio" and there are sample recordings.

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

# 6. Run the test suite
make test            # or: uv run pytest
```

Tip: `source .venv/bin/activate` lets you type `radio …` instead of `uv run radio …`.

**No dongle?** Every live command accepts `--simulate`, which uses a virtual radio with FM
stations at 88.5, 94.9, 99.5, 100.1 and 104.3 MHz, AM airband at 121.5 MHz, NBFM at
146.52 MHz, an OOK sensor at 433.92 MHz and a CW carrier at 7.1 MHz. The bundled recordings
in [`data/samples/`](data/samples) work with every file-based command:

```bash
uv run radio listen --preset fm_broadcast --simulate
uv run radio play data/samples/fm_broadcast_synthetic.sigmf-meta -o fm.wav
uv run radio decode ook --file data/samples/ism433_ook_synthetic.sigmf-meta
uv run radio scan --start 88M --stop 108M --step 2M --simulate --plot scan.png
```

## Browser interface

```bash
uv sync --extra ui           # or: pip install 'radiokit[ui]'
make ui                      # source checkout only: builds the page once (needs Node.js 22.12+)
uv run radio ui --simulate   # leave out --simulate to use the dongle
```

This serves a receiver on your own computer: a live full-bandwidth waterfall and spectrum,
click-to-tune, WBFM/NBFM/AM/SSB audio, squelch, the dongle's gain controls, and recording and
playback of IQ and audio. It is under construction: SSTV is not in it yet. See [docs/ui.md](docs/ui.md).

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
| `radio decode NAME -f … \| --file REC [-O key=value] [--json]` | Run a decoder plugin |
| `radio decoders` | List decoders and their options |
| `radio ui [--simulate] [--preset NAME] [--port 8073] [--recordings DIR]` | Live waterfall, receiver and recorder in the browser (needs the `ui` extra) |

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
        DEC["decoders/<br/>plugin registry (ook, …)"]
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
  decoders/   Decoder base, registry (+ entry points), OOK/PWM/PPM example
  analysis/   spectrum/waterfall of a source, signal detection, band scanner
  viz/        static matplotlib plots, live spectrum/waterfall
  config/     pydantic models, presets.toml
  cli/        `radio` (typer)
  server/     `radio ui`: engine, WebSocket protocol, web server (optional `ui` extra)
  device.py   discovery, capabilities, safe open/close, `radio doctor` checks
  pipeline.py run_pipeline, DemodSink, DecoderSink
tests/        unit, round-trip, chunk-boundary, mocked-dongle, CLI, examples, @hardware
frontend/     browser interface (TypeScript, Svelte, WebGL2)
examples/     record_fm, demod_to_wav, waterfall_from_file, scan_fm_band, run_decoder,
              custom_decoder_plugin, async_stream
data/samples/ two tiny synthetic cu8 SigMF recordings (FM station, 433 MHz OOK sensor)
docs/         linux-setup, rtl-sdr-v3-notes, dsp-primer, extending, ui
scripts/      setup-linux, blacklist-dvb-driver, install-udev-rules,
              build-librtlsdr-blog, make_fixtures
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

CI (GitHub Actions) runs lint, `mypy --strict` and the tests on Python 3.11 and 3.13, without
librtlsdr or PortAudio installed.

## Documentation

- [docs/linux-setup.md](docs/linux-setup.md): driver blacklist, udev, building the
  rtl-sdr-blog librtlsdr, `rtl_test`, common errors and fixes
- [docs/rtl-sdr-v3-notes.md](docs/rtl-sdr-v3-notes.md): hardware facts, direct sampling,
  bias-tee safety, gain strategy, DC spike/offset tuning, antennas
- [docs/dsp-primer.md](docs/dsp-primer.md): IQ, sample rate vs bandwidth, mixing, filtering,
  decimation, demodulation, linked to the code
- [docs/extending.md](docs/extending.md): writing a decoder plugin and a preset
- [docs/ui.md](docs/ui.md): the browser interface: use, network access, how it works

## Verified vs. needs hardware

Everything is tested on synthetic signals and the bundled recordings, including the
`RtlSdrSource` threading, drop accounting, offset tuning and bias-tee shutdown (against a fake
device). What can **only be confirmed with a real V3** is the end-to-end behaviour of
librtlsdr itself: actual drop-free throughput at 2.4 MS/s on your machine, gain/AGC behaviour,
bias-tee switching, direct sampling, and real-station audio quality. Run
`make test-hardware` with the dongle attached.

## Future work

Deliberately out of scope for the foundation:

- WBFM **stereo** (19 kHz pilot, 38 kHz L-R) and **RDS** decoding
- Decoders: **ADS-B/Mode S** (1090 MHz PPM + CRC-24), POCSAG/FLEX pagers, AIS, **Meteor-M
  LRPT** (QPSK; NOAA APT ended in 2025), device-specific ISM protocols (or bridge to `rtl_433`)
- Adaptive resampling to lock audio to the sound card clock on long `listen` sessions (the
  browser interface already does this)
- A frequency-hopping **scanner that stops on activity**
- `rtl_tcp` network source; multi-dongle coherent capture
- SigMF archives (`.sigmf` tar) and multi-capture recordings with retuning
- Recording and SSTV reception in the browser interface
