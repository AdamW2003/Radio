# Extending radiokit

Two common extensions: a **decoder** (turns IQ into decoded messages) and a **preset**
(a named radio + demod/decoder configuration). Both need no changes to radiokit itself.

## Writing a decoder

A decoder is a class that receives complex64 IQ blocks at a fixed sample rate and returns
`Detection` objects. Base class and registry:
[`radiokit/decoders/base.py`](../src/radiokit/decoders/base.py). Full example:
[`radiokit/decoders/ook.py`](../src/radiokit/decoders/ook.py) (433 MHz OOK, PWM/PPM). For a decoder
that demodulates FM first and produces files, see
[`radiokit/decoders/sstv.py`](../src/radiokit/decoders/sstv.py).

### The contract

```python
from radiokit.decoders import Decoder, Detection, register_decoder
from radiokit.dsp.types import ComplexArray

@register_decoder
class MyDecoder(Decoder):
    name = "mything"                  # CLI name: radio decode mything
    description = "One line for `radio decoders`"
    default_preset = "ism_433"        # used by `radio decode mything` with no --freq
    min_sample_rate = 50e3            # constructor raises ValueError below this

    def __init__(self, sample_rate: float, threshold_db: float = 10.0) -> None:
        super().__init__(sample_rate)
        self.threshold_db = threshold_db   # keyword args become -O options on the CLI
        self.reset()

    def reset(self) -> None:
        self._sample_index = 0             # all state lives here, explicitly

    def process(self, iq: ComplexArray) -> list[Detection]:
        out: list[Detection] = []
        # ... find things in this block; refer to absolute time via self._sample_index
        self._sample_index += iq.size
        return out

    def flush(self) -> list[Detection]:
        return []                          # emit anything still in progress at end of stream
```

Rules that make a decoder behave the same on live and recorded data:

1. **Blocks are arbitrary.** `process` may be given 1 sample or 1 million, and a packet
   will often straddle two blocks. Keep state (filter histories, partially received packets,
   the sample counter) on `self` and test chunk invariance: decoding a signal in one block
   and in many odd-sized blocks must give identical `Detection.to_dict()` output (see
   `test_chunk_invariance` in [tests/test_decoders.py](../tests/test_decoders.py)).
2. **Use the stateful DSP blocks** (`Nco`, `FirFilter`, `Decimator`, `Resampler`, `DcBlocker`,
   `Agc`) rather than one-shot functions, because they are already seamless across blocks.
   `OokDecoder` uses `Channelizer` to shift a signal at `offset_hz` to 0 Hz and filter it.
3. **The DC spike.** With offset tuning (`lo_offset_hz` in the preset) the spike sits away
   from your signal and a channel filter removes it. Without offset tuning, run a
   `DcBlocker` first.
4. **Report absolute positions.** `Detection(sample_index=…, time_s=…)` counts from the start
   of the stream, so results can be matched to SigMF annotations and the waterfall.
5. **Keep `summary` human-readable and `fields` JSON-serializable** (`--json` prints
   `to_dict()` per line).
6. Option names and defaults come from the constructor signature, and the first line of the
   class docstring shows in `radio decoders`. CLI `-O key=value` values are parsed as
   bool/None/int/frequency (`200k`)/str before reaching the constructor.
7. **If losing samples would confuse it**, implement `skip(samples)`. It is called with the number of samples that are
   missing before the next block, as `AdsbDecoder` needs for not joining the halves of two messages.
8. **If the center frequency matters**, take an option `center_freq`. `radio decode` fills it in from the radio or the recording. A
   decoder with `nmea = True` and a list of sentences in the field `nmea` works with `--nmea`. `AisDecoder` does both.

### Registering it

**In your own script** the `@register_decoder` decorator is enough: importing the module
registers it. See [examples/custom_decoder_plugin.py](../examples/custom_decoder_plugin.py),
which runs a burst detector on the bundled sample.

**As an installable plugin**, so `radio decode mything` works, declare an entry point in
*your* package's `pyproject.toml`:

```toml
[project.entry-points."radiokit.decoders"]
mything = "my_package.decoders:MyDecoder"
```

After `uv pip install -e path/to/my_package` (or adding it as a dependency), radiokit finds
it on first use of the registry. A plugin that fails to import produces a warning and is
skipped; it doesn't break the CLI.

