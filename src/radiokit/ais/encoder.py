"""Make AIS messages, for the simulated radio and tests. radiokit never transmits.

Arguments that are left out are sent as "not available".
"""

from __future__ import annotations

import math

import numpy as np

from radiokit.ais.demod import BIT_RATE, gmsk_frequency
from radiokit.ais.framing import frame_bits, nrzi
from radiokit.dsp.types import ComplexArray

__all__ = [
    "aid_message",
    "base_message",
    "class_a_message",
    "class_b_message",
    "extended_class_b_message",
    "modulate",
    "pack",
    "rescue_aircraft_message",
    "static_a_message",
    "static_b_messages",
]

_NO_LATITUDE, _NO_LONGITUDE = 91.0, 181.0


def pack(*fields: tuple[int, int]) -> bytes:
    """Join ``(value, bits)`` pairs, with zeros up to a whole byte."""
    value = bits = 0
    for number, size in fields:
        value = value << size | number & ((1 << size) - 1)
        bits += size
    fill = -bits % 8
    return (value << fill).to_bytes((bits + fill) // 8, "big")


def _text(text: str, characters: int) -> tuple[int, int]:
    value = 0
    for c in text.ljust(characters, "@")[:characters]:
        value = value << 6 | ord(c) & 0x3F
    return value, 6 * characters


def _position(
    latitude: float | None, longitude: float | None
) -> tuple[tuple[int, int], tuple[int, int]]:
    if latitude is None or longitude is None:
        latitude, longitude = _NO_LATITUDE, _NO_LONGITUDE
    return (round(longitude * 600_000), 28), (round(latitude * 600_000), 27)


def _speed(speed_kn: float | None, step: float = 0.1) -> tuple[int, int]:
    return (1023 if speed_kn is None else min(1022, round(speed_kn / step)), 10)


def _course(course: float | None) -> tuple[int, int]:
    return (3600 if course is None else round(course * 10) % 3600, 12)


def _heading(heading: float | None) -> tuple[int, int]:
    return (511 if heading is None else round(heading) % 360, 9)


def _edges(size: tuple[int, int, int, int]) -> tuple[tuple[int, int], ...]:
    return (size[0], 9), (size[1], 9), (size[2], 6), (size[3], 6)


def class_a_message(
    mmsi: int,
    latitude: float | None = None,
    longitude: float | None = None,
    *,
    speed_kn: float | None = None,
    course: float | None = None,
    heading: float | None = None,
    turn: float | None = None,
    status: int = 15,
    second: int = 60,
    kind: int = 1,
) -> bytes:
    """Messages 1, 2 and 3. ``turn`` is in degrees per minute."""
    rate = -128
    if turn is not None:
        rate = round(math.copysign(min(126.0, 4.733 * math.sqrt(abs(turn))), turn))
    return pack(
        (kind, 6), (0, 2), (mmsi, 30), (status, 4), (rate, 8), _speed(speed_kn), (0, 1),
        *_position(latitude, longitude), _course(course), _heading(heading), (second, 6), (0, 25),
    )  # fmt: skip


def base_message(
    mmsi: int,
    latitude: float | None = None,
    longitude: float | None = None,
    utc: tuple[int, int, int, int, int, int] = (0, 0, 0, 24, 60, 60),
) -> bytes:
    """Message 4."""
    year, month, day, hour, minute, second = utc
    return pack(
        (4, 6), (0, 2), (mmsi, 30), (year, 14), (month, 4), (day, 5), (hour, 5), (minute, 6),
        (second, 6), (0, 1), *_position(latitude, longitude), (0, 34),
    )  # fmt: skip


def static_a_message(
    mmsi: int,
    *,
    name: str = "",
    callsign: str = "",
    imo: int = 0,
    ship_type: int = 0,
    size: tuple[int, int, int, int] = (0, 0, 0, 0),
    eta: tuple[int, int, int, int] = (0, 0, 24, 60),
    draught_m: float = 0.0,
    destination: str = "",
) -> bytes:
    """Message 5. ``size``: meters to bow, stern, port and starboard."""
    month, day, hour, minute = eta
    return pack(
        (5, 6), (0, 2), (mmsi, 30), (0, 2), (imo, 30), _text(callsign, 7), _text(name, 20),
        (ship_type, 8), *_edges(size), (1, 4), (month, 4), (day, 5), (hour, 5), (minute, 6),
        (round(draught_m * 10), 8), _text(destination, 20), (0, 2),
    )  # fmt: skip


def rescue_aircraft_message(
    mmsi: int,
    latitude: float | None = None,
    longitude: float | None = None,
    *,
    altitude_m: int | None = None,
    speed_kn: float | None = None,
    course: float | None = None,
) -> bytes:
    """Message 9."""
    return pack(
        (9, 6), (0, 2), (mmsi, 30), (4095 if altitude_m is None else altitude_m, 12),
        _speed(speed_kn, 1.0), (0, 1), *_position(latitude, longitude), _course(course),
        (60, 6), (0, 34),
    )  # fmt: skip


def class_b_message(
    mmsi: int,
    latitude: float | None = None,
    longitude: float | None = None,
    *,
    speed_kn: float | None = None,
    course: float | None = None,
    heading: float | None = None,
) -> bytes:
    """Message 18."""
    return pack(
        (18, 6), (0, 2), (mmsi, 30), (0, 8), _speed(speed_kn), (0, 1),
        *_position(latitude, longitude), _course(course), _heading(heading), (60, 6), (0, 29),
    )  # fmt: skip


def extended_class_b_message(
    mmsi: int,
    latitude: float | None = None,
    longitude: float | None = None,
    *,
    speed_kn: float | None = None,
    course: float | None = None,
    heading: float | None = None,
    name: str = "",
    ship_type: int = 0,
    size: tuple[int, int, int, int] = (0, 0, 0, 0),
) -> bytes:
    """Message 19."""
    return pack(
        (19, 6), (0, 2), (mmsi, 30), (0, 8), _speed(speed_kn), (0, 1),
        *_position(latitude, longitude), _course(course), _heading(heading), (60, 6), (0, 4),
        _text(name, 20), (ship_type, 8), *_edges(size), (1, 4), (0, 7),
    )  # fmt: skip


def static_b_messages(
    mmsi: int,
    *,
    name: str = "",
    callsign: str = "",
    ship_type: int = 0,
    size: tuple[int, int, int, int] = (0, 0, 0, 0),
) -> tuple[bytes, bytes]:
    """The two parts of message 24."""
    head = (24, 6), (0, 2), (mmsi, 30)
    return (
        pack(*head, (0, 2), _text(name, 20)),
        pack(*head, (1, 2), (ship_type, 8), (0, 42), _text(callsign, 7), *_edges(size), (0, 6)),
    )


def aid_message(
    mmsi: int,
    latitude: float | None = None,
    longitude: float | None = None,
    *,
    name: str = "",
    aid_type: int = 0,
    size: tuple[int, int, int, int] = (0, 0, 0, 0),
    virtual: bool = False,
    off_position: bool | None = None,
) -> bytes:
    """Message 21. The name can have up to 34 characters."""
    return pack(
        (21, 6), (0, 2), (mmsi, 30), (aid_type, 5), _text(name, 20), (0, 1),
        *_position(latitude, longitude), *_edges(size), (1, 4),
        (60 if off_position is None else 0, 6), (bool(off_position), 1), (0, 8), (0, 1),
        (virtual, 1), (0, 2), _text(name[20:], len(name[20:])),
    )  # fmt: skip


def modulate(message: bytes, sample_rate: float, check: bytes | None = None) -> ComplexArray:
    """The transmission of a message, around 0 Hz and with amplitude 1.

    ``sample_rate`` has to be a multiple of the bit rate. The power rises before the training
    sequence and falls after the end flag, over 4 bits each. ``check`` replaces the checksum.
    """
    per_bit = round(sample_rate / BIT_RATE)
    if per_bit < 2 or abs(per_bit * BIT_RATE - sample_rate) > 1e-6 * sample_rate:
        raise ValueError(f"{sample_rate:g} S/s isn't a multiple of 9600 bit/s")
    ramp = 4 * per_bit
    frequency = np.pad(gmsk_frequency(nrzi(frame_bits(message, check)), per_bit), ramp)
    x = np.exp(2j * np.pi * np.cumsum(frequency) / sample_rate).astype(np.complex64)
    rise = np.sin(np.linspace(0, np.pi / 2, ramp)) ** 2
    x[:ramp] *= rise
    x[-ramp:] *= rise[::-1]
    return x
