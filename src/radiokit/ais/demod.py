"""Find AIS messages in IQ: two channels of GMSK at 9600 bit/s, received at the same time.

Each channel is shifted to 0 Hz, filtered and brought to 48 kS/s, five samples per bit. An FM
demodulator turns it into the frequency, which is above the carrier for one level and below for the
other. Then:

1. The end of the training sequence and the start flag are always the same, so they are searched
   for by correlation. Where they are found is the timing, to a fraction of a sample, and their
   mean is how far the transmitter (or the dongle) is off its frequency.
2. That part of the signal is shifted by this error, filtered more narrowly and demodulated again.
   The bits are read from it.

Transmissions can begin at any time. Nothing is assumed about the time slots.

At the usual :data:`SAMPLE_RATE` there are 30 samples per bit, and both channels are 25 kHz away
from the dongle's DC spike in the middle, outside the filters.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cache
from typing import Literal

import numpy as np

from radiokit.ais.framing import FLAG, MAX_FRAME_BITS, TRAINING_BITS, nrzi, read_frame
from radiokit.demod.fm import quadrature_demod
from radiokit.dsp.filters import design_lowpass
from radiokit.dsp.mixer import Nco
from radiokit.dsp.resample import Resampler
from radiokit.dsp.types import ComplexArray, Float64Array

__all__ = [
    "BIT_RATE",
    "CHANNELS",
    "FREQ_HZ",
    "MAX_OFFSET_HZ",
    "MIN_SAMPLE_RATE",
    "SAMPLE_RATE",
    "Frame",
    "FrameFinder",
    "gmsk_frequency",
]

Channel = Literal["A", "B"]

BIT_RATE = 9600
#: AIS 1 and AIS 2, called A and B in AIVDM sentences.
CHANNELS: dict[Channel, float] = {"A": 161.975e6, "B": 162.025e6}
#: Half way between the two.
FREQ_HZ = 162e6
#: What to receive them with. The dongle supports it, and it is a multiple of the bit rate.
SAMPLE_RATE = 288e3
MIN_SAMPLE_RATE = 96e3
#: Messages from transmitters this far off their frequency are found.
MAX_OFFSET_HZ = 3e3

_BIT = 5  # samples
_RATE = float(_BIT * BIT_RATE)
#: Modulation index 0.5: a quarter of the bit rate to each side.
_DEVIATION_HZ = BIT_RATE / 4
#: Of the transmitter's Gaussian filter: bandwidth times bit length.
_BT = 0.4

#: Half the width of the filters before demodulating: at first, and when the offset is known.
_WIDE_HZ = 9e3
_NARROW_HZ = 6.5e3
#: Input is worked on in pieces of this length, whatever the blocks are.
_PIECE_S = 0.01

#: Bits of the training sequence that are searched for. (The transmitter's power is still rising at
#: the beginning.)
_SYNC_TRAINING = 16
_SYNC_BITS = _SYNC_TRAINING + len(FLAG)
#: Correlation needed, and how strong the modulation has to be relative to what it should be.
_MIN_CORRELATION = 0.6
_STRENGTH = (0.5, 1.5)
#: Samples before the sync word that are needed to filter.
_BEFORE = 40
#: From the sync word on: the longest frame, the end flag, and some for the filters.
_SPAN = (_SYNC_BITS + MAX_FRAME_BITS + len(FLAG) + 8) * _BIT
#: The same for messages that fit into one time slot. Most do.
_SHORT_SPAN = (_SYNC_BITS + 256) * _BIT
#: Timing errors that are tried, in samples. The best first.
_TIMINGS = (0.0, -0.75, 0.75)


@dataclass(frozen=True)
class Frame:
    """A message whose checksum is right.

    Attributes:
        sample_index: Where its training sequence starts in the input.
        channel: ``A`` (161.975 MHz) or ``B`` (162.025 MHz).
        data: The message, without checksum.
        signal_db: Power in dBFS.
        offset_hz: How far it is from the channel's frequency.
    """

    sample_index: int
    channel: Channel
    data: bytes
    signal_db: float
    offset_hz: float


def gmsk_frequency(levels: Float64Array, per_bit: int) -> Float64Array:
    """Frequency in Hz over time for a sequence of levels, filtered as in a transmitter.

    Before the first and after the last bit there is the bare carrier.
    """
    t = np.arange(-2 * per_bit, 2 * per_bit + 1) / per_bit
    width = math.sqrt(math.log(2)) / (2 * math.pi * _BT)
    h = np.exp(-(t**2) / (2 * width**2))
    steps = np.concatenate([np.zeros(2 * per_bit), np.repeat(levels, per_bit)])
    steps = np.concatenate([steps, np.zeros(2 * per_bit)])
    out: Float64Array = _DEVIATION_HZ * np.convolve(steps, h / h.sum(), mode="same")
    return out[2 * per_bit : -2 * per_bit]


#: Applied to the demodulated frequency. A mean over the whole bit would hear less noise, but also
#: less of the fast changes that zeros become with NRZI, and messages are full of zeros.
_SMOOTH = np.full(3, 1 / 3)


@cache
def _narrow() -> Float64Array:
    return design_lowpass(_NARROW_HZ, _RATE, 3e3, 40)


@cache
def _sync_words() -> list[Float64Array]:
    """The frequency during the sync word, in units of the deviation, with mean 0.

    There are two: the training sequence may end with a 0 or a 1.
    """
    out = []
    for training in ("01", "10"):
        bits = training * (TRAINING_BITS // 2) + FLAG + "00"
        x = gmsk_frequency(nrzi(bits), _BIT) / _DEVIATION_HZ
        x = np.convolve(x, _SMOOTH, mode="same")
        x = x[(TRAINING_BITS - _SYNC_TRAINING) * _BIT :][: _SYNC_BITS * _BIT]
        out.append(x)
    return out


def _frequency(x: ComplexArray) -> Float64Array:
    """In units of the deviation, smoothed."""
    f = quadrature_demod(x, complex(x[0]))[0].astype(np.float64)
    out: Float64Array = np.convolve(f, _SMOOTH, mode="same") * _RATE / (2 * np.pi * _DEVIATION_HZ)
    return out


@dataclass(frozen=True)
class _Sync:
    """A sync word that was found: at which sample, with how much correlation and offset."""

    at: float
    correlation: float
    offset: float


def _find_sync(f: Float64Array, first: int, last: int) -> list[_Sync]:
    """Sync words that start at samples ``first`` up to, not including, ``last``, of ``f``."""
    n = _SYNC_BITS * _BIT
    part = f[first - 1 : last + n]  # one more on each side, to recognize a peak
    sums = np.concatenate([[0.0], np.cumsum(part)])
    squares = np.concatenate([[0.0], np.cumsum(part**2)])
    mean = (sums[n:] - sums[:-n]) / n
    spread = np.sqrt(np.maximum((squares[n:] - squares[:-n]) / n - mean**2, 1e-12))
    found = []
    for word in _sync_words():
        centered = word - word.mean()
        size = float(np.sqrt(np.mean(centered**2)))
        product = np.correlate(part, centered, mode="valid") / (n * size)
        likeness = np.abs(product) / spread
        strength = np.abs(product) / size
        good = (likeness > _MIN_CORRELATION) & (_STRENGTH[0] < strength) & (strength < _STRENGTH[1])
        for i in np.flatnonzero(good[1:-1]) + 1:
            left, here, right = likeness[i - 1 : i + 2]
            if here < left or here <= right:
                continue
            shift = 0.5 * (left - right) / (left - 2 * here + right)
            sign = math.copysign(1.0, product[i])
            offset = float(mean[i] - sign * strength[i] * word.mean())
            found.append(_Sync(first - 1 + int(i) + float(shift), float(here), offset))
    limit = 1.3 * MAX_OFFSET_HZ / _DEVIATION_HZ
    return sorted((s for s in found if abs(s.offset) < limit), key=lambda s: s.at)


def _read(x: ComplexArray, at: float, offset: float) -> tuple[bytes, float, float] | None:
    """Message, its length in samples and the exact offset, for a sync word at sample ``at``."""
    turn = -2j * np.pi * offset * _DEVIATION_HZ / _RATE
    for size in (_SHORT_SPAN + 2 * _BEFORE, x.size):
        part = x[:size]
        part = part * np.exp(turn * np.arange(part.size))
        f = _frequency(np.convolve(part, _narrow(), mode="same").astype(np.complex64))
        grid = np.arange(f.size)
        # With the narrower filter the offset can be measured better.
        head = np.interp(at + np.arange(_SYNC_BITS * _BIT), grid, f)
        rest = min((_offset_of(head, word) for word in _sync_words()), key=lambda r: r[0])[1]
        bits_at = at + (_BIT - 1) / 2 + _BIT * np.arange(_SYNC_BITS - 1, (f.size - at) // _BIT - 1)
        ended = False
        for timing in _TIMINGS:
            high = np.interp(bits_at + timing, grid, f) > rest
            same = high[1:] == high[:-1]
            bits = np.where(same, ord("1"), ord("0")).astype(np.uint8).tobytes().decode()
            data = read_frame(bits)
            if data is not None:
                length = (_SYNC_BITS + bits.index("111111") + 7) * _BIT
                return data, length, offset + rest
            ended = ended or "111111" in bits[:-2]
        if ended:
            break
    return None


def _offset_of(head: Float64Array, word: Float64Array) -> tuple[float, float]:
    """Fit ``strength * word + offset``. Returns the error and the offset."""
    centered = word - word.mean()
    strength = float(np.dot(head, centered) / np.dot(centered, centered))
    offset = float(head.mean() - strength * word.mean())
    return float(np.mean((head - strength * word - offset) ** 2)), offset


class _ChannelReceiver:
    """Finds the messages in one channel."""

    def __init__(self, sample_rate: float, channel: Channel, offset_hz: float) -> None:
        self._channel = channel
        self._nco = Nco(-offset_hz, sample_rate)
        self._resampler = Resampler.for_rates(sample_rate, _RATE, cutoff_hz=_WIDE_HZ)
        self._per_sample = float(1 / self._resampler.ratio)
        self._delay = self._resampler.group_delay_in
        self.start(0)

    def start(self, index: int) -> None:
        """Begin afresh with the input sample ``index``."""
        self._nco.reset()
        self._resampler.reset()
        self._first = index  # input sample of the resampler's first output
        # Silence before the start, so that a message can begin right there.
        self._x: ComplexArray = np.zeros(2 * _BEFORE, np.complex64)
        self._at = -2 * _BEFORE  # which output _x begins with
        self._free = -math.inf  # until then, a message is being received

    def process(self, iq: ComplexArray) -> list[Frame]:
        y = self._resampler.process(self._nco.process(iq))
        x = np.concatenate([self._x, y])
        # Places where a whole message can be seen, with some samples before it.
        first, last = _BEFORE, x.size - _SPAN - _BEFORE
        if last <= first:
            self._x = x
            return []
        out = []
        f = _frequency(x[: last + _SYNC_BITS * _BIT + _BEFORE])
        for sync in _find_sync(f, first, last):
            if self._at + sync.at < self._free:
                continue
            i = max(0, int(sync.at) - _BEFORE)
            found = _read(x[i : i + _SPAN + 2 * _BEFORE], sync.at - i, sync.offset)
            if found is None:
                continue
            data, length, offset = found
            self._free = self._at + sync.at + length
            begin = round(sync.at)
            power = float(np.mean(np.abs(x[begin : begin + int(length)]) ** 2))
            training = (TRAINING_BITS - _SYNC_TRAINING) * _BIT
            where = (self._at + sync.at - training) * self._per_sample - self._delay
            out.append(
                Frame(
                    max(0, self._first + round(where)),
                    self._channel,
                    data,
                    round(10 * math.log10(max(power, 1e-20)), 1),
                    round(offset * _DEVIATION_HZ),
                )
            )
        keep = last - _BEFORE
        self._x = x[keep:].copy()
        self._at += keep
        return out


class FrameFinder:
    """Finds messages on both channels in a stream of blocks of any size.

    The result doesn't depend on the sizes. A message is reported once the longest possible one
    starting at the same time would have ended, about 0.15 s after its start.

    Args:
        sample_rate: Of the IQ. :data:`SAMPLE_RATE` is best.
        center_freq: What the radio is tuned to.
    """

    def __init__(self, sample_rate: float, center_freq: float = FREQ_HZ) -> None:
        edge = sample_rate / 2 - _WIDE_HZ
        if any(abs(f - center_freq) > edge for f in CHANNELS.values()):
            raise ValueError(
                f"161.975 and 162.025 MHz aren't both within {sample_rate / 1e3:g} kHz "
                f"around {center_freq / 1e6:g} MHz"
            )
        self._piece = max(1, round(sample_rate * _PIECE_S))
        self._tail_size = math.ceil(sample_rate * (_SPAN + 4 * _BEFORE) / _RATE + 2 * self._piece)
        self._channels = [
            _ChannelReceiver(sample_rate, name, f - center_freq) for name, f in CHANNELS.items()
        ]
        self.reset()

    def reset(self) -> None:
        """Start a new stream."""
        self._start(0)

    def _start(self, index: int) -> None:
        self._index = index  # of the next sample
        self._ready: list[Frame] = []  # to be reported with the next block
        self._waiting: ComplexArray = np.zeros(0, np.complex64)
        for c in self._channels:
            c.start(index)

    def process(self, iq: ComplexArray) -> list[Frame]:
        """Messages that became complete with this block."""
        self._index += iq.size
        x = np.concatenate([self._waiting, iq]) if self._waiting.size else iq
        whole = x.size - x.size % self._piece
        out, self._ready = self._ready, []
        for i in range(0, whole, self._piece):
            piece = x[i : i + self._piece]
            frames = [frame for c in self._channels for frame in c.process(piece)]
            out += sorted(frames, key=lambda frame: frame.sample_index)
        self._waiting = x[whole:].copy()
        return out

    def flush(self) -> list[Frame]:
        """The stream ends here: look at the last samples, too."""
        index = self._index
        out = self.process(np.zeros(self._tail_size, np.complex64))
        self._start(index)
        return out

    def skip(self, samples: int) -> None:
        """Samples are missing. Nothing is joined across the gap.

        Whole messages from before it are reported with the next block.
        """
        ready = self.flush()
        self._start(self._index + samples)
        self._ready = ready
