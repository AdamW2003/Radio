"""Find packets in IQ or audio: 1200 bit/s, sent as two tones (AFSK) over FM.

Bell 202: 1200 Hz for one level and 2200 Hz for the other, coded like AIS (:mod:`radiokit.hdlc`).

1. The band around the expected frequency is brought to 48 kS/s, 40 samples per bit. Where the
   signal is in it isn't known well: a low satellite is shifted by up to 25 millionths of the
   frequency, 11 kHz at 437 MHz, and a dongle can be off, too. So several receivers next to each
   other listen at the same time, each to its own part, instead of one to a wide band with all of
   its noise. This needs no orbit and no location, so it works for any recording.
2. An FM demodulator turns the signal into audio. Its mean is how far the signal is off.
3. How strong each tone is over the length of a bit is compared. One tone often arrives weaker,
   depending on how the transmitter and the filters treat high notes, so this is done with several
   weights, and each result is read.
4. The moments of change keep a clock in step, and the bits are read between them.

What is received by several receivers or with several weights is reported once.
"""

from __future__ import annotations

import bisect
import math
import re
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise

import numpy as np

from radiokit.demod.fm import QuadratureDemod
from radiokit.dsp.filters import FirFilter, design_lowpass
from radiokit.dsp.mixer import Nco
from radiokit.dsp.resample import Resampler
from radiokit.dsp.types import AnyArray, ComplexArray, Float64Array
from radiokit.hdlc import FLAG, longest_frame, read_frame
from radiokit.packet.ax25 import MAX_BYTES, MIN_BYTES

__all__ = [
    "BIT_RATE",
    "CHANNEL_HZ",
    "MARK_HZ",
    "MIN_AUDIO_RATE",
    "MIN_SAMPLE_RATE",
    "SPACE_HZ",
    "Frame",
    "FrameFinder",
]

BIT_RATE = 1200
MARK_HZ, SPACE_HZ = 1200.0, 2200.0
#: Half the width of what one receiver listens to: 3 kHz deviation, 2.2 kHz tones, and some more
#: because the signal can be half a step off.
CHANNEL_HZ = 7e3
MIN_SAMPLE_RATE = 24e3
MIN_AUDIO_RATE = 8e3

_RATE = 48_000
_BIT = _RATE // BIT_RATE  # samples
#: Distance of the receivers from each other.
_SPACING_HZ = 3e3
_DEVIATION_HZ = 3e3
#: Input is worked on in pieces of this length, whatever the blocks are.
_STEP = _RATE // 20
#: How much the higher tone is worth in comparison.
_WEIGHTS = (0.5, 1.0, 2.0)
#: Part of the clock's error that is corrected at each change.
_PULL = 0.25
_LONGEST = longest_frame(8 * MAX_BYTES)
#: Steps for which strength and offset are remembered: the longest frame.
_HISTORY = math.ceil((_LONGEST + 64) * _BIT / _STEP) + 2
#: Two frames with the same contents can't begin closer than this, in samples.
_SAME = _RATE // 10
_FLAGS = re.compile(f"(?={FLAG})")


@dataclass(frozen=True)
class Frame:
    """A frame whose checksum is right.

    Attributes:
        sample_index: Where the flag before it starts in the input. (Others come before that one.)
        data: The frame, without checksum.
        signal_db: Power in dBFS, or ``None`` if it was found in audio.
        offset_hz: How far the signal is from the expected frequency, likewise.
    """

    sample_index: int
    data: bytes
    signal_db: float | None = None
    offset_hz: float | None = None


