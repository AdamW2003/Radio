"""Synthetic signal source: a "virtual radio" for tests, demos and development without hardware.

Emitters are placed at **absolute** RF frequencies. Tuning the source to ``center_freq``
shows each emitter at baseband offset ``freq - center_freq`` if it falls inside ``±fs/2``.
Every emitter is a closed-form function of the global sample index, so output is seamless
across blocks and identical however it is chunked.

Example:
    >>> src = SyntheticSource(sample_rate=1.024e6, center_freq=100e6,
    ...                       emitters=[FmTone(100.1e6, audio_hz=1000)], noise_dbfs=-50)
    >>> block = next(src.stream(4096))
"""

from __future__ import annotations

import math
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field

import numpy as np

from radiokit.config.models import RadioSettings
from radiokit.dsp.convert import cf32_to_cu8, cu8_to_cf32
from radiokit.dsp.types import ComplexArray, Float64Array
from radiokit.sources.base import SampleSource, SourceInfo

__all__ = [
    "AdsbTraffic",
    "AmTone",
    "Emitter",
    "FmTone",
    "Intermittent",
    "OokPwm",
    "SimulatedAircraft",
    "SstvStation",
    "SyntheticSource",
    "Tone",
    "default_scene",
    "simulated_radio",
]

_TWO_PI = 2.0 * math.pi


def _amp(power_dbfs: float) -> float:
    return float(10.0 ** (power_dbfs / 20.0))


class Emitter(ABC):
    """A transmitter at an absolute frequency.

    Subclasses implement :meth:`baseband`, the complex envelope at time ``t`` (seconds).
    The carrier offset relative to the tuned frequency is applied by the source.
    """

    freq: float
    power_dbfs: float
    #: Approximate occupied bandwidth (Hz), used to skip emitters outside the passband.
    bandwidth: float = 0.0

    @abstractmethod
    def baseband(self, t: Float64Array) -> np.ndarray:
        """Complex envelope (without the carrier offset) at times ``t``."""

    def render(self, t: Float64Array, center_freq: float, sample_rate: float) -> np.ndarray:
        """Render at baseband for a receiver tuned to ``center_freq`` (complex128)."""
        offset = self.freq - center_freq
        if abs(offset) - self.bandwidth / 2 > sample_rate / 2:
            return np.zeros(t.size, dtype=np.complex128)
        carrier = np.exp(1j * _TWO_PI * offset * t)
        return np.asarray(_amp(self.power_dbfs) * self.baseband(t) * carrier)


@dataclass
class Tone(Emitter):
    """An unmodulated carrier (CW)."""

    freq: float
    power_dbfs: float = -20.0
    phase: float = 0.0

    def baseband(self, t: Float64Array) -> np.ndarray:
        return np.full(t.size, np.exp(1j * self.phase), dtype=np.complex128)


@dataclass
class FmTone(Emitter):
    """Frequency modulation by one or more audio tones.

    Phase ``φ(t) = Σ (Δf_i / f_i)·sin(2π f_i t)`` gives instantaneous frequency
    ``Σ Δf_i·cos(2π f_i t)`` (Δf_i = ``deviation_hz`` · amplitude_i).

    Attributes:
        freq: Carrier frequency (Hz).
        audio_hz: Modulating tone(s), Hz.
        deviation_hz: Peak deviation for amplitude 1.0 (75 kHz broadcast, 5 kHz NBFM).
        amplitudes: Relative tone amplitudes (default all 1/len).
    """

    freq: float
    audio_hz: float | Sequence[float] = 1000.0
    deviation_hz: float = 75e3
    power_dbfs: float = -20.0
    amplitudes: Sequence[float] | None = None

    def __post_init__(self) -> None:
        tones = [self.audio_hz] if isinstance(self.audio_hz, int | float) else self.audio_hz
        self._tones = [float(f) for f in tones]
        amps = self.amplitudes or [1.0 / len(self._tones)] * len(self._tones)
        self._amps = [float(a) for a in amps]
        self.bandwidth = 2 * (self.deviation_hz + max(self._tones))

    def baseband(self, t: Float64Array) -> np.ndarray:
        phase = np.zeros_like(t)
        for f, a in zip(self._tones, self._amps, strict=True):
            phase += (self.deviation_hz * a / f) * np.sin(_TWO_PI * f * t)
        return np.exp(1j * phase)


