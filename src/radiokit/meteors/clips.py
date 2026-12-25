"""The sound of echoes: to hear one again, and to save short clips.

A clip begins a second before its echo and ends a second after it. Files are named only by time and
frequency. Nothing is ever deleted: at the limit, saving stops.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import shutil
import wave
from collections import deque
from pathlib import Path

import numpy as np

from radiokit.demod.fm import QuadratureDemod
from radiokit.dsp.filters import design_bandpass_complex, fir_filter
from radiokit.dsp.mixer import Nco
from radiokit.dsp.resample import Decimator
from radiokit.dsp.types import ComplexArray, FloatArray
from radiokit.meteors.channel import NARROW_RATE
from radiokit.meteors.detector import MAX_ECHO_S
from radiokit.meteors.transmitters import TransmitterKind

__all__ = ["CLIP_RATE", "LONGEST_S", "TONE_HZ", "ClipFolder", "ClipsFullError", "Tape", "as_wav"]

#: An echo exactly on the transmitter's frequency is heard as this tone.
TONE_HZ = 1000.0
#: Samples per second of the sound.
CLIP_RATE = 16_000
#: Before and after an echo.
_AROUND_S = 1.0
#: Of longer echoes, only the beginning is kept.
LONGEST_S = 20.0
#: What is heard on both sides of a carrier. Below it, less than the tone, or it would be folded.
_HEARD_HZ = (-950.0, 2950.0)
_BROADCAST_RATE = 128e3
#: Disk space that clips leave free.
MIN_FREE_BYTES = 500_000_000


class Tape:
    """The latest sound, long enough to cut out an echo that has just ended."""

    def __init__(self, kind: TransmitterKind) -> None:
        self._kind = kind
        self._pieces: deque[tuple[float, FloatArray]] = deque()  # when each begins, and its sound
        self._taps = design_bandpass_complex(*_HEARD_HZ, NARROW_RATE, 300.0)
        self._history: ComplexArray | None = None
        self._mixer = Nco(TONE_HZ, NARROW_RATE)
        self._demodulator = QuadratureDemod(_BROADCAST_RATE, 75e3)
        self._decimator = Decimator(
            round(_BROADCAST_RATE / CLIP_RATE), cutoff_hz=6e3, rate_in=_BROADCAST_RATE
        )

    def add(self, narrow: ComplexArray, begin_s: float) -> None:
        """Append the band that is analyzed, which begins at this second of the stream."""
        if self._kind == "fm":
            sound = self._decimator.process(self._demodulator.process(narrow))
        else:
            passed, self._history = fir_filter(narrow, self._taps, self._history)
            sound = self._mixer.process(passed).real
        self._pieces.append((begin_s, np.asarray(sound, dtype=np.float32)))
        while self._pieces[0][0] < begin_s - MAX_ECHO_S - 5:
            self._pieces.popleft()

    def cut(self, begin_s: float, end_s: float) -> FloatArray:
        """The sound of an echo between these seconds, silent where samples were lost.

        As loud as possible: what was received is far too quiet to be heard.
        """
        begin = begin_s - _AROUND_S
        length = min(end_s + _AROUND_S - begin, LONGEST_S)
        out = np.zeros(round(length * CLIP_RATE), dtype=np.float32)
        used = 0
        for at, sound in self._pieces:
            first = round((at - begin) * CLIP_RATE)
            a, b = max(first, 0), min(first + sound.size, out.size)
            if a < b:
                out[a:b] = sound[a - first : b - first]
                used = b
        out = out[:used]
        loudest = float(np.max(np.abs(out), initial=0.0))
        return out * np.float32(0.8 / loudest) if loudest > 0 else out


def as_wav(sound: FloatArray) -> bytes:
    """A WAV file with 16 bits per sample."""
    file = io.BytesIO()
    with wave.open(file, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(CLIP_RATE)
        w.writeframes((np.clip(sound, -1.0, 1.0) * 32767.0).astype("<i2").tobytes())
    return file.getvalue()


class ClipsFullError(Exception):
    """No more clips are saved, and why."""


class ClipFolder:
    """Saved clips. Only made when there is something to save.

    Args:
        folder: Where they go.
        min_free_bytes: Disk space that they leave free.
    """

    def __init__(self, folder: Path, min_free_bytes: int = MIN_FREE_BYTES) -> None:
        self.folder = folder
        self._min_free = min_free_bytes
        self._sizes: dict[str, int] = {}
        self.look()

    def look(self) -> None:
        """See what is there now: the user may have deleted some."""
        sizes = {}
        for path in self.folder.glob("*.wav"):
            with contextlib.suppress(OSError):  # just deleted
                sizes[path.name] = path.stat().st_size
        self._sizes = sizes

    @property
    def count(self) -> int:
        return len(self._sizes)

    @property
    def used_bytes(self) -> int:
        return sum(self._sizes.values())

    @staticmethod
    def name(time: float, freq: float) -> str:
        """The name of a clip: only when it began, in UTC, and the transmitter's frequency."""
        when = dt.datetime.fromtimestamp(round(time, 2), dt.UTC)
        stamp = f"{when:%Y-%m-%dT%H-%M-%S}.{when.microsecond // 10_000:02d}Z"
        return f"{stamp}_{freq / 1e6:.3f}MHz.wav"

    def path(self, time: float, freq: float) -> Path | None:
        """The file of an echo, if it was saved."""
        name = self.name(time, freq)
        return self.folder / name if name in self._sizes else None

    def save(self, time: float, freq: float, wav: bytes, limit_bytes: int) -> None:
        """Write a clip.

        Raises:
            ClipsFullError: Not, because it would go beyond the limit, or fill the disk.
            OSError: It could not be written.
        """
        # Room for the longest, so that it doesn't depend on the length of this one.
        most = limit_bytes - round(2 * LONGEST_S * CLIP_RATE)
        if self.used_bytes > most:
            self.look()
        if self.used_bytes > most:
            raise ClipsFullError(f"the limit of {limit_bytes / 1e6:.0f} MB is reached")
        self.folder.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(self.folder).free - len(wav) < self._min_free:
            raise ClipsFullError("the disk is almost full")
        path = self.folder / self.name(time, freq)
        try:
            with path.open("xb") as file:
                file.write(wav)
        except FileExistsError:
            return
        except OSError:
            path.unlink(missing_ok=True)  # only the beginning of what was just written
            raise
        self._sizes = self._sizes | {path.name: len(wav)}  # (others may be reading it)
