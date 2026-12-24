"""What AIS messages say: fields, "not available" values and 6-bit text.

Everything here is what a transmitter claims. Names, types and destinations are typed in on board,
positions come from the ship's own receiver, and anybody can send anything.

Reference: Recommendation ITU-R M.1371-6 (02/2026), annex 6, section 3. Earlier editions define the
same fields for the messages that are read here, with fewer ship types.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

__all__ = [
    "AID_TYPES",
    "MESSAGE_TYPES",
    "STATUS_NAMES",
    "Eta",
    "Kind",
    "Message",
    "ship_type_name",
    "station_kind",
]

Kind = Literal["ship", "base", "aid", "sar", "beacon"]

#: What the messages are for. Only those that :meth:`Message.parse` reads have more than a sender.
MESSAGE_TYPES = {
    1: "position",
    2: "position",
    3: "position",
    4: "base station",
    5: "ship and voyage data",
    6: "addressed data",
    7: "acknowledgement",
    8: "broadcast data",
    9: "search and rescue aircraft",
    10: "time inquiry",
    11: "time",
    12: "addressed safety text",
    13: "safety acknowledgement",
    14: "safety text",
    15: "interrogation",
    16: "assignment",
    17: "position corrections",
    18: "position, class B",
    19: "position and ship data, class B",
    20: "slot reservation",
    21: "aid to navigation",
    22: "channel management",
    23: "group assignment",
    24: "ship data, class B",
    25: "short data",
    26: "data",
    27: "position, long range",
}

STATUS_NAMES = {
    0: "under way using engine",
    1: "at anchor",
    2: "not under command",
    3: "restricted maneuverability",
    4: "constrained by draught",
    5: "moored",
    6: "aground",
    7: "fishing",
    8: "under way sailing",
    11: "towing astern",
    12: "pushing ahead or towing alongside",
    14: "distress beacon active",
}

AID_TYPES = {
    1: "reference point",
    2: "racon",
    3: "fixed structure off shore",
    4: "emergency wreck marking buoy",
    5: "light, without sectors",
    6: "light, with sectors",
    7: "leading light, front",
    8: "leading light, rear",
    9: "beacon, cardinal north",
    10: "beacon, cardinal east",
    11: "beacon, cardinal south",
    12: "beacon, cardinal west",
    13: "beacon, port hand",
    14: "beacon, starboard hand",
    15: "beacon, preferred channel port hand",
    16: "beacon, preferred channel starboard hand",
    17: "beacon, isolated danger",
    18: "beacon, safe water",
    19: "beacon, special mark",
    20: "cardinal mark north",
    21: "cardinal mark east",
    22: "cardinal mark south",
    23: "cardinal mark west",
    24: "port hand mark",
    25: "starboard hand mark",
    26: "preferred channel port hand",
    27: "preferred channel starboard hand",
    28: "isolated danger",
    29: "safe water",
    30: "special mark",
    31: "light vessel or rig",
}

_SHIP_GROUPS = {
    2: "wing in ground craft",
    4: "high-speed craft",
    6: "passenger ship",
    7: "cargo ship",
    8: "tanker",
    9: "other type",
}
_SHIP_TYPES = {
    1: "research vessel",
    2: "training vessel",
    3: "government ship",
    4: "ice breaker",
    5: "buoy tender",
    6: "cable layer",
    7: "pipe layer",
    9: "special purpose ship",
    11: "floating production vessel",
    12: "fish factory ship",
    13: "fish farm support vessel",
    14: "offshore support vessel",
    17: "construction vessel",
    18: "crew boat",
    19: "support vessel",
    30: "fishing vessel",
    31: "towing",
    32: "towing, long or wide",
    33: "dredger",
    34: "diving vessel",
    35: "naval vessel",
    36: "sailing vessel",
    37: "pleasure craft",
    38: "trawler",
    39: "patrol vessel",
    50: "pilot vessel",
    51: "search and rescue vessel",
    52: "tug",
    53: "tender",
    54: "anti-pollution or firefighting vessel",
    55: "law enforcement vessel",
    56: "local vessel",
    57: "local vessel",
    58: "medical transport",
    59: "ship of a state not in the conflict",
    65: "cruise ship",
    66: "ferry",
    67: "excursion ship",
    75: "bulk carrier",
    76: "container ship",
    77: "roll-on roll-off ship",
    78: "landing craft",
    86: "tug and tank barge",
}


_KINDS: dict[int, Kind] = {4: "base", 9: "sar", 21: "aid"}


def ship_type_name(code: int) -> str:
    """In words (table 51). Codes that are reserved are given as a number."""
    if code in _SHIP_TYPES:
        return _SHIP_TYPES[code]
    return _SHIP_GROUPS.get(code // 10, f"type {code}")


def station_kind(mmsi: int) -> Kind:
    """What the number itself says about its owner (Recommendation ITU-R M.585)."""
    digits = f"{mmsi:09d}"
    if digits.startswith("00"):
        return "base"
    if digits.startswith("111"):
        return "sar"
    if digits.startswith("99"):
        return "aid"
    if digits.startswith(("970", "972", "974")):
        return "beacon"
    return "ship"


@dataclass(frozen=True)
class Eta:
    """When a ship expects to arrive, in UTC. There is no year, and parts can be missing."""

    month: int | None = None
    day: int | None = None
    hour: int | None = None
    minute: int | None = None

    def __str__(self) -> str:
        date = f"{self.month or 0:02d}-{self.day or 0:02d}" if self.month and self.day else ""
        time = f"{self.hour:02d}:{self.minute or 0:02d}" if self.hour is not None else ""
        return " ".join(part for part in (date, time) if part)


@dataclass(frozen=True)
class Message:
    """One AIS message. What it doesn't contain, or says isn't available, is None.

    Attributes:
        type: Message type, 1 to 63.
        mmsi: Number of the sender, 9 digits including leading zeros.
        station: ``A`` or ``B`` for the two classes of ship equipment, if the message tells.
        latitude, longitude: In degrees.
        accurate: The position is said to be good to 10 m.
        speed_kn: Over ground. The highest value stands for this speed or more.
        course: Over ground, in degrees.
        heading: Where the bow points, in degrees.
        turn: Rate of turn in degrees per minute, to starboard if positive.
        turning: ``left`` or ``right``, also if only the direction is known.
        status: Navigational status, a key of :data:`STATUS_NAMES`.
        altitude_m: Of a search and rescue aircraft.
        name: Can be cut off after 20 characters.
        ship_type: See :func:`ship_type_name`.
        to_bow, to_stern, to_port, to_starboard: Meters from the position to the ship's edges.
        length_m, beam_m: Their sums.
        draught_m: The highest value, 25.5, stands for this or more.
        aid_type: A key of :data:`AID_TYPES`.
        virtual: The aid to navigation doesn't exist as an object.
        off_position: The aid to navigation isn't where it should be.
        utc: Date and time of a base station, ISO 8601.
    """

    type: int
    mmsi: int
    data: bytes
    station: Literal["A", "B"] | None = None
    latitude: float | None = None
    longitude: float | None = None
    accurate: bool | None = None
    speed_kn: float | None = None
    course: float | None = None
    heading: int | None = None
    turn: float | None = None
    turning: Literal["left", "right"] | None = None
    status: int | None = None
    altitude_m: int | None = None
    name: str | None = None
    callsign: str | None = None
    imo: int | None = None
    ship_type: int | None = None
    to_bow: int | None = None
    to_stern: int | None = None
    to_port: int | None = None
    to_starboard: int | None = None
    draught_m: float | None = None
    destination: str | None = None
    eta: Eta | None = None
    aid_type: int | None = None
    virtual: bool | None = None
    off_position: bool | None = None
    utc: str | None = None

    @property
    def id(self) -> str:
        """The sender's MMSI as it is written, with 9 digits."""
        return f"{self.mmsi:09d}"

    @property
    def kind(self) -> Kind:
        """What sent it."""
        # Not message 11: with that, ships answer when they are asked for the time.
        return _KINDS.get(self.type) or station_kind(self.mmsi)

    @property
    def understood(self) -> bool:
        """Whether more than the sender is read from messages of this type."""
        return self.type in _READERS

    @property
    def length_m(self) -> int | None:
        return _sum(self.to_bow, self.to_stern)

    @property
    def beam_m(self) -> int | None:
        return _sum(self.to_port, self.to_starboard)

    @staticmethod
    def parse(data: bytes) -> Message | None:
        """Read a message whose checksum was right. None if its length or sender is impossible."""
        fields = _Fields(data)
        if fields.size < 40:
            return None
        kind, mmsi = fields.number(0, 6), fields.number(8, 30)
        if kind == 0 or not 0 < mmsi <= 999_999_999:
            return None
        if kind not in _READERS:
            return Message(kind, mmsi, data)
        shortest, longest, read = _READERS[kind]
        if not shortest <= fields.size <= longest:
            return None
        return read(kind, mmsi, data, fields)