@dataclass
class AmTone(Emitter):
    """Double-sideband full-carrier AM: ``(1 + m·cos(2π f_a t))``."""

    freq: float
    audio_hz: float = 1000.0
    mod_index: float = 0.5
    power_dbfs: float = -20.0

    def __post_init__(self) -> None:
        self.bandwidth = 2 * self.audio_hz

    def baseband(self, t: Float64Array) -> np.ndarray:
        env = 1.0 + self.mod_index * np.cos(_TWO_PI * self.audio_hz * t)
        return env.astype(np.complex128)


@dataclass
class OokPwm(Emitter):
    """On-off keyed bursts with pulse-width modulation, like many 433 MHz ISM sensors.

    Each bit lasts ``bit_us``; the carrier is on for ``long_us`` (bit 1) or ``short_us``
    (bit 0) at the start of the bit. The packet repeats every ``interval_s`` starting at
    ``start_s``, ``repeats`` times (0 = forever).
    """

    freq: float
    bits: str = "101100111000111100001010"
    short_us: float = 250.0
    long_us: float = 750.0
    bit_us: float = 1000.0
    interval_s: float = 0.05
    start_s: float = 0.005
    repeats: int = 0
    power_dbfs: float = -20.0
    _bit_arr: np.ndarray = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if not self.bits or set(self.bits) - {"0", "1"}:
            raise ValueError("bits must be a non-empty string of 0/1")
        self._bit_arr = np.array([b == "1" for b in self.bits])
        self.bandwidth = 4e6 / self.short_us  # rough: a few × 1/pulse width

    def baseband(self, t: Float64Array) -> np.ndarray:
        rel = t - self.start_s
        k = np.floor(rel / self.interval_s)
        in_pkt = rel - k * self.interval_s
        valid = rel >= 0
        if self.repeats:
            valid &= k < self.repeats
        bit_idx = np.floor(in_pkt / (self.bit_us * 1e-6)).astype(np.int64)
        within = in_pkt - bit_idx * self.bit_us * 1e-6
        valid &= bit_idx < self._bit_arr.size
        bit_idx = np.clip(bit_idx, 0, self._bit_arr.size - 1)
        on_len = np.where(self._bit_arr[bit_idx], self.long_us, self.short_us) * 1e-6
        on = valid & (within < on_len)
        return on.astype(np.complex128)


@dataclass
class Intermittent(Emitter):
    """An emitter that transmits now and then, on a fixed schedule.

    It is on for ``on_s`` seconds from ``start_s``, and again every ``period_s``.
    """

    emitter: Emitter
    on_s: float
    period_s: float
    start_s: float = 0.0

    def __post_init__(self) -> None:
        self.freq = self.emitter.freq
        self.power_dbfs = self.emitter.power_dbfs
        self.bandwidth = self.emitter.bandwidth

    def is_on(self, t: Float64Array) -> np.ndarray:
        """Whether it transmits at times ``t``."""
        return np.asarray((t >= self.start_s) & ((t - self.start_s) % self.period_s < self.on_s))

    def baseband(self, t: Float64Array) -> np.ndarray:
        return np.asarray(self.emitter.baseband(t) * self.is_on(t))

    def render(self, t: Float64Array, center_freq: float, sample_rate: float) -> np.ndarray:
        if not self.is_on(t[[0, -1]]).any() and (t[-1] - t[0]) < min(
            self.on_s, self.period_s - self.on_s
        ):
            return np.zeros(t.size, dtype=np.complex128)  # off all the time: save the work
        return super().render(t, center_freq, sample_rate)


