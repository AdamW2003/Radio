"""Where satellites are and when they pass, and for the space station Doppler and recording.

All of it is calculated from orbit data, without the radio. A pass only means that a satellite could
be heard. The space station sends SSTV pictures during occasional events, so nothing here may
suggest that a pass brings pictures.

Browsers get two messages: ``passes`` about the space station, for the SSTV panel, and
``satellites`` with all of them. The second has the path of each satellite for the next orbit as
timed points, sent every ten minutes; browsers calculate the positions between.

The observer's location is kept in one file on this computer, readable by its owner only. It is used
for calculations here and shown in the browser interface, and goes nowhere else: not into requests,
log messages or recordings.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import math
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from radiokit.config.satellites import ISS, Satellite, load_satellites
from radiokit.server.config import (
    ISS_SSTV_HZ,
    Location,
    PassSettings,
    SatelliteSettings,
    read_settings,
)
from radiokit.server.engine import Engine, EngineError
from radiokit.server.orbit import Observer, OrbitStore, Pass, Predictor, coverage_km
from radiokit.server.sstv import SstvService

__all__ = ["PassListener", "PassService", "config_dir"]

log = logging.getLogger(__name__)

_DAYS_AHEAD = 3.0
#: Passes listed for the space station alone, and for all satellites together.
_MAX_PASSES = 12
_MAX_PASSES_OF_ALL = 40
_RECALCULATE_AFTER = dt.timedelta(hours=1)
#: The path begins this long before now and goes on for one orbit and until well after the next
#: one is due, so that there are always points on both sides of a position.
_TRACK_STEP = dt.timedelta(minutes=1)
_TRACK_AFTER = dt.timedelta(minutes=10)
_TRACK_MARGIN = dt.timedelta(minutes=3)
#: Two calculations of the same pass differ by less than this.
_SAME_PASS = dt.timedelta(minutes=10)
#: Recording starts this long before the station rises and ends this long after it sets.
_MARGIN = dt.timedelta(seconds=20)
_COMMAND_TIMEOUT_S = 10


def config_dir() -> Path:
    """Folder for radiokit's settings."""
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "radiokit"


def _stamp(when: dt.datetime | None) -> str | None:
    return when.isoformat(timespec="seconds") if when else None


class PassListener(Protocol):
    """Receives what browsers need to know."""

    def on_passes(self, state: dict[str, Any]) -> None: ...

    def on_satellites(self, state: dict[str, Any]) -> None: ...


@dataclass
class _Sky:
    """What has been calculated for one satellite."""

    satellite: Satellite
    predictor: Predictor | None = None
    basis: tuple[Any, ...] | None = None  # what the rest was calculated from
    calculated: dt.datetime | None = None
    passes: list[Pass] = field(default_factory=list)
    #: The same for browsers, by the time it rises. Each keeps its id when calculated again.
    entries: dict[dt.datetime, dict[str, Any]] = field(default_factory=dict)
    track: dict[str, Any] | None = None
    track_time: dt.datetime | None = None

    def forget(self) -> None:
        """There is nothing to calculate from."""
        self.predictor, self.passes, self.entries = None, [], {}
        self.track = self.track_time = None

    def predict(self, now: dt.datetime) -> None:
        """Calculate the passes of the next days."""
        assert self.predictor is not None
        self.passes = self.predictor.passes(now - _MARGIN, _DAYS_AHEAD)
        before = {e["id"]: rise for rise, e in self.entries.items()}
        self.entries = {}
        for p in self.passes:
            known = (key for key, rise in before.items() if abs(rise - p.rise) < _SAME_PASS)
            key = next(known, f"{self.satellite.id} {p.rise:%Y-%m-%dT%H:%M}")
            self.entries[p.rise] = {
                "id": key,
                "satellite": self.satellite.id,
                "rise": _stamp(p.rise),
                "culmination": _stamp(p.culmination),
                "set": _stamp(p.set),
                "max_elevation": round(p.max_elevation, 1),
                "rise_azimuth": round(p.rise_azimuth),
                "culmination_azimuth": round(p.culmination_azimuth),
                "set_azimuth": round(p.set_azimuth),
                "path": [[round(a, 1), round(max(0.0, e), 1)] for a, e in p.path],
            }

    def follow(self, now: dt.datetime) -> None:
        """Calculate the path of the next orbit."""
        assert self.predictor is not None
        self.track_time = now
        start = now.replace(second=0, microsecond=0) - _TRACK_MARGIN
        length = self.predictor.period + _TRACK_AFTER + 2 * _TRACK_MARGIN
        points = self.predictor.track(start, _TRACK_STEP, math.ceil(length / _TRACK_STEP) + 1)
        self.track = {
            "start": start.timestamp(),
            "step_s": _TRACK_STEP.total_seconds(),
            "period_s": round(self.predictor.period.total_seconds()),
            "points": [
                [
                    round(p.latitude, 3),
                    round(p.longitude, 3),
                    round(p.altitude_km, 1),
                    round(coverage_km(p.altitude_km)),
                    round(p.east, 1),
                    round(p.north, 1),
                    round(p.up, 1),
                ]
                for p in points
            ],
        }
        if not points:
            self.track = None


