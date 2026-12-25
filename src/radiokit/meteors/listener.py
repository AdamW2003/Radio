"""Listen to one transmitter: from the radio's samples to echoes."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import replace

from radiokit.dsp.types import ComplexArray
from radiokit.meteors.broadcast import CHANNEL_HZ, BroadcastDetector
from radiokit.meteors.channel import NarrowBand
from radiokit.meteors.detector import Detector, EchoDetector
from radiokit.meteors.echo import Echo
from radiokit.meteors.transmitters import TransmitterKind

__all__ = ["OVERLOAD", "Listener"]

#: More samples than this at full scale mean that the receiver is overloaded.
OVERLOAD = 1e-3


class Listener:
    """Finds echoes of one transmitter in blocks of samples.

    Args:
        sample_rate: Of the blocks.
        offset_hz: Where the transmitter's frequency is in them, relative to their center.
        kind: What the transmitter sends.
        on_narrow: Gets the band around it that is analyzed, for example to save it.

    Raises:
        ValueError: If that sample rate can't be used, or the frequency is outside the band.
    """

    def __init__(
        self,
        sample_rate: float,
        offset_hz: float,
        kind: TransmitterKind = "carrier",
        on_narrow: Callable[[ComplexArray], None] | None = None,
    ) -> None:
        self.detector: Detector = BroadcastDetector() if kind == "fm" else EchoDetector()
        rate = self.detector.rate
        self._make_band: Callable[[], NarrowBand] = lambda: (
            NarrowBand(sample_rate, offset_hz, rate, CHANNEL_HZ)
            if kind == "fm"
            else NarrowBand(sample_rate, offset_hz)
        )
        self._band = self._make_band()
        self._sample_rate = sample_rate
        self._on_narrow = on_narrow
        self._received = 0  # samples, including lost ones
        self._overloads: deque[float] = deque(maxlen=1000)  # when, for the latest blocks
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
        if self.clipped > OVERLOAD:
            self._overloads.append(self.received_s)
        if self._on_narrow is not None:
            self._on_narrow(narrow)
        return self._complete(self.detector.process(narrow))

    def skip(self, lost: int) -> list[Echo]:
        """Samples were lost before the next block."""
        self._received += lost
        self._band = self._make_band()
        behind = self._received / self._sample_rate - self.detector.position_s
        return self._complete(self.detector.skip(max(0, round(behind * self.detector.rate))))

    def flush(self) -> list[Echo]:
        """Nothing follows: return the echoes that were still going on."""
        return self._complete(self.detector.flush())

    def _complete(self, echoes: list[Echo]) -> list[Echo]:
        if not self._overloads:
            return echoes
        return [
            replace(e, overloaded=any(e.start_s <= at <= e.end_s + 0.1 for at in self._overloads))
            for e in echoes
        ]
