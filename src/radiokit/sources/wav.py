"""Read demodulated audio from WAV files, block by block."""

from __future__ import annotations

import wave
from collections.abc import Iterator
from pathlib import Path
from types import TracebackType
from typing import Self

import numpy as np
from numpy.typing import NDArray

from radiokit.dsp.types import FloatArray

__all__ = ["WavReader"]


class WavReader:
    """Integer PCM (8 to 32 bits); several channels are mixed to one.

    Raises:
        ValueError: Not a WAV file, or in a format like floating point.
    """

    def __init__(self, path: str | Path) -> None:
        try:
            self._wav = wave.open(str(path), "rb")  # noqa: SIM115 - closed in close()
        except (wave.Error, EOFError) as exc:
            reason = str(exc) or "it ends too early"
            raise ValueError(f"not a WAV file with integer samples ({reason})") from exc
        self.sample_rate = float(self._wav.getframerate())
        self.channels = self._wav.getnchannels()
        self.frames = self._wav.getnframes()
        self._width = self._wav.getsampwidth()

    @property
    def duration_s(self) -> float:
        """Length in seconds."""
        return self.frames / self.sample_rate

    def blocks(self, limit: int | None = None, size: int = 65_536) -> Iterator[FloatArray]:
        """Yield the audio as floats in -1..1, at most ``limit`` samples."""
        left = self.frames if limit is None else limit
        while left > 0:
            raw = self._wav.readframes(min(size, left))
            frame = self._width * self.channels
            raw = raw[: len(raw) - len(raw) % frame]
            if not raw:
                return
            x = self._to_float(raw).reshape(-1, self.channels).mean(axis=1)
            left -= x.size
            yield x.astype(np.float32)

    def _to_float(self, raw: bytes) -> FloatArray:
        x: NDArray[np.int32]
        if self._width == 1:  # the only unsigned format
            x = np.frombuffer(raw, np.uint8).astype(np.int32) - 128
            return (x / 128).astype(np.float32)
        if self._width == 3:
            b = np.frombuffer(raw, np.uint8).reshape(-1, 3)
            padded = np.zeros((b.shape[0], 4), np.uint8)
            padded[:, 1:] = b
            x = padded.view("<i4").ravel().astype(np.int32)
            return (x / 2.0**31).astype(np.float32)
        x = np.frombuffer(raw, f"<i{self._width}").astype(np.int32)
        return (x / 2.0 ** (8 * self._width - 1)).astype(np.float32)

    def close(self) -> None:
        self._wav.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
