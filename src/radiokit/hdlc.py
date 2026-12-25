"""HDLC frames as AIS and packet radio send them: NRZI, flags, bit stuffing and checksum.

A flag (01111110) begins and ends a frame; between two frames, one can do both. Inside a frame, a 0
is inserted after every five 1s, so that no flag can appear there. The last two bytes are a
checksum. NRZI: the frequency changes for a 0 and stays for a 1.

Each byte is sent with its *lowest* bit first.

References: ISO/IEC 13239, sections 4.2 and 4.3. Recommendation ITU-R M.1371-6 (02/2026), annex 2,
section 3.2.2. AX.25 Link Access Protocol for Amateur Packet Radio, version 2.2, section 3.
"""

from __future__ import annotations

import binascii
import re

import numpy as np
from numpy.typing import NDArray

__all__ = ["FLAG", "checksum", "frame_bits", "longest_frame", "nrzi", "read_frame"]

FLAG = "01111110"

_END = re.compile("111111")
_REVERSED = bytes(int(f"{i:08b}"[::-1], 2) for i in range(256))
#: What the checksum of a message followed by its checksum always is.
_INTACT = 0x1D0F


def _crc(on_air: bytes) -> int:
    """CRC-16 with the polynomial x^16 + x^12 + x^5 + 1, preset to ones."""
    return binascii.crc_hqx(on_air, 0xFFFF)


def checksum(message: bytes) -> bytes:
    """The two bytes that follow a message."""
    crc = _crc(message.translate(_REVERSED)) ^ 0xFFFF
    return crc.to_bytes(2, "big").translate(_REVERSED)


def _bits(on_air: bytes) -> str:
    return f"{int.from_bytes(on_air, 'big'):0{8 * len(on_air)}b}"


def frame_bits(message: bytes, check: bytes | None = None) -> str:
    """What is sent for a message, with both flags, as a string of 0 and 1 before NRZI.

    ``check`` replaces the checksum, for tests.
    """
    content = message + (checksum(message) if check is None else check)
    return FLAG + _bits(content.translate(_REVERSED)).replace("11111", "111110") + FLAG


def longest_frame(message_bits: int) -> int:
    """Bits between the flags for a message of this length, if as many are stuffed as can be."""
    return (message_bits + 16) * 6 // 5


def nrzi(bits: str) -> NDArray[np.float64]:
    """Levels, 1 or -1, for the bits: a change for each 0."""
    changes = np.frombuffer(bits.encode(), np.uint8) == ord("0")
    return np.where(np.cumsum(changes) % 2, 1.0, -1.0)


def read_frame(bits: str, shortest: int, longest: int) -> bytes | None:
    """The message in what follows a start flag, if there is one and its checksum is right.

    ``shortest`` and ``longest`` are lengths of messages in bits. Errors are never corrected.
    """
    end = _END.search(bits)
    if end is None:
        return None
    at = end.start()
    # Six 1s with a 0 on both sides are a flag. Seven are a transmission breaking off.
    if at == 0 or bits[at + 6 : at + 7] != "0":
        return None
    content = bits[: at - 1].replace("111110", "11111")
    if len(content) % 8 or not shortest + 16 <= len(content) <= longest + 16:
        return None
    on_air = int(content, 2).to_bytes(len(content) // 8, "big")
    if _crc(on_air) != _INTACT:
        return None
    return on_air[:-2].translate(_REVERSED)
