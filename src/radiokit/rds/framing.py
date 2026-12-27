"""Blocks and groups: where they begin in the stream of bits, and which of them are right.

A group is four blocks of 26 bits: 16 bits of data and a checkword of 10. An *offset word*, which
differs between the four, is added to the checkword. So a block that is right also says which one it
is, and that is all there is to find the beginning.

* **Finding it.** At every bit, the latest 26 are looked at as if a block ended there. In noise this
  seems to fit about six times per second, so three that agree with each other are needed. None of
  them may contain an error.
* **Losing it.** When 43 of the latest 45 blocks were wrong, as section M.2.1.5 of the standard
  suggests. If the clock slips by a bit, the new position is found first.
* **Repairing.** One wrong symbol makes two wrong bits next to each other, because a bit is the
  difference between two symbols. Only that is repaired. The code could repair bursts of five, but
  would then make a "right" block out of every third one that is nothing but noise. With two it is
  one of twenty, so a repaired block is marked as such, and is not enough for a station's name.

Reference: NRSC-4-A (2005) and NRSC-4 (1998), which contains EN 50067:1998. Sections 2.3 and 2.4,
annexes A to C.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

__all__ = ["BLOCK_BITS", "GROUP_BITS", "OFFSETS", "Block", "Group", "GroupFinder", "checkword"]

BLOCK_BITS = 26
GROUP_BITS = 4 * BLOCK_BITS
#: x^10 + x^8 + x^7 + x^5 + x^4 + x^3 + 1
_POLYNOMIAL = 0b10110111001

#: Offset words by the letter used in the standard. C' takes the place of C in groups of version B.
OFFSETS = {
    "A": 0b0011111100,
    "B": 0b0110011000,
    "C": 0b0101101000,
    "C'": 0b1101010000,
    "D": 0b0110110100,
}
#: Which block of a group an offset word belongs to.
_PLACE = {OFFSETS[name]: i for i, name in ((0, "A"), (1, "B"), (2, "C"), (2, "C'"), (3, "D"))}

#: Blocks that must agree on where a group begins, among this many.
_AGREE, _AMONG = 3, 8
#: The beginning is lost when so many of the latest blocks were wrong.
_WRONG, _LATEST = 43, 45
#: Blocks for telling how good reception is: 5 seconds.
_QUALITY_BLOCKS = 228


def _remainder(data: int) -> int:
    value = data << 10
    for bit in range(25, 9, -1):
        if value >> bit & 1:
            value ^= _POLYNOMIAL << (bit - 10)
    return value


_HIGH = [_remainder(byte << 8) for byte in range(256)]
_LOW = [_remainder(byte) for byte in range(256)]


def checkword(data: int) -> int:
    """The 10 bits that protect 16 bits of data, without an offset word."""
    return _HIGH[data >> 8] ^ _LOW[data & 0xFF]


def _syndrome(word: int) -> int:
    """What is left of the checkword of a received block: its offset word, if nothing is wrong."""
    return checkword(word >> 10) ^ (word & 0x3FF)


#: Single wrong bits and pairs, by what they do to the offset word.
_REPAIRS = {
    _syndrome(error): error
    for error in [
        *(1 << i for i in range(BLOCK_BITS)),
        *(0b11 << i for i in range(BLOCK_BITS - 1)),
    ]
}


@dataclass(frozen=True)
class Block:
    """16 bits of data, and whether they had to be repaired."""

    data: int
    repaired: bool = False


@dataclass(frozen=True)
class Group:
    """Four blocks. Those that couldn't be read are ``None``.

    Attributes:
        at: When it ended, in the unit that :meth:`GroupFinder.process` was given.
        blocks: Block 1 to 4.
        second_pi: Block 3 is of the kind that repeats block 1 (offset word C').
    """

    at: float
    blocks: tuple[Block | None, Block | None, Block | None, Block | None]
    second_pi: bool = False


class GroupFinder:
    """Finds groups in a stream of bits.

    Attributes:
        received: Blocks since the beginning, not counting those while it wasn't known where they
            begin.
        repaired, rejected: How many of them were repaired or couldn't be read.
    """

    def __init__(self) -> None:
        self.received = self.repaired = self.rejected = 0
        self.reset()

    def reset(self) -> None:
        """Bits are missing: look for the beginning again. The counters stay."""
        self._word = 0
        self._count = 0  # bits so far
        self._begin: int | None = None  # of groups, as a number of bits modulo 104
        #: End and beginning according to blocks that seemed right.
        self._hits: deque[tuple[int, int]] = deque()
        self._latest: deque[bool] = deque(maxlen=_LATEST)
        self._good: deque[bool] = deque(maxlen=_QUALITY_BLOCKS)
        self._blocks: list[Block | None] = []
        self._second_pi = False

    @property
    def synchronized(self) -> bool:
        """Whether it is known where groups begin."""
        return self._begin is not None

    @property
    def quality(self) -> float:
        """Part of the blocks in the last 5 seconds that were right without repair, 0 to 1."""
        return sum(self._good) / len(self._good) if self._good else 0.0

    def process(self, bits: Iterable[tuple[int, float]]) -> Iterator[Group]:
        """Groups that end within these bits, each given with its time."""
        for bit, at in bits:
            self._word = (self._word << 1 | bit) & 0x3FFFFFF
            self._count += 1
            if self._count < BLOCK_BITS:
                continue
            syndrome = _syndrome(self._word)
            place = _PLACE.get(syndrome)
            if place is not None:
                self._look_for_beginning(place)
            if self._begin is None:
                if self._count % BLOCK_BITS == 0:
                    self._good.append(False)
                continue
            into = (self._count - self._begin) % GROUP_BITS or GROUP_BITS
            if into % BLOCK_BITS:
                continue
            index = into // BLOCK_BITS - 1
            if index == 0 or index == len(self._blocks):
                yield from self._take(index, syndrome, at)

    def _look_for_beginning(self, place: int) -> None:
        begin = (self._count - BLOCK_BITS * (place + 1)) % GROUP_BITS
        self._hits.append((self._count, begin))
        while self._hits[0][0] <= self._count - _AMONG * BLOCK_BITS:
            self._hits.popleft()
        if begin == self._begin:
            return
        agree = [b for _, b in self._hits]
        now = 0 if self._begin is None else agree.count(self._begin)
        if agree.count(begin) >= max(_AGREE, now + 1):
            self._begin = begin
            self._latest.clear()
            self._blocks = []  # (an unfinished group is worthless)

    def _take(self, index: int, syndrome: int, at: float) -> Iterator[Group]:
        """Read the block that has just ended."""
        if index == 0:
            self._blocks, self._second_pi = [], False
        block = self._read(index, syndrome)
        self._blocks.append(block)
        clean = block is not None and not block.repaired
        self.received += 1
        self.rejected += block is None
        self.repaired += block is not None and block.repaired
        self._latest.append(clean)
        self._good.append(clean)
        if index == 3:
            one, two, three, four = self._blocks
            self._blocks = []
            yield Group(at, (one, two, three, four), self._second_pi)
        if self._latest.count(False) >= _WRONG:
            self._begin = None
            self._latest.clear()
            self._hits.clear()
            self._blocks = []

    def _read(self, index: int, syndrome: int) -> Block | None:
        data = self._word >> 10
        if index != 2:
            expected = OFFSETS["ABCD"[index]]
        else:
            second = self._blocks[1]
            if second is None or second.repaired:
                # Then this block tells of which version the group is, if there is no error in it.
                if syndrome in (OFFSETS["C"], OFFSETS["C'"]):
                    self._second_pi = syndrome == OFFSETS["C'"]
                    if second is not None and bool(second.data >> 11 & 1) != self._second_pi:
                        self._blocks[1] = None  # the repair was wrong
                    return Block(data)
                if second is None:
                    return None
            self._second_pi = bool(second.data >> 11 & 1)
            expected = OFFSETS["C'" if self._second_pi else "C"]
        if syndrome == expected:
            return Block(data)
        error = _REPAIRS.get(syndrome ^ expected)
        return None if error is None else Block((self._word ^ error) >> 10, True)
