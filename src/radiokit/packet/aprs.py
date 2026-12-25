"""APRS: positions, objects, messages and status in packets.

Read are positions in all three ways of writing them (plain, compressed, and Mic-E, in which half of
it is in the destination address), the same for objects and items, messages and status. Weather,
telemetry and the rest are left as text.

Everything is what a sender claims. Values that are left out or impossible are ``None``.

Reference: APRS Protocol Reference, version 1.0.1 (29 August 2000), chapters 5 to 14 and 16,
with the corrections in the unofficial version 1.2 draft C, https://github.com/wb2osz/aprsspec.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from radiokit.packet.ax25 import Packet, clean

__all__ = ["SYMBOLS", "Kind", "Report"]

Kind = Literal["position", "object", "message", "status", "other"]

#: The commonest symbols, by table and code. (The spec calls most of them something shorter.)
SYMBOLS = {
    "/!": "police", "/#": "digital repeater", "/&": "gateway", "/'": "small aircraft",
    "/-": "house", "/;": "campground", "/<": "motorcycle", "/=": "train", "/>": "car",
    "/B": "mailbox", "/O": "balloon", "/S": "space station", "/U": "bus", "/X": "helicopter",
    "/Y": "yacht", "/[": "person", "/^": "large aircraft", "/_": "weather station",
    "/a": "ambulance", "/b": "bicycle", "/f": "fire engine", "/g": "glider", "/j": "jeep",
    "/k": "truck", "/r": "repeater", "/s": "ship", "/u": "truck", "/v": "van",
    "/y": "house with antenna", "\\-": "house", "\\>": "car", "\\s": "ship",
}  # fmt: skip

_M_PER_FT = 0.3048
_KM_PER_MINUTE = 1.852  # of latitude
_LONGEST_NAME = 9
_LONGEST_TEXT = 200

_PLAIN = re.compile(
    rb"(\d\d)([0-7 ][\d ]\.[\d ][\d ])([NSns])([!-~])"
    rb"(\d{3})([0-7 ][\d ]\.[\d ][\d ])([EWew])([!-~])"
)
_COMPRESSED = re.compile(rb"([/\\A-Za-j])([!-{]{4})([!-{]{4})([!-~])([ -{])([ -~])([!-~])")
_COURSE = re.compile(rb"(\d{3})/(\d{3})")
_ALTITUDE = re.compile(rb"/A=(-\d{5}|\d{6})")
_TIME = re.compile(rb"\d{6}[zh/]")
_MESSAGE = re.compile(rb":([ -~]{9}):(.*)", re.DOTALL)
_NUMBER = re.compile(rb"\{\w{1,5}(?:\}\w{0,5})?$")
_MIC_E = re.compile("[0-9A-LP-Z]{3}[0-9LP-Z]{3}")
#: Which radio sent it is told by characters around a comment in Mic-E.
_RADIO = re.compile(rb"[>\]](.*?)[=^&]?|`(.*?)(?:_.)?|'(.*?)(?:\|.)?", re.DOTALL)

Place = tuple[float, float]


@dataclass(frozen=True)
class Report:
    """What a packet says.

    Attributes:
        kind: ``other``: only :attr:`text` is filled in.
        name: Of an object that the sender reports on. It isn't the sender.
        gone: The object is no longer there.
        within_km: The sender left digits out, so it can be this far from the position.
        symbol: What it is shown as, in words, if it is one of :data:`SYMBOLS`.
        to: Who a message is for.
        text: Comment, message or status, safe to show.
    """

    kind: Kind
    latitude: float | None = None
    longitude: float | None = None
    within_km: float | None = None
    symbol: str | None = None
    course: float | None = None
    speed_kn: float | None = None
    altitude_m: int | None = None
    name: str | None = None
    gone: bool = False
    to: str | None = None
    text: str = ""

    @classmethod
    def parse(cls, packet: Packet) -> Report:
        """Read a packet, as far as it can be understood."""
        info = packet.info
        found = None
        if packet.kind == "UI" and packet.text and info:
            kind, rest = info[:1], info[1:]
            if kind in b"!=":
                found = _position(rest)
            elif kind in b"/@" and _TIME.match(rest):
                found = _position(rest[7:])
            elif kind in b"`'":
                found = _mic_e(packet.destination.callsign, rest)
            elif kind in b";)":
                found = _object(info)
            elif kind == b":":
                found = _message(info)
            elif kind == b">":
                body = rest[7:] if re.match(rb"\d{6}z", rest) else rest
                found = cls("status", text=clean(body, _LONGEST_TEXT))
        return found or cls("other", text=clean(info, _LONGEST_TEXT))


def _minutes(text: bytes) -> tuple[float, int]:
    """``MM.mm``, and how many digits were left out. They count as zeros."""
    return float(text.replace(b" ", b"0")), text.count(b" ")


#: By digits left out. "A circle with a radius of the ambiguity centered on the given position."
_WITHIN_MINUTES = (0.0, 0.1, 1.0, 10.0, 60.0)


def _place(
    latitude: tuple[int, bytes, bool], longitude: tuple[int, bytes, bool]
) -> tuple[Place, float | None] | None:
    """Degrees, minutes, and whether it is south or west."""
    lat_minutes, missing = _minutes(latitude[1])
    lon_minutes, lon_missing = _minutes(longitude[1])
    if missing > lon_missing:  # leaving digits out of the latitude is enough
        lon_minutes, _ = _minutes(_blur(longitude[1], missing))
    if lat_minutes > 60 or lon_minutes > 60:
        return None
    lat, lon = latitude[0] + lat_minutes / 60, longitude[0] + lon_minutes / 60
    # A receiver without a position sends zeros.
    if lat > 90 or lon > 180 or (lat == lon == 0):
        return None
    place = (-lat if latitude[2] else lat, -lon if longitude[2] else lon)
    within = _WITHIN_MINUTES[max(missing, lon_missing)] * _KM_PER_MINUTE
    return place, round(within, 1) or None


def _blur(minutes: bytes, digits: int) -> bytes:
    """Leave out the last digits of ``MM.mm``."""
    out = bytearray(minutes)
    for i in (4, 3, 1, 0)[:digits]:
        out[i] = ord(" ")
    return bytes(out)


def _position(data: bytes) -> Report | None:
    """A position, plain or compressed, and what follows it."""
    plain = _PLAIN.match(data)
    if plain:
        lat, lat_minutes, ns, table, lon, lon_minutes, ew, code = plain.groups()
        found = _place((int(lat), lat_minutes, ns in b"Ss"), (int(lon), lon_minutes, ew in b"Ww"))
        if found is None:
            return None
        rest = data[plain.end() :]
        course = speed = None
        motion = _COURSE.match(rest)
        if motion and code != b"_":  # (of the wind, if it is a weather station)
            rest = rest[7:]
            course, speed = _motion(int(motion[1]), int(motion[2]))
        return _report(found, table + code, course, speed, rest)
    packed = _COMPRESSED.match(data)
    if packed:
        table, y, x, code, c, s, kind = packed.groups()
        place = (90 - _base91(y) / 380926, _base91(x) / 190463 - 180)
        if place[0] < -90 or place[1] > 180:
            return None
        course = speed = altitude = None
        if c != b" " and (kind[0] - 33) & 0x18 == 0x10:
            altitude = 1.002 ** _base91(c + s)
        elif b"!" <= c <= b"z":
            course, speed = _motion((c[0] - 33) * 4, 1.08 ** (s[0] - 33) - 1)
        if b"a" <= table <= b"j":  # a digit that would look like a part of the position
            table = bytes([table[0] - ord("a") + ord("0")])
        return _report((place, None), table + code, course, speed, data[packed.end() :], altitude)
    return None


def _base91(data: bytes) -> int:
    value = 0
    for byte in data:
        value = value * 91 + byte - 33
    return value


def _motion(course: float, speed_kn: float) -> tuple[float | None, float]:
    """Course 0 means unknown, 360 is north."""
    known = 0 < course <= 360 and speed_kn > 0
    return (course % 360 if known else None), round(speed_kn, 1)


def _report(
    found: tuple[Place, float | None],
    symbol: bytes,
    course: float | None,
    speed_kn: float | None,
    comment: bytes,
    altitude_ft: float | None = None,
) -> Report:
    (latitude, longitude), within = found
    height = _ALTITUDE.search(comment)
    if height:
        altitude_ft = float(height[1])
        comment = comment[: height.start()] + comment[height.end() :]
    return Report(
        "position",
        latitude=round(latitude, 5),
        longitude=round(longitude, 5),
        within_km=within,
        symbol=SYMBOLS.get(symbol.decode("latin-1")),
        course=course,
        speed_kn=speed_kn,
        altitude_m=None if altitude_ft is None else round(altitude_ft * _M_PER_FT),
        text=clean(comment, _LONGEST_TEXT),
    )


def _mic_e(destination: str, data: bytes) -> Report | None:
    """A position from the destination address and the first eight bytes of the contents."""
    if len(data) < 8 or not _MIC_E.fullmatch(destination):
        return None
    # A digit is sent as itself, or as one of the letters from A or from P. K, L and Z: left out.
    digits = "".join(
        " " if c in "KLZ" else c if c.isdigit() else chr((ord(c) - ord("A")) % 15 + ord("0"))
        for c in destination
    )
    north, far, west = (c >= "P" for c in destination[3:])
    degrees, minutes, hundredths, tens, units, rest = (byte - 28 for byte in data[:6])
    degrees += 100 * far
    if 180 <= degrees <= 189:
        degrees -= 80
    elif 190 <= degrees <= 199:
        degrees -= 190
    minutes -= 60 * (minutes >= 60)
    if " " in digits[:2] or not (
        0 <= degrees < 180 and 0 <= minutes < 60 and 0 <= hundredths < 100
    ):
        return None
    found = _place(
        (int(digits[:2]), f"{digits[2:4]}.{digits[4:]}".encode(), not north),
        (degrees, f"{minutes:02}.{hundredths:02}".encode(), west),
    )
    if found is None:
        return None
    speed = tens * 10 + units // 10
    course = units % 10 * 100 + rest
    speed -= 800 * (speed >= 800)
    course -= 400 * (course >= 400)
    motion: tuple[float | None, float | None] = (None, None)
    if 0 <= speed < 800 and 0 <= course <= 360:
        motion = _motion(course, speed)
    comment, altitude = data[8:], None
    radio = _RADIO.fullmatch(comment.rstrip(b"\r\n"))
    if radio:
        comment = radio[1] or radio[2] or radio[3] or b""
    height = re.match(rb"([!-{]{3})\}", comment)
    if height:
        altitude = (_base91(height[1]) - 10_000) / _M_PER_FT
        comment = comment[height.end() :]
    return _report(found, data[7:8] + data[6:7], *motion, comment, altitude)


def _object(info: bytes) -> Report | None:
    """Something that the sender reports the position of."""
    if info[:1] == b";":
        name, alive, rest = info[1:10], info[10:11], info[18:]
        if alive not in (b"*", b"_") or not _TIME.fullmatch(info[11:18]):
            return None
    else:
        item = re.match(rb"\)([ -~]{3,9}?)([!_])", info)
        if item is None:
            return None
        name, alive, rest = item[1], item[2], info[item.end() :]
    found = _position(rest)
    label = clean(name, _LONGEST_NAME)
    if found is None or not label:
        return None
    return Report(**{**vars(found), "kind": "object", "name": label, "gone": alive == b"_"})


def _message(info: bytes) -> Report | None:
    found = _MESSAGE.fullmatch(info)
    if found is None:
        return None
    text = _NUMBER.sub(b"", found[2].rstrip(b"\r\n"))
    return Report("message", to=clean(found[1], _LONGEST_NAME), text=clean(text, _LONGEST_TEXT))
