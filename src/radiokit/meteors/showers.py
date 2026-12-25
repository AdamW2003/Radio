"""Meteor showers: when they are active, and when their radiant is above the horizon of a place.

All of this is calculated from published lists (``config/showers.toml``). None of it is received:
one receiver can't tell which shower an echo belongs to.
"""

from __future__ import annotations

import datetime as dt
import math
import tomllib
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from radiokit.meteors.sun import apex, horizontal, sun_longitude, when_sun_at

__all__ = ["CREDITS", "Outlook", "Shower", "Sky", "daily_rhythm", "load_showers", "outlook", "sky"]

#: What the publishers of the lists ask for.
CREDITS = (
    (
        "Source: International Meteor Organization (IMO) – www.imo.net",
        "https://www.imo.net/about/using-imo-data/",
    ),
    (
        "Meteor shower data provided by the International Astronomical Union (IAU) Meteor Data "
        "Center Shower Database.",
        "https://www.iaumeteordatacenter.org",
    ),
)

_YEAR = dt.timedelta(days=365.2422)
_STEP = dt.timedelta(minutes=10)
#: A radiant that stays below this brings few meteors.
_LOW_DEG = 10.0
#: The best hours are those in which its height counts for at least this much of the greatest.
_GOOD = 0.75


class Shower(BaseModel):
    """An entry of the list. The fields are explained there."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str
    number: int
    name: str
    active: tuple[float, float]
    peak: float
    radiant: tuple[float, float]
    drift: tuple[float, float]
    drift_from: Literal["mdc", "imo"]
    speed_km_s: float = Field(gt=10, lt=75)
    population: float | None = None
    zhr: float | None = None
    variable: bool = False
    daytime: bool = False

    def radiant_at(self, longitude: float) -> tuple[float, float]:
        """Right ascension and declination when the Sun is at ``longitude``."""
        away = (longitude - self.peak + 180) % 360 - 180
        ra, dec = self.radiant
        return (ra + away * self.drift[0]) % 360, max(-90, min(90, dec + away * self.drift[1]))


@cache
def load_showers() -> tuple[Shower, ...]:
    """The showers that come with radiokit, in order of their peak."""
    text = resources.files("radiokit.config").joinpath("showers.toml").read_text("utf-8")
    entries: dict[str, dict[str, Any]] = tomllib.loads(text)
    return tuple(Shower(**entry | {"code": code}) for code, entry in entries.items())


@dataclass(frozen=True)
class Sky:
    """The radiant in the sky of a place during 24 hours.

    Attributes:
        path: Unix time, azimuth and elevation, every ten minutes.
        best: Beginning and end of the hours in which it is highest, in Unix time. ``None`` if it
            stays low or doesn't rise.
    """

    path: tuple[tuple[float, float, float], ...]
    highest: float
    lowest: float
    best: tuple[float, float] | None


@dataclass(frozen=True)
class Outlook:
    """When a shower is active: now, or the next time."""

    shower: Shower
    begin: dt.datetime
    peak: dt.datetime
    end: dt.datetime

    def active(self, now: dt.datetime) -> bool:
        return self.begin <= now < self.end


def outlook(now: dt.datetime) -> list[Outlook]:
    """All showers: those that are active, and then the others by when they begin."""
    found = []
    for shower in load_showers():
        begin = when_sun_at(shower.active[0], now)
        end = _after(shower.active[1], begin)
        if end <= now:
            begin = when_sun_at(shower.active[0], begin + _YEAR)
        elif begin > now and _after(shower.active[1], begin - _YEAR) > now:
            begin = when_sun_at(shower.active[0], begin - _YEAR)  # still that of the year before
        found.append(
            Outlook(shower, begin, _after(shower.peak, begin), _after(shower.active[1], begin))
        )
    return sorted(found, key=lambda o: (not o.active(now), o.begin))


def _after(longitude: float, begin: dt.datetime) -> dt.datetime:
    """When the Sun is at ``longitude`` in the year after ``begin``."""
    ahead = (longitude - sun_longitude(begin)) % 360
    return when_sun_at(longitude, begin + ahead / 360 * _YEAR)


def sky(shower: Shower, latitude: float, longitude: float, begin: dt.datetime) -> Sky:
    """Where the radiant is seen during 24 hours from ``begin``, rounded down to ten minutes."""
    begin = begin.replace(minute=begin.minute // 10 * 10, second=0, microsecond=0)
    radiant = shower.radiant_at(sun_longitude(begin + dt.timedelta(hours=12)))
    path = []
    for k in range(145):
        when = begin + k * _STEP
        azimuth, elevation = horizontal(*radiant, latitude, longitude, when)
        path.append((when.timestamp(), round(azimuth, 1), round(elevation, 1)))
    heights = [e for _, _, e in path]
    highest = max(heights)
    best = None
    if highest >= _LOW_DEG:
        good = _GOOD * math.sin(math.radians(highest))
        # The good hours around the highest point may go beyond the 24 hours, so look at both sides.
        top = begin + heights.index(highest) * _STEP

        def edge(step: dt.timedelta) -> float:
            when = top
            for _ in range(72):
                _, elevation = horizontal(*radiant, latitude, longitude, when + step)
                if math.sin(math.radians(elevation)) < good:
                    break
                when += step
            return when.timestamp()

        best = (edge(-_STEP), edge(_STEP))
    return Sky(tuple(path), highest, min(heights), best)


def daily_rhythm(
    latitude: float, longitude: float, begin: dt.datetime
) -> tuple[tuple[float, float], ...]:
    """Height of the point that the Earth flies toward: Unix time and degrees, every half hour.

    Meteors that belong to no shower come mostly from its surroundings, as drops hit the front
    window of a car. So there are most when it is high, in the morning, and fewest when it is below
    the horizon, in the evening.
    """
    points = []
    for k in range(48):
        when = begin + dt.timedelta(minutes=30 * k)
        _, elevation = horizontal(*apex(when), latitude, longitude, when)
        points.append((when.timestamp(), round(elevation, 1)))
    return tuple(points)
