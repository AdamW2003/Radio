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

import datetime as dt
import math
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TYPE_CHECKING, Any, ClassVar

import numpy as np

from radiokit.config.models import RadioSettings
from radiokit.dsp.convert import cf32_to_cu8, cu8_to_cf32
from radiokit.dsp.types import ComplexArray, Float64Array
from radiokit.sources.base import SampleSource, SourceInfo

if TYPE_CHECKING:
    from radiokit.rds.encoder import Data
    from radiokit.rs41.calibration import Counts

__all__ = [
    "AdsbTraffic",
    "AisStation",
    "AisTraffic",
    "AmTone",
    "Emitter",
    "FmStation",
    "FmTone",
    "Intermittent",
    "OokPwm",
    "PacketTraffic",
    "QpskNoise",
    "SensorTraffic",
    "SimulatedAircraft",
    "SimulatedShip",
    "SimulatedSonde",
    "SimulatedThermometer",
    "SimulatedTyre",
    "SondeTraffic",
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
        iq: np.ndarray = np.exp(1j * phase)
        return iq


@dataclass
class FmStation(Emitter):
    """An FM broadcast station with everything it sends: sound, pilot tone, stereo and RDS.

    Attributes:
        freq: Carrier frequency (Hz).
        audio_hz: Tones that are the same left and right.
        side_hz: Tones that are opposite left and right, so they are only heard in stereo.
        rds: Gives the RDS group with number 0, 1, 2 and so on (see :mod:`radiokit.rds.encoder`).
        pilot: Send the pilot tone, by which receivers know that there is stereo.
        audio_deviation_hz, side_deviation_hz, pilot_deviation_hz, rds_deviation_hz: Peak deviation
            by each part. Together they may be 75 kHz. The usual one for RDS is 2 kHz.
        rds_error_hz: Error of the RDS subcarrier. Up to 6 Hz are allowed.
        rds_phase: Of the subcarrier, in radians.
    """

    freq: float
    audio_hz: Sequence[float] = (440.0, 550.0, 660.0)
    side_hz: Sequence[float] = ()
    rds: Callable[[int], Data] | None = None
    pilot: bool = True
    power_dbfs: float = -20.0
    audio_deviation_hz: float = 55e3
    side_deviation_hz: float = 8e3
    pilot_deviation_hz: float = 6.75e3
    rds_deviation_hz: float = 2e3
    rds_error_hz: float = 0.0
    rds_phase: float = 0.0

    #: The phase is worked out at this rate, which is enough for its 60 kHz, and between these times
    #: it is a straight line. That takes less time than working it out for each sample.
    _RATE = 480e3
    _PILOT_HZ = 19e3

    def __post_init__(self) -> None:
        from radiokit.rds.encoder import Waveform

        self.bandwidth = 2 * (75e3 + 60e3)
        self._waveform = Waveform(self.rds) if self.rds is not None else None

    def _phase(self, first: int, last: int) -> Float64Array:
        """Phase of the carrier in radians at these multiples of 1/_RATE s.

        The deviation, integrated: ``cos(2π f t)`` becomes ``sin(2π f t) / f``.
        """
        t = np.arange(first, last) / self._RATE
        phase = np.zeros(t.size)
        for f in self.audio_hz:
            phase += self.audio_deviation_hz / len(self.audio_hz) / f * np.sin(_TWO_PI * f * t)
        if self.pilot:
            phase += self.pilot_deviation_hz / self._PILOT_HZ * np.sin(_TWO_PI * self._PILOT_HZ * t)
            for f in self.side_hz:  # times cos(2π 38 kHz t), without a carrier
                for sideband in (2 * self._PILOT_HZ - f, 2 * self._PILOT_HZ + f):
                    part = self.side_deviation_hz / len(self.side_hz) / 2 / sideband
                    phase += part * np.sin(_TWO_PI * sideband * t)
        if self._waveform is not None:
            subcarrier = 3 * self._PILOT_HZ + self.rds_error_hz
            around = np.arange(first - 1, last + 1) / self._RATE
            level = self._waveform(around * subcarrier / 48)
            slope = (level[2:] - level[:-2]) * self._RATE / 2
            turn = _TWO_PI * subcarrier * t + self.rds_phase
            # Integrated by parts. What is left out is 0.2% of it.
            phase += (self.rds_deviation_hz / subcarrier) * (
                level[1:-1] * np.sin(turn) + slope / (_TWO_PI * subcarrier) * np.cos(turn)
            )
        return phase

    def _signal(self, t: Float64Array, offset: float) -> np.ndarray:
        if t.size == 0:
            return np.zeros(0, dtype=np.complex128)
        first, last = math.floor(t[0] * self._RATE), math.floor(t[-1] * self._RATE) + 2
        phase = np.interp(t * self._RATE, np.arange(first, last), self._phase(first, last))
        return np.asarray(np.exp(1j * (phase + _TWO_PI * offset * t)))

    def baseband(self, t: Float64Array) -> np.ndarray:
        return self._signal(t, 0.0)

    def render(self, t: Float64Array, center_freq: float, sample_rate: float) -> np.ndarray:
        offset = self.freq - center_freq
        if abs(offset) - self.bandwidth / 2 > sample_rate / 2:
            return np.zeros(t.size, dtype=np.complex128)
        return np.asarray(_amp(self.power_dbfs) * self._signal(t, offset))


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
class QpskNoise(Emitter):
    """Random data in QPSK. It looks like a weather satellite's signal, with nothing to decode."""

    freq: float
    power_dbfs: float = -35.0
    symbol_rate: float = 72e3
    rolloff: float = 0.6
    seed: int = 1

    def __post_init__(self) -> None:
        self.bandwidth = (1 + self.rolloff) * self.symbol_rate
        turns = np.random.default_rng(self.seed).integers(4, size=4096)
        self._symbols = np.exp(1j * (math.pi / 4 + math.pi / 2 * turns))

    def baseband(self, t: Float64Array) -> np.ndarray:
        x = t * self.symbol_rate
        first = np.floor(x)
        out = np.zeros(t.size, dtype=np.complex128)
        for near in range(-3, 5):  # raised cosine pulses, which are short with this rolloff
            k = first + near
            d = x - k
            edge = 1 - (2 * self.rolloff * d) ** 2
            edge[np.abs(edge) < 1e-6] = 1e-6
            pulse = np.sinc(d) * np.cos(math.pi * self.rolloff * d) / edge
            out += pulse * self._symbols[k.astype(np.int64) % self._symbols.size]
        return out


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
        category: Kind of aircraft; see :class:`radiokit.adsb.Message`.
        squawk: Four digits from 0 to 7.
        has_autopilot: Send what the autopilot is set to: the altitude at which climbing or
            descending ends.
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
    category: str = "A3"
    squawk: str = "1000"
    has_autopilot: bool = False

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

        As in reality, position and velocity are sent twice a second, the callsign every five
        seconds and the rest every few seconds, at slightly irregular times.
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
            yield at(2), encoder.identification_message(self.icao, self.callsign, self.category)
        turn = (second + self.icao) % 3
        if turn == 0:
            yield at(5), encoder.status_message(self.icao, self.squawk)
        elif turn == 1:
            yield at(5), encoder.equipment_message(self.icao)
        elif self.has_autopilot:
            t = at(5)
            target = self.altitude_ft + math.copysign(self.climb_ft, self.vertical_rate_fpm(t))
            yield t, encoder.autopilot_message(self.icao, target, 1013.6, self.track_deg(t))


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
        SimulatedAircraft(0xF00001, "TEST1", 51.6, 2.6, 70, 450, 300, altitude_ft=36_000,
                          category="A5", squawk="2211", has_autopilot=True),
        SimulatedAircraft(0xF00002, "DEMO22", 50.8, 1.6, 45, 380, 80, clockwise=False,
                          altitude_ft=24_000, climb_ft=5_000, relative_db=-4, offset_hz=30e3,
                          squawk="5432", has_autopilot=True),
        SimulatedAircraft(0xF00003, "FAKE333", 51.1, 3.6, 30, 260, 190,
                          altitude_ft=9_000, climb_ft=4_000, climb_s=720, relative_db=-6,
                          offset_hz=-50e3, category="A2", squawk="0317", has_autopilot=True),
        SimulatedAircraft(0xF00004, "MOCK4", 52.2, 1.4, 25, 110, 20, clockwise=False,
                          altitude_ft=2_500, relative_db=-9, offset_hz=80e3, category="A1",
                          squawk="7000"),
        SimulatedAircraft(0xF00005, "SIM55", 51.9, 4.2, 55, 420, 240, altitude_ft=31_000,
                          relative_db=-12, sends_airspeed=True, squawk="1000"),
        SimulatedAircraft(0xF00006, "NOPOS6", 51.4, 2.2, 40, 300, 0, altitude_ft=18_000,
                          relative_db=-8, sends_position=False, category="A7"),
    ]  # fmt: skip