def _sum(a: int | None, b: int | None) -> int | None:
    return None if a is None or b is None else a + b


class _Fields:
    """Reads fields by the number of their first bit, counted from 0, and their length."""

    def __init__(self, data: bytes) -> None:
        self.size = 8 * len(data)
        self._value = int.from_bytes(data, "big")

    def number(self, at: int, bits: int) -> int:
        return self._value >> (self.size - at - bits) & ((1 << bits) - 1)

    def signed(self, at: int, bits: int) -> int:
        value = self.number(at, bits)
        return value - (1 << bits) if value >> (bits - 1) else value

    def flag(self, at: int) -> bool:
        return bool(self.number(at, 1))

    def text(self, at: int, characters: int) -> str | None:
        """Without padding. ``@`` ends a text. None if nothing is left."""
        codes = [self.number(at + 6 * i, 6) for i in range(characters)]
        text = "".join(chr(c + 64 if c < 32 else c) for c in codes)
        return text.partition("@")[0].strip() or None

    def position(self, at: int) -> tuple[float | None, float | None]:
        """Latitude and longitude, or twice None. Never only one of them."""
        longitude = self.signed(at, 28) / 600_000
        latitude = self.signed(at + 28, 27) / 600_000
        if abs(longitude) > 180 or abs(latitude) > 90:
            return None, None
        return round(latitude, 6), round(longitude, 6)

    def speed(self, at: int, step: float = 0.1) -> float | None:
        value = self.number(at, 10)
        return None if value == 1023 else round(value * step, 1)

    def course(self, at: int) -> float | None:
        value = self.number(at, 12)
        return None if value >= 3600 else value / 10

    def heading(self, at: int) -> int | None:
        value = self.number(at, 9)
        return None if value >= 360 else value

    def edges(self, at: int) -> tuple[int, int, int, int] | tuple[None, None, None, None]:
        """Distances to bow, stern, port and starboard. If all are 0, the size isn't known."""
        a, b = self.number(at, 9), self.number(at + 9, 9)
        c, d = self.number(at + 18, 6), self.number(at + 24, 6)
        return (a, b, c, d) if a or b or c or d else (None, None, None, None)


