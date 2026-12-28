"""Weather balloons in the server: decodes RS41 sondes and keeps a picture of the flights.

It works whenever the radio receives a part of the band from 400.15 to 406 MHz. See
:mod:`radiokit.server.tracking`. Three things are different from aircraft and ships:

* There is no fixed frequency. Where to listen is up to a
  :class:`~radiokit.server.balloonplan.Hunt`, which is told what was heard. The engine is asked to
  tune there.
* A flight takes two hours. All of it is kept, with fewer points the longer it gets.
* The last position is what someone looking for a landed sonde needs, so it stays for hours. Where
  it will land is estimated all the time, see :mod:`radiokit.rs41.landing`.
"""

from __future__ import annotations

import math
import statistics
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Protocol

from radiokit.adsb.cpr import distance_km
from radiokit.dsp.types import ComplexArray
from radiokit.rs41 import (
    BAND,
    MIN_SAMPLE_RATE,
    SAMPLE_RATE,
    Frame,
    FrameFinder,
    Reader,
    Report,
)
from radiokit.rs41.calibration import standard_pressure
from radiokit.rs41.geodesy import elevation_deg
from radiokit.rs41.landing import Landing, Sounding
from radiokit.server.balloonplan import Hunt
from radiokit.server.config import Location
from radiokit.server.scanplan import SETTLE_S
from radiokit.server.tracking import Tracker, Tracking, from_here
from radiokit.server.workers import IqBlock

__all__ = ["BalloonListener", "BalloonService", "receives_sondes"]

#: Seconds of silence after which one is marked, and after which it is removed.
_STALE_S = 30.0
_KEEP_S = 3 * 3600.0

_MAX_BALLOONS = 50
#: A trail has at most this many points. When it is full, every other one is removed, and from then
#: on the points are twice as far apart in time.
_TRAIL_POINTS = 240
_TRAIL_STEP_S = 5.0

#: Farther than this in the time since the last position is impossible: some distance for
#: inaccuracy and delays, plus the speed. The wind can blow at 100 m/s, and right after the burst
#: sondes fall that fast, too.
_SLACK_KM, _SLACK_M = 1.0, 500.0
_FASTEST_MS = 150.0

#: Rising or falling slower than this can be either.
_LEVEL_MS = 1.0
#: How long after the highest point the burst was just now.
_BURST_S = 60.0
#: Seconds of which the vertical speed is averaged.
_CLIMBS = 5
#: A signal is listed as one that can't be read if it is this strong and not near a known sonde.
_SIGNAL_DB, _NEAR_HZ = 0.0, 10e3

#: The landing is estimated again after so many seconds. It takes about 10 ms.
_LANDING_S = 10.0
#: On the ground: slower than this over it, after a fall.
_STILL_MS = 2.0

Flight = Literal["ascending", "burst", "descending", "level", "landed"]


class BalloonListener(Protocol):
    """Receives what browsers need to know. Called from the service's own thread."""

    def on_balloons(self, state: dict[str, Any]) -> None: ...


def receives_sondes(center_freq: float, sample_rate: float) -> bool:
    """Whether any of the band is received."""
    half = 0.45 * sample_rate
    return (
        sample_rate >= MIN_SAMPLE_RATE
        and center_freq + half > BAND[0]
        and center_freq - half < BAND[1]
    )


