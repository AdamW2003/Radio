"""Where satellites are: orbit data from CelesTrak, paths over the ground, passes over an observer.

**Orbit data.** `CelesTrak <https://celestrak.org>`_ is a free service that blocks programs that ask
too often. Its `usage policy <https://celestrak.org/usage-policy.php>`_ is followed here: the
data of a satellite is downloaded at most every two hours (normally twice a day), attempts are
remembered across restarts, and after any refusal nothing more is requested, for no satellite,
until the user asks for it. The data stays usable for days, so passes can be predicted without a
connection.

Each satellite is requested by its catalog number, one after the other. That is less than half a
kilobyte each; the groups that contain them have dozens of others.

**Privacy.** The request is the same for everybody. The observer's location is never part of it.

**Calculated, not received.** Nothing here says that a satellite sends anything.
"""

from __future__ import annotations

import contextlib
import csv
import datetime as dt
import gzip
import io
import json
import math
import os
import threading
import urllib.error
import urllib.request
import warnings
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np

from radiokit.config.satellites import Satellite

__all__ = [
    "FetchRefusedError",
    "Observer",
    "Orbit",
    "OrbitCache",
    "OrbitStore",
    "Pass",
    "Position",
    "Predictor",
    "TrackPoint",
    "cache_dir",
    "coverage_km",
    "fetch",
    "orbit_url",
    "to_skyfield",
]

#: CelesTrak has new data every two hours; asking more often is against its policy.
MIN_INTERVAL = dt.timedelta(hours=2)
#: Age at which data is replaced without being asked for.
REFRESH_AFTER = dt.timedelta(hours=12)
#: Pause after an attempt that didn't reach the server.
RETRY_AFTER = dt.timedelta(minutes=30)

# skyfield 1.55 uses something that NumPy 2.5 deprecates; users can't do anything about it.
warnings.filterwarnings("ignore", category=DeprecationWarning, module="skyfield")

_TIMEOUT_S = 15
_MAX_BYTES = 64 * 1024
_SPEED_OF_LIGHT = 299_792_458.0
_EARTH_KM = 6371.0
#: Nothing stays in orbit below this.
_LOWEST_KM = 120.0
#: Positions calculated for each pass, to draw its way across the sky.
_PATH_POINTS = 25


def cache_dir() -> Path:
    """Folder for data that can be downloaded again."""
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "radiokit"


class FetchRefusedError(Exception):
    """The server answered, but not with data."""


def orbit_url(catalog_number: int) -> str:
    """Where the data of one satellite is."""
    return f"https://celestrak.org/NORAD/elements/gp.php?CATNR={catalog_number}&FORMAT=csv"


def fetch(url: str) -> str:
    """Download a small text file.

    Raises:
        FetchRefusedError: Any answer other than 200.
        OSError: The server wasn't reached.
    """
    request = urllib.request.Request(
        url, headers={"User-Agent": "satellite-pass-predictor", "Accept-Encoding": "gzip"}
    )
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:
            if response.status != 200:
                raise FetchRefusedError(f"HTTP {response.status}")
            data: bytes = response.read(_MAX_BYTES)
            if response.headers.get("Content-Encoding") == "gzip":
                with gzip.GzipFile(fileobj=io.BytesIO(data)) as unpacked:
                    data = unpacked.read(_MAX_BYTES)
    except urllib.error.HTTPError as exc:
        raise FetchRefusedError(f"HTTP {exc.code}") from exc
    return data.decode("utf-8", errors="replace")


@cache
def _timescale() -> Any:
    from skyfield.api import load

    return load.timescale(builtin=True)  # (without this, it would download files)


def to_skyfield(times: list[dt.datetime]) -> Any:
    """Times as Skyfield wants them."""
    return _timescale().from_datetimes(times)


@dataclass(frozen=True)
class Orbit:
    """Orbital elements of one satellite."""

    satellite: Any
    epoch: dt.datetime

    @classmethod
    def parse(cls, text: str, catalog_number: int) -> Orbit:
        """Read CelesTrak's CSV.

        Raises:
            ValueError: Not orbit data of this satellite.
        """
        from skyfield.api import EarthSatellite

        rows = list(csv.DictReader(io.StringIO(text)))
        try:
            fields = next(r for r in rows if int(r["NORAD_CAT_ID"]) == catalog_number)
            satellite = EarthSatellite.from_omm(_timescale(), fields)
            return cls(satellite, satellite.epoch.utc_datetime())
        except (StopIteration, KeyError, TypeError, ValueError) as exc:
            raise ValueError("the answer contains no orbit data") from exc

    def tle(self) -> str:
        """The same as a name and two lines, the older form that other programs read."""
        from sgp4.exporter import export_tle

        model = self.satellite.model
        return "\n".join((f"SATELLITE {model.satnum}", *export_tle(model), ""))

    def northbound(self, when: dt.datetime) -> bool:
        """Whether the satellite flies north at that time."""
        at = _timescale().from_datetime(when)
        return float(self.satellite.at(at).velocity.km_per_s[2]) > 0