@dataclass(frozen=True)
class AisStation:
    """Something that sends AIS messages at regular times, on both channels in turn.

    Attributes:
        reports: ``(first, every, message)``: when it is sent first and then how often, in
            seconds, and what makes the message for a time.
        relative_db: Strength relative to the emitter's ``power_dbfs``.
        offset_hz: Error of its transmitter's frequency.
    """

    reports: Sequence[tuple[float, float, Callable[[float], bytes]]]
    relative_db: float = 0.0
    offset_hz: float = 0.0


@dataclass(frozen=True)
class SimulatedShip:
    """Where a ship is that sails in a circle at constant speed. At speed 0 it lies still.

    Attributes:
        latitude, longitude: Middle of the circle, degrees.
        radius_km: Radius of the circle.
        speed_kn: Over ground.
        start_deg: Direction from the middle to the ship at time 0.
    """

    latitude: float
    longitude: float
    radius_km: float = 5.0
    speed_kn: float = 0.0
    start_deg: float = 0.0

    def _bearing(self, t: float) -> float:
        return self.start_deg + math.degrees(self.speed_kn * _KM_PER_S_PER_KT * t / self.radius_km)

    def position(self, t: float) -> tuple[float, float]:
        """Latitude and longitude at time ``t``."""
        a = math.radians(self._bearing(t))
        lat = self.latitude + self.radius_km * math.cos(a) / _KM_PER_DEG
        east = self.radius_km * math.sin(a) / _KM_PER_DEG
        return lat, self.longitude + east / math.cos(math.radians(lat))

    def course(self, t: float) -> float:
        """Over ground at time ``t``, in degrees."""
        return (self._bearing(t) + 90) % 360


