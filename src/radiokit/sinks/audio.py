"""Play demodulated audio on the sound card via ``sounddevice`` (PortAudio).

``sounddevice`` is imported lazily: the rest of radiokit works without PortAudio installed.
On Debian/Ubuntu install it with ``sudo apt install libportaudio2``.

**Clock drift.** The dongle's sample clock and the sound card's clock are independent, so
over long sessions one runs slightly faster than the other. The blocking write used here lets
the sound card set the pace. If the radio runs faster, the source's queue fills slowly and
eventually reports dropped blocks. This is acceptable for listening; a production receiver
would add an adaptive resampler.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from radiokit.dsp.types import FloatArray
from radiokit.sinks.base import Sink

__all__ = ["AudioSink", "AudioUnavailableError", "load_sounddevice"]


class AudioUnavailableError(RuntimeError):
    """Raised when audio output is requested but PortAudio/sounddevice cannot be loaded."""


def load_sounddevice() -> Any:
    """Import ``sounddevice`` or raise :class:`AudioUnavailableError` with an install hint."""
    try:
        import sounddevice
    except (ImportError, OSError) as exc:
        raise AudioUnavailableError(
            "audio output needs PortAudio: `sudo apt install libportaudio2` "
            f"(or write a .wav with -o instead). Details: {exc}"
        ) from exc
    return sounddevice


class AudioSink(Sink[FloatArray]):
    """Blocking audio output.

    Args:
        sample_rate: Audio sample rate (Hz).
        channels: 1 (mono) or 2.
        device: PortAudio device name/index (``None`` = system default).
        latency: PortAudio latency hint; ``"high"`` is robust against hiccups.
        volume: Linear gain applied before clipping to ``[-1, 1]``.
    """

    def __init__(
        self,
        sample_rate: int = 48_000,
        channels: int = 1,
        device: str | int | None = None,
        latency: str | float = "high",
        volume: float = 1.0,
    ) -> None:
        super().__init__()
        self.sample_rate = int(sample_rate)
        self.channels = channels
        self.device = device
        self.latency = latency
        self.volume = volume
        self.underflows = 0
        self._stream: Any = None

    def open(self) -> None:
        if self._stream is not None:
            return
        sd = load_sounddevice()
        self._stream = sd.OutputStream(
            samplerate=self.sample_rate,
            channels=self.channels,
            dtype="float32",
            device=self.device,
            latency=self.latency,
        )
        self._stream.start()
        super().open()

    def write(self, block: FloatArray) -> None:
        if self._stream is None:
            self.open()
        a = np.clip(np.asarray(block, dtype=np.float32) * self.volume, -1.0, 1.0)
        if a.ndim == 1:
            a = a.reshape(-1, 1) if self.channels == 1 else np.repeat(a[:, None], self.channels, 1)
        if self._stream.write(np.ascontiguousarray(a)):
            self.underflows += 1

    def close(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
            finally:
                self._stream.close()
                self._stream = None
        super().close()
