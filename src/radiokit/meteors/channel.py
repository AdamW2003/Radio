"""From the radio's samples to a narrow band around a transmitter's carrier."""

from __future__ import annotations

import numpy as np

from radiokit.dsp.mixer import Nco
from radiokit.dsp.power import clip_fraction
from radiokit.dsp.resample import Decimator
from radiokit.dsp.types import ComplexArray

__all__ = ["LISTEN_RATE", "NARROW_RATE", "OFFSET_HZ", "NarrowBand", "listening_center"]

#: Sample rate while listening: a low one that the dongle supports and that is easy to reduce.
LISTEN_RATE = 256e3
#: The radio is tuned this far below the carrier, so that its DC spike is far outside the band.
OFFSET_HZ = 60e3
#: Sample rate of the band that is analyzed.
NARROW_RATE = 16e3
#: The filter passes this much on both sides of the carrier.
_PASS_HZ = 6.5e3


def listening_center(freq: float) -> float:
    """Where to tune the radio to listen to a carrier at ``freq``."""
    return freq - OFFSET_HZ


class NarrowBand:
    """Moves a carrier to 0 Hz and reduces the band around it to :data:`NARROW_RATE`.

    Args:
        sample_rate: Of the samples to come: a multiple of :data:`NARROW_RATE`.
        offset_hz: Where the carrier is in them, relative to their center.
    """

    def __init__(self, sample_rate: float, offset_hz: float = OFFSET_HZ) -> None:
        factor = round(sample_rate / NARROW_RATE)
        if factor < 1 or abs(factor * NARROW_RATE - sample_rate) > 1e-6 * sample_rate:
            raise ValueError(
                f"the sample rate must be a multiple of {NARROW_RATE / 1e3:g} kS/s, "
                f"not {sample_rate / 1e3:g} kS/s"
            )
        if abs(offset_hz) + _PASS_HZ > sample_rate / 2 and factor > 1:
            raise ValueError("the carrier is outside the received band")
        self.factor = factor
        self._mixer = Nco(-offset_hz, sample_rate)
        self._decimator = (
            Decimator(factor, cutoff_hz=_PASS_HZ, rate_in=sample_rate) if factor > 1 else None
        )
        #: Filter delay in samples of the output.
        self.delay = self._decimator.group_delay_in / factor if self._decimator else 0.0
        #: The largest part of the samples of a block that was at full scale, since last asked.
        self._clipped = 0.0

    def process(self, samples: ComplexArray) -> ComplexArray:
        """The narrow band of the next block."""
        self._clipped = max(self._clipped, clip_fraction(samples))
        shifted = self._mixer.process(samples)
        if self._decimator is None:
            return shifted
        return np.asarray(self._decimator.process(shifted), dtype=np.complex64)

    def take_clipped(self) -> float:
        """How much of the signal was at full scale since the last call."""
        clipped, self._clipped = self._clipped, 0.0
        return clipped
