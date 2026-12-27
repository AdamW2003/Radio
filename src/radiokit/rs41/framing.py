"""From the bytes on the air to the blocks of a frame, and back.

A frame has 320 bytes, or 518 if instruments are attached to the sonde::

    0x000  8    header, always the same
    0x008  48   parity of two Reed-Solomon codewords
    0x038  1    0x0F for a short frame, 0xF0 for a long one
    0x039       blocks: id, length, data, and a CRC-16 of the data (the low byte first)

The codewords protect everything from 0x038 on. One has the bytes at even places, the other those
at odd ones, so that a burst of errors is shared between them. In a short frame, the zeros that
would make it a long one aren't sent. Everything is combined with a fixed mask of 64 bytes, so that
the signal changes often enough whatever is in it. Bytes are sent with the lowest bit first, after
a preamble of alternating bits.

This was worked out by listeners. Descriptions: https://github.com/bazjo/RS41_Decoding, and the
sources of https://github.com/dbdexter-dev/sondedump (MIT) and
https://github.com/einergehtnochrein/ra-firmware (BSD-3-Clause). The code here is independent.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from radiokit.rs41 import reedsolomon as rs

__all__ = [
    "HEADER",
    "HEADER_SENT",
    "LONG_FRAME",
    "PREAMBLE_BYTES",
    "SHORT_FRAME",
    "Block",
    "build_frame",
    "crc16",
    "is_long",
    "read_blocks",
    "repair",
    "scramble",
]

SHORT_FRAME = 320
LONG_FRAME = 518
PREAMBLE_BYTES = 40

HEADER = bytes.fromhex("8635F44093DF1A60")
_MASK = np.frombuffer(
    bytes.fromhex(
        "96833E51B149089832 05590EF944C626 2160C2EA795D6DA1 5469470CDCE85CF1"
        "F776827F0799A22C 937C3063F5102E61 D0BCB4B606AAF423 786E3BAEBF7B4CC1"
    ),
    np.uint8,
)

_PARITY = 0x08
_TYPE = 0x38
_BLOCKS = 0x39
_SHORT_TYPE, _LONG_TYPE = 0x0F, 0xF0
_PADDING = 0x76


def scramble(data: bytes) -> bytes:
    """Apply the mask, or remove it. ``data`` begins with the header."""
    values = np.frombuffer(data, np.uint8)
    return (values ^ np.resize(_MASK, values.size)).tobytes()


#: The header as it is sent: 10 B6 CA 11 22 96 12 F8.
HEADER_SENT = scramble(HEADER)


def _crc_table() -> list[int]:
    table = []
    for byte in range(256):
        value = byte << 8
        for _ in range(8):
            value = (value << 1 ^ 0x1021 if value & 0x8000 else value << 1) & 0xFFFF
        table.append(value)
    return table


_CRC = _crc_table()


def crc16(data: bytes) -> int:
    """The checksum of a block: polynomial 0x1021, starting with 0xFFFF."""
    value = 0xFFFF
    for byte in data:
        value = (value << 8 & 0xFFFF) ^ _CRC[value >> 8 ^ byte]
    return value


def is_long(kind: int) -> bool:
    """Whether the byte at 0x38 says that the frame is a long one, even with some bits wrong."""
    return (kind ^ _LONG_TYPE).bit_count() < 4


def repair(frame: bytes) -> tuple[bytes, int | None]:
    """Correct errors in a frame without mask. Returns it, and how many bytes were wrong.

    The number is ``None`` if there were too many in one of the codewords, or in both. The bytes of
    the other one are corrected even then.
    """
    if len(frame) not in (SHORT_FRAME, LONG_FRAME):
        raise ValueError("a frame has 320 or 518 bytes")
    out = bytearray(HEADER + frame[len(HEADER) :])
    total: int | None = 0
    for k in (0, 1):
        checks = slice(_PARITY + k * rs.PARITY_BYTES, _PARITY + (k + 1) * rs.PARITY_BYTES)
        places = slice(_TYPE + k, None, 2)
        fixed = rs.correct(bytes(out[places]), bytes(out[checks]))
        if fixed is None:
            total = None
            continue
        out[places], out[checks] = fixed[0], fixed[1]
        total = None if total is None else total + fixed[2]
    return bytes(out), total


@dataclass(frozen=True)
class Block:
    """A block whose checksum is right."""

    id: int
    data: bytes


def read_blocks(frame: bytes) -> list[Block]:
    """The blocks of a frame. Those with a wrong checksum are left out.

    If the length of a block is wrong, nothing after it can be found.
    """
    out = []
    at = _BLOCKS
    while at + 4 <= len(frame):
        kind, size = frame[at], frame[at + 1]
        end = at + 2 + size
        if end + 2 > len(frame):
            break
        data = frame[at + 2 : end]
        if crc16(data) == int.from_bytes(frame[end : end + 2], "little") and kind != _PADDING:
            out.append(Block(kind, data))
        at = end + 2
    return out


def build_frame(blocks: Sequence[Block], long: bool = False) -> bytes:
    """A complete frame without mask, filled up with padding. For the simulation and tests."""
    size = LONG_FRAME if long else SHORT_FRAME
    body = bytearray([_LONG_TYPE if long else _SHORT_TYPE])

    def add(kind: int, data: bytes) -> None:
        body.extend((kind, len(data)))
        body.extend(data + crc16(data).to_bytes(2, "little"))

    for block in blocks:
        add(block.id, block.data)
    rest = size - _TYPE - len(body)
    while rest >= 4:
        fill = min(rest - 4, 255)
        if 0 < rest - 4 - fill < 4:
            fill -= 4  # or there would be no room for the last one
        add(_PADDING, bytes(fill))
        rest = size - _TYPE - len(body)
    if rest:
        raise ValueError("these blocks don't fit into a frame")
    checks = [rs.parity(bytes(body[k::2])) for k in (0, 1)]
    return HEADER + checks[0] + checks[1] + bytes(body)
