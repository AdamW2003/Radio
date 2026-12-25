"""Where on the ground each point of a weather image is, and where in the image a place is.

The instrument (MSU-MR) looks straight down and turns a mirror across the direction of flight, 6.5
times a second, over 110 degrees. So each line of an image is a strip of ground to both sides of the
satellite's path, and the flight adds the next one. From the time of a line and the orbit follows
where the satellite was, and from the angle of a pixel where it looked.

**Geometry.** SatDump has measured small corrections for each satellite, such as how the instrument
is tilted, and stores those it knows with the images. The same model is used here with the same
numbers (its ``raytrace_to_earth`` and ``NormalLineSatProj``). They differ between its versions,
by up to 45 km for Meteor-M N2-3, so the position has to be checked against coastlines, which is
what :func:`compare_with_coast` does.

**Line times** are sent once per strip of eight lines, and some are lost or wrong. Since the mirror
turns evenly, a straight line through them gives the time of every line.

Everything is calculated with points and directions in space, fixed to the turning Earth. Nothing
special therefore happens at the poles or at the 180th meridian.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, Field

from radiokit.server.orbit import Orbit, to_skyfield
from radiokit.server.satdump import LINES_PER_STRIP

__all__ = [
    "Comparison",
    "Geometry",
    "Swath",
    "SwathError",
    "compare_with_coast",
    "read_coast",
    "to_space",
]

Floats = NDArray[np.float64]

WIDTH = 1568
#: One turn of the mirror, seconds.
LINE_S = 1 / 6.5
_STRIP_S = LINES_PER_STRIP * LINE_S
#: The time of a strip belongs to this one of its lines (as in SatDump).
_TIMED_LINE = 4
#: Times farther than this from the straight line through them are wrong.
_TIME_ERROR_S = 0.5
#: Tilt that SatDump adds for all instruments of this kind, degrees.
_COMMON_ROLL = -0.06

#: Orbit data farther from the time of the image than this could be off by many kilometers.
_MAX_AGE = dt.timedelta(days=14)

# The Earth (WGS84), km.
_A = 6378.137
_B = 6356.752314245
_E2 = 1 - (_B / _A) ** 2

#: Lines between two calculated positions of the satellite. In between, 25 m are lost at most.
_KNOT = 32
#: Positions are calculated for this many lines before the first and after the last.
_MARGIN = 640


class SwathError(Exception):
    """An image can't be placed on the map; the message is for the user."""


class Geometry(BaseModel):
    """How the instrument looks, in degrees and seconds. SatDump's names are in brackets."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    #: Angle that a line covers (scan_angle).
    scan: float = Field(default=110.1, ge=90, le=130)
    #: To the left of the direction of flight (roll_offset).
    roll: float = Field(default=0.0, ge=-10, le=10)
    #: Forward (pitch_offset).
    pitch: float = Field(default=0.0, ge=-10, le=10)
    #: Turned about the vertical (yaw_offset).
    yaw: float = Field(default=0.0, ge=-10, le=10)
    #: Added to the times (timestamp_offset).
    delay_s: float = Field(default=0.0, ge=-10, le=10)

    @classmethod
    def read(cls, config: Any) -> Geometry | None:
        """From the ``projection_cfg`` of SatDump's products, if it is of the known kind."""
        if not isinstance(config, dict) or config.get("type") != "normal_single_line":
            return None
        names = {
            "scan": "scan_angle",
            "roll": "roll_offset",
            "pitch": "pitch_offset",
            "yaw": "yaw_offset",
            "delay_s": "timestamp_offset",
        }
        try:
            return cls.model_validate({k: config[v] for k, v in names.items() if v in config})
        except ValueError:
            return None


def to_space(latitude: Any, longitude: Any) -> Floats:
    """Points at sea level, in degrees, as x, y and z in km (last axis), fixed to the Earth."""
    la, lo = np.radians(latitude), np.radians(longitude)
    n = _A / np.sqrt(1 - _E2 * np.sin(la) ** 2)
    x, y = n * np.cos(la) * np.cos(lo), n * np.cos(la) * np.sin(lo)
    return np.stack([x, y, n * (1 - _E2) * np.sin(la)], axis=-1)


def _to_degrees(points: Floats) -> tuple[Floats, Floats]:
    """Latitude and longitude of points at sea level."""
    x, y, z = np.moveaxis(points, -1, 0)
    return np.degrees(np.arctan2(z, (1 - _E2) * np.hypot(x, y))), np.degrees(np.arctan2(y, x))


def _dot(a: Floats, b: Floats) -> Floats:
    return np.asarray(np.einsum("...i,...i->...", a, b))


def _unit(a: Floats) -> Floats:
    return np.asarray(a / np.linalg.norm(a, axis=-1, keepdims=True))


