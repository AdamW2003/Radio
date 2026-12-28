"""What transmitters have in common, and simple ones."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from radiokit.dsp.types import Float64Array

__all__ = [
    "KM_PER_DEG",
    "KM_PER_S_PER_KT",
    "TWO_PI",
    "AmTone",
    "Emitter",
    "FmTone",
    "Intermittent",
    "OokPwm",
    "QpskNoise",
    "Tone",
    "amplitude",
]

TWO_PI = 2.0 * math.pi
KM_PER_DEG = 111.195
KM_PER_S_PER_KT = 1.852 / 3600


def amplitude(power_dbfs: float) -> float:
    """What a sample's magnitude is at this level."""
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
        carrier = np.exp(1j * TWO_PI * offset * t)
        return np.asarray(amplitude(self.power_dbfs) * self.baseband(t) * carrier)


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
            phase += (self.deviation_hz * a / f) * np.sin(TWO_PI * f * t)
        iq: np.ndarray = np.exp(1j * phase)
        return iq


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
        env = 1.0 + self.mod_index * np.cos(TWO_PI * self.audio_hz * t)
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
