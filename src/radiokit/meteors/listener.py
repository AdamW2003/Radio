"""Listen to one transmitter: from the radio's samples to echoes."""

from __future__ import annotations

from collections.abc import Callable

from radiokit.dsp.types import ComplexArray
from radiokit.meteors.channel import NARROW_RATE, NarrowBand
from radiokit.meteors.detector import EchoDetector
from radiokit.meteors.echo import Echo

__all__ = ["OVERLOAD", "Listener"]

#: More samples than this at full scale mean that the receiver is overloaded.
OVERLOAD = 1e-3


class Listener:
    """Finds echoes of one transmitter in blocks of samples.

    Args:
        sample_rate: Of the blocks.
        offset_hz: Where the transmitter's frequency is in them, relative to their center.
        on_narrow: Gets the narrow band around it, for example to save it.
    """

    def __init__(
        self,
        sample_rate: float,
        offset_hz: float,
        on_narrow: Callable[[ComplexArray], None] | None = None,
    ) -> None:
        self._make_band: Callable[[], NarrowBand] = lambda: NarrowBand(sample_rate, offset_hz)
        self._band = self._make_band()
        self._sample_rate = sample_rate
        self._on_narrow = on_narrow
        self._received = 0  # samples, including lost ones
        self.detector = EchoDetector()
        #: The part of the latest block that was at full scale.
        self.clipped = 0.0

    @property
    def received_s(self) -> float:
        """Seconds of the stream so far, including lost samples."""
        return self._received / self._sample_rate

    def process(self, samples: ComplexArray) -> list[Echo]:
        """Analyze a block and return the echoes that have ended."""
        self._received += samples.size
        narrow = self._band.process(samples)
        self.clipped = self._band.take_clipped()
        if self._on_narrow is not None:
            self._on_narrow(narrow)
        return self.detector.process(narrow)

    def skip(self, lost: int) -> list[Echo]:
        """Samples were lost before the next block."""
        self._received += lost
        self._band = self._make_band()
        behind = self._received / self._sample_rate - self.detector.position_s
        return self.detector.skip(max(0, round(behind * NARROW_RATE)))

    def flush(self) -> list[Echo]:
        """Nothing follows: return the echoes that were still going on."""
        return self.detector.flush()