def _turn(a: Floats, axis: Floats, degrees: float) -> Floats:
    """Turn vectors about axes of length 1 (Rodrigues' formula)."""
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    along = _dot(a, axis)[..., None] * axis
    return along + (a - along) * c + np.cross(axis, a) * s


def _fit_times(times: Sequence[float | None]) -> tuple[float, float]:
    """The straight line through the times of the strips: that of strip 0, and seconds per strip."""
    known = [(i, t) for i, t in enumerate(times) if t is not None]
    if len(known) < 2:
        raise SwathError("The image has no times.")
    index, value = np.array(known, dtype=float).T
    # Most of them are right, so the middle one of their distances to the known pace is.
    first = float(np.median(value - index * _STRIP_S))
    good = np.abs(value - index * _STRIP_S - first) < _TIME_ERROR_S
    if good.sum() < max(2, len(known) / 2):
        raise SwathError("The times in the image contradict each other.")
    if np.ptp(index[good]) >= 100:  # long enough to measure the pace better than it is known
        pace, first = np.polyfit(index[good], value[good] - value[0], 1)
        if abs(pace / _STRIP_S - 1) < 2e-3:
            return float(first + value[0]), float(pace)
    return float(np.mean(value[good] - index[good] * _STRIP_S)), _STRIP_S


@dataclass(frozen=True)
class _Frames:
    """Where the satellite is and how the instrument looks, for some lines."""

    place: Floats
    #: Direction of flight, and the other two of the mirror's plane: about down, and to the left.
    ahead: Floats
    down: Floats
    left: Floats
    #: The line of sight isn't quite at right angles to the direction of flight.
    lean: Floats