class SyntheticSource(SampleSource):
    """Generates complex baseband from :class:`Emitter` objects plus Gaussian noise.

    Args:
        sample_rate: Output sample rate (Hz).
        center_freq: Initial tuning (Hz).
        emitters: Transmitters in the virtual world.
        noise_dbfs: Total complex noise power in dBFS (``None`` for no noise).
        num_samples: Stop after this many samples (``None`` = endless).
        seed: Seed for the noise generator (deterministic output).
        realtime: Throttle to wall-clock rate (as if live).
        emulate_rtlsdr: Add a DC spike and quantize to ``cu8`` like the real dongle.
        dc_offset: DC offset added when ``emulate_rtlsdr`` is set.
        lo_offset_hz: Emulate offset tuning like :class:`~radiokit.sources.RtlSdrSource`: the
            virtual tuner sits at ``center_freq + lo_offset_hz`` (where the DC spike appears)
            and the stream is shifted back so ``center_freq`` is at 0 Hz.
    """

    def __init__(
        self,
        sample_rate: float = 2.4e6,
        center_freq: float = 100e6,
        emitters: Sequence[Emitter] = (),
        noise_dbfs: float | None = -50.0,
        num_samples: int | None = None,
        seed: int = 0,
        realtime: bool = False,
        emulate_rtlsdr: bool = False,
        dc_offset: complex = 0.01 + 0.006j,
        lo_offset_hz: float = 0.0,
    ) -> None:
        super().__init__()
        self._sample_rate = float(sample_rate)
        self._center_freq = float(center_freq)
        self.emitters = list(emitters)
        self.noise_dbfs = noise_dbfs
        self.num_samples = num_samples
        self.seed = seed
        self.realtime = realtime
        self.emulate_rtlsdr = emulate_rtlsdr
        self.dc_offset = dc_offset
        self.lo_offset_hz = float(lo_offset_hz)
        self._reset_time()

    def _reset_time(self) -> None:
        self._n = 0  # global sample index of the next sample
        self._rng = np.random.default_rng(self.seed)

    @property
    def sample_rate(self) -> float:
        return self._sample_rate

    @property
    def center_freq(self) -> float:
        return self._center_freq

    def info(self) -> SourceInfo:
        return SourceInfo(
            sample_rate=self.sample_rate,
            center_freq=self.center_freq,
            native_datatype="cu8" if self.emulate_rtlsdr else "cf32_le",
            hardware="radiokit SyntheticSource"
            + (" (emulating RTL-SDR cu8)" if self.emulate_rtlsdr else ""),
            extra={
                "synthetic": True,
                "noise_dbfs": self.noise_dbfs,
                "lo_offset_hz": self.lo_offset_hz,
            },
        )

    def tune(self, freq_hz: float) -> None:
        """Retune; emitters' phases continue (time keeps running)."""
        self._center_freq = float(freq_hz)

    def generate(self, n: int) -> ComplexArray:
        """Produce the next ``n`` samples (advances time)."""
        t = (self._n + np.arange(n, dtype=np.float64)) / self._sample_rate
        x = np.zeros(n, dtype=np.complex128)
        tuner_freq = self._center_freq + self.lo_offset_hz
        for em in self.emitters:
            x += em.render(t, tuner_freq, self._sample_rate)
        if self.noise_dbfs is not None:
            sigma = math.sqrt(10.0 ** (self.noise_dbfs / 10.0) / 2.0)
            # Draw interleaved (I, Q) pairs in one call so the random stream is consumed in
            # the same order however the output is chunked.
            x += sigma * self._rng.standard_normal(2 * n).view(np.complex128)
        if self.emulate_rtlsdr:
            x += self.dc_offset
            x = cu8_to_cf32(cf32_to_cu8(x.astype(np.complex64))).astype(np.complex128)
        if self.lo_offset_hz:
            # Shift the wanted frequency back to 0 Hz; closed-form phase => chunk-invariant.
            x *= np.exp(2j * math.pi * self.lo_offset_hz * t)
        out = x.astype(np.complex64)
        self._n += n
        return out

    def capture(self, num_samples: int) -> ComplexArray:
        """Capture ``num_samples`` at the current tuning (for the scanner)."""
        return self.generate(num_samples)

    def _stream(self, block_size: int) -> Iterator[ComplexArray]:
        self._reset_time()
        t0 = time.monotonic()
        produced = 0
        while self.num_samples is None or produced < self.num_samples:
            n = block_size
            if self.num_samples is not None:
                n = min(n, self.num_samples - produced)
            block = self.generate(n)
            produced += n
            if self.realtime:
                delay = t0 + produced / self._sample_rate - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
            yield block