@dataclass(frozen=True)
class _Saved:
    """What is known about the data, as stored on disk."""

    text: str | None = None
    fetched: dt.datetime | None = None
    attempted: dt.datetime | None = None
    problem: str | None = None
    #: The answer was no use, so asking for this satellite again is up to the user.
    refused: bool = False
    #: The server refused to answer, so asking it for anything is.
    halted: bool = False


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class OrbitCache:
    """The newest data of one satellite, on disk and in memory. Safe to use from several threads."""

    def __init__(
        self,
        satellite: Satellite,
        folder: Path | None = None,
        download: Callable[[str], str] = fetch,
        clock: Callable[[], dt.datetime] = _now,
    ) -> None:
        self.satellite = satellite
        self._path = (folder or cache_dir()) / f"{satellite.id}-orbit.json"
        self._download = download
        self._clock = clock
        self._lock = threading.Lock()
        self._saved = self._load()
        self._orbit: Orbit | None = None
        if self._saved.text is not None:
            try:
                self._orbit = Orbit.parse(self._saved.text, satellite.catalog_number)
            except ValueError:
                self._saved = replace(self._saved, text=None, fetched=None)

    def _load(self) -> _Saved:
        def time(value: Any) -> dt.datetime | None:
            when = dt.datetime.fromisoformat(value) if isinstance(value, str) else None
            return when.replace(tzinfo=dt.UTC) if when and when.tzinfo is None else when

        try:
            d = json.loads(self._path.read_text("utf-8"))
            text, problem, refused = d.get("text"), d.get("problem"), d.get("refused") is True
            return _Saved(
                text if isinstance(text, str) else None,
                time(d.get("fetched")),
                time(d.get("attempted")),
                problem if isinstance(problem, str) else None,
                refused,
                d.get("halted", refused) is True,  # (older versions didn't tell them apart)
            )
        except (OSError, ValueError, AttributeError):
            return _Saved()

    def _store(self) -> None:
        s = self._saved
        data = {
            "text": s.text,
            "fetched": s.fetched.isoformat() if s.fetched else None,
            "attempted": s.attempted.isoformat() if s.attempted else None,
            "problem": s.problem,
            "refused": s.refused,
            "halted": s.halted,
        }
        temporary = self._path.with_suffix(".tmp")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(data), "utf-8")
        temporary.replace(self._path)

    @property
    def orbit(self) -> Orbit | None:
        """The data, however old, or ``None`` if there has never been any."""
        return self._orbit

    @property
    def text(self) -> str | None:
        """The data as it was sent. It is the same for everybody."""
        return self._saved.text if self._orbit is not None else None

    @property
    def fetched(self) -> dt.datetime | None:
        """When the data was downloaded."""
        return self._saved.fetched

    @property
    def problem(self) -> str | None:
        """Why the last download failed."""
        return self._saved.problem

    @property
    def attempted(self) -> dt.datetime | None:
        """When a download was last tried."""
        return self._saved.attempted

    @property
    def halted(self) -> bool:
        """The server refused the last request, which is a reason not to send it any others."""
        return self._saved.halted

    def resume(self) -> None:
        """The server answers again."""
        with self._lock:
            if self._saved.halted:
                self._saved = replace(self._saved, halted=False)
                with contextlib.suppress(OSError):
                    self._store()

    @property
    def next_allowed(self) -> dt.datetime | None:
        """Earliest time for the next download, or ``None`` if there has been none."""
        s = self._saved
        if s.attempted is None:
            return None
        unreached = s.problem is not None and not s.refused
        return s.attempted + (RETRY_AFTER if unreached else MIN_INTERVAL)

    def due(self) -> bool:
        """Whether the data should be renewed without being asked for."""
        s, now = self._saved, self._clock()
        if s.refused or not self.allowed(now):
            return False
        return s.fetched is None or not dt.timedelta(0) <= now - s.fetched < REFRESH_AFTER

    def allowed(self, now: dt.datetime) -> bool:
        """Whether a download is not too early."""
        s, allowed = self._saved, self.next_allowed
        # An attempt in the future means that the computer's clock was wrong at some time.
        return allowed is None or now >= allowed or (s.attempted is not None and s.attempted > now)

    def update(self) -> bool:
        """Download new data unless it is too early. Returns whether there is new data."""
        with self._lock:
            now = self._clock()
            if not self.allowed(now):
                return False
            # Remember the attempt first, so that a crash can't lead to a rapid series of them.
            self._saved = replace(self._saved, attempted=now, problem=None, refused=False)
            try:
                self._store()
            except OSError as exc:
                self._fail(f"{self._path.parent} can't be written: {exc.strerror}", refused=True)
                return False
            try:
                text = self._download(orbit_url(self.satellite.catalog_number))
                orbit = Orbit.parse(text, self.satellite.catalog_number)
            except FetchRefusedError as exc:
                self._saved = replace(self._saved, halted=True)
                self._fail(f"CelesTrak did not send orbit data ({exc}).", refused=True)
                return False
            except ValueError as exc:
                self._saved = replace(self._saved, halted=False)
                self._fail(f"CelesTrak did not send orbit data ({exc}).", refused=True)
                return False
            except OSError as exc:
                reason = getattr(exc, "reason", None) or exc
                self._fail(f"CelesTrak could not be reached ({reason}).", refused=False)
                return False
            self._orbit = orbit
            self._saved = _Saved(text, now, now)
            self._store()
            return True

    def _fail(self, problem: str, *, refused: bool) -> None:
        self._saved = replace(self._saved, problem=problem, refused=refused)
        with contextlib.suppress(OSError):
            self._store()