class Swath:
    """The ground that an image shows.

    Args:
        orbit: Of the satellite, from about the time of the image.
        times: Of each strip of lines, seconds since 1970, or ``None``.
        lines: Height of the image.

    Raises:
        SwathError: The times or the orbit are no use.
    """

    def __init__(
        self,
        orbit: Orbit,
        times: Sequence[float | None],
        lines: int,
        geometry: Geometry | None = None,
    ) -> None:
        self.geometry = geometry or Geometry()
        self.lines = lines
        first, pace = _fit_times(times)
        self._line_s = pace / LINES_PER_STRIP
        self._first = first - _TIMED_LINE * self._line_s
        if abs(self.time(lines / 2) - orbit.epoch) > _MAX_AGE:
            raise SwathError("The orbit data is not from the time of the image.")
        self._knots = np.arange(-_MARGIN, lines + _MARGIN + _KNOT, _KNOT, dtype=float)
        self._states = self._follow(orbit)

    def time(self, line: float) -> dt.datetime:
        """When a line was scanned, by the satellite's clock."""
        return dt.datetime.fromtimestamp(self._first + line * self._line_s, dt.UTC)

    def _follow(self, orbit: Orbit) -> _Frames:
        """The satellite and its axes at the knots."""
        from skyfield.api import wgs84
        from skyfield.framelib import itrs

        g = self.geometry
        at = to_skyfield([self.time(k) + dt.timedelta(seconds=g.delay_s) for k in self._knots])
        geocentric = orbit.satellite.at(at)
        turn = itrs.rotation_at(at)
        place = np.einsum("ijt,jt->ti", turn, geocentric.position.km)
        # As seen from the stars: the satellite doesn't turn with the Earth.
        speed = np.einsum("ijt,jt->ti", turn, geocentric.velocity.km_per_s)
        if not np.isfinite(place).all() or np.linalg.norm(place, axis=1).min() < _A + 100:
            raise SwathError("The orbit data is no use for the time of the image.")
        below = wgs84.geographic_position_of(geocentric)
        nadir = _unit(to_space(below.latitude.degrees, below.longitude.degrees) - place)
        ahead = _turn(_unit(speed), nadir, g.yaw)
        right = _unit(_turn(ahead, nadir, 90))
        lean = _dot(nadir, ahead)
        down = _unit(nadir - lean[:, None] * ahead)
        left = np.cross(ahead, down)
        ahead, down, left = (_turn(a, right, g.pitch) for a in (ahead, down, left))
        return _Frames(place, ahead, down, left, lean)

    def _frames(self, line: Floats) -> _Frames:
        """The satellite and its axes for any lines, from the knots around them."""
        s = np.clip((line - self._knots[0]) / _KNOT, 0, len(self._knots) - 1.001)
        i = s.astype(int)
        f = (s - i)[..., None]

        def between(a: Floats) -> Floats:
            return np.asarray(a[i] * (1 - f) + a[i + 1] * f)

        k = self._states
        lean = between(k.lean[:, None])[..., 0]
        ahead, down, left = (_unit(between(a)) for a in (k.ahead, k.down, k.left))
        return _Frames(between(k.place), ahead, down, left, lean)

    def _angle(self, x: Any) -> Floats:
        """Of a pixel, to the left of straight down, radians."""
        g = self.geometry
        off = (np.asarray(x, float) - (WIDTH / 2 - 1)) / WIDTH * g.scan
        return np.asarray(np.radians(off + g.roll + _COMMON_ROLL))

    def ground(self, x: Any, line: Any) -> tuple[Floats, Floats]:
        """Latitude and longitude of points of the image. NaN if they are past the horizon."""
        x, line = np.broadcast_arrays(np.asarray(x, float), np.asarray(line, float))
        f, a = self._frames(line), self._angle(x)
        across = np.sqrt(1 - f.lean**2)
        look = f.lean[..., None] * f.ahead + across[..., None] * (
            np.cos(a)[..., None] * f.down + np.sin(a)[..., None] * f.left
        )
        # Where that meets the Earth, stretched to a sphere.
        stretch = np.array([1, 1, _A / _B])
        p, d = f.place * stretch, look * stretch
        aa, bb, cc = _dot(d, d), _dot(p, d), _dot(p, p) - _A**2
        root = bb**2 - aa * cc
        with np.errstate(invalid="ignore"):
            distance = np.where(root >= 0, (-bb - np.sqrt(root)) / aa, np.nan)
        return _to_degrees(f.place + distance[..., None] * look)

    def find(self, points: Floats) -> tuple[Floats, Floats]:
        """Pixel and line at which the image shows points (from :func:`to_space`).

        NaN if they aren't in it. This is :meth:`ground` the other way round.
        """
        from scipy.spatial import cKDTree

        # Most coasts of the world were never above the horizon: leave them out first.
        path = self._states.place
        horizon = float(np.sqrt(np.max(_dot(path, path)) - _B**2))
        between = float(np.max(np.linalg.norm(np.diff(path, axis=0), axis=1)))
        nearest = cKDTree(path).query(points, distance_upper_bound=horizon + between)[0]
        far = np.asarray(nearest == np.inf)
        x, line = np.full(far.shape, np.nan), np.full(far.shape, np.nan)
        x[~far], line[~far] = self._find(points[~far])
        return x, line

    def _find(self, points: Floats) -> tuple[Floats, Floats]:
        line = np.full(points.shape[:-1], self.lines / 2)
        for _ in range(8):
            f = self._frames(line)
            d = points - f.place
            missing = _dot(d, f.ahead) - f.lean * np.linalg.norm(d, axis=-1)
            # The satellite flies on, and turns down with the Earth's curve.
            radius = np.linalg.norm(f.place, axis=-1)
            speed = 7.4 * (1 - np.clip(_dot(d, f.down) / radius, -0.5, 0.5))
            line = np.clip(line + missing / speed / self._line_s, self._knots[0], self._knots[-1])
        f = self._frames(line)
        d = points - f.place
        close = np.abs(_dot(d, f.ahead) - f.lean * np.linalg.norm(d, axis=-1)) < 0.5
        g = self.geometry
        off = np.degrees(np.arctan2(_dot(d, f.left), _dot(d, f.down))) - g.roll - _COMMON_ROLL
        x = off / g.scan * WIDTH + WIDTH / 2 - 1
        facing = _dot(d, points) < 0  # and not on the far side of the Earth
        inside = (x > -0.5) & (x < WIDTH - 0.5) & (line > -0.5) & (line < self.lines - 0.5)
        ok = close & facing & inside
        return np.where(ok, x, np.nan), np.where(ok, line, np.nan)

    def mesh(self) -> dict[str, Any]:
        """Places of a grid of points, close enough for straight lines between them.

        ``x`` and ``y`` are edges between pixels, so that the grid covers the whole image.
        ``points`` has latitude and longitude for each, line by line.
        """
        # Finer at the sides, where the ground curves away.
        side = [*range(0, 200, 8), *range(200, 400, 16)]
        xs = np.array([*side, *range(400, WIDTH - 399, 32), *(WIDTH - x for x in reversed(side))])
        ys = np.unique(np.append(np.arange(0, self.lines, _KNOT), self.lines))
        latitude, longitude = self.ground(xs[None, :] - 0.5, ys[:, None] - 0.5)
        table = np.stack([latitude, longitude], axis=-1).round(4)
        points = [[None if math.isnan(a) else [a, b] for a, b in row] for row in table.tolist()]
        return {"x": xs.tolist(), "y": ys.tolist(), "points": points}


# -- comparison with the map ---------------------------------------------------------------------
@dataclass(frozen=True)
class Comparison:
    """How far coastlines in an image are from where the map has them."""

    #: Pixels and lines by which the image would have to be read farther right and farther down.
    dx: int
    dy: int
    error_km: float
    #: Parts of it: to the side of the satellite's path, and along it.
    across_km: float
    along_km: float