@dataclass
class SstvStation(Emitter):
    """An FM station that sends a picture by SSTV over and over, with a pause in between.

    Attributes:
        freq: Carrier frequency (Hz).
        mode: SSTV mode (see :data:`radiokit.sstv.MODES`).
        image: RGB picture; a test card by default.
        deviation_hz: Peak deviation.
        pause_s: Unmodulated carrier between pictures.
        doppler_cycles: Doppler shift, accumulated: carrier cycles gained up to time ``t``.
    """

    freq: float
    mode: str = "pd120"
    image: np.ndarray | None = None
    deviation_hz: float = 3.5e3
    power_dbfs: float = -30.0
    pause_s: float = 5.0
    doppler_cycles: Callable[[Float64Array], Float64Array] | None = None

    _RATE = 48_000.0

    def __post_init__(self) -> None:
        from radiokit.sstv import color_card, find_mode

        self.bandwidth = 2 * (self.deviation_hz + 2.3e3)
        self._mode = find_mode(self.mode)
        if self.image is None:
            self.image = color_card(self._mode)
        self._pieces = self._make_pieces()
        # Phase of the carrier (cycles) at every 1/_RATE s of one repetition. It is worked out
        # a line at a time when first needed, so that starting the source takes no time.
        self._phase: Float64Array = np.zeros(1)
        self._known = 1
        self._tone_cycles = 0.0
        self._ends_at = 0.0  # end of the pieces taken so far, seconds
        self.repeat_s = 0.910 + self._mode.duration_s + self.pause_s

    def _make_pieces(self) -> Iterator[tuple[Float64Array, Float64Array]]:
        from radiokit.sstv.encoder import tones

        assert self.image is not None
        yield from tones(self.image, self._mode)
        yield np.array([self.pause_s + 0.1]), np.array([0.0])

    def _extend(self, samples: int) -> None:
        """Compute the phase table up to ``samples`` entries."""
        if self._phase.size == 1:
            self._phase = np.zeros(math.ceil((self.repeat_s + 0.05) * self._RATE) + 2)
        while self._known < samples:
            durations, freqs = next(self._pieces)
            ends = self._ends_at + np.cumsum(durations)
            self._ends_at = float(ends[-1])
            stop = min(math.floor(self._ends_at * self._RATE) + 1, self._phase.size)
            t = (np.arange(self._known, stop) - 0.5) / self._RATE
            f = freqs[np.minimum(np.searchsorted(ends, t, side="right"), freqs.size - 1)]
            cycles = self._tone_cycles + np.cumsum(f) / self._RATE
            audio = np.where(f > 0, np.sin(_TWO_PI * cycles), 0.0)
            if cycles.size:
                self._tone_cycles = float(cycles[-1])
                last = self._phase[self._known - 1]
                self._phase[self._known : stop] = last + self.deviation_hz / self._RATE * np.cumsum(
                    audio
                )
            self._known = stop

    def baseband(self, t: Float64Array) -> np.ndarray:
        at = np.mod(t, self.repeat_s) * self._RATE
        self._extend(int(np.max(at)) + 2)
        i = at.astype(np.int64)
        phase = self._phase[i] + (self._phase[i + 1] - self._phase[i]) * (at - i)
        if self.doppler_cycles is not None:
            phase = phase + self.doppler_cycles(t)
        return np.asarray(np.exp(1j * _TWO_PI * phase))