class OrbitStore:
    """The data of all satellites, and what CelesTrak's rules mean for several of them."""

    def __init__(
        self,
        satellites: Mapping[str, Satellite],
        folder: Path | None = None,
        download: Callable[[str], str] = fetch,
        clock: Callable[[], dt.datetime] = _now,
    ) -> None:
        self._clock = clock
        self._caches = {k: OrbitCache(s, folder, download, clock) for k, s in satellites.items()}

    def __getitem__(self, satellite: str) -> OrbitCache:
        return self._caches[satellite]

    @property
    def _halted(self) -> list[OrbitCache]:
        return [c for c in self._caches.values() if c.halted]

    def due(self, satellites: Iterable[str]) -> list[str]:
        """Those of them whose data should be renewed without being asked for."""
        return [] if self._halted else [k for k in satellites if self[k].due()]

    def allowed(self, satellites: Iterable[str]) -> list[str]:
        """Those of them that may be downloaded if the user asks for it."""
        now = self._clock()
        if not all(c.allowed(now) for c in self._halted):
            return []
        return [k for k in satellites if self[k].allowed(now)]

    def next_allowed(self, satellites: Collection[str]) -> dt.datetime | None:
        """Earliest time at which one of them may be downloaded. ``None``: at once."""
        times = [t for k in satellites if (t := self[k].next_allowed) is not None]
        waits = [t for c in self._halted if (t := c.next_allowed) is not None]
        if len(times) == len(satellites):  # none that was never tried
            waits += [min(times)] if times else []
        return max(waits, default=None)

    def update(self, satellites: Iterable[str]) -> None:
        """Download new data, one after the other, and stop if the server refuses.

        The one that was tried longest ago comes first. So one that is always refused can't keep the
        others from getting theirs.
        """
        never = dt.datetime.min.replace(tzinfo=dt.UTC)
        for key in sorted(satellites, key=lambda k: self[k].attempted or never):
            cache = self[key]
            new = cache.update()
            if cache.halted:
                return
            if new:
                for other in self._halted:
                    other.resume()


@dataclass(frozen=True)
class Observer:
    """A place on Earth (WGS 84)."""

    latitude: float
    longitude: float
    altitude_m: float = 0.0


def coverage_km(altitude_km: float) -> float:
    """How far from the point below it, over the ground, a satellite is above the horizon."""
    return _EARTH_KM * math.acos(min(1.0, _EARTH_KM / (_EARTH_KM + altitude_km)))


def _doppler(range_rate: float, freq: float) -> float:
    return -range_rate / _SPEED_OF_LIGHT * freq


@dataclass(frozen=True)
class Position:
    """Where the satellite is as seen by the observer."""

    elevation: float
    azimuth: float
    range_km: float
    #: Speed away from the observer, m/s.
    range_rate: float

    def doppler_hz(self, freq: float) -> float:
        """How far a signal sent on ``freq`` arrives from there."""
        return _doppler(self.range_rate, freq)


@dataclass(frozen=True)
class TrackPoint:
    """Where the satellite is at one moment, over the ground (WGS 84) and from the observer.

    Attributes:
        east, north, up: km from the observer. Unlike angles these change evenly, even if the
            satellite passes overhead, so that the points between can be calculated.
    """

    latitude: float
    longitude: float
    altitude_km: float
    east: float
    north: float
    up: float