@lru_cache(maxsize=64)
def _ais_phase(message: bytes) -> np.ndarray:
    """Phase of a transmission in radians, :data:`_AIS_STEPS` times per bit."""
    from radiokit.ais.demod import BIT_RATE, gmsk_frequency
    from radiokit.ais.framing import frame_bits, nrzi

    frequency = gmsk_frequency(nrzi(frame_bits(message)), _AIS_STEPS)
    return np.asarray(_TWO_PI * np.cumsum(frequency) / (BIT_RATE * _AIS_STEPS))


_AIS_STEPS = 20


@dataclass
class AisTraffic(Emitter):
    """What stations send on one of the two AIS channels (see :mod:`radiokit.ais`).

    ``channel`` is 0 for 161.975 MHz and 1 for 162.025 MHz. A station's messages alternate.
    """

    stations: Sequence[AisStation]
    channel: int
    power_dbfs: float = -22.0

    #: Longer than any message that is simulated.
    _LONGEST_S = 0.06

    def __post_init__(self) -> None:
        self.freq = (161.975e6, 162.025e6)[self.channel]
        self.bandwidth = 25e3

    def messages(self, begin: float, end: float) -> Iterator[tuple[float, bytes, AisStation]]:
        """What starts at a time from ``begin`` to before ``end``."""
        for station in self.stations:
            for i, (first, every, make) in enumerate(station.reports):
                for n in range(
                    max(0, math.ceil((begin - first) / every)), math.ceil((end - first) / every)
                ):
                    if (n + i) % 2 == self.channel:
                        start = first + n * every
                        yield start, make(start), station

    def baseband(self, t: Float64Array) -> np.ndarray:
        from radiokit.ais.demod import BIT_RATE

        out = np.zeros(t.size, dtype=np.complex128)
        if t.size == 0:
            return out
        rate = BIT_RATE * _AIS_STEPS
        for start, message, station in self.messages(
            float(t[0]) - self._LONGEST_S, float(t[-1]) + 1e-9
        ):
            phase = _ais_phase(message)
            i, j = np.searchsorted(t, (start, start + phase.size / rate))
            at = t[i:j] - start
            angle = np.interp(at * rate, np.arange(phase.size), phase)
            angle += _TWO_PI * station.offset_hz * at
            out[i:j] += _amp(station.relative_db) * np.exp(1j * angle)
        return out


