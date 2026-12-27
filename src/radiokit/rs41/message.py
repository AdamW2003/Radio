"""What an RS41 says in one frame, and what follows from several frames of the same sonde.

:func:`read_frame` reads one frame by itself. :class:`Reader` also collects the calibration of each
sonde, and adds what needs it: temperature, humidity, pressure, the exact type and the timer that
switches the transmitter off.

Values that weren't sent, or can't be right, are ``None``.
"""

from __future__ import annotations

import datetime as dt
import math
import struct
from collections import OrderedDict
from dataclasses import dataclass, replace

from radiokit.rs41.calibration import (
    PIECE_BYTES,
    Calibration,
    Counts,
    standard_pressure,
)
from radiokit.rs41.framing import Block, read_blocks
from radiokit.rs41.geodesy import from_ecef, local_velocity

__all__ = ["GPS_AHEAD_S", "Reader", "Report", "read_frame"]

#: GPS time doesn't follow leap seconds. It has been this far ahead of UTC since 2017.
GPS_AHEAD_S = 18

STATUS = 0x79
MEASUREMENTS = 0x7A
SHORT_MEASUREMENTS = 0x7F
GPS_TIME = 0x7C
POSITION = 0x7B
POSITION_AND_TIME = 0x82
SATELLITES = 0x83
XDATA = 0x7E
ENCRYPTED = (0x78, 0x80)

_GPS_EPOCH = dt.datetime(1980, 1, 6)
_WEEK_MS = 7 * 86_400_000
#: Of the satellite map in block 0x83: GPS and Galileo.
_SATELLITE_BITS = 168

#: Higher and faster than any balloon, or falling faster than anything with a parachute.
_ALTITUDES = (-500.0, 60_000.0)
_MAX_SPEED = 200.0
_MAX_VERTICAL = 200.0
_MIN_SATELLITES = 4

#: Text from attached instruments. In a long frame there is room for less.
_MAX_XDATA = 4

#: Calibrations that are kept. More sondes than that aren't in the air at once within reach.
_MAX_SONDES = 100


@dataclass(frozen=True)
class Report:
    """What a sonde sent in a frame.

    Attributes:
        serial: Its serial number, 8 letters and digits.
        frame: Number of the frame. It counts the seconds since the sonde was switched on.
        encrypted: Position and measurements are encrypted (RS41-SGM). Nothing can be read then.
        kind: The type. The exact one appears after some time.
        battery_v: Voltage of the batteries.
        descending: What the sonde itself has noticed.
        time: ISO 8601, without a time zone. See ``time_scale``.
        time_scale: ``GPS`` (:data:`GPS_AHEAD_S` ahead of UTC) or ``UTC``.
        altitude_m: Above the WGS84 ellipsoid, not the sea.
        speed_ms: Over the ground.
        track: Direction it moves to, in degrees from north.
        climb_ms: Up is positive.
        satellites: Used for the position. For the newer format: received.
        pressure_hpa: Only from sondes with a pressure sensor.
        kill_countdown_s: Time until the transmitter switches off, once the timer runs.
        kill_after_s: What that timer is set to.
        set_frequency: What the transmitter is set to, in Hz.
        xdata: Text from attached instruments, not interpreted.
        calibration: Pieces of the calibration received so far, of 51.
    """

    serial: str
    frame: int
    encrypted: bool = False
    kind: str = "RS41"
    battery_v: float | None = None
    descending: bool = False
    time: str | None = None
    time_scale: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    altitude_m: float | None = None
    speed_ms: float | None = None
    track: float | None = None
    climb_ms: float | None = None
    satellites: int | None = None
    temperature_c: float | None = None
    humidity: float | None = None
    pressure_hpa: float | None = None
    kill_countdown_s: int | None = None
    kill_after_s: int | None = None
    set_frequency: float | None = None
    xdata: tuple[str, ...] = ()
    calibration: int = 0


@dataclass(frozen=True)
class _Extras:
    """What only makes sense together with other frames."""

    piece_number: int
    piece: bytes
    counts: Counts | None


def _serial(data: bytes) -> str | None:
    if not all(48 <= b <= 57 or 65 <= b <= 90 for b in data):
        return None
    return data.decode("ascii")


def _u24(data: bytes, at: int) -> int:
    return int.from_bytes(data[at : at + 3], "little")


def _counts(block: Block) -> Counts:
    groups = [
        (_u24(block.data, i), _u24(block.data, i + 3), _u24(block.data, i + 6))
        for i in range(0, 36 if block.id == MEASUREMENTS else 27, 9)
    ]
    if block.id == MEASUREMENTS and groups[3][0] != 0:
        warmth = struct.unpack_from("<h", block.data, 0x26)[0] / 100
        return Counts(groups[0], groups[1], groups[2], groups[3], warmth)
    return Counts(groups[0], groups[1], groups[2])


def _gps_time(data: bytes) -> str | None:
    week, ms = struct.unpack_from("<HI", data)
    # Before the receiver knows the time, there is something else. The RS41 is from 2013.
    if not 1700 <= week <= 5000 or ms >= _WEEK_MS:
        return None
    # (Not rounded: the milliseconds are a little below or above the full second.)
    time = _GPS_EPOCH + dt.timedelta(weeks=week, milliseconds=ms)
    return time.isoformat(timespec="milliseconds")