@dataclass(frozen=True)
class Pass:
    """One pass above the horizon. Angles in degrees; azimuth clockwise from north."""

    rise: dt.datetime
    culmination: dt.datetime
    set: dt.datetime
    max_elevation: float
    rise_azimuth: float
    set_azimuth: float
    culmination_azimuth: float
    #: Speed away from the observer when it rises, m/s (negative: it approaches).
    rise_range_rate: float
    #: Azimuth and elevation at times evenly spaced from rise to set.
    path: tuple[tuple[float, float], ...] = ()

    def doppler_hz(self, freq: float) -> float:
        """The largest shift of the pass; it falls to about minus this until the end."""
        return _doppler(self.rise_range_rate, freq)


class Predictor:
    """Passes and positions for one orbit and observer."""

    def __init__(self, orbit: Orbit, observer: Observer) -> None:
        from skyfield.api import wgs84

        self._orbit = orbit
        self._place = wgs84.latlon(
            observer.latitude, observer.longitude, elevation_m=observer.altitude_m
        )
        self._difference = orbit.satellite - self._place

    @property
    def period(self) -> dt.timedelta:
        """Time for one orbit."""
        return dt.timedelta(minutes=2 * math.pi / float(self._orbit.satellite.model.no_kozai))

    def track(self, start: dt.datetime, step: dt.timedelta, count: int) -> list[TrackPoint]:
        """``count`` positions, ``step`` apart.

        None at all if one of them can't be right: with very old data, or shortly before it falls
        back to Earth, a satellite is soon calculated to be in the air, underground or nowhere.
        """
        from skyfield.api import wgs84

        at = _timescale().from_datetimes([start + i * step for i in range(count)])
        geocentric = self._orbit.satellite.at(at)
        below = wgs84.geographic_position_of(geocentric)
        elevation, azimuth, distance = self._difference.at(at).altaz()
        flat = distance.km * np.cos(elevation.radians)
        columns = (
            below.latitude.degrees,
            below.longitude.degrees,
            below.elevation.km,
            flat * np.sin(azimuth.radians),
            flat * np.cos(azimuth.radians),
            distance.km * np.sin(elevation.radians),
        )
        table = np.stack(columns, axis=1)
        if not np.isfinite(table).all() or below.elevation.km.min() < _LOWEST_KM:
            return []
        return [TrackPoint(*map(float, row)) for row in table]

    def _path(self, rise: dt.datetime, end: dt.datetime) -> tuple[tuple[float, float], ...]:
        step = (end - rise) / (_PATH_POINTS - 1)
        times = _timescale().from_datetimes([rise + i * step for i in range(_PATH_POINTS)])
        elevation, azimuth, _ = self._difference.at(times).altaz()
        return tuple(
            (float(a), float(e)) for a, e in zip(azimuth.degrees, elevation.degrees, strict=True)
        )

    def position(self, when: dt.datetime) -> Position:
        """Position and speed at a time."""
        at = self._difference.at(_timescale().from_datetime(when))
        elevation, azimuth, distance, _, _, rate = at.frame_latlon_and_rates(self._place)
        return Position(
            float(elevation.degrees),
            float(azimuth.degrees),
            float(distance.km),
            float(rate.km_per_s) * 1e3,
        )

    def passes(self, start: dt.datetime, days: float, min_elevation: float = 0.0) -> list[Pass]:
        """Passes that end after ``start`` and rise within ``days``, highest point included.

        ``min_elevation`` leaves out passes that stay lower than that.
        """
        if not self.track(start, dt.timedelta(days=days) / 30, 31):
            return []
        ts = _timescale()
        begin = start - dt.timedelta(minutes=30)  # a pass may be under way (they last up to 16 min)
        end = start + dt.timedelta(days=days, minutes=30)
        times, events = self._orbit.satellite.find_events(
            self._place, ts.from_datetime(begin), ts.from_datetime(end)
        )
        found: list[Pass] = []
        rise: dt.datetime | None = None
        top: list[tuple[float, dt.datetime]] = []
        for t, event in zip(times, np.asarray(events), strict=True):
            when = t.utc_datetime()
            if event == 0:
                rise, top = when, []
            elif event == 1:
                top.append((self.position(when).elevation, when))
            elif rise is not None and top:
                height, culmination = max(top)
                in_range = when > start and rise <= start + dt.timedelta(days=days)
                if in_range and height >= min_elevation:
                    at_rise, at_set = self.position(rise), self.position(when)
                    at_top = self.position(culmination)
                    found.append(
                        Pass(
                            rise,
                            culmination,
                            when,
                            height,
                            at_rise.azimuth,
                            at_set.azimuth,
                            at_top.azimuth,
                            at_rise.range_rate,
                            self._path(rise, when),
                        )
                    )
                rise = None
        return found