def _known(value: int, missing: int = 0) -> int | None:
    return None if value == missing else value


def _class_a(kind: int, mmsi: int, data: bytes, f: _Fields) -> Message:
    latitude, longitude = f.position(61)
    status = f.number(38, 4)
    rate = f.signed(42, 8)
    turn = None
    if abs(rate) <= 126:
        turn = round(math.copysign((rate / 4.733) ** 2, rate), 1)
    return Message(
        kind,
        mmsi,
        data,
        station="A",
        latitude=latitude,
        longitude=longitude,
        accurate=f.flag(60) if latitude is not None else None,
        speed_kn=f.speed(50),
        course=f.course(116),
        heading=f.heading(128),
        turn=turn,
        turning=None if rate in (0, -128) else "right" if rate > 0 else "left",
        status=status if status in STATUS_NAMES else None,
    )


def _time_report(kind: int, mmsi: int, data: bytes, f: _Fields) -> Message:
    latitude, longitude = f.position(79)
    year, month, day = f.number(38, 14), f.number(52, 4), f.number(56, 5)
    hour, minute, second = f.number(61, 5), f.number(66, 6), f.number(72, 6)
    utc = None
    if 0 < year <= 9999 and 0 < month <= 12 and day and hour < 24 and minute < 60 and second < 60:
        utc = f"{year:04d}-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}:{second:02d}Z"
    return Message(
        kind,
        mmsi,
        data,
        latitude=latitude,
        longitude=longitude,
        accurate=f.flag(78) if latitude is not None else None,
        utc=utc,
    )


