"""Compact position reporting (CPR): how aircraft send positions in few bits.

The globe is divided into zones, and a message says where in its zone the aircraft is, but not in
which zone. "Even" and "odd" messages use zones of slightly different size, so one of each
gives the zone. After that, the last position is enough to know it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

__all__ = [
    "Cpr",
    "bearing_deg",
    "decode_near",
    "decode_pair",
    "decode_surface_pair",
    "distance_km",
    "encode",
    "longitude_zones",
]

_SCALE = 1 << 17
_EARTH_KM = 6371.0


@dataclass(frozen=True)
class Cpr:
    """An encoded position."""

    odd: bool
    lat: int
    lon: int
    surface: bool = False


def _transition(zones: int) -> float:
    """Latitude above which there are fewer than ``zones`` longitude zones."""
    a = 1 - math.cos(math.pi / 30)
    b = 1 - math.cos(2 * math.pi / zones)
    return math.degrees(math.acos(math.sqrt(a / b)))


#: For 59 zones, 58, ... 3. At exactly 87 degrees there are two.
_TRANSITIONS = [_transition(n) for n in range(59, 2, -1)]


def longitude_zones(lat: float) -> int:
    """NL: the number of (even) longitude zones at a latitude."""
    lat = abs(lat)
    if lat > 87:
        return 1
    for i, limit in enumerate(_TRANSITIONS):
        if lat < limit:
            return 59 - i
    return 2


def _wrap(lon: float) -> float:
    return (lon + 180) % 360 - 180


def _lat_step(odd: bool, surface: bool) -> float:
    return (90 if surface else 360) / (59 if odd else 60)


def _lon_step(lat: float, odd: bool, surface: bool) -> float:
    return (90 if surface else 360) / max(1, longitude_zones(lat) - odd)


def encode(lat: float, lon: float, odd: bool, surface: bool = False) -> Cpr:
    """Encode a position."""
    step = _lat_step(odd, surface)
    y = math.floor(_SCALE * ((lat % step) / step) + 0.5)
    rounded = step * (y / _SCALE + math.floor(lat / step))
    step = _lon_step(rounded, odd, surface)
    x = math.floor(_SCALE * ((lon % step) / step) + 0.5)
    return Cpr(odd, y % _SCALE, x % _SCALE, surface)


def _pair(
    even: Cpr, odd: Cpr, newer_odd: bool, span: float = 360, south: float = 0
) -> tuple[float, float] | None:
    """Decode a pair for zones that together cover ``span`` degrees, starting at ``south``."""
    ye, yo = even.lat / _SCALE, odd.lat / _SCALE
    j = math.floor(59 * ye - 60 * yo + 0.5)
    lat_even = south + span / 60 * (j % 60 + ye)
    lat_odd = south + span / 59 * (j % 59 + yo)
    if lat_even >= 270:
        lat_even -= 360
    if lat_odd >= 270:
        lat_odd -= 360
    if abs(lat_even) > 90 or abs(lat_odd) > 90:
        return None
    zones = longitude_zones(lat_even)
    if zones != longitude_zones(lat_odd):
        return None  # sent from either side of a zone border: wait for the next message
    xe, xo = even.lon / _SCALE, odd.lon / _SCALE
    m = math.floor(xe * (zones - 1) - xo * zones + 0.5)
    count = max(1, zones - newer_odd)
    lon = span / count * (m % count + (xo if newer_odd else xe))
    return (lat_odd if newer_odd else lat_even), _wrap(lon)


def decode_pair(even: Cpr, odd: Cpr, newer_odd: bool) -> tuple[float, float] | None:
    """Latitude and longitude at the time of the newer of two messages from the air.

    ``None`` if the two don't belong to the same zones.
    """
    return _pair(even, odd, newer_odd)


def decode_surface_pair(
    even: Cpr, odd: Cpr, newer_odd: bool, near: tuple[float, float], max_km: float
) -> tuple[float, float] | None:
    """Like :func:`decode_pair`, for aircraft on the ground.

    Their messages fit eight places on Earth, thousands of kilometers apart. ``near`` is where the
    receiver is; ``None`` if none of the places is within ``max_km``.
    """
    places = [
        (found[0], _wrap(found[1] + 90 * k))
        for south in (0, -90)
        if (found := _pair(even, odd, newer_odd, 90, south)) is not None
        for k in range(4)
    ]
    best = min(places, key=lambda p: distance_km(near, p), default=None)
    return best if best is not None and distance_km(near, best) <= max_km else None


def decode_near(cpr: Cpr, near: tuple[float, float]) -> tuple[float, float] | None:
    """Decode one message, given a position less than half a zone away.

    Half a zone is about 330 km for aircraft in the air and 80 km for those on the ground.
    """
    step = _lat_step(cpr.odd, cpr.surface)
    y = cpr.lat / _SCALE
    lat = step * (math.floor(0.5 + near[0] / step - y) + y)
    if abs(lat) > 90:
        return None
    step = _lon_step(lat, cpr.odd, cpr.surface)
    x = cpr.lon / _SCALE
    lon = step * (math.floor(0.5 + near[1] / step - x) + x)
    return lat, _wrap(lon)


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Distance along the Earth's surface between two ``(latitude, longitude)``."""
    la, lb = math.radians(a[0]), math.radians(b[0])
    dlon = math.radians(b[1] - a[1])
    h = math.sin((lb - la) / 2) ** 2 + math.cos(la) * math.cos(lb) * math.sin(dlon / 2) ** 2
    return 2 * _EARTH_KM * math.asin(math.sqrt(min(1.0, h)))


def bearing_deg(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Direction from ``a`` to ``b``, degrees clockwise from north."""
    la, lb = math.radians(a[0]), math.radians(b[0])
    dlon = math.radians(b[1] - a[1])
    y = math.sin(dlon) * math.cos(lb)
    x = math.cos(la) * math.sin(lb) - math.sin(la) * math.cos(lb) * math.cos(dlon)
    return math.degrees(math.atan2(y, x)) % 360
