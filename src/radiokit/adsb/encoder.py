"""Make ADS-B messages, for the simulated radio and tests. radiokit never transmits."""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

from radiokit.adsb.cpr import encode
from radiokit.adsb.demod import crc24

__all__ = [
    "airspeed_message",
    "autopilot_message",
    "equipment_message",
    "half_bits",
    "identification_message",
    "position_message",
    "status_message",
    "velocity_message",
    "with_crc",
]


def with_crc(icao: int, me: int, df: int = 17, control: int = 5) -> bytes:
    """A complete message with the 56 bits ``me``."""
    head = bytes([df << 3 | control]) + icao.to_bytes(3, "big") + me.to_bytes(7, "big")
    return head + crc24(head).to_bytes(3, "big")


def identification_message(icao: int, callsign: str, category: str = "A0") -> bytes:
    """Callsign: up to eight capital letters, digits and spaces. Category: such as ``A3``."""
    me = "DCBA".index(category[0]) + 1 << 51 | int(category[1]) << 48
    for i, c in enumerate(callsign.ljust(8)):
        me |= (ord(c) & 0x3F) << 42 - 6 * i
    return with_crc(icao, me)


def position_message(icao: int, lat: float, lon: float, altitude_ft: float, odd: bool) -> bytes:
    """Position in the air with barometric altitude (-1000 to 50 175 ft)."""
    n = round((altitude_ft + 1000) / 25)
    altitude = (n & 0x7F0) << 1 | 0x10 | n & 0xF
    cpr = encode(lat, lon, odd)
    return with_crc(icao, 11 << 51 | altitude << 36 | odd << 34 | cpr.lat << 17 | cpr.lon)


def _vertical(rate_fpm: float) -> int:
    n = min(511, round(abs(rate_fpm) / 64) + 1)
    return (rate_fpm < 0) << 19 | n << 10


def velocity_message(
    icao: int, speed_kt: float, track_deg: float, rate_fpm: float, gnss_minus_baro_ft: float = 0
) -> bytes:
    """Speed and track over the ground (below 1000 kt)."""
    east = round(speed_kt * math.sin(math.radians(track_deg)))
    north = round(speed_kt * math.cos(math.radians(track_deg)))
    me = 19 << 51 | 1 << 48 | (east < 0) << 42 | (abs(east) + 1) << 32
    me |= (north < 0) << 31 | (abs(north) + 1) << 21
    me |= (gnss_minus_baro_ft < 0) << 7 | round(abs(gnss_minus_baro_ft) / 25) + 1
    return with_crc(icao, me | _vertical(rate_fpm))


def airspeed_message(icao: int, speed_kt: float, heading_deg: float, rate_fpm: float) -> bytes:
    """True airspeed (below 1000 kt) and heading."""
    heading = round(heading_deg % 360 * 1024 / 360) % 1024
    me = 19 << 51 | 3 << 48 | 1 << 42 | heading << 32 | 1 << 31 | (round(speed_kt) + 1) << 21
    return with_crc(icao, me | _vertical(rate_fpm))


def status_message(icao: int, squawk: str, emergency: int = 0) -> bytes:
    """Squawk: four digits from 0 to 7. Emergency: 0 is none."""
    code = 0
    for digit, bits in zip(squawk, ((11, 9, 7), (5, 3, 1), (12, 10, 8), (4, 2, 0)), strict=True):
        for i, bit in enumerate(bits):
            code |= (int(digit) >> i & 1) << bit
    return with_crc(icao, 28 << 51 | 1 << 48 | emergency << 45 | code << 32)


def autopilot_message(
    icao: int,
    altitude_ft: float,
    pressure_hpa: float,
    heading_deg: float,
    by_computer: bool = False,
) -> bytes:
    """What the autopilot is set to. It is on, and so is collision avoidance."""
    me = 29 << 51 | 1 << 49 | by_computer << 47 | (round(altitude_ft / 32) + 1) << 36
    me |= (round((pressure_hpa - 800) / 0.8) + 1) << 27
    me |= 1 << 26 | round(heading_deg % 360 * 512 / 360) % 512 << 17
    return with_crc(icao, me | 9 << 13 | 1 << 9 | 1 << 8 | 1 << 3)


def equipment_message(icao: int, version: int = 2, accuracy: int = 9) -> bytes:
    """Edition of the standard, and category of accuracy (NACp)."""
    return with_crc(icao, 31 << 51 | version << 13 | accuracy << 8)


def half_bits(message: bytes) -> NDArray[np.bool_]:
    """Whether the transmitter is on, for each half microsecond of preamble and message."""
    bits = np.unpackbits(np.frombuffer(message, np.uint8)).astype(bool)
    out = np.zeros(16 + 2 * bits.size, bool)
    out[[0, 2, 7, 9]] = True
    out[16::2] = bits
    out[17::2] = ~bits
    return out