def _voyage(kind: int, mmsi: int, data: bytes, f: _Fields) -> Message:
    a, b, c, d = f.edges(240)
    month, day, hour, minute = (
        f.number(274, 4),
        f.number(278, 5),
        f.number(283, 5),
        f.number(288, 6),
    )
    eta = Eta(
        month if 0 < month <= 12 else None,
        day or None,
        hour if hour < 24 else None,
        minute if minute < 60 else None,
    )
    imo = f.number(40, 30)
    return Message(
        kind,
        mmsi,
        data,
        station="A",
        imo=imo if 1_000_000 <= imo <= 9_999_999 else None,
        callsign=f.text(70, 7),
        name=f.text(112, 20),
        ship_type=_known(f.number(232, 8)),
        to_bow=a,
        to_stern=b,
        to_port=c,
        to_starboard=d,
        eta=eta if str(eta) else None,
        draught_m=f.number(294, 8) / 10 or None,
        destination=f.text(302, 20),
    )


def _rescue_aircraft(kind: int, mmsi: int, data: bytes, f: _Fields) -> Message:
    latitude, longitude = f.position(61)
    return Message(
        kind,
        mmsi,
        data,
        latitude=latitude,
        longitude=longitude,
        accurate=f.flag(60) if latitude is not None else None,
        altitude_m=_known(f.number(38, 12), 4095),
        speed_kn=f.speed(50, 1.0),
        course=f.course(116),
    )


def _class_b(kind: int, mmsi: int, data: bytes, f: _Fields) -> Message:
    latitude, longitude = f.position(57)
    a = b = c = d = name = ship_type = None
    if kind == 19:
        name, ship_type = f.text(143, 20), _known(f.number(263, 8))
        a, b, c, d = f.edges(271)
    return Message(
        kind,
        mmsi,
        data,
        station="B",
        latitude=latitude,
        longitude=longitude,
        accurate=f.flag(56) if latitude is not None else None,
        speed_kn=f.speed(46),
        course=f.course(112),
        heading=f.heading(124),
        name=name,
        ship_type=ship_type,
        to_bow=a,
        to_stern=b,
        to_port=c,
        to_starboard=d,
    )


def _aid(kind: int, mmsi: int, data: bytes, f: _Fields) -> Message:
    latitude, longitude = f.position(164)
    a, b, c, d = f.edges(219)
    # A name longer than 20 characters goes on at the end of the message.
    name = f.text(43, 20)
    more = f.text(272, min(14, (f.size - 272) // 6))
    if more and name and f.number(43 + 6 * 19, 6):
        name += (" " if f.number(43 + 6 * 19, 6) == 32 else "") + more
    return Message(
        kind,
        mmsi,
        data,
        latitude=latitude,
        longitude=longitude,
        accurate=f.flag(163) if latitude is not None else None,
        name=name,
        aid_type=_known(f.number(38, 5)),
        to_bow=a,
        to_stern=b,
        to_port=c,
        to_starboard=d,
        virtual=f.flag(269),
        # Only means something if there is a time.
        off_position=f.flag(259) if f.number(253, 6) < 60 else None,
    )


def _static_b(kind: int, mmsi: int, data: bytes, f: _Fields) -> Message | None:
    part = f.number(38, 2)
    if part == 0:
        return Message(kind, mmsi, data, station="B", name=f.text(40, 20))
    if part != 1 or f.size != 168:
        return Message(kind, mmsi, data) if part > 1 else None
    a, b, c, d = f.edges(132)
    if f"{mmsi:09d}".startswith("98"):
        # Boats that belong to a ship. Some are known to send that ship's number instead of a size.
        a = b = c = d = None
    return Message(
        kind,
        mmsi,
        data,
        station="B",
        ship_type=_known(f.number(40, 8)),
        callsign=f.text(90, 7),
        to_bow=a,
        to_stern=b,
        to_port=c,
        to_starboard=d,
    )


#: Shortest and longest length in bits, and what reads the message.
_READERS: dict[int, tuple[int, int, Callable[[int, int, bytes, _Fields], Message | None]]] = {
    1: (168, 168, _class_a),
    2: (168, 168, _class_a),
    3: (168, 168, _class_a),
    4: (168, 168, _time_report),
    5: (424, 424, _voyage),
    9: (168, 168, _rescue_aircraft),
    11: (168, 168, _time_report),
    18: (168, 168, _class_b),
    19: (312, 312, _class_b),
    21: (272, 360, _aid),
    24: (160, 168, _static_b),
}