@dataclass
class _Balloon:
    """What is known about one sonde. Times are from the service's clock."""

    report: Report
    frame: Frame
    seen: float
    frames: int = 0
    corrected: int = 0
    # The last position, which stays when the sonde doesn't know where it is any more.
    position: tuple[float, float] | None = None
    altitude_m: float | None = None
    position_seen: float = 0.0
    highest_m: float | None = None
    highest_seen: float = 0.0
    has_risen: bool = False
    climbs: deque[float] = field(default_factory=lambda: deque(maxlen=_CLIMBS))
    trail: list[tuple[float, float, int]] = field(default_factory=list)
    trail_seen: float = 0.0
    trail_step: float = _TRAIL_STEP_S
    sounding: Sounding = field(default_factory=Sounding)
    landing: Landing | None = None
    #: When and from which phase of the flight that was estimated.
    estimated: tuple[float, bool] | None = None
    #: The last position that was too far away to be true, and when.
    doubted: tuple[tuple[float, float], float, float] | None = None

    def update(self, frame: Frame, new: Report, now: float) -> None:
        """Take over what a frame says."""
        self.seen, self.frame = now, frame
        self.frames += 1
        if frame.corrected is None:
            # Only a part could be read. What is missing wasn't sent as "unknown".
            old = self.report
            changes = {
                name: getattr(old, name)
                for name in Report.__dataclass_fields__
                if getattr(new, name) is None
            }
            new = replace(new, **changes)
        else:
            self.corrected += frame.corrected
        if new.encrypted != self.report.encrypted and frame.corrected is None:
            new = replace(new, encrypted=self.report.encrypted)
        self.report = new
        if new.latitude is None or new.longitude is None or new.altitude_m is None:
            return
        if not self._move((new.latitude, new.longitude), new.altitude_m, now):
            # Its speed is as doubtful as its position.
            self.report = replace(new, speed_ms=None, track=None, climb_ms=None)
        elif new.climb_ms is not None:
            self.climbs.append(new.climb_ms)
            self.has_risen = self.has_risen or self.climb > _LEVEL_MS
            if new.speed_ms is not None and new.track is not None:
                track = math.radians(new.track)
                wind = new.speed_ms * math.sin(track), new.speed_ms * math.cos(track)
                self.sounding.add(now, new.altitude_m, wind, new.climb_ms)

    @property
    def climb(self) -> float:
        """Without the swinging of the sonde on its string."""
        return statistics.median(self.climbs) if self.climbs else 0.0

    def _move(self, position: tuple[float, float], altitude: float, now: float) -> bool:
        if (
            self.position is not None
            and self.altitude_m is not None
            and not _possible(
                (self.position, self.altitude_m, self.position_seen), (position, altitude, now)
            )
        ):
            # One wrong position doesn't move a balloon. But if the next one agrees with it, then
            # the earlier ones were wrong.
            doubted, self.doubted = self.doubted, (position, altitude, now)
            if doubted is None or not _possible(doubted, (position, altitude, now)):
                return False
            self.trail.clear()
            self.climbs.clear()
            self.sounding, self.landing, self.estimated = Sounding(), None, None
            self.highest_m, self.has_risen, self.trail_step = None, False, _TRAIL_STEP_S
        self.position, self.altitude_m, self.position_seen = position, altitude, now
        self.doubted = None
        if self.highest_m is None or altitude > self.highest_m:
            self.highest_m, self.highest_seen = altitude, now
        if not self.trail or now - self.trail_seen >= self.trail_step:
            self.trail.append((round(position[0], 5), round(position[1], 5), round(altitude)))
            self.trail_seen = now
            if len(self.trail) > _TRAIL_POINTS:
                top = max(range(len(self.trail)), key=lambda i: self.trail[i][2])
                self.trail = [p for i, p in enumerate(self.trail) if i % 2 == 0 or i == top]
                self.trail_step *= 2
        return True

    def flight(self, now: float) -> Flight | None:
        """What it is doing, as far as its last positions tell."""
        if not self.climbs or self.position is None:
            return None
        if self.climb > _LEVEL_MS:
            return "ascending"
        if self.climb >= -_LEVEL_MS:
            still = self.report.speed_ms is not None and self.report.speed_ms < _STILL_MS
            return "landed" if self.sounding.falling and still else "level"
        return "burst" if self.has_risen and now - self.highest_seen < _BURST_S else "descending"

    def estimate(self) -> Landing | None:
        """Where it will land, or probably has if it isn't received any more."""
        if self.position is None or self.altitude_m is None:
            return None
        if self.flight(self.position_seen) == "landed":
            return None  # it is where it is
        when, falling = self.position_seen, self.sounding.falling
        if (
            self.estimated is None
            or falling != self.estimated[1]
            or when - self.estimated[0] >= _LANDING_S
            or (self.landing is None and when != self.estimated[0])
        ):
            self.estimated = when, falling
            self.landing = self.sounding.landing(self.position, self.altitude_m)
        return self.landing


def _possible(
    before: tuple[tuple[float, float], float, float],
    after: tuple[tuple[float, float], float, float],
) -> bool:
    """Whether something can have moved so far. Each is position, altitude and time."""
    seconds = max(0.0, after[2] - before[2])
    return (
        distance_km(before[0], after[0]) <= _SLACK_KM + _FASTEST_MS * seconds / 1000
        and abs(after[1] - before[1]) <= _SLACK_M + _FASTEST_MS * seconds
    )


