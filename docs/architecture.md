# Architecture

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
        DEC["decoders/<br/>plugin registry (ook, sstv, packet, adsb, ais, rs41, rds, …)"]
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

## Key interfaces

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

## Using the library

```python
from radiokit.sources import RtlSdrSource
from radiokit.sinks import SigMFRecorder, WavSink
from radiokit.demod import make_demodulator
from radiokit.pipeline import DemodSink, run_pipeline

with RtlSdrSource(100.1e6, 2.4e6, gain=30) as src:
    rec = SigMFRecorder.from_source_info("recordings/fm", src.info())
    wav = DemodSink(make_demodulator("wbfm", src.sample_rate), [WavSink("fm.wav", 48_000)])
    run_pipeline(src, [rec, wav], duration_s=10)  # record IQ and audio at the same time
```

More examples are in [`examples/`](../examples). To add a decoder, preset, demodulator, source or sink, see
[extending.md](extending.md).

## The browser interface

`radio ui` doesn't use `run_pipeline`. Its engine is the only reader of the source and hands each block to threads for the
waterfall, audio, recording and each decoder, through bounded queues. How that works is in [ui.md](ui.md#how-it-works).

## Other programs

Two are used if they are installed, and neither is needed for anything else. Both run as separate processes with a list of arguments and without a shell, and
none of their code is in radiokit, which is under the MIT license.

| Program | For | How |
|---|---|---|
| [SatDump](https://github.com/SatDump/SatDump) | Weather images | Reads a finished recording |
| [rtl_433](https://github.com/merbanan/rtl_433) (GPL-2.0) | Wireless sensors | Gets samples on its standard input while they are received, and prints JSON. How this is kept safe is in [ui.md](ui.md#how-it-works) |

## Repository layout

```
src/radiokit/
  sources/    SampleSource, RtlSdrSource, FileSource, SyntheticSource
    simulated/  what SyntheticSource receives: simple emitters, FM and SSTV stations, aircraft, ships,
                packets, balloons, sensors
  sinks/      SigMFRecorder, RawRecorder, AudioSink, WavSink, NullSink
  dsp/        convert, dc, mixer, filters, resample, agc, spectrum, power, window
  demod/      WBFM/NBFM (de-emphasis 50/75 µs), AM, USB/LSB + registry
  decoders/   Decoder base, registry (+ entry points), OOK/PWM/PPM, SSTV, packet radio, ADS-B, AIS, RS41, RDS
  sstv/       SSTV modes (PD120, PD180, Robot 36), receiver, encoder for tests
  adsb/       Mode S demodulator, ADS-B messages, positions (CPR), encoder for simulation
  ais/        two-channel GMSK demodulator, framing, AIS messages, AIVDM sentences, encoder for simulation
  rs41/       weather balloons: GFSK demodulator for all of the band received, Reed-Solomon code, frames,
              calibration, estimate of the landing, encoder for simulation
  packet/     1200 baud AFSK demodulator, AX.25 frames, APRS reports, encoder for simulation
  meteors/    echoes of meteors: narrow band, detector, transmitters, history, showers, clips,
              simulated echoes
  sensors/    wireless sensors: bands, channel filter, rtl_433 as a separate program, its messages and units,
              encoder for simulation
  rds/        names and texts of FM stations: receiver for the 57 kHz subcarrier, blocks and groups, what a station
              says about itself, characters and types, encoder for simulation
  files.py    the user's folders, and writing small files safely
  hdlc.py     frames with flags, stuffed bits and a checksum, for AIS and packet radio
  analysis/   spectrum/waterfall of a source, signal detection, band scanner
  viz/        static matplotlib plots, live spectrum/waterfall
  config/     pydantic models, presets.toml, satellites.toml, meteors.toml, showers.toml
  cli/        `radio` (typer)
  server/     `radio ui`: engine, recorder, SSTV, satellites, weather images (SatDump), packet radio,
              aircraft, ships, balloons, scanner, meteors (echoes), sensors (rtl_433), FM stations (RDS),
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
docs/         user-guide, ui, commands, linux-setup, rtl-sdr-v3-notes, meteors, extending,
              architecture, dsp-primer, status, dongle-checklist
scripts/      setup-linux, blacklist-dvb-driver, install-udev-rules,
              build-librtlsdr-blog; make_fixtures, make_map, make_aviation (data in the repository);
              meteor_detection (measures the detector); radio_without_dongle (for browser tests)
```

## Where the data comes from

| Data | Source | Made by |
|---|---|---|
| Coastlines, borders, cities, lakes | [Natural Earth](https://www.naturalearthdata.com), public domain | `scripts/make_map.py`, `scripts/make_aviation.py` |
| Airports, runways | [OurAirports](https://ourairports.com/data/), public domain | `scripts/make_aviation.py` |
| Names of airlines | [Wikidata](https://www.wikidata.org), CC0 | `scripts/make_aviation.py` |
| Satellites, meteor transmitters, showers | Named in each file, with the date they were checked | By hand: `satellites.toml`, `meteors.toml`, `showers.toml` in `src/radiokit/config/` |
| Orbits | [CelesTrak](https://celestrak.org), downloaded about twice a day once a location is stored | At run time |