def _utc_time(data: bytes) -> str | None:
    year, month, day, hour, minute, second = struct.unpack_from("<HBBBBB", data)
    if not 2013 <= year <= 2100:
        return None
    try:
        time = dt.datetime(year, month, day, hour, minute, min(second, 59))
    except ValueError:
        return None
    return time.isoformat(timespec="milliseconds")


def _movement(report: Report, data: bytes, satellites: int | None) -> Report:
    """Add position and speed: three numbers in cm and three in cm/s, relative to the Earth."""
    report = replace(report, satellites=satellites)
    x, y, z, vx, vy, vz = struct.unpack_from("<iiihhh", data)
    if satellites is not None and satellites < _MIN_SATELLITES:
        return report
    # Far from the surface, all of this makes no sense. (0, 0, 0 is the middle of the Earth.)
    if not 6.3e8 < math.sqrt(x**2 + y**2 + z**2) < 6.5e8:
        return report
    latitude, longitude, altitude = from_ecef(x / 100, y / 100, z / 100)
    if not _ALTITUDES[0] < altitude < _ALTITUDES[1]:
        return report
    report = replace(
        report,
        latitude=round(latitude, 6),
        longitude=round(longitude, 6),
        altitude_m=round(altitude, 1),
    )
    east, north, up = local_velocity(latitude, longitude, (vx / 100, vy / 100, vz / 100))
    speed = math.hypot(east, north)
    if speed > _MAX_SPEED or abs(up) > _MAX_VERTICAL:
        return report
    track = round(math.degrees(math.atan2(east, north)) % 360, 1) % 360 if speed >= 0.1 else None
    return replace(report, speed_ms=round(speed, 1), track=track, climb_ms=round(up, 1))


def _xdata(data: bytes) -> str | None:
    """One byte, then text. Anything that can't be shown is replaced."""
    text = "".join(chr(b) if 32 <= b < 127 else "?" for b in data[1:].rstrip(b"\0\r\n "))
    return text or None


def _read(blocks: list[Block]) -> tuple[Report, _Extras] | None:
    status = next((b.data for b in blocks if b.id == STATUS and len(b.data) == 40), None)
    serial = status and _serial(status[2:10])
    if not status or not serial:
        return None
    flags = int.from_bytes(status[0x0D:0x0F], "little")
    battery = status[0x0A] / 10
    report = Report(
        serial,
        int.from_bytes(status[:2], "little"),
        encrypted=any(b.id in ENCRYPTED for b in blocks) or status[0x0F] in (3, 4),
        battery_v=battery if 0 < battery < 10 else None,
        descending=bool(flags & 2),
    )
    counts = None
    in_view = next(
        (
            (int.from_bytes(b.data[4:25], "little") & (1 << _SATELLITE_BITS) - 1).bit_count()
            for b in blocks
            if b.id == SATELLITES and len(b.data) == 41
        ),
        None,
    )
    for block in blocks:
        data, size = block.data, len(block.data)
        if (block.id, size) in ((MEASUREMENTS, 42), (SHORT_MEASUREMENTS, 27)):
            counts = _counts(block)
        elif block.id == GPS_TIME and size == 30:
            report = replace(report, time=_gps_time(data), time_scale="GPS")
        elif block.id == POSITION and size == 21:
            report = _movement(report, data, data[18])
        elif block.id == POSITION_AND_TIME and size == 38:
            report = replace(report, time=_utc_time(data[18:]), time_scale="UTC")
            report = _movement(report, data, in_view)
        elif block.id == XDATA and size > 1 and len(report.xdata) < _MAX_XDATA:
            text = _xdata(data)
            report = replace(report, xdata=(*report.xdata, text)) if text else report
    if report.time is None:
        report = replace(report, time_scale=None)
    return report, _Extras(status[0x17], status[0x18 : 0x18 + PIECE_BYTES], counts)


def read_frame(frame: bytes) -> Report | None:
    """Read a frame by itself. ``None`` if it doesn't say which sonde sent it."""
    found = _read(read_blocks(frame))
    return found and found[0]


class Reader:
    """Reads frames of any number of sondes, and remembers the calibration of each."""

    def __init__(self) -> None:
        self._calibrations: OrderedDict[str, Calibration] = OrderedDict()

    def read(self, frame: bytes) -> Report | None:
        """Like :func:`read_frame`, with what can be calculated so far."""
        found = _read(read_blocks(frame))
        if found is None:
            return None
        report, extras = found
        calibration = self._calibrations.setdefault(report.serial, Calibration())
        self._calibrations.move_to_end(report.serial)
        while len(self._calibrations) > _MAX_SONDES:
            self._calibrations.popitem(last=False)
        calibration.add(extras.piece_number, extras.piece)
        report = replace(
            report,
            kind=calibration.kind or ("RS41-SGM" if report.encrypted else report.kind),
            kill_countdown_s=calibration.kill_countdown_s,
            kill_after_s=calibration.kill_after_s,
            set_frequency=calibration.frequency,
            calibration=calibration.received,
        )
        counts = extras.counts
        if counts is None:
            return report
        pressure = calibration.pressure(counts)
        around = pressure
        if around is None and report.altitude_m is not None:
            around = standard_pressure(max(0.0, report.altitude_m))
        humidity = None if around is None else calibration.humidity(counts, around)
        return replace(
            report,
            temperature_c=_rounded(calibration.temperature(counts), 1),
            humidity=_rounded(humidity, 1),
            pressure_hpa=_rounded(pressure, 2),
        )


def _rounded(value: float | None, digits: int) -> float | None:
    return None if value is None else round(value, digits)
