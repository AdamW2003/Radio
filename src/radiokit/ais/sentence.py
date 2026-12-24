"""AIVDM sentences: the text form in which AIS receivers and programs pass on messages.

A sentence such as ``!AIVDM,1,1,,A,15RTgt0PAso;90TKcjM8h6g208CQ,0*4A`` has the number of sentences
for this message, which one this is, a number that keeps the parts together, the channel, the
message with 6 bits per character, how many bits were added to fill the last character, and a
checksum.

Reference: IEC 61162-1 and NMEA 0183, as explained in E. S. Raymond, "AIVDM/AIVDO protocol
decoding" (https://gpsd.gitlab.io/gpsd/AIVDM.html).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

__all__ = ["read_sentences", "to_sentences"]

#: A sentence may have 82 characters in all.
_MAX_PAYLOAD = 60
_FORM = re.compile(
    r"!..VD[MO],(\d),(\d),(\d?),([AB12]?),([0-W`-w]*),([0-5])\*([0-9A-Fa-f]{2})\s*", re.ASCII
)


def _check(content: str) -> int:
    value = 0
    for c in content.encode():
        value ^= c
    return value


def to_sentences(data: bytes, channel: str, number: int = 0) -> list[str]:
    """A message as sentences. ``number`` (0 to 9) is used if there are several."""
    bits = 8 * len(data)
    fill = -bits % 6
    value = int.from_bytes(data, "big") << fill
    codes = [value >> at & 0x3F for at in range(bits + fill - 6, -1, -6)]
    payload = "".join(chr(c + 48 if c < 40 else c + 56) for c in codes)
    parts = [payload[i : i + _MAX_PAYLOAD] for i in range(0, len(payload), _MAX_PAYLOAD)]
    out = []
    for i, part in enumerate(parts, 1):
        group = number % 10 if len(parts) > 1 else ""
        filled = fill if i == len(parts) else 0
        content = f"AIVDM,{len(parts)},{i},{group},{channel},{part},{filled}"
        out.append(f"!{content}*{_check(content):02X}")
    return out


def read_sentences(sentences: Iterable[str]) -> bytes:
    """The message in the sentences that belong to it, in order.

    Some programs cut off spare bits at the end. They are filled up to a whole byte with zeros.

    Raises:
        ValueError: They are damaged, incomplete or don't belong together.
    """
    value = bits = 0
    group: tuple[str, str] | None = None
    count = 0
    for count, sentence in enumerate(sentences, 1):
        found = _FORM.fullmatch(sentence)
        if found is None:
            raise ValueError(f"not an AIVDM sentence: {sentence[:100]!r}")
        total, index, name, _, payload, fill, check = found.groups()
        if _check(sentence[1 : found.end(6)]) != int(check, 16):
            raise ValueError(f"wrong checksum: {sentence!r}")
        if int(index) != count or (group is not None and group != (total, name)):
            raise ValueError(f"does not follow the sentence before it: {sentence!r}")
        group = total, name
        for c in payload:
            value = value << 6 | (ord(c) - 48 if ord(c) < 88 else ord(c) - 56)
        value >>= int(fill)
        bits += 6 * len(payload) - int(fill)
    if group is None or count != int(group[0]):
        raise ValueError("sentences are missing")
    if not bits:
        raise ValueError("the message is empty")
    fill_up = -bits % 8
    return (value << fill_up).to_bytes((bits + fill_up) // 8, "big")
