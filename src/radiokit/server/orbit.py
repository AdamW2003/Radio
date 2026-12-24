"""Where the space station is: orbit data from CelesTrak, and passes over an observer.

**Orbit data.** `CelesTrak <https://celestrak.org>`_ is a free service that blocks programs that ask
too often. Its `usage policy <https://celestrak.org/usage-policy.php>`_ is followed here: data is
downloaded at most every two hours (normally twice a day), attempts are remembered across restarts,
and after any refusal nothing more is requested until the user asks for it. The data stays usable
for days, so passes can be predicted without a connection.

**Privacy.** The request is the same for everybody. The observer's location is never part of it.
"""

from __future__ import annotations

import contextlib
import csv
import datetime as dt
import gzip
import io
import json
import os
import threading
import urllib.error
import urllib.request
import warnings
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np

__all__ = [
    "ORBIT_URL",
    "FetchRefusedError",
    "Observer",
    "Orbit",
    "OrbitCache",
    "Pass",
    "Position",
    "Predictor",
    "cache_dir",
    "fetch",
]

ISS_CATALOG_NUMBER = 25544
ORBIT_URL = f"https://celestrak.org/NORAD/elements/gp.php?CATNR={ISS_CATALOG_NUMBER}&FORMAT=csv"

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


def cache_dir() -> Path:
    """Folder for data that can be downloaded again."""
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "radiokit"


class FetchRefusedError(Exception):
    """The server answered, but not with data."""


def fetch(url: str = ORBIT_URL) -> str:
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


@dataclass(frozen=True)
class Orbit:
    """Orbital elements of one satellite."""

    satellite: Any
    epoch: dt.datetime

    @classmethod
    def parse(cls, text: str) -> Orbit:
        """Read CelesTrak's CSV.

        Raises:
            ValueError: Not orbit data of the space station.
        """
        from skyfield.api import EarthSatellite

        rows = list(csv.DictReader(io.StringIO(text)))
        try:
            fields = next(r for r in rows if int(r["NORAD_CAT_ID"]) == ISS_CATALOG_NUMBER)
            satellite = EarthSatellite.from_omm(_timescale(), fields)
            return cls(satellite, satellite.epoch.utc_datetime())
        except (StopIteration, KeyError, TypeError, ValueError) as exc:
            raise ValueError("the answer contains no orbit data") from exc


@dataclass(frozen=True)
class _Saved:
    """What is known about the data, as stored on disk."""

    text: str | None = None
    fetched: dt.datetime | None = None
    attempted: dt.datetime | None = None
    problem: str | None = None
    refused: bool = False


class OrbitCache:
    """The newest orbit data, on disk and in memory. Safe to use from several threads."""

    def __init__(
        self,
        folder: Path | None = None,
        download: Callable[[], str] = fetch,
        clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    ) -> None:
        self._path = (folder or cache_dir()) / "iss-orbit.json"
        self._download = download
        self._clock = clock
        self._lock = threading.Lock()
        self._saved = self._load()
        self._orbit: Orbit | None = None
        if self._saved.text is not None:
            try:
                self._orbit = Orbit.parse(self._saved.text)
            except ValueError:
                self._saved = replace(self._saved, text=None, fetched=None)

    def _load(self) -> _Saved:
        def time(value: Any) -> dt.datetime | None:
            when = dt.datetime.fromisoformat(value) if isinstance(value, str) else None
            return when.replace(tzinfo=dt.UTC) if when and when.tzinfo is None else when

        try:
            d = json.loads(self._path.read_text("utf-8"))
            text, problem = d.get("text"), d.get("problem")
            return _Saved(
                text if isinstance(text, str) else None,
                time(d.get("fetched")),
                time(d.get("attempted")),
                problem if isinstance(problem, str) else None,
                d.get("refused") is True,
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
    def fetched(self) -> dt.datetime | None:
        """When the data was downloaded."""
        return self._saved.fetched

    @property
    def problem(self) -> str | None:
        """Why the last download failed."""
        return self._saved.problem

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
        if s.refused or not self._allowed(now):
            return False
        return s.fetched is None or not dt.timedelta(0) <= now - s.fetched < REFRESH_AFTER

    def _allowed(self, now: dt.datetime) -> bool:
        s, allowed = self._saved, self.next_allowed
        # An attempt in the future means that the computer's clock was wrong at some time.
        return allowed is None or now >= allowed or (s.attempted is not None and s.attempted > now)

    def update(self) -> bool:
        """Download new data unless it is too early. Returns whether there is new data."""
        with self._lock:
            now = self._clock()
            if not self._allowed(now):
                return False
            # Remember the attempt first, so that a crash can't lead to a rapid series of them.
            self._saved = replace(self._saved, attempted=now, problem=None, refused=False)
            try:
                self._store()
            except OSError as exc:
                self._fail(f"{self._path.parent} can't be written: {exc.strerror}", refused=True)
                return False
            try:
                text = self._download()
                orbit = Orbit.parse(text)
            except (FetchRefusedError, ValueError) as exc:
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


@dataclass(frozen=True)
class Observer:
    """A place on Earth (WGS 84)."""

    latitude: float
    longitude: float
    altitude_m: float = 0.0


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
class Pass:
    """One pass above the horizon. Angles in degrees; azimuth clockwise from north."""

    rise: dt.datetime
    culmination: dt.datetime
    set: dt.datetime
    max_elevation: float
    rise_azimuth: float
    set_azimuth: float
    #: Speed away from the observer when it rises, m/s (negative: it approaches).
    rise_range_rate: float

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
        ts = _timescale()
        begin = start - dt.timedelta(minutes=30)  # a pass may be under way (they last ~11 min)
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
                    found.append(
                        Pass(
                            rise,
                            culmination,
                            when,
                            height,
                            at_rise.azimuth,
                            at_set.azimuth,
                            at_rise.range_rate,
                        )
                    )
                rise = None
        return found