**Inside radiokit**, put the module in `src/radiokit/decoders/` and import it in
`available_decoders()`, as is done for `ook`, `sstv`, `adsb`, `ais`, `rs41`, `packet` and `rds`.

**Decoders that work on demodulated audio** can also accept WAV files: implement the class method
`for_audio(sample_rate, **options)` and `process_audio(audio)`, as `SstvDecoder` and `PacketDecoder` do. `radio decode mything
--file x.wav` then uses them.

### Testing it without hardware

Use `SyntheticSource` with an `Emitter` that produces your signal at baseband. Subclass
`Emitter` and implement `baseband(t)`; [tests/test_decoders.py](../tests/test_decoders.py)
has a 20-line `OokPpm` emitter. Set `emulate_rtlsdr=True` to add 8-bit quantization and the
DC offset, and `lo_offset_hz=` to reproduce offset tuning:

```python
src = SyntheticSource(1.024e6, 433.92e6, [MyEmitter(433.95e6)], noise_dbfs=-42,
                      emulate_rtlsdr=True, lo_offset_hz=300e3)
iq = src.capture(200_000)
dets = MyDecoder(1.024e6).process(iq) + ...
```

For whole transmissions there are ready-made emitters, such as `SstvStation`, `AdsbTraffic`, `AisTraffic`, `SondeTraffic` and `PacketTraffic`.

If your signal has HDLC frames (flags, bit stuffing and a 16-bit checksum), [`radiokit/hdlc.py`](../src/radiokit/hdlc.py) reads and makes them.
AIS and packet radio share it.

To create a small committed fixture, follow `scripts/make_fixtures.py`. Use a low sample
rate (250 kS/s) and cu8 so it stays well under a few hundred KB, and run `make fixtures`.

Then test against a real capture:
`radio record --preset ism_433 -t 30s -o recordings/ism` followed by
`radio decode mything --file recordings/ism.sigmf-meta`.

## Adding a preset

Presets are TOML tables validated by pydantic
([`config/models.py`](../src/radiokit/config/models.py)). Built-ins live in
[`config/presets.toml`](../src/radiokit/config/presets.toml). Add your own to
`~/.config/radiokit/presets.toml` (or a file named in `$RADIOKIT_PRESETS`). Later files
override earlier presets with the same name.

```toml
[weather_sensor]
description = "Outdoor weather sensor at 433.92 MHz"
decoder = "ook"                     # used by `radio decode` with this preset
notes = "Transmits every ~48 s."

[weather_sensor.radio]
center_freq = "433.92M"             # human-friendly frequencies are accepted
sample_rate = "1.024M"
gain = 40                           # dB, or "auto"
lo_offset_hz = "300k"               # tune 300 kHz off and shift back: avoids the DC spike
bias_tee = false                    # only true with a powered LNA. Never into a DC short!

[weather_sensor.demod]              # optional; for `radio listen/play`
mode = "am"
bandwidth_hz = "20k"

[weather_sensor.decoder_options]
bandwidth_hz = 200e3
min_snr_db = 10
```

(Inline tables work too: `radio = { center_freq = "433.92M", gain = 40 }`. That is how
the built-in file is written.)

Check it with `radio presets`, then use it anywhere: `radio record -p weather_sensor`,
`radio decode ook -p weather_sensor`, or `radio spectrum -p weather_sensor --live`.
Command-line flags override preset values. Invalid values (such as a sample rate in the
RTL2832U's unusable gap, or unknown keys) are rejected with a clear error when the preset
is loaded.

## Adding a demodulator

Subclass `Demodulator` ([demod/base.py](../src/radiokit/demod/base.py)), set
`name`, `default_bandwidth` and `default_audio_cutoff` (override `min_channel_rate` if
needed), implement `demodulate(channel_iq) -> audio` (and `_reset_demod` for any state), and
decorate the class with `@register_demodulator`. The base
class handles channelizing, resampling to the audio rate and squelch, so `NbfmDemod` is
about 15 lines.

## Adding a source or sink

Implement `SampleSource` (`sample_rate`, `center_freq`, `_stream(block_size)`, and optionally
`open`/`close`) or `Sink` (`write`, optionally `on_dropped`). `run_pipeline` and every CLI
command that takes a source work unchanged. An `rtl_tcp` source is the natural next one (see
[README](../README.md#future-work)).