def _ais_stations() -> list[AisStation]:
    """Invented traffic between England and Belgium.

    No ship's number starts with 9, and no country has the digits 900 that the others contain.
    They send as often as real ones, but things that take minutes begin early.
    """
    from radiokit.ais import encoder as enc

    slot = 256 / 9600
    ferry = SimulatedShip(51.45, 2.55, radius_km=9, speed_kn=16, start_deg=200)
    sailor = SimulatedShip(51.62, 2.95, radius_km=4, speed_kn=5.5, start_deg=60)
    tug = SimulatedShip(51.35, 2.95, radius_km=3, speed_kn=9, start_deg=320)
    rescue = SimulatedShip(51.55, 2.3, radius_km=14, speed_kn=95, start_deg=20)

    def class_a(ship: SimulatedShip, mmsi: int) -> Callable[[float], bytes]:
        def make(t: float) -> bytes:
            course = ship.course(t)
            return enc.class_a_message(
                mmsi, *ship.position(t), speed_kn=ship.speed_kn, course=course,
                heading=course + 2, turn=0, status=0, second=int(t) % 60,
            )  # fmt: skip

        return make

    def class_b(t: float) -> bytes:
        return enc.class_b_message(
            900_000_003, *sailor.position(t), speed_kn=sailor.speed_kn, course=sailor.course(t)
        )

    def helicopter(t: float) -> bytes:
        return enc.rescue_aircraft_message(
            111_900_001, *rescue.position(t), altitude_m=150, speed_kn=rescue.speed_kn,
            course=rescue.course(t),
        )  # fmt: skip

    def always(message: bytes) -> Callable[[float], bytes]:
        return lambda t: message

    ferry_data = enc.static_a_message(
        900_000_001, name="TEST FERRY", callsign="TEST1", ship_type=60, size=(90, 30, 10, 10),
        draught_m=5.4, destination="NOWHERE", eta=(12, 31, 23, 59),
    )  # fmt: skip
    tanker_data = enc.static_a_message(
        900_000_002, name="DEMO TANKER", callsign="DEMO2", ship_type=80, size=(180, 30, 15, 17),
        draught_m=11.2, destination="EXAMPLE PORT",
    )  # fmt: skip
    tanker = enc.class_a_message(
        900_000_002, 51.52, 2.72, speed_kn=0.1, course=213, heading=48, turn=0, status=1
    )
    sailor_data = enc.static_b_messages(
        900_000_003, name="MOCK SAILOR", callsign="MOCK3", ship_type=36, size=(8, 4, 2, 2)
    )
    nowhere = enc.class_a_message(900_000_004, speed_kn=0.0, status=5)
    nowhere_data = enc.static_a_message(900_000_004, name="NO POSITION", ship_type=70)
    buoy = enc.aid_message(
        999_000_001, 51.58, 2.62, name="INVENTED BUOY", aid_type=30, off_position=False
    )
    wreck = enc.aid_message(
        999_000_002, 51.4, 2.75, name="IMAGINARY WRECK MARK", aid_type=28, virtual=True
    )
    base = enc.base_message(9_000_001, 51.35, 3.2)
    return [
        # The ferry and the base station send at the same time, on different channels.
        AisStation(
            [(1.0, 6, class_a(ferry, 900_000_001)), (3.0, 360, always(ferry_data))], offset_hz=300
        ),
        AisStation([(1.4, 360, always(tanker_data)), (2.5, 180, always(tanker))], relative_db=-4),
        AisStation(
            [
                (2.0, 30, class_b),
                (4.0, 360, always(sailor_data[0])),
                (4.5, 360, always(sailor_data[1])),
            ],
            relative_db=-9,
            offset_hz=-450,
        ),
        AisStation(
            [(3.5, 180, always(nowhere)), (5.0, 360, always(nowhere_data))], relative_db=-6
        ),
        # Its name comes late.
        AisStation(
            [
                (1.5, 10, class_a(tug, 900_000_005)),
                (120, 360, always(enc.static_a_message(900_000_005, name="FICTION TUG",
                                                       callsign="FAKE5", ship_type=52,
                                                       size=(10, 20, 5, 5)))),
            ],
            relative_db=-8,
        ),
        # One right after the other. These take two time slots.
        AisStation([(2.0 + slot, 180, always(buoy))], relative_db=-7),
        AisStation([(2.0 + 3 * slot, 180, always(wreck))], relative_db=-3),
        AisStation([(1.0 + slot, 10, always(base)), (1.0, 10, always(base))], relative_db=2),
        AisStation([(5.5, 10, helicopter)], relative_db=-5, offset_hz=700),
    ]  # fmt: skip


@lru_cache(maxsize=32)
def _packet_phase(frame: bytes) -> np.ndarray:
    """Phase of a transmission in radians, :data:`_PACKET_RATE` times per second."""
    from radiokit.packet.encoder import audio

    sound = audio(frame, _PACKET_RATE)
    return np.asarray(_TWO_PI * _PACKET_DEVIATION_HZ * np.cumsum(sound) / _PACKET_RATE)


_PACKET_RATE = 48_000
_PACKET_DEVIATION_HZ = 3e3


