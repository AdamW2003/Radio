"""DC-offset removal.

The RTL2832U/R820T2 produces a spike at exactly 0 Hz (the tuned center frequency) from LO
leakage and ADC/I-Q DC offsets. Two remedies:

1. **Remove it**: a DC blocker (a high-pass with a very low corner) subtracts the slowly varying
   mean. This also removes any wanted signal sitting exactly at 0 Hz, so don't use it on an
   unshifted AM/OOK carrier at the center.
2. **Avoid it** (offset tuning): tune the hardware a little off the wanted frequency, then shift
   the wanted signal back to 0 Hz digitally with :class:`radiokit.dsp.mixer.Nco`. The spike
   lands outside the channel filter. :class:`radiokit.sources.RtlSdrSource` does this with
   ``lo_offset_hz``.
"""

from __future__ import annotations

import math
from typing import TypeVar

import numpy as np

from radiokit.dsp.filters import IirFilter
from radiokit.dsp.types import AnyArray

__all__ = ["DcBlocker", "remove_dc"]

ArrT = TypeVar("ArrT", bound=np.ndarray)


def remove_dc(x: AnyArray) -> AnyArray:
    """Subtract the block mean (stateless). Good for offline analysis of a whole capture."""
    return np.asarray(x - x.mean(), dtype=x.dtype)


class DcBlocker:
    """Stateful DC blocker ``y[n] = x[n] - x[n-1] + α·y[n-1]``.

    A first-order high-pass with a zero at DC and a pole at ``α`` just inside the unit circle.
    ``α = exp(-2π·fc/fs)`` gives a -3 dB corner at roughly ``fc``.

    Args:
        sample_rate: Sample rate in Hz.
        cutoff_hz: Corner frequency (default 10 Hz: removes DC, leaves audio/RF content intact).
    """

    def __init__(self, sample_rate: float, cutoff_hz: float = 10.0) -> None:
        self.alpha = math.exp(-2.0 * math.pi * cutoff_hz / sample_rate)
        self._filt = IirFilter([1.0, -1.0], [1.0, -self.alpha])

    def process(self, x: ArrT) -> ArrT:
        """Filter one block (real or complex; state carries across calls)."""
        out: ArrT = self._filt.process(x)
        return out

    def reset(self) -> None:
        """Clear the filter state."""
        self._filt.reset()


def dc_offset(x: AnyArray) -> complex:
    """Estimate the DC offset (mean) of a block."""
    return complex(np.mean(x))
