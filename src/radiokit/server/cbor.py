"""Read CBOR (RFC 8949), the binary form of JSON in which SatDump describes its images.

Only what JSON can express: no tags and no items of unknown length. The files come from another
program that worked on what a radio received, so nothing in them is trusted: sizes are checked
against the data that is really there before anything is made from them.
"""

from __future__ import annotations

import struct
from typing import Any

__all__ = ["loads"]

_MAX_DEPTH = 32
_FLOATS = {25: ">e", 26: ">f", 27: ">d"}
_SIMPLE = {20: False, 21: True, 22: None, 23: None}


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.at = 0

    def take(self, count: int) -> bytes:
        if count > len(self.data) - self.at:
            raise ValueError("the data ends too early")
        self.at += count
        return self.data[self.at - count : self.at]

    def item(self, depth: int = 0) -> Any:
        if depth > _MAX_DEPTH:
            raise ValueError("nested too deeply")
        first = self.take(1)[0]
        major, info = first >> 5, first & 31
        if major == 7:
            if info in _FLOATS:
                return struct.unpack(_FLOATS[info], self.take(1 << (info - 24)))[0]
            if info in _SIMPLE:
                return _SIMPLE[info]
            raise ValueError("a value of an unknown kind")
        if info < 24:
            n = info
        elif info <= 27:
            n = int.from_bytes(self.take(1 << (info - 24)))
        else:
            raise ValueError("an item of unknown length")
        if major == 0:
            return n
        if major == 1:
            return -1 - n
        if major == 2:
            return self.take(n)
        if major == 3:
            return self.take(n).decode("utf-8", "replace")
        if n * (major - 3) > len(self.data) - self.at:  # each item needs a byte at least
            raise ValueError("the data ends too early")
        if major == 4:
            return [self.item(depth + 1) for _ in range(n)]
        if major == 5:
            return {str(self.item(depth + 1)): self.item(depth + 1) for _ in range(n)}
        raise ValueError("a tag")


def loads(data: bytes) -> Any:
    """Decode one item.

    Raises:
        ValueError: Damaged, or more than JSON can express.
    """
    return _Reader(data).item()