@dataclass
class PacketTraffic(Emitter):
    """Packets (see :mod:`radiokit.packet`) that a satellite sends on, one after the other.

    Attributes:
        freq: Carrier frequency (Hz).
        frames: Without checksum. They are sent in turn, over and over.
        every_s: From the start of one to the start of the next. No frame may take longer.
        offset_hz: Error of the transmitter's frequency, or Doppler shift.
    """

    freq: float
    frames: Sequence[bytes]
    every_s: float = 3.0
    power_dbfs: float = -28.0
    offset_hz: float = 0.0

    def __post_init__(self) -> None:
        self.bandwidth = 2 * (_PACKET_DEVIATION_HZ + 2.2e3)

    def baseband(self, t: Float64Array) -> np.ndarray:
        out = np.zeros(t.size, dtype=np.complex128)
        if t.size == 0:
            return out
        for n in range(max(0, int(t[0] // self.every_s)), int(t[-1] // self.every_s) + 1):
            phase = _packet_phase(self.frames[n % len(self.frames)])
            start = n * self.every_s
            i, j = np.searchsorted(t, (start, start + phase.size / _PACKET_RATE))
            at = t[i:j] - start
            angle = np.interp(at * _PACKET_RATE, np.arange(phase.size), phase)
            out[i:j] = np.exp(1j * (angle + _TWO_PI * self.offset_hz * at))
        return out


def _packets() -> list[bytes]:
    """Invented stations, relayed by an invented satellite. No callsign begins like these."""
    from radiokit.packet import encoder as enc

    via = "SIMSAT*"
    mobile, contents = enc.mic_e(50.85, 4.35, course=88, speed_kn=37)
    return [
        enc.frame("TEST1", "CQ", via, "=" + enc.position(52.2, 0.12) + "Simulated, not real"),
        enc.frame("DEMO2-9", mobile, via, contents + b"Invented car"),
        enc.frame("SIMSAT", "CQ", "", ">Simulated satellite"),
        enc.frame("MOCK3-7", "APRS", via, "!" + enc.position(48.86, 2.35, "/[") + "/A=000115Hi!"),
        enc.frame("TEST1", "CQ", via, ":DEMO2-9  :Hello from the simulation{1"),
        enc.frame("FAKE4", "APRS", via, ";BALLOON  *251200z" + enc.position(47.4, 8.5, "/O")),
        enc.frame("NOPOS5", "CQ", via, "No position here"),
    ]


@dataclass(frozen=True)
class SimulatedSonde:
    """An invented weather balloon. Every three hours it is launched, bursts and lands.

    ``begin_s`` is how long it has been flying when the simulation starts. It doesn't fly faster
    than a real one, so that what it says about its speed agrees with where it is.
    """

    freq: float
    #: The last digits of the serial number. All begin with X and the number of the flight.
    number: int
    latitude: float
    longitude: float
    begin_s: float
    climb_ms: float = 5.0
    burst_m: float = 31_000.0
    speed_ms: float = 14.0
    track: float = 80.0
    kind: str = "RS41-SG"
    power_dbfs: float = -45.0
    #: When in each second its frame begins.
    phase_s: float = 0.1
    encrypted: bool = False
    #: Sends in the newer format, and data of an attached instrument.
    newer: bool = False
    instrument: bool = False

    #: Time from one launch to the next. It falls at 6 m/s near the ground, and faster higher up.
    _FLIGHT_S = 10_800
    _LANDING_MS = 6.0
    #: The air gets thinner by a factor of e over this many meters.
    _SCALE_M = 7_000.0

    @property
    def burst_s(self) -> float:
        """Time from launch to burst."""
        return self.burst_m / self.climb_ms

    def altitude(self, age: float) -> float:
        """Meters, ``age`` seconds after the launch."""
        if age < self.burst_s:
            return self.climb_ms * age
        # The speed of fall is proportional to 1 / sqrt(density).
        double = 2 * self._SCALE_M
        x = math.exp(-self.burst_m / double) + self._LANDING_MS * (age - self.burst_s) / double
        return max(0.0, -double * math.log(x))

    def climb(self, age: float) -> float:
        if age < self.burst_s:
            return self.climb_ms
        height = self.altitude(age)
        return -self._LANDING_MS * math.exp(height / (2 * self._SCALE_M)) if height > 0 else 0.0

    def course(self, age: float) -> float:
        """Where the wind blows to. That depends on the altitude, on the way down as well."""
        return (self.track + self.altitude(age) / 400) % 360

    def speed(self, age: float) -> float:
        """Of the wind, which is strongest at 11 km."""
        height = self.altitude(age)
        return self.speed_ms * (0.6 + 0.8 * math.exp(-(((height - 11_000) / 5_000) ** 2)))

    def position(self, age: float) -> tuple[float, float]:
        way, second = _drift(self), min(int(age), self._FLIGHT_S - 1)
        east, north = way[:, second] + (age - second) * (way[:, second + 1] - way[:, second])
        latitude = self.latitude + north / 111_200
        across = 111_200 * math.cos(math.radians(self.latitude))
        return float(latitude), self.longitude + float(east) / across

    def frame(self, second: int) -> bytes | None:
        """What it sends in a second of the simulation. ``None`` after it has landed."""
        from radiokit.rs41 import encoder as enc
        from radiokit.rs41.calibration import standard_pressure
        from radiokit.rs41.framing import build_frame

        flight, age = divmod(second + self.begin_s, self._FLIGHT_S)
        height = self.altitude(age)
        if height <= 0 and age > self.burst_s:
            return None
        serial = f"X{int(flight) % 1000:03d}{self.number:04d}"
        falling = age >= self.burst_s
        # It is switched on some time before the launch.
        number = int(age) + 1200
        table = enc.calibration_table(
            serial,
            kind=self.kind,
            freq=self.freq,
            kill_countdown_s=int(30_600 - (age - self.burst_s)) if falling else -1,
        )
        blocks = [
            enc.status_block(
                serial, number, table, battery_v=2.9 - age / 20_000, descending=falling,
                encrypted=self.encrypted,
            )
        ]  # fmt: skip
        if self.encrypted:
            return build_frame([*blocks, enc.encrypted_block(second)])
        temperature = 15 - 0.0065 * min(height, 11_000) + 0.0005 * max(0, height - 20_000)
        pressure = standard_pressure(height) if self.kind == "RS41-SGP" else None
        humidity = max(2.0, 70 - height / 200)
        # In whole degrees and percent, so that few different values have to be searched for.
        counts = _sonde_counts(round(temperature), round(humidity))
        if pressure is not None:
            counts = enc.with_pressure(counts, pressure)
        blocks.append(enc.measurements_block(counts))
        now = dt.datetime(2026, 1, 1) + dt.timedelta(seconds=second)
        movement = (*self.position(age), height, self.speed(age), self.course(age), self.climb(age))
        if self.newer:
            blocks += [enc.position_and_time_block(now, *movement), enc.satellites_block(14)]
        else:
            blocks += [enc.gps_time_block(now), enc.position_block(*movement, satellites=11)]
        if self.instrument:
            # Like an ozone sensor of type 05, but with numbers that count up.
            blocks.append(enc.xdata_block(f"0501{second % 65536:04X}0BB80064"))
        return build_frame(blocks, long=self.instrument)


@lru_cache(maxsize=16)
def _drift(sonde: SimulatedSonde) -> np.ndarray:
    """How far to the east and north the wind has carried it, in m, for each second of a flight."""
    way = np.zeros((2, sonde._FLIGHT_S + 1))
    for age in range(sonde._FLIGHT_S):
        if sonde.altitude(age + 0.5) <= 0:
            break  # on the ground
        course = math.radians(sonde.course(age + 0.5))
        way[:, age + 1] = math.sin(course), math.cos(course)
        way[:, age + 1] *= sonde.speed(age + 0.5)
    return np.asarray(np.cumsum(way, axis=1))


@lru_cache(maxsize=256)
def _sonde_counts(temperature: int, humidity: int) -> Counts:
    from radiokit.rs41.encoder import counts_for

    return counts_for(temperature, humidity)


#: Steps per bit in which the phase is calculated.
_SONDE_STEPS = 8


@lru_cache(maxsize=16)
def _sonde_phase(sonde: SimulatedSonde, second: int) -> np.ndarray | None:
    """Phase of a transmission in radians."""
    from radiokit.rs41.encoder import DEVIATION_HZ, gfsk_frequency, transmitted_bits

    frame = sonde.frame(second)
    if frame is None:
        return None
    frequency = gfsk_frequency(transmitted_bits(frame), _SONDE_STEPS)
    return np.asarray(_TWO_PI * DEVIATION_HZ * np.cumsum(frequency) / (4800 * _SONDE_STEPS))


@dataclass
class SondeTraffic(Emitter):
    """What a weather balloon sends (see :mod:`radiokit.rs41`): one frame per second."""

    sonde: SimulatedSonde

    def __post_init__(self) -> None:
        self.freq = self.sonde.freq
        self.power_dbfs = self.sonde.power_dbfs
        self.bandwidth = 10e3

    def baseband(self, t: Float64Array) -> np.ndarray:
        return self._signal(t, 0.0)

    def render(self, t: Float64Array, center_freq: float, sample_rate: float) -> np.ndarray:
        offset = self.freq - center_freq
        if abs(offset) - self.bandwidth / 2 > sample_rate / 2:
            return np.zeros(t.size, dtype=np.complex128)
        return np.asarray(_amp(self.power_dbfs) * self._signal(t, offset))

    def _signal(self, t: Float64Array, offset: float) -> np.ndarray:
        """With the offset, which costs almost nothing here."""
        out = np.zeros(t.size, dtype=np.complex128)
        if t.size == 0:
            return out
        begin = self.sonde.phase_s
        for second in range(max(0, math.floor(t[0] - begin)), math.floor(t[-1] - begin) + 1):
            phase = _sonde_phase(self.sonde, second)
            if phase is None:
                continue
            rate = 4800 * _SONDE_STEPS
            start = second + begin
            i, j = np.searchsorted(t, (start, start + phase.size / rate))
            angle = np.interp((t[i:j] - start) * rate, np.arange(phase.size), phase)
            out[i:j] = np.exp(1j * (angle + _TWO_PI * offset * t[i:j]))
        return out


def _sondes() -> list[SimulatedSonde]:
    """Three on neighboring frequencies, of which one bursts after 50 seconds, and one far away."""
    return [
        SimulatedSonde(402.7e6, 1, 51.35, 1.35, begin_s=2600, kind="RS41-SGP"),
        SimulatedSonde(
            403.31e6, 2, 51.05, 2.2, begin_s=30_300 / 5.4 - 50, climb_ms=5.4, burst_m=30_300,
            speed_ms=9, track=20, power_dbfs=-49, phase_s=0.35, newer=True, instrument=True,
        ),
        SimulatedSonde(
            404.2e6, 3, 50.9, 1.0, begin_s=1500, kind="RS41-SGM", power_dbfs=-52, phase_s=0.6,
            encrypted=True,
        ),
        SimulatedSonde(405.5e6, 4, 50.6, 3.1, begin_s=300, power_dbfs=-54, phase_s=0.8),
    ]  # fmt: skip


@dataclass(frozen=True)
class SimulatedThermometer:
    """An invented thermometer in the garden. The temperature rises and falls within 5 minutes."""

    number: int
    channel: int
    temperature_c: float
    humidity: int
    battery_ok: bool = True
    first_s: float = 1.0
    every_s: float = 20.0
    relative_db: float = 0.0
    offset_hz: float = 0.0

    #: Longer than any of its transmissions.
    longest_s: ClassVar[float] = 1.2

    def envelope(self, start: float, at: Float64Array) -> np.ndarray:
        """What it sends, at times since ``start``."""
        from radiokit.sensors.encoder import thermometer_pulses

        swing = math.sin(_TWO_PI * start / 300)
        temperature = self.temperature_c + 1.5 * swing
        humidity = round(self.humidity - 4 * swing)
        edges = np.ravel(
            thermometer_pulses(self.number, temperature, humidity, self.channel, self.battery_ok)
        )
        return (np.searchsorted(edges, at, "right") % 2).astype(np.complex128)


@dataclass(frozen=True)
class SimulatedTyre:
    """An invented tyre pressure sensor. It sends each message three times."""

    number: int
    pressure_bar: float
    temperature_c: int
    first_s: float = 3.0
    every_s: float = 10.0
    relative_db: float = 0.0
    offset_hz: float = 0.0

    longest_s: ClassVar[float] = 0.2
    _DEVIATION_HZ: ClassVar[float] = 35e3
    _REPEAT_S: ClassVar[float] = 0.06

    def envelope(self, start: float, at: Float64Array) -> np.ndarray:
        """What it sends, at times since ``start``."""
        from radiokit.sensors.encoder import TYRE_BIT_S, tyre_bits

        bits = tyre_bits(self.number, self.pressure_bar, self.temperature_c)
        steps = np.where(np.array(list(bits)) == "1", 1, -1)
        turns = np.concatenate([[0], np.cumsum(steps)]) * self._DEVIATION_HZ * TYRE_BIT_S
        within = at % self._REPEAT_S
        phase = _TWO_PI * np.interp(within / TYRE_BIT_S, np.arange(turns.size), turns)
        on = (within < steps.size * TYRE_BIT_S) & (at < 3 * self._REPEAT_S)
        return np.asarray(np.where(on, np.exp(1j * phase), 0))


@dataclass
class SensorTraffic(Emitter):
    """What wireless sensors send now and then (see :mod:`radiokit.sensors`)."""

    freq: float
    sensors: Sequence[SimulatedThermometer | SimulatedTyre]
    power_dbfs: float = -20.0

    def __post_init__(self) -> None:
        self.bandwidth = 200e3

    def baseband(self, t: Float64Array) -> np.ndarray:
        out = np.zeros(t.size, dtype=np.complex128)
        if t.size == 0:
            return out
        for s in self.sensors:
            first = max(0, math.ceil((t[0] - s.longest_s - s.first_s) / s.every_s))
            for n in range(first, math.floor((t[-1] - s.first_s) / s.every_s) + 1):
                start = s.first_s + n * s.every_s
                i, j = np.searchsorted(t, (start, start + s.longest_s))
                at = t[i:j] - start
                carrier = np.exp(1j * _TWO_PI * s.offset_hz * at)
                out[i:j] += _amp(s.relative_db) * s.envelope(start, at) * carrier
        return out


def _sensors() -> list[SimulatedThermometer | SimulatedTyre]:
    """Two thermometers, one with a low battery, and two tyres, one of them rather flat."""
    return [
        SimulatedThermometer(0x5A, 1, 18.5, 60, offset_hz=12e3),
        SimulatedThermometer(0xC3, 2, 4.0, 82, battery_ok=False, first_s=6, relative_db=-5,
                             offset_hz=-25e3),
        SimulatedTyre(0xF0000001, 2.4, 21, offset_hz=-8e3),
        SimulatedTyre(0xF0000002, 1.7, 19, first_s=4.5, relative_db=-4, offset_hz=15e3),
    ]  # fmt: skip


def _fm_stations() -> list[Emitter]:
    """Invented stations. No country has PI codes that begin with 0.

    One sends nothing but sound, one is mono without a pilot tone, and one uses its name for texts.
    """
    from radiokit.rds import encoder as enc

    #: It is always New Year in the simulation.
    midnight = dt.datetime(2026, 1, 1, tzinfo=dt.timezone(dt.timedelta(hours=1)))

    def on_air(pi: int, kind: int, *programmes: list[Data]) -> Callable[[int], Data]:
        """The programmes one after the other, half a minute each, and the time once a minute."""

        def group(number: int) -> Data:
            seconds = number / enc.GROUPS_PER_S
            before = (number - 1) / enc.GROUPS_PER_S
            if seconds // 60 != before // 60:
                when = midnight + dt.timedelta(minutes=seconds // 60)
                return enc.clock_group(pi, when, programme_type=kind)
            now = programmes[int(seconds // 30) % len(programmes)]
            return now[number % len(now)]

        return group

    def changing(number: int) -> Data:
        """A new piece every four seconds, and the real name in between."""
        pieces = ("SIM FOUR", "SENDS", "SIM FOUR", "SLOGANS")
        piece = pieces[int(number / enc.GROUPS_PER_S // 4) % len(pieces)]
        return enc.name_groups(0x0F04, piece, programme_type=11)[number % 4]

    one = enc.name_groups(0x0F01, "SIM ONE", programme_type=10)
    texts = ("This station is simulated", "Now: Sample Song - The Test Tones")
    accents: dict[str, Any] = {"programme_type": 14, "traffic_programme": True}
    return [
        FmStation(
            88.5e6, (440.0, 554.4, 659.3), pilot=False, power_dbfs=-30,
            rds=on_air(
                0x0F02, 1, enc.name_groups(0x0F02, "MONO SIM", programme_type=1, music=False,
                                           version_b=True),
            ),
        ),
        FmStation(
            94.9e6, (523.3, 659.3, 784.0), (1100.0,), power_dbfs=-25,
            rds=on_air(
                0x0F03, 14,
                enc.programme(
                    enc.name_groups(0x0F03, "CAFÉ SIM", **accents),
                    enc.text_groups(0x0F03, "Déjà vu, señor? Größe, čaj, Øresund", **accents),
                ),
            ),
        ),
        FmTone(99.5e6, audio_hz=[392.0, 493.9], power_dbfs=-35),
        FmStation(
            100.1e6, (440.0, 550.0, 660.0), (880.0,), power_dbfs=-18,
            rds=on_air(
                0x0F01, 10,
                *(
                    enc.programme(
                        one, enc.text_groups(0x0F01, text, flag=bool(i), programme_type=10)
                    )
                    for i, text in enumerate(texts)
                ),
            ),
        ),
        FmStation(104.3e6, (349.2, 440.0, 523.3), (700.0,), power_dbfs=-28, rds=changing),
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

    * FM broadcast stations (88-108 MHz) carrying chords of audio tones, all but the one at 99.5 MHz
      with RDS,
    * an AM airband carrier at 121.5 MHz,
    * five invented airband stations that transmit now and then, two of them on neighboring
      8.33 kHz channels,
    * random data at 137.9 MHz that looks like a weather satellite,
    * an SSTV station at 145.8 MHz that repeats a test card in PD120,
    * packets from invented stations at 145.825 and 437.825 MHz, the second 6 kHz too high,
    * an NBFM carrier at 146.52 MHz,
    * four invented weather balloons near 403 MHz: one rises, one bursts after 50 seconds, one is
      encrypted, and one is far from the others at 405.5 MHz,
    * an OOK/PWM ISM sensor at 433.92 MHz,
    * two invented thermometers and two invented tyre sensors, also there,
    * six invented aircraft sending ADS-B at 1090 MHz, one of them without its position,
    * invented ships, buoys and a base station sending AIS at 161.975 and 162.025 MHz, one ship
      without its position,
    * echoes of meteors, an aircraft and a satellite at the frequencies of ``meteors.toml``,
      and echoes of a distant FM station at 76.5 MHz,
    * a CW carrier at 7.1 MHz (HF, for direct-sampling presets).
    """
    # Imported here because the simulated echoes are emitters themselves.
    from radiokit.meteors.simulation import echo_traffic
    from radiokit.meteors.transmitters import built_in_transmitters

    return [
        *_fm_stations(),
        AmTone(121.5e6, audio_hz=800.0, mod_index=0.6, power_dbfs=-30),
        *_airband_traffic(),
        QpskNoise(137.9e6),
        SstvStation(145.8e6, power_dbfs=-30),
        PacketTraffic(145.825e6, _packets()),
        PacketTraffic(437.825e6, _packets(), offset_hz=6e3),
        FmTone(146.52e6, audio_hz=1000.0, deviation_hz=3e3, power_dbfs=-30),
        *(SondeTraffic(sonde) for sonde in _sondes()),
        OokPwm(433.92e6, power_dbfs=-25, interval_s=0.25),
        SensorTraffic(433.92e6, _sensors()),
        AdsbTraffic(_aircraft()),
        *(AisTraffic(_ais_stations(), channel) for channel in (0, 1)),
        *(echo_traffic(t.freq) for t in built_in_transmitters().values()),
        echo_traffic(76.5e6, "fm"),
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
