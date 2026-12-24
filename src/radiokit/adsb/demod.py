"""Find valid 112-bit Mode S messages in IQ at 2 MS/s.

A message starts with an 8 µs preamble, four pulses of 0.5 µs at 0, 1, 3.5 and 4.5 µs. Then come
112 bits of 1 µs, with a pulse in the first half for 1 and in the second half for 0. At 2 MS/s
there is one sample per half bit::

    sample  0 1 2 3 4 5 6 7 8 9 10 ... 15 | 16 17 | 18 19 | ...
    pulse   #   #         #   #           | bit 0 | bit 1 |

Aircraft don't transmit in step with our samples, and pulses that fall between two are spread
over both. The signal is therefore also looked at a quarter, half and three quarters of a sample
later (interpolated). In real signals this nearly doubles the number of messages.

Everything up to the checksum is done on whole arrays. A message is accepted if its 24-bit CRC is
right; errors are never corrected, since that would let noise through as aircraft.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from radiokit.dsp.types import ComplexArray

__all__ = ["FREQ_HZ", "MESSAGE_SAMPLES", "SAMPLE_RATE", "Frame", "MessageFinder", "crc24"]

FREQ_HZ = 1090e6
SAMPLE_RATE = 2e6
MESSAGE_BITS = 112
_PREAMBLE = 16  # samples
MESSAGE_SAMPLES = _PREAMBLE + 2 * MESSAGE_BITS

_GENERATOR = 0x1FFF409
#: Preamble pulses must be this much stronger than the silence around them. Messages without bit
#: errors are at least 9 times stronger than the noise.
_MIN_PREAMBLE = 3.5
#: The same for the pulses of the message. In noise the ratio is about 3.
_MIN_CONTRAST = 4.0

#: How many positions between two samples are looked at, and how: with a sinc of 12 taps. (A window
#: would weaken the highest frequencies, which these short pulses need.)
_PHASES = 4
_HALF = 6
_TAPS = np.sinc(np.arange(1 - _HALF, _HALF + 1) - np.arange(_PHASES)[:, None] / _PHASES)
_TAPS = (_TAPS / _TAPS.sum(axis=1, keepdims=True)).astype(np.float32)
#: Samples worked on at once: what fits in a processor's cache.
_PIECE = 16_384


def _remainders() -> NDArray[np.uint32]:
    """What each bit of a message contributes to the CRC of all 112 bits."""
    out = np.zeros(MESSAGE_BITS, np.uint32)
    r = 1
    for i in range(MESSAGE_BITS - 1, -1, -1):
        out[i] = r
        r <<= 1
        if r & 0x1000000:
            r ^= _GENERATOR
    return out


_REMAINDERS = _remainders()
_BIT_OFFSETS = _PREAMBLE + np.arange(2 * MESSAGE_BITS)


def crc24(message: bytes) -> int:
    """Mode S checksum of some bytes.

    Of the first 11 bytes of a message, it is what the last three must be. Of all 14, it is 0
    if the message is intact.
    """
    r = 0
    for byte in message:
        r ^= byte << 16
        for _ in range(8):
            r <<= 1
            if r & 0x1000000:
                r ^= _GENERATOR
    return r


@dataclass(frozen=True)
class Frame:
    """An intact message. ``signal_db`` is the power of its pulses in dBFS."""

    sample_index: int
    data: bytes
    signal_db: float


class MessageFinder:
    """Finds messages in a stream of blocks of any size. The result doesn't depend on the sizes."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        """Start a new stream."""
        self._next = 0  # stream index of the first sample not received yet
        self._clear()

    def _clear(self) -> None:
        # The interpolator looks back a few samples, so there is silence before the start.
        self._tail: ComplexArray = np.zeros(_HALF - 1, np.complex64)
        self._free = (
            0  # in 1/_PHASES samples; before this, the last message is still being received
        )

    def skip(self, samples: int) -> None:
        """Samples were lost: forget the partial message, but keep counting."""
        self._next += samples
        self._clear()

    def process(self, iq: ComplexArray) -> list[Frame]:
        """Messages completed by this block."""
        out: list[Frame] = []
        for i in range(0, iq.size, _PIECE):
            out += self._process(iq[i : i + _PIECE])
        return out

    def _process(self, iq: ComplexArray) -> list[Frame]:
        x = np.concatenate([self._tail, iq])
        self._next += iq.size
        # Positions at which a whole message, and what the interpolator needs, is available.
        count = x.size - (_HALF - 1) - MESSAGE_SAMPLES - _HALF + 1
        if count <= 0:
            self._tail = x
            return []
        found = self._search(x, count)
        self._tail = x[count:].copy()
        return found

    def flush(self) -> list[Frame]:
        """End of the stream: look at the last samples too."""
        found = self.process(np.zeros(_HALF, np.complex64))
        self._next -= _HALF
        self._clear()
        return found

    def _search(self, x: ComplexArray, count: int) -> list[Frame]:
        first = self._next - x.size + (_HALF - 1)  # stream index of position 0
        size = 2 * (count + MESSAGE_SAMPLES - 1)
        # Real arithmetic only: products of complex numbers are rounded differently depending on
        # where in an array they are, and the result would depend on the block size.
        iq = x.view(np.float32)
        hits: list[tuple[int, bytes, float]] = []
        for phase, taps in enumerate(_TAPS):
            if phase == 0:
                view = iq[2 * (_HALF - 1) :][:size]
            else:
                view = np.zeros(size, np.float32)
                for k, tap in enumerate(taps):
                    view += tap * iq[2 * k :][:size]
            power = view[0::2] ** 2 + view[1::2] ** 2
            for at, data, level in _valid_messages(power, count):
                hits.append((_PHASES * (first + at) + phase, data, level))
        out = []
        for position, data, level in sorted(hits):
            # The same message is usually found at several neighboring positions.
            if position >= self._free:
                self._free = position + _PHASES * MESSAGE_SAMPLES
                index = position // _PHASES
                out.append(Frame(index, data, round(10 * math.log10(level), 1)))
        return out


def _valid_messages(power: NDArray[np.float32], count: int) -> list[tuple[int, bytes, float]]:
    """``(position, message, pulse power)`` for messages starting at the first ``count`` samples."""

    def p(i: int) -> NDArray[np.float32]:
        return power[i : i + count]

    pulses = p(0) + p(2) + p(7) + p(9)
    quiet = p(4) + p(5) + p(11) + p(12) + p(13) + p(14)
    at = np.flatnonzero(pulses * 1.5 > _MIN_PREAMBLE * quiet)
    # The first five bits are the format: 10001 (17) or 10010 (18).
    b = [power[at + _PREAMBLE + 2 * i] > power[at + _PREAMBLE + 2 * i + 1] for i in range(5)]
    at = at[b[0] & ~b[1] & ~b[2] & (b[3] ^ b[4])]
    if at.size == 0:
        return []
    chips = power[at[:, None] + _BIT_OFFSETS]
    first, second = chips[:, 0::2], chips[:, 1::2]
    bits = first > second
    parts: NDArray[np.uint32] = np.where(bits, _REMAINDERS, np.uint32(0))
    intact = np.bitwise_xor.reduce(parts, axis=1, keepdims=True)[:, 0] == 0
    out = []
    for i in np.flatnonzero(intact):
        pulse = float(np.maximum(first[i], second[i]).mean())
        gap = float(np.minimum(first[i], second[i]).mean())
        if pulse > _MIN_CONTRAST * gap:
            out.append((int(at[i]), np.packbits(bits[i]).tobytes(), pulse))
    return out