class BalloonService(Tracker[_Balloon, tuple[Frame, Report]]):
    """Owns the RS41 decoder and the list of balloons.

    Args:
        listener: Where the picture goes, at most once a second.
        location: Where the antenna is, if known. Asked every time.
        clock: Seconds, never going backwards (a hook for tests).
    """

    kind = "balloons"

    def __init__(
        self,
        listener: BalloonListener,
        location: Callable[[], Location | None] = lambda: None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(listener.on_balloons, location, clock)
        #: Asks the engine to tune for a hunt. Must not block. Set by the engine.
        self.tune: Callable[[Hunt, float], object] = lambda hunt, center: None
        self._followed = False  # only touched by the engine's thread

        # Only touched by the worker's thread.
        self._finder = FrameFinder(SAMPLE_RATE, 403e6)
        self._reader = Reader()
        self._where: tuple[float, float] | None = None
        self._settling = 0
        self._pieces = 0
        self._hunt: Hunt | None = None
        self._read: list[float] = []  # frequencies since the last second
        self._weak: list[float] = []
        self._asked = 0  # samples since the engine was asked to tune

        # Guarded by the lock.
        self._search: dict[str, Any] = {}
        self._signals: list[dict[str, float]] = []
        self._problem: str | None = None

    # -- called by the engine --------------------------------------------------------------------
    @staticmethod
    def receives(center_freq: float, sample_rate: float) -> bool:
        return receives_sondes(center_freq, sample_rate)

    def follow(self, hunt: Hunt) -> None:
        """Tell ``hunt`` what is heard from now on, until tracking ends."""
        self._followed = True
        with self._lock:
            self._problem = None
            self._search = _describe_hunt(hunt)
        self._worker.call(lambda: self._set_hunt(hunt))

    def report(self, problem: str) -> None:
        """Tell the user why the search ended."""
        with self._lock:
            self._problem = problem
        self._publisher.changed()

    def set_status(self, status: Tracking, started_here: bool) -> None:
        if self._followed and not started_here:
            self._followed = False
            self._worker.call(lambda: self._set_hunt(None))
        super().set_status(status, started_here)

    # -- worker thread ---------------------------------------------------------------------------
    def _set_hunt(self, hunt: Hunt | None) -> None:
        self._hunt = hunt
        self._read, self._weak, self._asked = [], [], 0
        with self._lock:
            self._search = {} if hunt is None else _describe_hunt(hunt)
        self._publisher.changed()

    def _reset(self) -> None:
        self._finder.reset()
        self._pieces = 0
        with self._lock:
            self._signals = []

    def _skip(self, samples: int) -> None:
        self._finder.skip(samples)
        self._pieces = 0

    def _find(self, iq: ComplexArray) -> list[tuple[Frame, Report]]:
        return self._parse(self._finder.process(iq))

    def _finish(self) -> list[tuple[Frame, Report]]:
        return self._parse(self._finder.flush())

    def _parse(self, frames: list[Frame]) -> list[tuple[Frame, Report]]:
        out = []
        for frame in frames:
            report = self._reader.read(frame.data)
            if report is None:
                self._weak.append(frame.freq)
            else:
                self._read.append(frame.freq)
                out.append((frame, report))
        return out

    def _decode(self, block: IqBlock) -> None:
        where = (block.center_freq, block.sample_rate)
        if where != self._where:
            if not self._begun:  # tuned, but still the same stream
                self._end_stream()
                self._settling = math.ceil(SETTLE_S * block.sample_rate)
            self._where = where
            self._finder = FrameFinder(block.sample_rate, block.center_freq)
            self._pieces = 0
            self._read, self._weak = [], []
        if self._settling > 0:  # there can still be samples from before
            self._settling -= block.samples.size
            return
        super()._decode(block)
        if self._finder.pieces != self._pieces:
            self._pieces = self._finder.pieces
            self._second_passed(block)
        self._ask(block)

    def _second_passed(self, block: IqBlock) -> None:
        hunt, read, weak = self._hunt, self._read, self._weak
        self._read, self._weak = [], []
        if hunt is not None and hunt.center == block.center_freq:
            hunt.listened(read, weak, self._finder.signals)
            self._asked = 0 if hunt.center == block.center_freq else -1
        with self._lock:
            if hunt is not None:
                self._search = _describe_hunt(hunt)
            known = [b.frame.freq for b in self._items.values() if self._clock() - b.seen < 10]
            self._signals = [
                {"freq": s.freq, "snr_db": s.snr_db}
                for s in self._finder.signals
                if s.snr_db >= _SIGNAL_DB and all(abs(s.freq - f) > _NEAR_HZ for f in known)
            ]
        self._publisher.changed()

    def _ask(self, block: IqBlock) -> None:
        """Have the radio tuned to where the hunt wants it, again after a second if need be."""
        hunt = self._hunt
        if hunt is None or hunt.center == block.center_freq:
            return
        if self._asked < 0 or self._asked >= block.sample_rate:
            self._asked = 0
            self.tune(hunt, hunt.center)
        self._asked += block.samples.size

    # -- with the lock held ----------------------------------------------------------------------
    def _update(self, found: tuple[Frame, Report], now: float) -> None:
        frame, report = found
        self._messages += 1
        balloon = self._items.get(report.serial)
        if balloon is None:
            if len(self._items) >= _MAX_BALLOONS:
                oldest = min(self._items.values(), key=lambda b: b.seen)
                del self._items[oldest.report.serial]
            balloon = self._items[report.serial] = _Balloon(report, frame, now)
        balloon.update(frame, report, now)

    def _remove_old(self) -> None:
        for serial, balloon in list(self._items.items()):
            if self._as_of - balloon.seen > _KEEP_S:
                del self._items[serial]

    def _more(self) -> dict[str, Any]:
        on = self._live
        center, rate = self._where or (0.0, 0.0)
        half = 0.45 * rate
        search = self._search or {
            "phase": "fixed" if on and self._where else None,
            "freq": None,
            "window": [max(center - half, BAND[0]), min(center + half, BAND[1])] if on else None,
            "part": None,
            "parts": None,
            "sweeps": 0,
            "patience_s": None,
        }
        return {
            "search": search,
            "signals": self._signals if on else [],
            "problem": self._problem,
        }

    def _describe(self, item: _Balloon, place: Location | None) -> dict[str, Any]:
        b, r = item, item.report
        distance, bearing = from_here(place, b.position)
        elevation = None
        if place is not None and b.position is not None and b.altitude_m is not None:
            here = (place.latitude, place.longitude, place.altitude_m)
            elevation = round(elevation_deg(here, (*b.position, b.altitude_m)), 1)
        estimated = None
        if r.pressure_hpa is None and b.altitude_m is not None:
            estimated = round(standard_pressure(max(0.0, b.altitude_m)), 1)
        return {
            "serial": r.serial,
            "kind": r.kind,
            "encrypted": r.encrypted,
            "freq": b.frame.freq,
            "set_freq": r.set_frequency,
            "frame": r.frame,
            "time": r.time,
            "time_scale": r.time_scale,
            "latitude": b.position and b.position[0],
            "longitude": b.position and b.position[1],
            "altitude_m": b.altitude_m,
            "speed_ms": r.speed_ms,
            "track": r.track,
            "climb_ms": r.climb_ms,
            "satellites": r.satellites,
            "battery_v": r.battery_v,
            "temperature_c": r.temperature_c,
            "humidity": r.humidity,
            "pressure_hpa": r.pressure_hpa,
            "calibration": r.calibration,
            "noticed_descent": r.descending,
            "kill_countdown_s": r.kill_countdown_s,
            "kill_after_s": r.kill_after_s,
            "xdata": list(r.xdata),
            "signal_db": b.frame.signal_db,
            "snr_db": b.frame.snr_db,
            "frames": b.frames,
            "corrected": b.corrected,
            "seen_s": self._age(b.seen),
            "position_s": None if b.position is None else self._age(b.position_seen),
            "stale": self._as_of - b.seen > _STALE_S,
            "flight": b.flight(self._as_of),
            "highest_m": b.highest_m,
            "burst": b.has_risen and b.flight(self._as_of) in ("burst", "descending"),
            "estimated_pressure_hpa": estimated,
            "distance_km": distance,
            "bearing_deg": bearing,
            "elevation_deg": elevation,
            "landing": self._describe_landing(b, place),
            "trail": [list(p) for p in b.trail],
        }

    def _describe_landing(self, b: _Balloon, place: Location | None) -> dict[str, Any] | None:
        landing = b.estimate()
        if landing is None or b.estimated is None:
            return None
        distance, bearing = from_here(place, landing.place)
        passed = self._as_of - b.estimated[0]
        early, middle, late = (round(s - passed) for s in landing.after_s)
        return {
            "latitude": landing.place[0],
            "longitude": landing.place[1],
            "radius_km": round(landing.radius_km, 1),
            "in_s": middle,
            "between_s": [early, late],
            "burst_m": None if landing.burst_m is None else round(landing.burst_m, -2),
            "wind_known": round(landing.wind_known, 2),
            "distance_km": distance,
            "bearing_deg": bearing,
            "half": [list(p) for p in landing.half],
            "most": [list(p) for p in landing.most],
            "points": [list(p) for p in landing.points],
        }


def _describe_hunt(hunt: Hunt) -> dict[str, Any]:
    searching = hunt.phase == "searching"
    return {
        "phase": hunt.phase,
        "freq": hunt.freq,
        "window": list(hunt.window),
        "part": hunt.part + 1 if searching else None,
        "parts": hunt.parts if searching else None,
        "sweeps": hunt.sweeps,
        "patience_s": hunt.patience_s,
    }
