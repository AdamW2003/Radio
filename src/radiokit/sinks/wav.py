"""Streaming WAV writer for demodulated audio (16-bit PCM)."""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

import numpy as np

from radiokit.dsp.types import FloatArray
from radiokit.sinks.base import Sink

__all__ = ["WavSink"]


class WavSink(Sink[FloatArray]):
    """Write float audio in ``[-1, 1]`` to a 16-bit PCM ``.wav`` file, block by block.

    Samples outside ``[-1, 1]`` are clipped. Uses the stdlib :mod:`wave` module, so the
    header is fixed up on :meth:`close`.

    Args:
        path: Output ``.wav`` path.
        sample_rate: Audio sample rate (Hz), e.g. 48000.
        channels: Number of interleaved channels.
    """

    def __init__(self, path: str | Path, sample_rate: int, channels: int = 1) -> None:
        super().__init__()
        self.path = Path(path)
        self.sample_rate = int(sample_rate)
        self.channels = channels
        self.frames_written = 0
        self.clipped = 0
        self._wav: Any = None

    def open(self) -> None:
        if self._wav is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        w = wave.open(str(self.path), "wb")  # noqa: SIM115 - closed in close()
        w.setnchannels(self.channels)
        w.setsampwidth(2)
        w.setframerate(self.sample_rate)
        self._wav = w
        super().open()

    def write(self, block: FloatArray) -> None:
        if self._wav is None:
            self.open()
        a = np.asarray(block, dtype=np.float32)
        self.clipped += int(np.count_nonzero(np.abs(a) > 1.0))
        pcm = (np.clip(a, -1.0, 1.0) * 32767.0).astype("<i2")
        self._wav.writeframes(pcm.tobytes())
        self.frames_written += a.shape[0] // (1 if a.ndim > 1 else self.channels)

    def close(self) -> None:
        if self._wav is not None:
            self._wav.close()
            self._wav = None
        super().close()