@dataclass(frozen=True)
class SimulatedAircraft:
    """An aircraft that flies in a circle at constant speed, climbing and descending in turn.

    Attributes:
        icao: 24-bit address.
        callsign: Up to eight capital letters and digits.
        latitude, longitude: Middle of the circle, degrees.
        radius_km: Radius of the circle.
        speed_kt: Ground speed.
        start_deg: Direction from the middle to the aircraft at time 0.
        clockwise: Which way it flies.
        altitude_ft: Mean altitude.
        climb_ft: How far it climbs above and descends below that.
        climb_s: Time for climbing and descending once.
        relative_db: Strength relative to the emitter's ``power_dbfs``.
        offset_hz: Error of its transmitter's frequency.
        sends_position: Some aircraft only send who they are and how fast.
        sends_airspeed: Send airspeed and heading instead of ground speed and track.
    """

    icao: int
    callsign: str
    latitude: float
    longitude: float
    radius_km: float
    speed_kt: float
    start_deg: float = 0.0
    clockwise: bool = True
    altitude_ft: float = 30_000.0
    climb_ft: float = 0.0
    climb_s: float = 900.0
    relative_db: float = 0.0
    offset_hz: float = 0.0
    sends_position: bool = True
    sends_airspeed: bool = False

    def position(self, t: float) -> tuple[float, float]:
        """Latitude and longitude at time ``t``."""
        a = math.radians(self._bearing(t))
        lat = self.latitude + self.radius_km * math.cos(a) / _KM_PER_DEG
        east = self.radius_km * math.sin(a) / _KM_PER_DEG
        return lat, self.longitude + east / math.cos(math.radians(lat))

    def track_deg(self, t: float) -> float:
        """Direction of flight at time ``t``."""
        return (self._bearing(t) + (90 if self.clockwise else -90)) % 360

    def altitude(self, t: float) -> float:
        """Altitude in feet at time ``t``."""
        return self.altitude_ft + self.climb_ft * math.sin(_TWO_PI * t / self.climb_s)

    def vertical_rate_fpm(self, t: float) -> float:
        """Climb rate in feet per minute at time ``t``."""
        w = _TWO_PI / self.climb_s
        return 60 * self.climb_ft * w * math.cos(w * t)

    def _bearing(self, t: float) -> float:
        turned = math.degrees(self.speed_kt * _KM_PER_S_PER_KT * t / self.radius_km)
        return self.start_deg + (turned if self.clockwise else -turned)

    def messages(self, second: int) -> Iterator[tuple[float, bytes]]:
        """``(time, message)`` for everything sent from ``second`` until the next one.

        As in reality, position and velocity are sent twice a second and the callsign every five
        seconds, at slightly irregular times.
        """
        from radiokit.adsb import encoder

        def at(slot: int) -> float:
            # A fixed function of the time, so that it doesn't matter who asks, or when.
            wobble = math.sin(12.9898 * (6 * second + slot) + self.icao % 977) * 43758.5453
            return second + slot / 6 + 0.1 * (wobble % 1)

        for half in (0, 1):
            t = at(3 * half)
            if self.sends_position:
                lat, lon = self.position(t)
                lon = (lon + 180) % 360 - 180
                odd = half == 1
                yield t, encoder.position_message(self.icao, lat, lon, self.altitude(t), odd)
            t = at(3 * half + 1)
            make = encoder.airspeed_message if self.sends_airspeed else encoder.velocity_message
            yield (
                t,
                make(self.icao, self.speed_kt, self.track_deg(t), self.vertical_rate_fpm(t)),
            )
        if (second + self.icao) % 5 == 0:
            yield at(2), encoder.identification_message(self.icao, self.callsign)


_KM_PER_DEG = 111.195
_KM_PER_S_PER_KT = 1.852 / 3600


@dataclass
class AdsbTraffic(Emitter):
    """Aircraft that send ADS-B messages (see :mod:`radiokit.adsb`)."""

    aircraft: Sequence[SimulatedAircraft]
    freq: float = 1090e6
    power_dbfs: float = -14.0

    _DURATION = 120e-6

    def __post_init__(self) -> None:
        self.bandwidth = 2e6

    def baseband(self, t: Float64Array) -> np.ndarray:
        from radiokit.adsb.encoder import half_bits

        out = np.zeros(t.size, dtype=np.complex128)
        if t.size == 0:
            return out
        begin, end = float(t[0]) - self._DURATION, float(t[-1])
        for second in range(max(0, math.floor(begin)), math.floor(end) + 1):
            for plane in self.aircraft:
                for start, message in plane.messages(second):
                    if not begin < start <= end:
                        continue
                    i, j = np.searchsorted(t, (start, start + self._DURATION))
                    at = t[i:j]
                    half = np.minimum(((at - start) / 0.5e-6).astype(np.int64), 239)
                    carrier = np.exp(1j * _TWO_PI * plane.offset_hz * at)
                    out[i:j] += _amp(plane.relative_db) * half_bits(message)[half] * carrier
        return out


