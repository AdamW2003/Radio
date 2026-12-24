"""Frequency shifting (complex mixing with a numerically controlled oscillator).

Multiplying a complex baseband signal by ``exp(j·2π·f·n/fs)`` moves every spectral component
up by ``f`` Hz. To bring a station at ``+f`` down to 0 Hz (DC), shift by ``-f``.

Because we work with *complex* (I/Q) samples there is no image: positive and negative
frequencies are distinct, so a shift is a pure rotation of the spectrum.
"""

from __future__ import annotations

import math

import numpy as np

from radiokit.dsp.types import ComplexArray

__all__ = ["Nco", "freq_shift"]

_TWO_PI = 2.0 * math.pi


def freq_shift(
    x: ComplexArray, shift_hz: float, sample_rate: float, phase: float = 0.0
) -> tuple[ComplexArray, float]:
    """Shift ``x`` in frequency by ``shift_hz``.

    Pure function: the oscillator phase is passed in and returned so that consecutive blocks
    join without a phase discontinuity.

    Args:
        x: Complex input block.
        shift_hz: Frequency shift in Hz (positive moves the spectrum up).
        sample_rate: Sample rate in Hz.
        phase: Oscillator phase (radians) at the first sample of ``x``.

    Returns:
        ``(shifted, next_phase)`` where ``next_phase`` is the phase for the next block.
    """
    n = x.shape[0]
    step = _TWO_PI * shift_hz / sample_rate
    # Phase is computed in float64 from the block start, so error does not accumulate
    # sample-by-sample; we only wrap between blocks.
    ph = phase + step * np.arange(n, dtype=np.float64)
    lo = np.exp(1j * ph).astype(np.complex64)
    next_phase = math.fmod(phase + step * n, _TWO_PI)
    return (x * lo).astype(np.complex64, copy=False), next_phase


class Nco:
    """Stateful frequency shifter (numerically controlled oscillator + mixer).

    :attr:`shift_hz` may be changed between blocks. The phase carries on from where it was, so
    the output has no jump.

    Example:
        >>> nco = Nco(shift_hz=-250e3, sample_rate=2.4e6)
        >>> # y = nco.process(block) for each block; phase continues seamlessly
    """

    def __init__(self, shift_hz: float, sample_rate: float) -> None:
        self.shift_hz = float(shift_hz)
        self.sample_rate = float(sample_rate)
        self.phase = 0.0

    def process(self, x: ComplexArray) -> ComplexArray:
        """Shift one block; state (phase) is carried to the next call."""
        if self.shift_hz == 0.0 and self.phase == 0.0:
            return x
        y, self.phase = freq_shift(x, self.shift_hz, self.sample_rate, self.phase)
        return y

    def reset(self) -> None:
        """Reset the oscillator phase to zero."""
        self.phase = 0.0
