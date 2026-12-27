"""Between places on the WGS84 ellipsoid and the coordinates that sondes send (ECEF).

ECEF has its origin in the middle of the Earth, x towards 0° N 0° E, y towards 0° N 90° E and z
towards the north pole, all in meters. Heights are above the ellipsoid. The sea is up to about
100 m above or below that.
"""

from __future__ import annotations

import math

__all__ = ["elevation_deg", "from_ecef", "local_velocity", "to_ecef"]

Vector = tuple[float, float, float]

_A = 6378137.0
_F = 1 / 298.257223563
_E2 = _F * (2 - _F)


def to_ecef(latitude: float, longitude: float, height_m: float) -> Vector:
    """From degrees and meters."""
    lat, lon = math.radians(latitude), math.radians(longitude)
    n = _A / math.sqrt(1 - _E2 * math.sin(lat) ** 2)
    across = (n + height_m) * math.cos(lat)
    return (
        across * math.cos(lon),
        across * math.sin(lon),
        (n * (1 - _E2) + height_m) * math.sin(lat),
    )


def from_ecef(x: float, y: float, z: float) -> Vector:
    """Latitude and longitude in degrees, and height in meters."""
    across = math.hypot(x, y)
    lat = math.atan2(z, across * (1 - _E2))
    for _ in range(5):  # each round makes the error several hundred times smaller
        n = _A / math.sqrt(1 - _E2 * math.sin(lat) ** 2)
        lat = math.atan2(z + _E2 * n * math.sin(lat), across)
    n = _A / math.sqrt(1 - _E2 * math.sin(lat) ** 2)
    # (Unlike the usual formula, this one also works at the poles.)
    height = across * math.cos(lat) + z * math.sin(lat) - _A**2 / n
    return math.degrees(lat), math.degrees(math.atan2(y, x)), height


def local_velocity(latitude: float, longitude: float, velocity: Vector) -> Vector:
    """A velocity (or direction) in ECEF as seen at a place: to the east, to the north and up."""
    lat, lon = math.radians(latitude), math.radians(longitude)
    x, y, z = velocity
    outward = x * math.cos(lon) + y * math.sin(lon)
    return (
        y * math.cos(lon) - x * math.sin(lon),
        z * math.cos(lat) - outward * math.sin(lat),
        outward * math.cos(lat) + z * math.sin(lat),
    )


def elevation_deg(here: Vector, there: Vector) -> float:
    """Angle above the horizon at which ``there`` is seen, both as latitude, longitude, height."""
    a, b = to_ecef(*here), to_ecef(*there)
    east, north, up = local_velocity(here[0], here[1], (b[0] - a[0], b[1] - a[1], b[2] - a[2]))
    return math.degrees(math.atan2(up, math.hypot(east, north)))