def _aircraft() -> list[SimulatedAircraft]:
    """Invented traffic near the Channel. The addresses are in a block no country uses."""
    return [
        SimulatedAircraft(0xF00001, "TEST1", 51.6, 2.6, 70, 450, 300, altitude_ft=36_000),
        SimulatedAircraft(0xF00002, "DEMO22", 50.8, 1.6, 45, 380, 80, clockwise=False,
                          altitude_ft=24_000, climb_ft=5_000, relative_db=-4, offset_hz=30e3),
        SimulatedAircraft(0xF00003, "FAKE333", 51.1, 3.6, 30, 260, 190,
                          altitude_ft=9_000, climb_ft=4_000, climb_s=720, relative_db=-6,
                          offset_hz=-50e3),
        SimulatedAircraft(0xF00004, "MOCK4", 52.2, 1.4, 25, 110, 20, clockwise=False,
                          altitude_ft=2_500, relative_db=-9, offset_hz=80e3),
        SimulatedAircraft(0xF00005, "SIM55", 51.9, 4.2, 55, 420, 240, altitude_ft=31_000,
                          relative_db=-12, sends_airspeed=True),
        SimulatedAircraft(0xF00006, "NOPOS6", 51.4, 2.2, 40, 300, 0, altitude_ft=18_000,
                          relative_db=-8, sends_position=False),
    ]  # fmt: skip


def _airband_traffic() -> list[Emitter]:
    """Invented stations, clear of 121.5 MHz. Each has its own tone, so it can be told by ear."""

    def station(
        freq: float, tone: float, power: float, on: float, every: float, start: float
    ) -> Emitter:
        return Intermittent(AmTone(freq, tone, 0.6, power), on, every, start)

    return [
        station(119.1e6, 500, -32, on=2.5, every=7, start=1),
        station(124.2e6, 600, -34, on=3, every=10, start=2),
        station(124.2e6 + 25e3 / 3, 700, -38, on=4, every=13, start=3),
        station(129.425e6, 900, -45, on=1.5, every=11, start=4),
        station(134.975e6, 400, -40, on=5, every=17, start=5),
    ]


def default_scene() -> list[Emitter]:
    """A small virtual RF environment used by ``--simulate`` in the CLI.

    * FM broadcast stations (88-108 MHz) carrying chords of audio tones,
    * an AM airband carrier at 121.5 MHz,
    * five invented airband stations that transmit now and then, two of them on neighboring
      8.33 kHz channels,
    * an SSTV station at 145.8 MHz that repeats a test card in PD120,
    * an NBFM carrier at 146.52 MHz,
    * an OOK/PWM ISM sensor at 433.92 MHz,
    * six invented aircraft sending ADS-B at 1090 MHz, one of them without its position,
    * a CW carrier at 7.1 MHz (HF, for direct-sampling presets).
    """
    return [
        FmTone(88.5e6, audio_hz=[440.0, 554.4, 659.3], power_dbfs=-30),
        FmTone(94.9e6, audio_hz=[523.3, 659.3, 784.0], power_dbfs=-25),
        FmTone(99.5e6, audio_hz=[392.0, 493.9], power_dbfs=-35),
        FmTone(100.1e6, audio_hz=[440.0, 550.0, 660.0], power_dbfs=-18),
        FmTone(104.3e6, audio_hz=[349.2, 440.0, 523.3], power_dbfs=-28),
        AmTone(121.5e6, audio_hz=800.0, mod_index=0.6, power_dbfs=-30),
        *_airband_traffic(),
        SstvStation(145.8e6, power_dbfs=-30),
        FmTone(146.52e6, audio_hz=1000.0, deviation_hz=3e3, power_dbfs=-30),
        OokPwm(433.92e6, power_dbfs=-25, interval_s=0.25),
        AdsbTraffic(_aircraft()),
        Tone(7.1e6, power_dbfs=-30),
    ]


def simulated_radio(settings: RadioSettings, realtime: bool = True) -> SyntheticSource:
    """A stand-in for a dongle with ``settings``, receiving :func:`default_scene`.

    Used by ``--simulate`` on the command line and by the browser interface.
    """
    return SyntheticSource(
        settings.sample_rate,
        settings.center_freq,
        default_scene(),
        # ~1 LSB of the 8-bit ADC, like a dongle at sensible gain (dithers quantization)
        noise_dbfs=-42,
        realtime=realtime,
        emulate_rtlsdr=True,
        lo_offset_hz=settings.lo_offset_hz,
        seed=time.time_ns() // 1_000_000_000,
    )
