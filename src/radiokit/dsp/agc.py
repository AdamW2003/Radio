"""Automatic gain control (software).

This is distinct from the *tuner* AGC in the dongle (which adjusts RF gain). Software AGC
normalizes a demodulated or channel-filtered signal to a target level so that weak and strong
stations play back at similar loudness. It is mostly useful for AM and SSB, whose demodulated
amplitude follows the received signal strength. FM output does not, because it depends only
on frequency deviation.

Implementation (vectorized, explicit state, chunk-invariant):

* The envelope ``|x|`` is tracked by two exponential moving averages, a *fast* one (attack)
  and a *slow* one (decay), and the larger is used. A sudden strong signal therefore turns the
  gain down within the attack time, while gaps or fades raise it only slowly.
* Each average is **bias-corrected** (divided by ``1 - aⁿ``), so at start-up it equals the plain
  mean of the samples seen so far instead of ramping up from zero. That avoids a burst of
  maximum gain at the start of a stream.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from radiokit.dsp.filters import IirFilter
from radiokit.dsp.types import AnyArray, Float64Array

__all__ = ["Agc", "BiasCorrectedEma"]


class BiasCorrectedEma:
    """Exponential moving average ``y[n] = a·y[n-1] + (1-a)·x[n]`` divided by ``1 - a^(n+1)``.

    Args:
        time_constant_s: Averaging time constant τ (``a = exp(-1/(τ·fs))``).
        sample_rate: Sample rate in Hz.
    """

    def __init__(self, time_constant_s: float, sample_rate: float) -> None:
        self.a = math.exp(-1.0 / (time_constant_s * sample_rate))
        self._log_a = math.log(self.a)
        self._filt = IirFilter([1.0 - self.a], [1.0, -self.a])
        self._n = 0

    def process(self, x: Float64Array) -> Float64Array:
        y = self._filt.process(x).astype(np.float64)
        k = self._n + 1 + np.arange(x.size, dtype=np.float64)
        y /= -np.expm1(k * self._log_a)  # 1 - a^k, computed accurately
        self._n += x.size
        out: Float64Array = y
        return out

    def reset(self) -> None:
        self._filt.reset()
        self._n = 0


class Agc:
    """Stateful fast-attack / slow-decay envelope AGC.

    Args:
        sample_rate: Sample rate of the signal being leveled.
        target: Desired output envelope level (linear, e.g. 0.3).
        time_constant_s: Decay (release) time constant: how slowly gain rises in fades/gaps.
        attack_time_s: Attack time constant (default ``time_constant_s / 10``).
        max_gain: Gain ceiling, so that noise isn't amplified without bound during silence.
    """

    def __init__(
        self,
        sample_rate: float,
        target: float = 0.3,
        time_constant_s: float = 0.1,
        attack_time_s: float | None = None,
        max_gain: float = 1e4,
    ) -> None:
        self.target = target
        self.max_gain = max_gain
        self._slow = BiasCorrectedEma(time_constant_s, sample_rate)
        self._fast = BiasCorrectedEma(attack_time_s or time_constant_s / 10.0, sample_rate)

    def process(self, x: AnyArray) -> Any:
        """Level one block; returns the same dtype as ``x``."""
        mag = np.abs(x).astype(np.float64)
        env = np.maximum(self._fast.process(mag), self._slow.process(mag))
        gain = np.minimum(self.target / np.maximum(env, 1e-12), self.max_gain)
        return (x * gain).astype(x.dtype, copy=False)

    def reset(self) -> None:
        """Reset the envelope trackers."""
        self._fast.reset()
        self._slow.reset()