class PassService:
    """Predicts passes and acts on them, once a second, on its own thread."""

    def __init__(
        self,
        listener: PassListener,
        engine: Engine,
        sstv: SstvService | None = None,
        orbits: OrbitStore | None = None,
        settings_file: Path | None = None,
        clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
        satellites: dict[str, Satellite] | None = None,
    ) -> None:
        self._satellites = satellites or load_satellites()
        self._listener = listener
        self._engine = engine
        self._sstv = sstv
        self._orbits = orbits or OrbitStore(self._satellites)
        self._file = settings_file or config_dir() / "station.json"
        self._clock = clock
        self._lock = threading.RLock()  # guards everything below
        self._settings = self._load()
        self._skies = {key: _Sky(s) for key, s in self._satellites.items()}
        self._notice: str | None = None
        self._recording: Pass | None = None  # the pass being recorded by itself
        self._attempted: dt.datetime | None = None  # end of the last pass dealt with
        self._published: str | None = None
        self._published_satellites: dict[str, Any] | None = None
        self._updating: threading.Thread | None = None
        self._wake = threading.Event()
        self._closing = False
        self._thread = threading.Thread(target=self._run, name="radiokit-passes", daemon=True)

    # -- lifecycle -------------------------------------------------------------------------------
    def launch(self) -> None:
        """Start working."""
        self._thread.start()

    def close(self) -> None:
        """Stop. A recording is completed by the engine."""
        self._closing = True
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join(_COMMAND_TIMEOUT_S + 1)

    # -- settings (any thread) -------------------------------------------------------------------
    @property
    def settings(self) -> PassSettings:
        """Settings in force."""
        return self._settings

    def set_location(self, location: Location | None) -> None:
        """Set or forget where the antenna is.

        Raises:
            OSError: It could not be stored.
        """
        changes: dict[str, Any] = {"location": location}
        if location is None:
            changes["auto_record"] = False
        self._change(changes)

    def set_auto_record(self, on: bool, min_elevation: float) -> None:
        """Choose whether passes are recorded, and how high they have to get."""
        if on and self._settings.location is None:
            raise ValueError("Enter your location first.")
        self._change({"auto_record": on, "min_elevation": min_elevation})

    def set_satellite(self, satellite: str, shown: bool, downlink: str) -> None:
        """Choose whether a satellite is shown, and which of its downlinks is used."""
        known = self._satellites.get(satellite)
        if known is None or known.downlink(downlink).id != downlink:
            raise ValueError("There is no such satellite or downlink.")
        chosen = SatelliteSettings(shown=shown, downlink=downlink)
        with self._lock:
            self._change({"satellites": {**self._settings.satellites, satellite: chosen}})

    def _change(self, changes: dict[str, Any]) -> None:
        with self._lock:
            settings = self._settings.model_copy(update=changes)
            self._store(settings)
            self._settings = settings
            self._notice = None
            self._attempted = None  # decide again about a pass under way
        self._tick()

    def update_orbit(self) -> None:
        """Download new orbit data now, for each satellite for which CelesTrak's rules allow it.

        Raises:
            ValueError: It is too early.
        """
        needed = self._needed()
        allowed = self._orbits.allowed(needed)
        if not allowed:
            when = self._orbits.next_allowed(needed) or self._clock()
            raise ValueError(
                "CelesTrak asks not to download more often than every two hours. "
                f"Try again after {when.astimezone():%H:%M}."
            )
        self._download(allowed)

    def _load(self) -> PassSettings:
        try:
            settings, ignored = read_settings(self._file.read_text("utf-8"))
        except FileNotFoundError:
            return PassSettings()
        except (OSError, ValueError):
            log.warning("%s can't be read and is ignored", self._file)
            return PassSettings()
        if ignored:
            log.warning("%s: ignored what isn't understood: %s", self._file, ", ".join(ignored))
        return settings

    def _store(self, settings: PassSettings) -> None:
        self._file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._file.with_suffix(".tmp")
        temporary.unlink(missing_ok=True)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(settings.model_dump_json(indent=2) + "\n")
        temporary.replace(self._file)

    # -- work ------------------------------------------------------------------------------------
    def _run(self) -> None:
        while not self._closing:
            try:
                self._tick()
            except Exception:
                log.exception("pass prediction failed")
            self._wake.wait(1)

    def _shown(self, satellite: str) -> bool:
        chosen = self._settings.satellites.get(satellite)
        return chosen is None or chosen.shown

    def _needed(self) -> list[str]:
        """Satellites whose orbit is wanted. The SSTV panel always shows the space station's."""
        return [key for key in self._satellites if key == ISS or self._shown(key)]

    def _download(self, satellites: list[str]) -> None:
        """Get orbit data on a thread of its own: the network may be slow."""
        with self._lock:
            if self._updating is not None and self._updating.is_alive():
                return
            self._updating = threading.Thread(
                target=self._orbits.update,
                args=(satellites,),
                name="radiokit-orbit",
                daemon=True,
            )
            self._updating.start()

    def _tick(self) -> None:
        with self._lock:
            now = self._clock()
            # Without a location there is no use for the data, so nothing is requested.
            if self._settings.location is not None and (due := self._orbits.due(self._needed())):
                self._download(due)
            for sky in self._skies.values():
                self._predict(sky, now)
            station = self._skies[ISS].passes
            current = next((p for p in station if p.rise - _MARGIN <= now <= p.set + _MARGIN), None)
            self._correct_doppler(now, current)
            self._record(now, current)
            self._publish(now, current)
            self._publish_satellites()

    def _predict(self, sky: _Sky, now: dt.datetime) -> None:
        key = sky.satellite.id
        shown = self._shown(key)
        location = self._settings.location if shown or key == ISS else None
        orbit = self._orbits[key].orbit
        basis = (location, orbit)
        # (The last pass stays in the list until its margin is over.)
        if any(p.set + _MARGIN <= now for p in sky.passes):
            sky.passes = [p for p in sky.passes if p.set + _MARGIN > now]
            sky.entries = {p.rise: sky.entries[p.rise] for p in sky.passes}

        def fresh(since: dt.datetime | None, limit: dt.timedelta) -> bool:
            return since is not None and dt.timedelta(0) <= now - since < limit

        changed = basis != sky.basis
        if changed:
            sky.basis, sky.track_time = basis, None
            if location is None or orbit is None:
                sky.forget()
            else:
                place = Observer(location.latitude, location.longitude, location.altitude_m)
                sky.predictor = Predictor(orbit, place)
        if sky.predictor is None:
            return
        try:
            if changed or not fresh(sky.calculated, _RECALCULATE_AFTER):
                sky.calculated = now
                sky.predict(now)
            if not shown:
                sky.track = sky.track_time = None
            elif not fresh(sky.track_time, _TRACK_AFTER):
                sky.follow(now)
        except Exception:  # the others go on
            log.exception("%s: its passes can't be calculated", sky.satellite.name)
            sky.forget()

    def _correct_doppler(self, now: dt.datetime, current: Pass | None) -> None:
        """Let the SSTV decoder follow the shift. Only a real signal has one."""
        if self._sstv is None:
            return
        shift = 0.0
        on_downlink = abs(self._sstv.settings.freq - ISS_SSTV_HZ) < 1
        predictor = self._skies[ISS].predictor
        if current and predictor and on_downlink and self._engine.receiving == "rtlsdr":
            shift = round(predictor.position(now).doppler_hz(ISS_SSTV_HZ), -1)
        self._sstv.set_shift(shift)

    def _record(self, now: dt.datetime, current: Pass | None) -> None:
        s = self._settings
        wanted = current is not None and s.auto_record and current.max_elevation >= s.min_elevation
        if self._recording is not None and (not wanted or now > self._recording.set + _MARGIN):
            self._recording = None
            self._finish(self._engine.end_pass)
        if not wanted or current is None or self._recording is not None:
            return
        # One attempt per pass. (Its times move a little when it is calculated again.)
        if self._attempted is not None and current.rise < self._attempted:
            return
        self._attempted = current.set
        if self._finish(lambda: self._engine.begin_pass(ISS_SSTV_HZ)):
            self._recording = current

    def _finish(self, command: Callable[[], Any]) -> bool:
        try:
            command().result(_COMMAND_TIMEOUT_S)
        except EngineError as exc:
            self._notice = f"The pass is not being recorded. {exc}"
            return False
        except TimeoutError:
            self._notice = "The pass is not being recorded: the radio is not responding."
            return False
        self._notice = None
        return True

    # -- output ----------------------------------------------------------------------------------
    def _downloads(self) -> dict[str, Any]:
        """What browsers need for offering a download."""
        return {
            "next_update": _stamp(self._orbits.next_allowed(self._needed())),
            "updating": self._updating is not None and self._updating.is_alive(),
        }

    def _publish_satellites(self) -> None:
        satellites = []
        for key, sky in self._skies.items():
            known, cache = sky.satellite, self._orbits[key]
            chosen = self._settings.satellites.get(key, SatelliteSettings())
            satellites.append(
                {
                    **known.model_dump(mode="json"),
                    "shown": chosen.shown,
                    "downlink": known.downlink(chosen.downlink).id,
                    "epoch": _stamp(cache.orbit.epoch) if cache.orbit else None,
                    "problem": cache.problem,
                    "track": sky.track,
                }
            )
        entries = [
            (r, e) for k, s in self._skies.items() if self._shown(k) for r, e in s.entries.items()
        ]
        entries.sort(key=lambda x: x[0])
        state = {
            "type": "satellites",
            "satellites": satellites,
            "passes": [e for _, e in entries[:_MAX_PASSES_OF_ALL]],
            "orbit": self._downloads(),
        }
        if state != self._published_satellites:
            self._published_satellites = state
            self._listener.on_satellites(state)

    def _publish(self, now: dt.datetime, current: Pass | None) -> None:
        s, cache, sky = self._settings, self._orbits[ISS], self._skies[ISS]
        orbit = cache.orbit
        position = None
        if current and sky.predictor and current.rise <= now <= current.set:
            p = sky.predictor.position(now)
            position = {
                "elevation": round(p.elevation, 1),
                "azimuth": round(p.azimuth, 1),
                "range_km": round(p.range_km),
                "doppler_hz": round(p.doppler_hz(ISS_SSTV_HZ)),
            }
        state = {
            "type": "passes",
            **s.model_dump(exclude={"satellites"}),
            "recording": self._recording is not None,
            "notice": self._notice,
            "orbit": {
                "epoch": _stamp(orbit.epoch) if orbit else None,
                "fetched": _stamp(cache.fetched),
                "problem": cache.problem,
                **self._downloads(),
            },
            "passes": [
                {
                    "rise": _stamp(p.rise),
                    "culmination": _stamp(p.culmination),
                    "set": _stamp(p.set),
                    "max_elevation": round(p.max_elevation, 1),
                    "rise_azimuth": round(p.rise_azimuth),
                    "set_azimuth": round(p.set_azimuth),
                    "max_doppler_hz": round(p.doppler_hz(ISS_SSTV_HZ)),
                }
                for p in sky.passes[:_MAX_PASSES]
            ],
            "position": position,
        }
        text = json.dumps(state)
        if text != self._published:
            self._published = text
            self._listener.on_passes(state)
