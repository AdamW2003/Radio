"""Frequency demodulation: wideband (broadcast) and narrowband FM.

**Quadrature (polar) discriminator.** For complex baseband ``x[n] = A·exp(jφ[n])`` the
instantaneous frequency is the phase advance per sample::

    Δφ[n] = arg( x[n] · conj(x[n-1]) )        (radians/sample)
    f[n]  = Δφ[n] · fs / 2π                   (Hz)

The amplitude ``A`` cancels, so FM is immune to amplitude fading and needs no AGC. Dividing by
the peak deviation (75 kHz broadcast, 2.5-5 kHz NBFM) gives audio normalized to ±1.

**De-emphasis.** FM noise at the discriminator output rises with frequency (a triangular noise
spectrum). Broadcasters therefore boost treble before transmission (pre-emphasis), and the
receiver applies the inverse: a single-pole low-pass with time constant τ, corner
``1/(2πτ)``. That is **50 µs** (3.18 kHz) in Europe and most of the world, and **75 µs**
(2.12 kHz) in the Americas and South Korea. Skipping it makes stations sound harsh and hissy;
using the wrong τ makes them slightly dull or bright.
"""

from __future__ import annotations

import math
from typing import ClassVar

import numpy as np

from radiokit.demod.base import Demodulator, register_demodulator
from radiokit.dsp.dc import DcBlocker
from radiokit.dsp.filters import IirFilter
from radiokit.dsp.types import ComplexArray, FloatArray

__all__ = ["DeEmphasis", "NbfmDemod", "QuadratureDemod", "WbfmDemod", "quadrature_demod"]


def quadrature_demod(x: ComplexArray, prev: complex = 0j) -> tuple[FloatArray, complex]:
    """Polar discriminator: phase difference between consecutive samples (radians/sample).

    Pure function: ``prev`` is the last sample of the previous block; the new last sample is
    returned for the next call.
    """
    if x.size == 0:
        return np.zeros(0, dtype=np.float32), prev
    shifted = np.empty_like(x)
    shifted[0] = prev
    shifted[1:] = x[:-1]
    d = np.angle(x * np.conj(shifted)).astype(np.float32)
    return d, complex(x[-1])


class QuadratureDemod:
    """Stateful :func:`quadrature_demod` with output scaled to ``±1`` at ``deviation_hz``."""

    def __init__(self, sample_rate: float, deviation_hz: float) -> None:
        self.gain = sample_rate / (2.0 * math.pi * deviation_hz)
        self._prev = 0j

    def process(self, x: ComplexArray) -> FloatArray:
        d, self._prev = quadrature_demod(x, self._prev)
        return (d * np.float32(self.gain)).astype(np.float32)

    def reset(self) -> None:
        self._prev = 0j


class DeEmphasis:
    """Single-pole FM de-emphasis low-pass ``H(s) = 1 / (1 + sτ)``.

    Discretized with the matched-z transform: ``y[n] = (1-a)·x[n] + a·y[n-1]``, with
    ``a = exp(-1 / (τ·fs))``.

    Args:
        sample_rate: Rate the filter runs at.
        tau_us: Time constant in µs (50 or 75).
    """

    def __init__(self, sample_rate: float, tau_us: float) -> None:
        self.tau_us = tau_us
        a = math.exp(-1.0 / (tau_us * 1e-6 * sample_rate))
        self._filt = IirFilter([1.0 - a], [1.0, -a])

    def process(self, x: FloatArray) -> FloatArray:
        y: FloatArray = self._filt.process(x)
        return y

    def reset(self) -> None:
        self._filt.reset()


class _FmBase(Demodulator):
    default_deviation: ClassVar[float] = 5e3
    default_deemphasis_us: ClassVar[float] = 0.0

    def __init__(
        self,
        input_rate: float,
        audio_rate: int = 48_000,
        offset_hz: float = 0.0,
        bandwidth_hz: float | None = None,
        squelch_db: float | None = None,
        audio_cutoff_hz: float | None = None,
        deviation_hz: float | None = None,
        deemphasis_us: float | None = None,
    ) -> None:
        super().__init__(
            input_rate, audio_rate, offset_hz, bandwidth_hz, squelch_db, audio_cutoff_hz
        )
        self.deviation = deviation_hz or self.default_deviation
        self.deemphasis_us = (
            self.default_deemphasis_us if deemphasis_us is None else float(deemphasis_us)
        )
        self.discriminator = QuadratureDemod(self.channel_rate, self.deviation)
        self.deemph = (
            DeEmphasis(self.channel_rate, self.deemphasis_us) if self.deemphasis_us > 0 else None
        )
        # Removes the DC term a mistuned carrier produces at the discriminator output.
        self.dc = DcBlocker(self.channel_rate, cutoff_hz=20.0)

    def demodulate(self, channel: ComplexArray) -> FloatArray:
        audio = self.discriminator.process(channel)
        if self.deemph is not None:
            audio = self.deemph.process(audio)
        out: FloatArray = self.dc.process(audio)
        return out

    def _reset_demod(self) -> None:
        self.discriminator.reset()
        self.dc.reset()
        if self.deemph is not None:
            self.deemph.reset()


@register_demodulator
class WbfmDemod(_FmBase):
    """Wideband (broadcast) FM, mono.

    Channel ±100 kHz at ≥ 240 kS/s, 75 kHz deviation, 50 µs de-emphasis by default (pass
    ``deemphasis_us=75`` in the Americas), 15 kHz audio.

    Stereo (the 19 kHz pilot and the 38 kHz L-R subcarrier) is not decoded; see *Future work* in
    the README. RDS has a receiver of its own, :mod:`radiokit.rds`.
    """

    name = "wbfm"
    default_bandwidth = 200e3
    default_audio_cutoff = 15e3
    default_deviation = 75e3
    default_deemphasis_us = 50.0

    @classmethod
    def min_channel_rate(cls, bandwidth: float) -> float:
        return max(240e3, 1.2 * bandwidth)


@register_demodulator
class NbfmDemod(_FmBase):
    """Narrowband FM (two-way radio, amateur, weather-satellite APT audio).

    Defaults: 12.5 kHz channel, 5 kHz deviation (pass ``deviation_hz=2500`` for 12.5 kHz
    "narrow" systems), no de-emphasis, 5 kHz audio.
    """

    name = "nbfm"
    default_bandwidth = 12.5e3
    default_audio_cutoff = 5e3
    default_deviation = 5e3
    default_deemphasis_us = 0.0

    @classmethod
    def min_channel_rate(cls, bandwidth: float) -> float:
        return max(48e3, 2.4 * bandwidth)
