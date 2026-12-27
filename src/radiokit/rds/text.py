"""What the numbers in RDS stand for: characters and types of programme.

RDS has a character set of its own. Digits, letters and most signs are as in ASCII. The rest is like
no other set: 0x82 is é. Everything here is one of its characters or a space, so a text can't
contain control characters, or any that change the direction of writing.

The set is the Latin one, figure E.1 of the standard. Two others, with Greek and Cyrillic, can be
selected by control characters, and aren't supported.

Types of programme have other names in North America (RBDS): 10 is pop music in Europe and country
there. Nothing in the signal says which list is meant.

Reference: NRSC-4-A (2005), annexes E and F. The euro sign at 0xA9 is from IEC 62106.
"""

from __future__ import annotations

from typing import Literal

__all__ = ["Region", "decode", "encode", "programme_type", "region_for"]

Region = Literal["RDS", "RBDS"]

_ROWS = (
    " !\"#¤%&'()*+,-./",
    "0123456789:;<=>?",
    "@ABCDEFGHIJKLMNO",
    "PQRSTUVWXYZ[\\]―_",
    "‖abcdefghijklmno",
    "pqrstuvwxyz{|}¯ ",
    "áàéèíìóòúùÑÇŞß¡Ĳ",
    "âäêëîïôöûüñçşğıĳ",
    "ªα©‰Ğěňőπ€£$←↑→↓",
    "º¹²³±İńűµ¿÷°¼½¾§",
    "ÁÀÉÈÍÌÓÒÚÙŘČŠŽĐĿ",
    "ÂÄÊËÎÏÔÖÛÜřčšžđŀ",
    "ÃÅÆŒŷÝÕØÞŊŔĆŚŹŦð",
    "ãåæœŵýõøþŋŕćśźŧ ",
)
#: Control characters become spaces, as the standard asks for.
_CHARACTERS = " " * 32 + "".join(_ROWS)
_CODES = {character: code for code, character in reversed(list(enumerate(_CHARACTERS)))}
_CODES[" "] = 0x20

#: Only says where a long word could be divided.
_SOFT_HYPHEN = 0x1F


def decode(data: bytes) -> str:
    """Text as sent, with a space for anything that isn't a character."""
    return "".join(_CHARACTERS[code] for code in data if code != _SOFT_HYPHEN)


def encode(text: str) -> bytes:
    """The codes of a text.

    Raises:
        ValueError: RDS has no such character.
    """
    try:
        return bytes(_CODES[character] for character in text)
    except KeyError as exc:
        raise ValueError(f"RDS has no character {exc.args[0]!r}") from None


#: 0 means that there is none, or that it isn't said.
_TYPES: dict[Region, tuple[str | None, ...]] = {
    "RDS": (
        None, "News", "Current affairs", "Information", "Sport", "Education", "Drama", "Culture",
        "Science", "Varied", "Pop music", "Rock music", "Easy listening", "Light classical",
        "Serious classical", "Other music", "Weather", "Finance", "Children's programmes",
        "Social affairs", "Religion", "Phone-in", "Travel", "Leisure", "Jazz music",
        "Country music", "National music", "Oldies music", "Folk music", "Documentary",
        "Alarm test", "Alarm",
    ),
    "RBDS": (
        None, "News", "Information", "Sports", "Talk", "Rock", "Classic rock", "Adult hits",
        "Soft rock", "Top 40", "Country", "Oldies", "Soft", "Nostalgia", "Jazz", "Classical",
        "Rhythm and blues", "Soft rhythm and blues", "Foreign language", "Religious music",
        "Religious talk", "Personality", "Public", "College", None, None, None, None, None,
        "Weather", "Emergency test", "Emergency",
    ),
}  # fmt: skip


def programme_type(code: int, region: Region) -> str | None:
    """The name of a type of programme, or ``None`` if it has none."""
    return _TYPES[region][code]


def region_for(deemphasis_us: float) -> Region:
    """Which names to use. Where stations need 75 µs of de-emphasis, those of North America.

    (Also in South Korea, which has 75 µs as well. Switched off, it is taken for Europe.)
    """
    return "RBDS" if deemphasis_us == 75 else "RDS"
