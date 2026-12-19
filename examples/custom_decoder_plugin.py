#!/usr/bin/env python3
"""A minimal custom decoder, registered at runtime (see docs/extending.md).

It reports bursts: stretches where the signal power rises well above the noise floor. It's
a template showing the plugin contract: stateful across blocks, emits Detection objects,
flushes at the end.

    uv run python examples/custom_decoder_plugin.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from radiokit.decoders import Decoder, Detection, create_decoder, register_decoder
from radiokit.dsp.types import ComplexArray
from radiokit.pipeline import DecoderSink, run_pipeline
from radiokit.sources import FileSource

SAMPLE = Path(__file__).resolve().parents[1] / "data/samples/ism433_ook_synthetic.sigmf-meta"


@register_decoder
class BurstDecoder(Decoder):
    """Reports bursts of energy (power > floor + threshold for at least ``min_ms``)."""

    name = "burst"
    description = "Energy-burst detector (template for new decoders)"
    default_preset = "ism_433"

    def __init__(self, sample_rate: float, threshold_db: float = 12.0, min_ms: float = 1.0,
                 hold_ms: float = 5.0) -> None:  # fmt: skip
        super().__init__(sample_rate)
        self.threshold = 10 ** (threshold_db / 10)
        self.min_len = int(min_ms * 1e-3 * sample_rate)
        self.hold = int(hold_ms * 1e-3 * sample_rate)  # gaps shorter than this don't end a burst
        self.reset()

    def reset(self) -> None:
        self._n = 0  # global sample index of the next block
        self._floor: float | None = None
        self._start: int | None = None  # start of the burst in progress
        self._last_on = 0

    def process(self, iq: ComplexArray) -> list[Detection]:
        p = np.abs(iq) ** 2
        if self._floor is None:
            self._floor = float(np.median(p))
        on = np.flatnonzero(p > self._floor * self.threshold) + self._n
        out: list[Detection] = []
        for i in on:  # (vectorize this for production use)
            if self._start is not None and i - self._last_on > self.hold:
                out += self._close()
            if self._start is None:
                self._start = int(i)
            self._last_on = int(i)
        self._n += iq.size
        if self._start is not None and self._n - self._last_on > self.hold:
            out += self._close()
        return out

    def flush(self) -> list[Detection]:
        return self._close()

    def _close(self) -> list[Detection]:
        if self._start is None:
            return []
        start, length = self._start, self._last_on - self._start + 1
        self._start = None
        if length < self.min_len:
            return []
        ms = 1e3 * length / self.sample_rate
        return [Detection(self.name, start, start / self.sample_rate, f"burst of {ms:.1f} ms",
                          {"duration_ms": round(ms, 2)})]  # fmt: skip


def main() -> None:
    src = FileSource(SAMPLE)
    sink = DecoderSink(create_decoder("burst", src.sample_rate),
                       lambda d: print(f"{d.time_s:7.4f}s  {d.summary}"))  # fmt: skip
    run_pipeline(src, [sink])


if __name__ == "__main__":
    main()
