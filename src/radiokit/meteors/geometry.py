"""Which transmitter suits a place, and which part of the sky it lights up there.

Everything here is calculated from positions, without asking anyone: whether the horizon hides the
transmitter, and which part of the layer where meteors burn up both ends can see. It says nothing
about how strong the transmitter is, or about hills and houses.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass

import numpy as np

from radiokit.adsb.cpr import bearing_deg, distance_km
from radiokit.dsp.types import Float64Array
from radiokit.meteors.transmitters import Transmitter

__all__ = ["Area", "Prospect", "dipole_leg_m", "prospect", "rank", "reflection_area"]

Place = tuple[float, float]

_EARTH_KM = 6371.0
#: Most meteors that radio hears burn up around this height.
METEOR_HEIGHT_KM = 100.0
#: Lower than this, hills, houses and the ground are in the way.
_LOWEST_DEG = 3.0
#: Closer than this, the signal itself may be received all the time: the horizon doesn't hide a high
#: mast yet...
_DIRECT_KM = 100.0
#: ...and up to here, the lower air scatters enough of a strong one.
_SCATTER_KM = 300.0
_SPACING_KM = 50.0


def dipole_leg_m(freq: float) -> float:
    """Length of each half of a dipole: a quarter of the wavelength, less 5% for real wires."""
    return 0.95 * 299_792_458.0 / freq / 4


def _reach_km() -> float:
    """How far away on the ground a meteor may be to be just above the lowest elevation."""
    low = math.radians(_LOWEST_DEG)
    angle = math.acos(_EARTH_KM * math.cos(low) / (_EARTH_KM + METEOR_HEIGHT_KM)) - low
    return _EARTH_KM * angle


_REACH_KM = _reach_km()


@dataclass(frozen=True)
class Area:
    """The part of the Earth above which a meteor can reflect a transmitter to a place.

    Attributes:
        size_km2: How large it is.
        part: The same as a part of all the sky that the place sees at that height.
        center: Its middle.
        outline: A line around it, as latitudes and longitudes.
    """

    size_km2: float
    part: float
    center: Place
    outline: tuple[Place, ...]


@dataclass(frozen=True)
class Prospect:
    """How well a transmitter suits a place.

    Attributes:
        score: For ranking: higher is better, and 0 is useless.
        sentence: Why, in plain words and without anything that tells where the place is.
        distance_km, bearing_deg: To the transmitter.
        face_deg: Where to point the broad side of the antenna, or ``None`` if it doesn't matter.
    """

    transmitter: Transmitter
    score: float
    sentence: str
    distance_km: float | None = None
    bearing_deg: float | None = None
    face_deg: float | None = None
    area: Area | None = None


def _vectors(latitudes: Float64Array, longitudes: Float64Array) -> Float64Array:
    la, lo = np.radians(latitudes), np.radians(longitudes)
    return np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], axis=-1)


def _destination(start: Place, bearing: float, distance: float) -> Place:
    la, lo, b = math.radians(start[0]), math.radians(start[1]), math.radians(bearing)
    d = distance / _EARTH_KM
    lat = math.asin(math.sin(la) * math.cos(d) + math.cos(la) * math.sin(d) * math.cos(b))
    lon = lo + math.atan2(
        math.sin(b) * math.sin(d) * math.cos(la), math.cos(d) - math.sin(la) * math.sin(lat)
    )
    return math.degrees(lat), (math.degrees(lon) + 540) % 360 - 180


def _in_beam(beam: tuple[float, float] | None, bearing: float) -> bool:
    if beam is None:
        return True
    width = (beam[1] - beam[0]) % 360 or 360.0
    return (bearing - beam[0]) % 360 <= width


def reflection_area(
    here: Place, there: Place, beam: tuple[float, float] | None = None
) -> Area | None:
    """Above which part of the Earth a meteor is seen from both places and lit by the beam."""

    def inside(point: Place) -> bool:
        return (
            distance_km(here, point) <= _REACH_KM
            and distance_km(there, point) <= _REACH_KM
            and _in_beam(beam, bearing_deg(there, point))
        )

    if distance_km(here, there) >= 2 * _REACH_KM:
        return None
    rings = np.arange(_SPACING_KM / 2, _REACH_KM, _SPACING_KM)
    points: list[Place] = []
    total = 0
    for ring in rings:
        count = max(6, round(2 * math.pi * ring / _SPACING_KM))
        total += count
        ring_points = (_destination(here, 360 * k / count, float(ring)) for k in range(count))
        points += [p for p in ring_points if inside(p)]
    if not points:
        return None
    middle = _vectors(np.array([p[0] for p in points]), np.array([p[1] for p in points])).mean(0)
    middle /= np.linalg.norm(middle)
    center = (
        math.degrees(math.asin(float(middle[2]))),
        math.degrees(math.atan2(float(middle[1]), float(middle[0]))),
    )
    start = min(points, key=lambda p: distance_km(p, center))
    outline = tuple(_edge(inside, start, 5.0 * k) for k in range(72))
    return Area(len(points) * _SPACING_KM**2, len(points) / total, center, outline)


def _edge(inside: Callable[[Place], bool], start: Place, bearing: float) -> Place:
    """Where one leaves the area, going from ``start`` in a direction."""
    near, far = 0.0, 0.0
    while inside(_destination(start, bearing, far + 100)) and far < 2 * _REACH_KM:
        far += 100
    near, far = far, far + 100
    for _ in range(7):
        middle = (near + far) / 2
        if inside(_destination(start, bearing, middle)):
            near = middle
        else:
            far = middle
    lat, lon = _destination(start, bearing, near)
    return round(lat, 2), round(lon, 2)


def prospect(transmitter: Transmitter, here: Place) -> Prospect:
    """How well ``transmitter`` suits a place."""
    there = transmitter.position
    if there is None:
        return Prospect(
            transmitter, 0.01, "Its position isn't known, so nothing can be calculated."
        )
    distance, bearing = distance_km(here, there), bearing_deg(here, there)
    area = reflection_area(here, there, transmitter.beam)
    face: float | None = None
    if area is not None and distance_km(here, area.center) > 100:
        face = bearing_deg(here, area.center)

    def result(score: float, sentence: str) -> Prospect:
        if not transmitter.on_air:
            return Prospect(
                transmitter, 0.0, "Reported as switched off.", distance, bearing, face, area
            )
        return Prospect(transmitter, score, sentence, distance, bearing, face, area)

    if distance < _DIRECT_KM:
        return result(
            0.02, "Too close: the horizon hardly hides it, so its own signal may cover the echoes."
        )
    if area is None:
        if transmitter.beam and reflection_area(here, there) is not None:
            return result(
                0.01,
                "Its beam points away from the part of the sky that you both see, so echoes are "
                "weak at best.",
            )
        return result(
            0.0, "Too far away: where meteors burn up, there is no part of the sky you both see."
        )
    share = "a large" if area.part >= 0.3 else "a fair" if area.part >= 0.12 else "only a small"
    beamed = " within its beam" if transmitter.beam else ""
    if distance < _SCATTER_KM:
        return result(
            area.part / 2,
            f"You both see {share} part of the sky where meteors burn up{beamed}, but it is so "
            "close that you may hear it weakly all the time.",
        )
    return result(
        area.part,
        f"The horizon hides it, and you both see {share} part of the sky where meteors burn up"
        f"{beamed}.",
    )


def rank(transmitters: Iterable[Transmitter], here: Place) -> list[Prospect]:
    """The transmitters, the most suitable first."""
    return sorted((prospect(t, here) for t in transmitters), key=lambda p: -p.score)
