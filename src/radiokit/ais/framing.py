"""From the bits on the air to a message and back.

A transmission is a training sequence of alternating bits and an HDLC frame (:mod:`radiokit.hdlc`).

A message is made of fields that are written into the bytes with the highest bit first, unlike the
order in which the bits of a byte are sent.

Reference: Recommendation ITU-R M.1371-6 (02/2026), annex 2, sections 2.3 to 2.6 and 3.2.2.
"""

from __future__ import annotations

from radiokit import hdlc
from radiokit.hdlc import FLAG, checksum, nrzi

__all__ = [
    "FLAG",
    "MAX_FRAME_BITS",
    "MAX_MESSAGE_BITS",
    "TRAINING_BITS",
    "checksum",
    "frame_bits",
    "nrzi",
    "read_frame",
]

TRAINING_BITS = 24
#: Five time slots of 256 bits, less ramp-up, training sequence, flags, checksum and the buffer.
MAX_MESSAGE_BITS = 1064
#: The same between the flags, with the checksum and as many stuffed bits as there can be.
MAX_FRAME_BITS = hdlc.longest_frame(MAX_MESSAGE_BITS)
#: The shortest message (UTC inquiry) has 72 bits.
_MIN_MESSAGE_BITS = 72


def frame_bits(message: bytes, check: bytes | None = None) -> str:
    """Everything that is sent for a message, as a string of 0 and 1 before NRZI.

    ``check`` replaces the checksum, for tests.
    """
    return "01" * (TRAINING_BITS // 2) + hdlc.frame_bits(message, check)


def read_frame(bits: str) -> bytes | None:
    """The message in what follows a start flag, if there is one and its checksum is right."""
    return hdlc.read_frame(bits, _MIN_MESSAGE_BITS, MAX_MESSAGE_BITS)
