"""Turn IQ blocks into encoded waterfall rows."""

from __future__ import annotations

import math
import threading
from collections.abc import Iterator

from radiokit.dsp.spectrum import WaterfallBuilder
from radiokit.server.config import SpectrumSettings
from radiokit.server.protocol import encode_row
from radiokit.server.workers import IqBlock

__all__ = ["RowMaker"]


def _make_builder(block: IqBlock, settings: SpectrumSettings) -> WaterfallBuilder:
    """A builder that emits exactly ``rows_per_s`` and uses every sample.

    A row spans ``S = rate / rows_per_s`` samples, which is rarely a whole number of FFT
    frames, so the frames overlap just enough to fit. If a frame is longer than ``S`` (large
    FFT, low rate) consecutive rows overlap instead, which keeps the speed constant.
    """
    span = block.sample_rate / settings.rows_per_s
    frames = max(1, math.ceil(span / settings.nfft))
    hop = span / frames
    return WaterfallBuilder(
        block.sample_rate,
        settings.nfft,
        frames_per_row=frames,
        overlap=1.0 - hop / settings.nfft,
        center_freq=block.center_freq,
        max_row_times=1,
    )


class RowMaker:
    """Stateful block → row converter.

    Every row is labelled with the center frequency its own samples were acquired at. Rows
    never mix samples from before and after a retune, a restart or a gap.
    """

    def __init__(self, settings: SpectrumSettings) -> None:
        self._lock = threading.Lock()
        self._settings = settings
        self._active: SpectrumSettings | None = None
        self._builder: WaterfallBuilder | None = None
        self._epoch = -1
        self._expected = 0
        self.rows = 0  # also the next sequence number

    @property
    def settings(self) -> SpectrumSettings:
        """Settings in force for the next block."""
        with self._lock:
            return self._settings

    @settings.setter
    def settings(self, value: SpectrumSettings) -> None:
        with self._lock:
            self._settings = value

    def process(self, block: IqBlock) -> Iterator[tuple[int, bytes]]:
        """Yield ``(sequence number, encoded row)`` for each row completed by ``block``."""
        settings = self.settings
        b = self._builder
        if b is None or block.epoch != self._epoch or settings != self._active:
            b = self._builder = _make_builder(block, settings)
            self._active, self._epoch = settings, block.epoch
        elif block.center_freq != b.center_freq:
            b.retune(block.center_freq)
        elif block.sample_index != self._expected:
            b.discard_pending()
        self._expected = block.end_index
        for row in b.add(block.samples):
            seq = self.rows
            self.rows += 1
            yield seq, encode_row(row, seq, b.center_freq, b.sample_rate, block.epoch)
