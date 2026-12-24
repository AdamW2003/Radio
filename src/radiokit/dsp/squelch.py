"""Squelch: silence the audio while no signal is present.

A plain comparison per block chatters when the level hovers around the threshold, clicks when
it switches, and depends on the block size. This one works sample by sample:

1. the channel power is smoothed over a few milliseconds,
2. the gate opens at the threshold and closes only ``hysteresis_db`` below it,
3. the gate fades in and out over a few milliseconds instead of switching.
"""

from __future__ import annotations

import math

import numpy as np

from radiokit.dsp.filters import IirFilter
from radiokit.dsp.types import ComplexArray, FloatArray

__all__ = ["Squelch"]

#: Below this gain (-60 dB) the output is exactly zero.
_SILENT = 1e-3


def _one_pole(tau_s: float, sample_rate: float) -> IirFilter:
    a = math.exp(-1.0 / (tau_s * sample_rate))
    return IirFilter([1.0 - a], [1.0, -a])


class Squelch:
    """Stateful, chunk-invariant squelch gate.

    Args:
        sample_rate: Rate of the channel IQ and of the audio that is gated.
        threshold_db: Channel power (dBFS) at which the gate opens; ``None`` keeps it open.
            :attr:`threshold_db` may be changed at any time.
        hysteresis_db: How far below the threshold the power must fall before it closes.
        detect_s: Time constant of the power measurement.
        fade_s: Time constant of the fade.
    """

    def __init__(
        self,
        sample_rate: float,
        threshold_db: float | None = None,
        hysteresis_db: float = 3.0,
        detect_s: float = 5e-3,
        fade_s: float = 2e-3,
    ) -> None:
        self.threshold_db = threshold_db
        self.hysteresis_db = hysteresis_db
        self._power = _one_pole(detect_s, sample_rate)
        self._gain = _one_pole(fade_s, sample_rate)
        self._open = threshold_db is None

    @property
    def is_open(self) -> bool:
        """Whether the gate was open at the end of the last block."""
        return self._open

    def process(self, channel: ComplexArray, audio: FloatArray) -> FloatArray:
        """Gate ``audio`` by the power of ``channel`` (same length and rate)."""
        x = channel.astype(np.complex128)
        power = self._power.process(x.real**2 + x.imag**2)
        if self.threshold_db is None:
            target = np.ones(audio.size)
        else:
            opens = power >= 10.0 ** (self.threshold_db / 10.0)
            closes = power < 10.0 ** ((self.threshold_db - self.hysteresis_db) / 10.0)
            # Between the two levels the gate stays as it was: look up the last decision.
            decided = np.where(opens | closes, np.arange(audio.size), -1)
            last = np.maximum.accumulate(decided)
            target = np.where(last >= 0, opens[last], self._open).astype(np.float64)
        if target.size:
            self._open = bool(target[-1])
        gain = self._gain.process(target)
        gain[gain < _SILENT] = 0.0
        out: FloatArray = (audio * gain).astype(np.float32)
        return out

    def reset(self) -> None:
        """Forget the measured power and close the gate (if a threshold is set)."""
        self._power.reset()
        self._gain.reset()
        self._open = self.threshold_db is None
