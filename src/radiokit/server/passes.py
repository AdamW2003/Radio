"""Passes of the space station: prediction, Doppler correction and automatic recording.

A pass only means that the station can be heard. It sends SSTV pictures during occasional events,
so nothing here may suggest that a pass brings pictures.

The observer's location is kept in one file on this computer, readable by its owner only. It is used
for calculations here and shown in the browser interface, and goes nowhere else: not into requests,
log messages or recordings.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from pydantic import ValidationError

from radiokit.server.config import ISS_SSTV_HZ, Location, PassSettings
from radiokit.server.engine import Engine, EngineError
from radiokit.server.orbit import Observer, OrbitCache, Pass, Predictor
from radiokit.server.sstv import SstvService

__all__ = ["PassListener", "PassService", "config_dir"]

log = logging.getLogger(__name__)

_DAYS_AHEAD = 3.0
_MAX_PASSES = 12
_RECALCULATE_AFTER = dt.timedelta(hours=1)
#: Recording starts this long before the station rises and ends this long after it sets.
_MARGIN = dt.timedelta(seconds=20)
_COMMAND_TIMEOUT_S = 10


def config_dir() -> Path:
    """Folder for radiokit's settings."""
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "radiokit"


class PassListener(Protocol):
    """Receives what browsers need to know."""

    def on_passes(self, state: dict[str, Any]) -> None: ...


class PassService:
    """Predicts passes and acts on them, once a second, on its own thread."""

    def __init__(
        self,
        listener: PassListener,
        engine: Engine,
        sstv: SstvService | None = None,
        cache: OrbitCache | None = None,
        settings_file: Path | None = None,
        clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    ) -> None:
        self._listener = listener
        self._engine = engine
        self._sstv = sstv
        self._cache = cache or OrbitCache()
        self._file = settings_file or config_dir() / "station.json"
        self._clock = clock
        self._lock = threading.RLock()  # guards everything below
        self._settings = self._load()
        self._predictor: Predictor | None = None
        self._basis: tuple[Any, ...] | None = None  # what the passes were calculated from
        self._passes: list[Pass] = []
        self._calculated: dt.datetime | None = None
        self._notice: str | None = None
        self._recording: Pass | None = None  # the pass being recorded by itself
        self._attempted: dt.datetime | None = None  # end of the last pass dealt with
        self._published: str | None = None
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

    def _change(self, changes: dict[str, Any]) -> None:
        with self._lock:
            settings = self._settings.model_copy(update=changes)
            self._store(settings)
            self._settings = settings
            self._notice = None
            self._attempted = None  # decide again about a pass under way
        self._tick()

    def update_orbit(self) -> None:
        """Download new orbit data now, if CelesTrak's rules allow it.

        Raises:
            ValueError: It is too early.
        """
        allowed = self._cache.next_allowed
        if allowed is not None and self._clock() < allowed:
            raise ValueError(
                "CelesTrak asks not to download more often than every two hours. "
                f"Try again after {allowed.astimezone():%H:%M}."
            )
        self._download()

    def _load(self) -> PassSettings:
        try:
            return PassSettings.model_validate_json(self._file.read_text("utf-8"))
        except FileNotFoundError:
            return PassSettings()
        except (OSError, ValidationError, ValueError):
            log.warning("%s can't be read and is ignored", self._file)
            return PassSettings()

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

    def _download(self) -> None:
        """Get orbit data on a thread of its own: the network may be slow."""
        with self._lock:
            if self._updating is not None and self._updating.is_alive():
                return
            self._updating = threading.Thread(
                target=self._cache.update, name="radiokit-orbit", daemon=True
            )
            self._updating.start()

    def _tick(self) -> None:
        with self._lock:
            now = self._clock()
            # Without a location there is no use for the data, so nothing is requested.
            if self._settings.location is not None and self._cache.due():
                self._download()
            self._predict(now)
            current = next(
                (p for p in self._passes if p.rise - _MARGIN <= now <= p.set + _MARGIN), None
            )
            self._correct_doppler(now, current)
            self._record(now, current)
            self._publish(now, current)

    def _predict(self, now: dt.datetime) -> None:
        location, orbit = self._settings.location, self._cache.orbit
        basis = (location, orbit)
        # (The last pass stays in the list until its margin is over.)
        self._passes = [p for p in self._passes if p.set + _MARGIN > now]
        fresh = self._calculated is not None and (
            dt.timedelta(0) <= now - self._calculated < _RECALCULATE_AFTER
        )
        if basis == self._basis and fresh:
            return
        self._basis, self._calculated = basis, now
        if location is None or orbit is None:
            self._predictor, self._passes = None, []
            return
        self._predictor = Predictor(
            orbit, Observer(location.latitude, location.longitude, location.altitude_m)
        )
        self._passes = self._predictor.passes(now - _MARGIN, _DAYS_AHEAD)[:_MAX_PASSES]

    def _correct_doppler(self, now: dt.datetime, current: Pass | None) -> None:
        """Let the SSTV decoder follow the shift. Only a real signal has one."""
        if self._sstv is None:
            return
        shift = 0.0
        on_downlink = abs(self._sstv.settings.freq - ISS_SSTV_HZ) < 1
        if current and self._predictor and on_downlink and self._engine.receiving == "rtlsdr":
            shift = round(self._predictor.position(now).doppler_hz(ISS_SSTV_HZ), -1)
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
    def _publish(self, now: dt.datetime, current: Pass | None) -> None:
        s, cache = self._settings, self._cache

        def stamp(when: dt.datetime | None) -> str | None:
            return when.isoformat(timespec="seconds") if when else None

        orbit = cache.orbit
        position = None
        if current and self._predictor and current.rise <= now <= current.set:
            p = self._predictor.position(now)
            position = {
                "elevation": round(p.elevation, 1),
                "azimuth": round(p.azimuth, 1),
                "range_km": round(p.range_km),
                "doppler_hz": round(p.doppler_hz(ISS_SSTV_HZ)),
            }
        state = {
            "type": "passes",
            **s.model_dump(),
            "recording": self._recording is not None,
            "notice": self._notice,
            "orbit": {
                "epoch": stamp(orbit.epoch) if orbit else None,
                "fetched": stamp(cache.fetched),
                "problem": cache.problem,
                "next_update": stamp(cache.next_allowed),
                "updating": self._updating is not None and self._updating.is_alive(),
            },
            "passes": [
                {
                    "rise": stamp(p.rise),
                    "culmination": stamp(p.culmination),
                    "set": stamp(p.set),
                    "max_elevation": round(p.max_elevation, 1),
                    "rise_azimuth": round(p.rise_azimuth),
                    "set_azimuth": round(p.set_azimuth),
                    "max_doppler_hz": round(p.doppler_hz(ISS_SSTV_HZ)),
                }
                for p in self._passes
            ],
            "position": position,
        }
        text = json.dumps(state)
        if text != self._published:
            self._published = text
            self._listener.on_passes(state)