def _tone_filter(tone_hz: float) -> AnyArray:
    """Compares the last bit's length with a tone, after removing slow changes and the mean."""
    tone = np.exp(2j * np.pi * tone_hz * np.arange(_BIT) / _RATE) / _BIT
    # The mean over 4 bits is 0 for both tones, or nearly.
    size = 4 * _BIT
    without_mean = -np.full(size + 1, 1 / (size + 1))
    without_mean[size // 2] += 1
    return np.convolve(tone, without_mean)


_FILTERS = (_tone_filter(MARK_HZ), _tone_filter(SPACE_HZ))
#: From the middle of a bit to when its tone is measured, in samples.
_TONE_DELAY = (_FILTERS[0].size - 1) / 2


class _Reader:
    """Reads bits and frames from a signal that is positive for one tone, negative for the other."""

    def __init__(self) -> None:
        self._last = 0.0  # the signal's newest sample
        self._next = _BIT / 2  # when to read the next bit
        self._level = self._read = False  # of the signal now, and when the last bit was read
        self._bits = ""

    def process(self, x: Float64Array, begin: int) -> Iterator[tuple[float, float, bytes]]:
        """Frames that end in these samples, with the times at which they started and ended."""
        y = np.concatenate([[self._last], x])
        self._last = float(y[-1])
        high = y > 0
        before = np.flatnonzero(high[1:] != high[:-1])
        # Between two samples, on a straight line.
        times = begin - 1 + before + y[before] / (y[before] - y[before + 1])
        parts = [self._bits]
        count = len(self._bits)
        clock = []  # how many bits there were at some moments, and when the next one was due
        for time in times.tolist():
            parts.append(self._until(time))
            count += len(parts[-1])
            clock.append((count, self._next))
            self._level = not self._level
            # Changes should come half way between two readings.
            self._next += _PULL * (time - self._next + _BIT / 2)
        parts.append(self._until(begin + x.size - 1))
        self._bits = "".join(parts)
        clock.append((len(self._bits), self._next))
        for first, last, data in self._frames():
            # (The clock can have slipped since, in the noise after the frame.)
            bits, due = clock[bisect.bisect_left(clock, (last, -math.inf))]
            end = due - (bits - last + 0.5) * _BIT
            yield end - (last - first) * _BIT, end, data

    def _until(self, time: float) -> str:
        """The bits up to a time, during which the signal hasn't changed."""
        if self._next > time:
            return ""
        count = math.floor((time - self._next) / _BIT) + 1
        first = "1" if self._level == self._read else "0"
        self._read = self._level
        self._next += count * _BIT
        return first + "1" * (count - 1)

    def _frames(self) -> Iterator[tuple[int, int, bytes]]:
        """Frames, with the numbers of their first bit and of the one after the last."""
        bits = self._bits
        flags = [m.start() for m in _FLAGS.finditer(bits)]
        for begin, end in pairwise(flags):
            if end - begin > 8 * MIN_BYTES:
                data = read_frame(bits[begin + 8 : end + 8], 8 * MIN_BYTES, 8 * MAX_BYTES)
                if data is not None:
                    yield begin, end + 8, data
        keep = flags[-1] if flags and len(bits) - flags[-1] < _LONGEST + 16 else len(bits) - 7
        self._bits = bits[max(0, keep) :]


@dataclass(frozen=True)
class _Found:
    """A frame, and when it started and ended, in samples at the internal rate."""

    start: float
    end: float
    data: bytes
    signal_db: float | None = None
    offset_hz: float | None = None
    #: How far it is from the middle of what this receiver listens to.
    error_hz: float = 0.0

    def is_same(self, other: _Found) -> bool:
        return self.data == other.data and abs(self.start - other.start) < _SAME


class _AudioReceiver:
    """Finds frames in audio."""

    def __init__(self) -> None:
        self._tones = [FirFilter(taps) for taps in _FILTERS]
        self._readers = [_Reader() for _ in _WEIGHTS]
        self._at = 0

    def process(self, audio: AnyArray) -> Iterator[_Found]:
        """The next step."""
        mark, space = (np.abs(tone.process(audio)).astype(np.float64) for tone in self._tones)
        begin, self._at = self._at, self._at + audio.size
        for weight, reader in zip(_WEIGHTS, self._readers, strict=True):
            for start, end, data in reader.process(mark - weight * space, begin):
                yield _Found(start - _TONE_DELAY, end - _TONE_DELAY, data)


class _FmReceiver:
    """Finds frames in one part of the band."""

    def __init__(self, offset_hz: float) -> None:
        self.offset_hz = offset_hz
        self._nco = Nco(-offset_hz, _RATE)
        self._filter = FirFilter(design_lowpass(CHANNEL_HZ, _RATE, 3e3, 50))
        self._fm = QuadratureDemod(_RATE, _DEVIATION_HZ)
        self._audio = _AudioReceiver()
        self._at = 0
        #: Time, power and mean frequency of the latest steps.
        self._past: deque[tuple[int, float, float]] = deque(maxlen=_HISTORY)

    def process(self, x: ComplexArray) -> Iterator[_Found]:
        """The next step."""
        y = self._filter.process(self._nco.process(x))
        audio = self._fm.process(y)
        power, frequency = float(np.mean(np.abs(y) ** 2)), float(audio.mean()) * _DEVIATION_HZ
        self._past.append((self._at, power, frequency))
        self._at += x.size
        delay = self._filter.group_delay
        for f in self._audio.process(audio):
            during = [s for s in self._past if f.start <= s[0] and s[0] + x.size <= f.end]
            _, power, frequency = np.mean(during or [self._past[-1]], axis=0)
            yield _Found(
                f.start - delay,
                f.end - delay,
                f.data,
                round(10 * math.log10(max(power, 1e-20)), 1),
                round(self.offset_hz + frequency),
                abs(frequency),
            )


class FrameFinder:
    """Finds frames in a stream of blocks of any size. The result doesn't depend on the sizes.

    Args:
        sample_rate: Of the IQ.
        offset_hz: Where the signal is expected, relative to the center of the IQ.
        search_hz: How far from there it can be.
    """

    def __init__(self, sample_rate: float, offset_hz: float = 0.0, search_hz: float = 0.0) -> None:
        reach = search_hz + CHANNEL_HZ
        if abs(offset_hz) + reach > sample_rate / 2:
            raise ValueError(
                f"{offset_hz / 1e3:g} kHz from the center and {reach / 1e3:g} kHz around it "
                f"aren't within {sample_rate / 1e3:g} kHz"
            )
        if reach > 0.45 * _RATE:
            raise ValueError(f"the search can't go farther than {0.45 * _RATE - CHANNEL_HZ:g} Hz")
        steps = math.ceil(search_hz / _SPACING_HZ)
        #: The middle first: that is where the signal should be.
        self._offsets = [0.0] + [
            sign * i * search_hz / steps for i in range(1, steps + 1) for sign in (1, -1)
        ]
        self._setup(sample_rate, Nco(-offset_hz, sample_rate), min(reach, 0.45 * sample_rate))

    @classmethod
    def for_audio(cls, sample_rate: float) -> FrameFinder:
        """For audio that has already been demodulated."""
        self = cls.__new__(cls)
        self._offsets = []
        self._setup(sample_rate, None, min(5e3, 0.45 * sample_rate))
        return self

    def _setup(self, sample_rate: float, nco: Nco | None, cutoff_hz: float) -> None:
        self._nco = nco
        self._resampler = Resampler.for_rates(sample_rate, _RATE, cutoff_hz=cutoff_hz)
        self._per_sample = float(1 / self._resampler.ratio)
        self.reset()

    def reset(self) -> None:
        """Start a new stream."""
        self._start(0)

    def _start(self, index: int) -> None:
        self._index = index  # of the next sample
        self._first = index
        if self._nco is not None:
            self._nco.reset()
        self._resampler.reset()
        self._waiting: AnyArray | None = None  # at the internal rate, less than a step
        self._receivers: list[_FmReceiver | _AudioReceiver] = [
            _FmReceiver(offset) for offset in self._offsets
        ] or [_AudioReceiver()]
        self._held: list[_Found] = []  # until it is certain that nobody else finds them
        self._reported: list[_Found] = []
        self._ready: list[Frame] = []  # to be reported with the next block

    def process(self, x: AnyArray) -> list[Frame]:
        """Frames that became complete with this block."""
        self._index += x.size
        y = self._resampler.process(x if self._nco is None else self._nco.process(x))
        if self._waiting is not None:
            y = np.concatenate([self._waiting, y])
        whole = y.size - y.size % _STEP
        out, self._ready = self._ready, []
        for i in range(0, whole, _STEP):
            out += self._step(y[i : i + _STEP])
        self._waiting = y[whole:].copy()
        return out

    def _step(self, x: AnyArray) -> list[Frame]:
        held, self._held = self._held, []
        for f in (f for receiver in self._receivers for f in receiver.process(x)):
            if any(f.is_same(r) for r in self._reported):
                continue
            # Of several that find it, take the receiver that it fits best.
            for found in (held, self._held):
                i = next((i for i, other in enumerate(found) if f.is_same(other)), None)
                if i is not None:
                    found[i] = min(found[i], f, key=lambda f: f.error_hz)
                    break
            else:
                self._held.append(f)
        held.sort(key=lambda f: f.start)
        self._reported = [*self._reported, *held][-20:]
        return [self._frame(f) for f in held]

    def _frame(self, f: _Found) -> Frame:
        where = f.start * self._per_sample - self._resampler.group_delay_in
        return Frame(self._first + max(0, round(where)), f.data, f.signal_db, f.offset_hz)

    def flush(self) -> list[Frame]:
        """The stream ends here: look at the last samples, too."""
        index = self._index
        tail = math.ceil(4 * _STEP * self._per_sample + 2 * self._resampler.group_delay_in)
        out = self.process(np.zeros(tail, np.complex64 if self._offsets else np.float32))
        self._start(index)
        return out

    def skip(self, samples: int) -> None:
        """Samples are missing. Nothing is joined across the gap.

        Whole frames from before it are reported with the next block.
        """
        ready = self.flush()
        self._start(self._index + samples)
        self._ready = ready
