"""Make RDS and the multiplex of an FM station, for the simulated radio and tests.

radiokit never transmits.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence
from functools import lru_cache

import numpy as np

from radiokit.dsp.types import Float64Array
from radiokit.rds.demod import BIT_RATE, symbol
from radiokit.rds.framing import GROUP_BITS, OFFSETS, checkword
from radiokit.rds.text import encode

__all__ = [
    "GROUPS_PER_S",
    "Data",
    "Waveform",
    "clock_group",
    "group_bits",
    "name_groups",
    "programme",
    "text_groups",
]

GROUPS_PER_S = BIT_RATE / GROUP_BITS
#: The 16 bits of each of the four blocks.
Data = tuple[int, int, int, int]


def group_bits(data: Data) -> str:
    """104 bits, with checkwords. Whether it is of version B is told from its contents."""
    offsets = ("A", "B", "C'" if data[1] >> 11 & 1 else "C", "D")
    return "".join(
        f"{word:016b}{checkword(word) ^ OFFSETS[offset]:010b}"
        for word, offset in zip(data, offsets, strict=True)
    )


def _second(kind: int, version_b: bool, traffic: bool, programme_type: int, rest: int) -> int:
    return kind << 12 | version_b << 11 | traffic << 10 | programme_type << 5 | rest


def _pairs(codes: bytes) -> list[int]:
    return [int.from_bytes(codes[i : i + 2], "big") for i in range(0, len(codes), 2)]


def name_groups(
    pi: int,
    name: str,
    *,
    programme_type: int = 0,
    traffic_programme: bool = False,
    announcement: bool = False,
    music: bool = True,
    version_b: bool = False,
) -> list[Data]:
    """Four groups of type 0 with a name of up to 8 characters."""
    # In place of alternative frequencies: "there are none", and a filler.
    third = pi if version_b else 0xE0CD
    flags = announcement << 4 | music << 3
    return [
        (pi, _second(0, version_b, traffic_programme, programme_type, flags | i), third, pair)
        for i, pair in enumerate(_pairs(encode(name.ljust(8))))
    ]


def text_groups(
    pi: int,
    text: str,
    *,
    flag: bool = False,
    programme_type: int = 0,
    traffic_programme: bool = False,
    version_b: bool = False,
    end_mark: bool = True,
) -> list[Data]:
    """Groups of type 2 with a text of up to 64 characters, or 32 in version B."""
    size = 2 if version_b else 4
    codes = encode(text)
    if end_mark and len(codes) < 16 * size:
        codes += b"\r"
    codes = codes.ljust(-(-len(codes) // size) * size)
    out: list[Data] = []
    for i in range(0, len(codes), size):
        second = _second(2, version_b, traffic_programme, programme_type, flag << 4 | i // size)
        pairs = _pairs(codes[i : i + size])
        out.append((pi, second, pi if version_b else pairs[0], pairs[-1]))
    return out


def clock_group(pi: int, when: dt.datetime, *, programme_type: int = 0) -> Data:
    """A group of type 4A with a time that has a time zone."""
    utc = when.astimezone(dt.UTC)
    day = (utc.date() - dt.date(1858, 11, 17)).days
    offset = when.utcoffset() or dt.timedelta()
    half_hours = round(offset / dt.timedelta(minutes=30))
    zone = (half_hours < 0) << 5 | abs(half_hours)
    return (
        pi,
        _second(4, False, False, programme_type, day >> 15),
        (day & 0x7FFF) << 1 | utc.hour >> 4,
        (utc.hour & 15) << 12 | utc.minute << 6 | zone,
    )


def programme(*parts: Sequence[Data]) -> list[Data]:
    """One group of each part in turn, until the longest was sent once.

    The others are repeated meanwhile. All of what is given has to be complete in the result, so the
    lengths of the others should divide that of the longest.
    """
    longest = max(len(part) for part in parts)
    return [part[i % len(part)] for i in range(longest) for part in parts]


class Waveform:
    """The signal of RDS around its subcarrier, for a programme of groups.

    Args:
        group: Gives the data of group number 0, 1, 2 and so on.
    """

    #: Values per bit in the tables. Between them it is a straight line.
    STEPS = 32
    #: Bits before and after its own that a symbol reaches.
    _REACH = 2

    def __init__(self, group: Callable[[int], Data]) -> None:
        self._group = group
        #: Whether an odd number of ones was sent before a group.
        self._odd = [False]
        self._table = lru_cache(maxsize=16)(self._make_table)

    def _levels(self, number: int) -> Float64Array:
        """Symbols of a group, +1 or -1. A one is sent as a change."""
        if number < 0:
            return -np.ones(GROUP_BITS)
        while len(self._odd) <= number:
            ones = group_bits(self._group(len(self._odd) - 1)).count("1")
            self._odd.append(self._odd[-1] ^ bool(ones % 2))
        bits = np.array(list(group_bits(self._group(number))), dtype=int)
        return np.asarray(2.0 * ((np.cumsum(bits) + self._odd[number]) % 2) - 1)

    def _make_table(self, number: int) -> Float64Array:
        reach = self._REACH
        levels = np.concatenate(
            [
                self._levels(number - 1)[-reach:],
                self._levels(number),
                self._levels(number + 1)[: reach + 1],
            ]
        )
        steps = self.STEPS
        train = np.zeros(levels.size * steps)
        train[::steps] = levels
        shape = symbol(np.arange(-reach * steps, reach * steps + 1) / steps)
        whole = np.convolve(train, shape)[2 * reach * steps :]
        return np.asarray(whole[: GROUP_BITS * steps + 1])

    def __call__(self, bits: Float64Array) -> Float64Array:
        """The signal at increasing times, given in bits since the beginning."""
        out = np.zeros(bits.size)
        if bits.size == 0:
            return out
        first, last = (int(np.floor(b / GROUP_BITS)) for b in (bits[0], bits[-1]))
        for number in range(first, last + 1):
            i, j = np.searchsorted(bits, (number * GROUP_BITS, (number + 1) * GROUP_BITS))
            at = (bits[i:j] - number * GROUP_BITS) * self.STEPS
            table = self._table(number)
            out[i:j] = np.interp(at, np.arange(table.size), table)
        return out / _PEAK


def _peak() -> float:
    """Of a long row of equal bits, which is a sine. Its level is what the standard specifies."""
    t = np.arange(64) / 64
    return float(np.max(sum(symbol(t + k) for k in range(-4, 5))))


_PEAK = _peak()
