"""Where a sonde will probably land, from nothing but what it has sent.

On its way up a sonde measures the wind at every altitude, and on its way down it drifts through the
same layers again. So this needs no forecast, and no internet. What is not known is drawn at random,
a thousand times (a Monte Carlo simulation): when the balloon bursts, how fast the sonde falls, how
the wind has changed since it was measured, and what it is in layers that nobody has heard about.
Where those thousand flights end shows not only the place, but also how sure that is.

The spreads of the random numbers were set with real flights and tested with 30 others: RS41-SG
from Janneby and Cabauw, https://doi.org/10.5281/zenodo.24111862 (CC BY 4.0). In them the wind at
an altitude changed by 0.6 m/s in minutes and by 1.6 m/s in two hours, and the speed of fall,
reduced to the density of the air at sea level, was 3 m/s, but between 2 and 5 from one flight to
another. They burst at 21 km, lower than most others. docs/ui.md says how well it works.

Terrain isn't known: the ground is where the sonde was first heard, if that was low and it was
rising, or else near sea level.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from scipy.special import ndtr, ndtri

from radiokit.dsp.types import Float64Array
from radiokit.rs41.calibration import standard_pressure

__all__ = ["Landing", "Sounding"]

Place = tuple[float, float]

#: Flights that are simulated.
_FLIGHTS = 1000
#: Thickness of a layer, and how many there are: up to 45 km.
_LAYER_M = 250.0
_LAYERS = 180
_KM = _LAYER_M / 1000
_EARTH_M = 6_371_000.0

#: Altitude of the burst. Large balloons of weather services reach 30 km and more, small ones 20.
_BURST_M, _BURST_SD_M, _HIGHEST_M = 28_000.0, 5_000.0, 42_000.0
#: How much the speed of climbing differs from what it was in the last minute (of 1).
_CLIMB_SD = 0.1
#: Speed of fall at sea level before anything is known about it. The logarithm has this spread.
_FALL_MS, _FALL_SD = 4.0, 0.5
#: The same per square root of km further down: the parachute twists, or what is left of the
#: balloon comes off.
_FALL_DRIFT = 0.09
#: How far the speed of the last minute is from that of the rest of the fall: in the end, and how
#: much more right after the burst. That fades in so many seconds. (The parachute may open late, or
#: what is left of the balloon may hold the sonde back at first.)
_FALL_DOUBT, _FALL_DOUBT_AT_FIRST, _FALL_SETTLES_S = 0.05, 0.3, 240.0

#: Change of the wind since it was measured, in m/s to the east and to the north each: the variance
#: at once and per hour, and the altitude in km over which changes are alike. (The flights named
#: above had 1 per hour in calm weeks. Comparisons of wind profilers with sondes found more.)
_CHANGE, _CHANGE_PER_H, _CHANGE_KM = 0.3, 1.5, 1.0
#: Spread of the wind far from any layer with a known one, and the distance in km that takes.
_UNKNOWN_MS, _UNKNOWN_KM = 8.0, 7.0
#: Near the ground the wind has this part of its speed higher up.
_GROUND_WIND = 0.4

#: Terrain is higher or lower than expected by this.
_GROUND_SD_M = 100.0
#: The place where it was first heard is near the ground if it is lower than this.
_LOW_M = 1500.0
#: Seconds of the last speed up or down that count, and how many are needed for an estimate.
_RECENT_S, _LEAST = 60, 10
#: Seconds of going up after which it isn't falling any more, or never was.
_RISING_S = 10.0
#: Seconds of falling after which it has burst.
_FALLING_S = 3.0
#: Slower than this is neither rising nor falling.
_LEVEL_MS = 1.0

_MIDDLES = (np.arange(_LAYERS) + 0.5) * _LAYER_M


@lru_cache(maxsize=1)
def _thinness() -> Float64Array:
    """How much faster than at sea level something falls in each layer: 1 / sqrt(density)."""
    edges = [standard_pressure(i * _LAYER_M) for i in range(_LAYERS + 1)]
    density = -np.diff(edges)  # the pressure falls by the weight of the air in a layer
    return np.asarray(np.sqrt(density[0] / density), np.float64)


@dataclass(frozen=True)
class _Chance:
    """The random numbers. Always the same ones, so an estimate changes only if the flight does.

    All have a spread of 1. The first index is the flight, then the direction (if any) and layer.
    """

    burst: Float64Array
    climb: Float64Array
    fall: Float64Array
    fall_drift: Float64Array
    ground: Float64Array
    change: Float64Array
    unknown: Float64Array


@lru_cache(maxsize=1)
def _chance() -> _Chance:
    rng = np.random.default_rng(41)

    def alike(over_km: float) -> Float64Array:
        """East and north for each layer; those near each other are similar."""
        x = rng.standard_normal((_FLIGHTS, 2, _LAYERS))
        keep = math.exp(-_KM / over_km)
        for i in range(1, _LAYERS):
            x[:, :, i] = keep * x[:, :, i - 1] + math.sqrt(1 - keep**2) * x[:, :, i]
        return x

    return _Chance(
        burst=(rng.permutation(_FLIGHTS) + 0.5) / _FLIGHTS,  # evenly from 0 to 1
        climb=rng.standard_normal(_FLIGHTS),
        fall=rng.standard_normal(_FLIGHTS),
        fall_drift=rng.standard_normal((_FLIGHTS, _LAYERS)),
        ground=rng.standard_normal(_FLIGHTS),
        change=alike(_CHANGE_KM),
        unknown=alike(_UNKNOWN_KM),
    )


@dataclass(frozen=True)
class Landing:
    """An estimate. Places are latitude and longitude in degrees.

    Attributes:
        place: The middle of the simulated landings.
        radius_km: 9 of 10 are within this distance of it.
        half, most: Outlines of the areas with 50% and 90% of them.
        points: Some of them.
        after_s: Seconds from the last position to the landing: earliest (1 of 10 is earlier),
            middle and latest.
        burst_m: Middle of the altitudes at which it bursts, or ``None`` if it has.
        wind_known: Which part of the time until the landing is spent in layers whose wind has been
            measured.
    """

    place: Place
    radius_km: float
    half: list[Place]
    most: list[Place]
    points: list[Place]
    after_s: tuple[float, float, float]
    burst_m: float | None
    wind_known: float


class Sounding:
    """What one sonde has told about the air it went through."""

    def __init__(self) -> None:
        self._sum = np.zeros((2, _LAYERS))
        self._count = np.zeros(_LAYERS)
        self._when = np.full(_LAYERS, -np.inf)
        self._layer = -1
        self._recent: deque[tuple[float, float, float]] = deque()  # time, altitude, climb
        self._fallen_s = self._risen_s = 0.0
        self._change: Float64Array = np.zeros(2)  # of the wind since the way up, lately
        self._before: Float64Array | None = None  # wind in this layer on the way up
        self._ground_m: float | None = None  # as far as it is known

    def add(self, now: float, altitude_m: float, wind: Place, climb_ms: float) -> None:
        """One frame. ``wind`` is the speed over the ground to the east and to the north in m/s."""
        layer = int(altitude_m // _LAYER_M)
        if self._ground_m is None:
            low = altitude_m < _LOW_M and climb_ms > -_LEVEL_MS
            self._ground_m = max(0.0, altitude_m) if low else 0.0
        if self._recent:
            passed = min(5.0, max(0.0, now - self._recent[-1][0]))
            if climb_ms < -_LEVEL_MS:
                self._fallen_s += passed
            # A sonde swings on its string, so a moment of going up doesn't mean anything.
            self._risen_s = self._risen_s + passed if climb_ms > _LEVEL_MS else 0.0
            if self._risen_s >= _RISING_S:
                self._fallen_s = 0.0
        self._recent.append((now, altitude_m, climb_ms))
        while now - self._recent[0][0] > _RECENT_S:
            self._recent.popleft()
        if not 0 <= layer < _LAYERS:
            return
        if layer != self._layer:
            self._leave()
            self._layer = layer
            # What was measured here on the way up is replaced, but tells how the wind has changed.
            known = self._count[layer] > 0
            self._before = self._sum[:, layer] / self._count[layer] if known else None
            self._sum[:, layer], self._count[layer] = 0.0, 0
        self._sum[:, layer] += wind
        self._count[layer] += 1
        self._when[layer] = now

    def _leave(self) -> None:
        if self._before is None or self._layer < 0:
            return
        change = self._sum[:, self._layer] / self._count[self._layer] - self._before
        if self._fallen_s > 0:
            keep = math.exp(-_KM / _CHANGE_KM)
            self._change = keep * self._change + (1 - keep) * change

    @property
    def falling(self) -> bool:
        """Whether it has burst."""
        return self._fallen_s >= _FALLING_S

    def _wind(self) -> tuple[Float64Array, Float64Array]:
        """The wind in each layer as far as known, and the distance in km to where it is known."""
        known = np.flatnonzero(self._count)
        measured = self._sum[:, known] / self._count[known]
        layers = np.arange(_LAYERS)
        wind = np.stack([np.interp(layers, known, m) for m in measured])
        below = layers < known[0]
        wind[:, below] *= _GROUND_WIND + (1 - _GROUND_WIND) * _MIDDLES[below] / _MIDDLES[known[0]]
        return wind, np.abs(layers[:, None] - known).min(axis=1) * _KM

    def landing(self, place: Place, altitude_m: float) -> Landing | None:
        """Simulate the rest of the flight from its last position, where it was last heard.

        ``None`` if it is neither rising nor falling, or too little is known.
        """
        climbs = [c for _, _, c in self._recent]
        if len(climbs) < _LEAST or not self._count.any():
            return None
        if not 0 <= altitude_m < _LAYERS * _LAYER_M - 1:
            return None
        falling = self.falling
        if not falling and float(np.mean(climbs)) < _LEVEL_MS:
            return None
        chance, now = _chance(), self._recent[-1][0]
        ground = np.clip((self._ground_m or 0.0) + _GROUND_SD_M * chance.ground, 0.0, altitude_m)

        # Up: how long it stays in each layer.
        bottoms = _MIDDLES - _LAYER_M / 2
        if falling:
            top = np.full(_FLIGHTS, altitude_m)
            up = np.zeros((_FLIGHTS, _LAYERS))
        else:
            least = ndtr((altitude_m - _BURST_M) / _BURST_SD_M)
            most = ndtr((_HIGHEST_M - _BURST_M) / _BURST_SD_M)
            share = least + (most - least) * chance.burst
            top = np.maximum(_BURST_M + _BURST_SD_M * ndtri(share), altitude_m)
            speed = float(np.mean(climbs)) * np.exp(_CLIMB_SD * chance.climb)
            up = _within(bottoms, np.full(_FLIGHTS, altitude_m), top) / speed[:, None]

        # Down. The thinner the air, the faster.
        fall, spread = self._fall()
        below = np.arange(_LAYERS) <= altitude_m // _LAYER_M if falling else np.ones(_LAYERS, bool)
        steps = _FALL_DRIFT * math.sqrt(_KM) * chance.fall_drift * below
        drift = np.cumsum(steps[:, ::-1], axis=1)[:, ::-1]  # from the top down
        speeds = np.exp(fall + spread * chance.fall[:, None] + drift) * _thinness()
        down = _within(bottoms, ground, top) / speeds

        # When it falls through a layer, and how old what is known about its wind is by then.
        middle_down = np.median(down, axis=0)
        later = np.median(up.sum(axis=1)) + np.cumsum(middle_down[::-1])[::-1] - middle_down / 2
        wind, distance = self._wind()
        measured = np.where(self._count > 0, self._when, now)
        age_h = np.maximum(0.0, now + later - measured) / 3600
        spread_ms = np.sqrt(_CHANGE + _CHANGE_PER_H * age_h)
        change = chance.change * spread_ms
        if falling:
            # Just below, the wind has changed as it has here.
            alike = np.exp(-np.maximum(0.0, altitude_m - _MIDDLES) / 1000 / _CHANGE_KM)
            change = change * np.sqrt(1 - alike**2) + self._change[:, None] * alike
        unknown = _UNKNOWN_MS * np.sqrt(1 - np.exp(-2 * distance / _UNKNOWN_KM))
        winds = wind + unknown * chance.unknown
        # Seen from the ground, something high up covers a little less.
        seen = _EARTH_M / (_EARTH_M + _MIDDLES)
        moved = np.einsum("fdl,fl->fd", winds * seen, up) + np.einsum(
            "fdl,fl->fd", (winds + change) * seen, down
        )

        after = up.sum(axis=1) + down.sum(axis=1)
        known = self._count > 0
        total = (up + down).sum()
        early, middle, late = np.percentile(after, [10, 50, 90])
        half, most = _outlines(moved)
        middle_m = np.median(moved, axis=0)
        return Landing(
            place=_places(place, middle_m[None])[0],
            radius_km=float(np.quantile(np.hypot(*(moved - middle_m).T), 0.9)) / 1000,
            half=_places(place, half),
            most=_places(place, most),
            points=_places(place, moved[:: _FLIGHTS // 50]),
            after_s=(float(early), float(middle), float(late)),
            burst_m=None if falling else float(np.median(top)),
            wind_known=float((up + down)[:, known].sum() / total) if total > 0 else 1.0,
        )

    def _fall(self) -> tuple[float, float]:
        """Logarithm of the speed of fall at sea level, and its spread."""
        prior, spread = math.log(_FALL_MS), _FALL_SD
        falls = [
            -climb / _thinness()[min(_LAYERS - 1, max(0, int(altitude // _LAYER_M)))]
            for _, altitude, climb in self._recent
            if climb < -_LEVEL_MS
        ]
        if not self.falling or not falls:
            return prior, spread
        measured = math.log(float(np.median(falls)))
        fading = math.exp(-self._fallen_s / _FALL_SETTLES_S)
        doubt = _FALL_DOUBT + _FALL_DOUBT_AT_FIRST * fading
        weight = spread**2 / (spread**2 + doubt**2)
        return prior + weight * (measured - prior), math.sqrt(weight) * doubt


def _within(bottoms: Float64Array, low: Float64Array, high: Float64Array) -> Float64Array:
    """How many meters of each layer are between ``low`` and ``high``, for each flight."""
    inside = np.minimum(bottoms + _LAYER_M, high[:, None]) - np.maximum(bottoms, low[:, None])
    return np.asarray(np.maximum(inside, 0.0), np.float64)


def _places(start: Place, meters: Float64Array) -> list[Place]:
    """Where one is after going so many meters to the east and north."""
    latitude = start[0] + np.degrees(meters[:, 1] / _EARTH_M)
    # Meridians get closer towards the poles: what counts is halfway.
    halfway = np.radians(np.clip((start[0] + latitude) / 2, -89, 89))
    longitude = start[1] + np.degrees(meters[:, 0] / _EARTH_M / np.cos(halfway))
    longitude = (longitude + 180) % 360 - 180
    return [
        (round(float(a), 4), round(float(b), 4))
        for a, b in zip(np.clip(latitude, -90, 90), longitude, strict=True)
    ]


def _outlines(moved: Float64Array) -> tuple[Float64Array, Float64Array]:
    """Ellipses in the shape of the cloud, as large as it takes to have 50% and 90% inside."""
    middle = np.median(moved, axis=0)
    # A meter is added to each direction, so that there always is a shape.
    size, axes = np.linalg.eigh(np.cov(moved.T) + np.eye(2))
    apart = np.sqrt((((moved - middle) @ axes) ** 2 / size).sum(axis=1))
    turn = np.linspace(0, 2 * np.pi, 36, endpoint=False)
    ring = (np.stack([np.cos(turn), np.sin(turn)], axis=1) * np.sqrt(size)) @ axes.T
    half, most = np.quantile(apart, [0.5, 0.9])
    return middle + half * ring, middle + most * ring
