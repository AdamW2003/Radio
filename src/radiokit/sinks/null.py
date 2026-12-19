"""A sink that discards data (useful for benchmarks and testing sample-drop behaviour)."""

from __future__ import annotations

from typing import Any

from radiokit.sinks.base import Sink

__all__ = ["NullSink"]


class NullSink(Sink[Any]):
    """Counts and discards blocks."""

    def __init__(self) -> None:
        super().__init__()
        self.samples = 0
        self.blocks = 0
        self.dropped: list[tuple[int, int]] = []

    def write(self, block: Any) -> None:
        self.samples += len(block)
        self.blocks += 1

    def on_dropped(self, sample_index: int, dropped_samples: int) -> None:
        self.dropped.append((sample_index, dropped_samples))
