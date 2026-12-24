"""What is in an ADS-B message (DF17, and DF18 from equipment other than a transponder)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from radiokit.adsb.cpr import Cpr

__all__ = ["Message", "decode_altitude", "parse_message"]

#: Six-bit characters; ``#`` marks unused codes.
_CHARACTERS = "#ABCDEFGHIJKLMNOPQRSTUVWXYZ##### ###############0123456789######"

Kind = Literal["identification", "position", "surface position", "velocity"]


@dataclass(frozen=True)
class Message:
    """The contents of one message. ``None`` means not sent, or sent as unknown.

    Attributes:
        icao: Address of the aircraft, six hex digits. With a ``~`` in front it isn't an ICAO
            address but one made up by the sender (DF18 with control field 1).
        kind: What the message is about.
        callsign: Flight or registration, without trailing spaces.
        altitude_ft: Barometric altitude.
        cpr: Encoded position; see :mod:`radiokit.adsb.cpr`.
        speed_kt: Speed, of the kind given by ``speed_type``.
        speed_type: ``ground``, or ``true`` or ``indicated`` airspeed.
        track_deg: Direction in degrees clockwise from north, of the kind given by ``track_type``.
        track_type: ``track``, the movement over the ground, or ``heading``, where the nose points
            (relative to magnetic north). The latter comes with an airspeed.
        vertical_rate_fpm: Climb (positive) or descent in ft/min.
    """

    icao: str
    kind: Kind
    callsign: str | None = None
    altitude_ft: int | None = None
    cpr: Cpr | None = None
    speed_kt: float | None = None
    speed_type: Literal["ground", "true", "indicated"] | None = None
    track_deg: float | None = None
    track_type: Literal["track", "heading"] | None = None
    vertical_rate_fpm: int | None = None


def parse_message(data: bytes) -> Message | None:
    """Read a message whose checksum has been verified.

    Returns:
        ``None`` for messages that aren't ADS-B, or of a type that isn't used here.
    """
    df, control = data[0] >> 3, data[0] & 7
    if df == 17:
        prefix = ""
    elif df == 18 and control in (0, 1):  # the others are relayed by ground stations
        prefix = "~" if control else ""
    else:
        return None
    icao = prefix + data[1:4].hex().upper()
    me = int.from_bytes(data[4:11], "big")  # 56 bits
    code = me >> 51
    if 1 <= code <= 4:
        return Message(icao, "identification", callsign=_callsign(me))
    if 5 <= code <= 8:
        return _surface(icao, me)
    if 9 <= code <= 18:
        altitude = decode_altitude(me >> 36 & 0xFFF)
        return Message(icao, "position", altitude_ft=altitude, cpr=_cpr(me, surface=False))
    if code == 19:
        return _velocity(icao, me)
    return None


def _callsign(me: int) -> str | None:
    text = "".join(_CHARACTERS[me >> shift & 0x3F] for shift in range(42, -1, -6)).rstrip()
    return text if text and "#" not in text else None


def _cpr(me: int, surface: bool) -> Cpr:
    return Cpr(bool(me >> 34 & 1), me >> 17 & 0x1FFFF, me & 0x1FFFF, surface)


def decode_altitude(field: int) -> int | None:
    """Barometric altitude in feet from the 12-bit field of a position message."""
    if field == 0:
        return None
    if field & 0x10:  # in steps of 25 ft
        return ((field & 0xFE0) >> 1 | field & 0xF) * 25 - 1000
    return _gillham(field)


def _gillham(field: int) -> int | None:
    """Steps of 100 ft in a Gray code, as from old altimeters and above 50 175 ft."""
    c1, a1, c2, a2, c4, a4, b1, _, b2, d2, b4, d4 = (field >> i & 1 for i in range(11, -1, -1))

    def from_gray(*bits: int) -> int:
        value = bit = 0
        for b in bits:
            bit ^= b
            value = value << 1 | bit
        return value

    hundreds = from_gray(c1, c2, c4)
    if hundreds == 7:
        hundreds = 5
    elif hundreds in (0, 5, 6):
        return None
    five_hundreds = from_gray(d2, d4, a1, a2, a4, b1, b2, b4)
    if five_hundreds % 2:
        hundreds = 6 - hundreds
    return five_hundreds * 500 + hundreds * 100 - 1300


def _surface(icao: str, me: int) -> Message:
    movement = me >> 44 & 0x7F
    track = (me >> 36 & 0x7F) * 360 / 128 if me >> 43 & 1 else None
    speed = _ground_movement(movement)
    return Message(
        icao,
        "surface position",
        cpr=_cpr(me, surface=True),
        speed_kt=speed,
        speed_type=None if speed is None else "ground",
        track_deg=track,
        track_type=None if track is None else "track",
    )


#: First code, its speed (kt), and the step to the next.
_MOVEMENT = (
    (2, 0.125, 0.125),
    (9, 1.0, 0.25),
    (13, 2.0, 0.5),
    (39, 15.0, 1.0),
    (94, 70.0, 2.0),
    (109, 100.0, 5.0),
    (124, 175.0, 0.0),
)


def _ground_movement(code: int) -> float | None:
    if code == 1:
        return 0.0
    if not 2 <= code <= 124:
        return None
    first, speed, step = next(row for row in reversed(_MOVEMENT) if code >= row[0])
    return speed + (code - first) * step


def _velocity(icao: str, me: int) -> Message | None:
    subtype = me >> 48 & 7
    if not 1 <= subtype <= 4:
        return None
    factor = 4 if subtype in (2, 4) else 1  # supersonic
    speed = track = None
    kind: Literal["ground", "true", "indicated"] | None = None
    if subtype <= 2:
        east, north = me >> 32 & 0x3FF, me >> 21 & 0x3FF
        if east and north:
            vx = (east - 1) * factor * (-1 if me >> 42 & 1 else 1)
            vy = (north - 1) * factor * (-1 if me >> 31 & 1 else 1)
            speed, kind = math.hypot(vx, vy), "ground"
            track = math.degrees(math.atan2(vx, vy)) % 360 if speed else None
    else:
        if me >> 42 & 1:
            track = (me >> 32 & 0x3FF) * 360 / 1024
        if airspeed := me >> 21 & 0x3FF:
            speed = float((airspeed - 1) * factor)
            kind = "true" if me >> 31 & 1 else "indicated"
    rate = me >> 10 & 0x1FF
    vertical = (rate - 1) * 64 * (-1 if me >> 19 & 1 else 1) if rate else None
    return Message(
        icao,
        "velocity",
        speed_kt=None if speed is None else round(speed, 1),
        speed_type=kind,
        track_deg=None if track is None else round(track, 2) % 360,
        track_type=None if track is None else "track" if subtype <= 2 else "heading",
        vertical_rate_fpm=vertical,
    )