#: Largest errors looked for, in pixels and lines. Both are about 1 km in the middle.
_REACH_X, _REACH_Y = 40, 64
#: Only the middle part of each line: farther out, pixels are large and coasts look flat.
_USED = 0.36
_MIN_POINTS = 400
#: How far the best match has to stand out from the others, in standard deviations.
_CLEAR = 6.0


def read_coast(path: Path) -> Floats:
    """Points about 1 km apart on the coastlines of the browser's map (``map-fine.json``).

    Raises:
        OSError, ValueError: Not such a file.
    """
    data = json.loads(path.read_text("utf-8"))
    parts = []
    for line in data["coast"]:
        corners = np.cumsum(np.reshape(line, (-1, 2)), axis=0) / data["scale"]
        points = to_space(corners[:, 1], corners[:, 0])
        steps = np.maximum(1, np.linalg.norm(np.diff(points, axis=0), axis=1).round()).astype(int)
        index = np.repeat(np.arange(len(steps)), steps)
        into = (np.arange(steps.sum()) - np.repeat(np.cumsum(steps) - steps, steps)) / steps[index]
        parts.append(points[index] + into[:, None] * (points[index + 1] - points[index]))
    return np.concatenate(parts)


def _edges(image: NDArray[Any]) -> Floats:
    """How sharply the brightness changes at each pixel, compared with the surroundings."""
    from scipy import ndimage

    gray = image.astype(np.float32)
    empty = np.asarray(~image.any(axis=1))
    missing = np.zeros(image.shape, bool)
    missing[empty] = True
    if empty.any() and not empty.all():  # no edges where lines are missing
        rows = np.arange(len(empty))
        nearest = np.interp(rows, rows[~empty], rows[~empty]).round().astype(int)
        gray = gray[nearest]
    smooth = ndimage.gaussian_filter(gray, 1.2)
    slope = np.hypot(ndimage.sobel(smooth, 0), ndimage.sobel(smooth, 1))
    usual = ndimage.uniform_filter(slope, 41) + 1e-3 * (float(slope.mean()) + 1e-6)
    edges = np.minimum(slope / usual, 3.0)
    edges[ndimage.binary_dilation(missing, iterations=4)] = 1.0
    return np.asarray(edges, np.float64)


def compare_with_coast(image: NDArray[Any], swath: Swath, coast: Floats) -> Comparison | None:
    """Find the shift at which coastlines fit best to edges in the image.

    Clouds have edges as well, and hide coasts. If no shift stands out, or there is hardly any
    coast, the answer is ``None``: nothing can be said.

    Args:
        image: Brightness, one byte per pixel.
        coast: Points on coastlines about 1 km apart, from :func:`read_coast`.
    """
    from scipy import fft

    x, y = swath.find(coast)
    middle = np.abs(x - WIDTH / 2) < _USED * WIDTH  # (False for NaN)
    marks = np.zeros(image.shape, bool)
    marks[np.rint(y[middle]).astype(int), np.rint(x[middle]).astype(int)] = True
    marks[~image.any(axis=1)] = False
    rows = np.nonzero(marks)[0]
    if rows.size < _MIN_POINTS:
        return None
    edges = np.pad(_edges(image), ((_REACH_Y, _REACH_Y), (_REACH_X, _REACH_X)), constant_values=1)
    shape = (2 * _REACH_Y + 1, 2 * _REACH_X + 1)
    # The mean of the edges at all coast points, for each shift: a correlation.
    size = [fft.next_fast_len(n, real=True) for n in edges.shape]
    spectrum = fft.rfft2(edges.astype(np.float32), size)
    spectrum *= np.conj(fft.rfft2(marks.astype(np.float32), size))
    score = fft.irfft2(spectrum, size)[: shape[0], : shape[1]] / rows.size
    best_y, best_x = np.unravel_index(int(np.argmax(score)), shape)
    others = np.ones(shape, bool)
    others[max(0, best_y - 8) : best_y + 9, max(0, best_x - 8) : best_x + 9] = False
    height = (score[best_y, best_x] - score[others].mean()) / score[others].std()
    dx, dy = int(best_x) - _REACH_X, int(best_y) - _REACH_Y
    if height < _CLEAR or abs(dx) == _REACH_X or abs(dy) == _REACH_Y:
        return None

    at = float(np.median(rows))

    def distance(right: int, down: int) -> float:
        a, b = (to_space(*swath.ground(WIDTH / 2 + r, at + d)) for r, d in ((0, 0), (right, down)))
        return float(np.linalg.norm(a - b))

    return Comparison(dx, dy, distance(dx, dy), distance(dx, 0), distance(0, dy))
