"""Where satellites are, when they pass, and receiving them while they do.

All of it is calculated from orbit data, without the radio. A pass only means that a satellite could
be heard. The space station sends SSTV pictures during occasional events, so nothing here may
suggest that a pass brings pictures.

Browsers get two messages: ``passes`` about the space station, for the SSTV panel, and
``satellites`` with all of them. The second has the path of each satellite for the next orbit as
timed points, sent every ten minutes; browsers calculate the positions between.

**Receiving.** Passes are recorded because the user asked for one, or by themselves for the
satellites for which that is switched on. There is one attempt per pass. :mod:`.passplan` decides
between passes that overlap, and :meth:`.Engine.begin_pass` whether the radio is free.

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
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from radiokit.config.satellites import ISS, Downlink, Satellite, load_satellites
from radiokit.server.config import (
    ISS_SSTV_HZ,
    Location,
    PassSettings,
    SatelliteSettings,
    read_settings,
)
from radiokit.server.engine import PASS_BYTES_PER_S, Engine, EngineError, PassTarget
from radiokit.server.orbit import Observer, Orbit, OrbitStore, Pass, Predictor, coverage_km
from radiokit.server.packets import PacketService
from radiokit.server.passplan import Wish, choose
from radiokit.server.recordings import PassInfo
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
#: Recording starts this long before a satellite rises and ends this long after it sets.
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


@dataclass(frozen=True)
class _Reception:
    """A pass that has the radio. It is finished as planned, whatever is calculated meanwhile."""

    id: str
    satellite: Satellite
    downlink: Downlink
    passing: Pass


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
        packets: PacketService | None = None,
    ) -> None:
        self._satellites = satellites or load_satellites()
        self._listener = listener
        self._engine = engine
        self._sstv = sstv
        self._packets = packets
        self._orbits = orbits or OrbitStore(self._satellites)
        self._file = settings_file or config_dir() / "station.json"
        self._clock = clock
        self._lock = threading.RLock()  # guards everything below
        self._settings = self._load()
        self._skies = {key: _Sky(s) for key, s in self._satellites.items()}
        self._notice: tuple[str, str] | None = None  # which satellite, and what went wrong
        self._active: _Reception | None = None
        self._requested: set[str] = set()  # ids of passes that the user asked for
        #: Why passes are not received (any more), by id.
        self._over: dict[str, Literal["declined", "failed", "stopped"]] = {}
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

    def orbits(self) -> dict[str, Orbit]:
        """The orbits that are known, by the satellite's name."""
        found = {s.name: self._orbits[key].orbit for key, s in self._satellites.items()}
        return {name: orbit for name, orbit in found.items() if orbit is not None}

    def set_location(self, location: Location | None) -> None:
        """Set or forget where the antenna is.

        Raises:
            OSError: It could not be stored.
        """
        with self._lock:
            changes: dict[str, Any] = {"location": location}
            if location is None:
                changes["satellites"] = {
                    key: s.model_copy(update={"auto_record": False})
                    for key, s in self._settings.satellites.items()
                }
            if location != self._settings.location:  # these are not the same passes any more
                self._over.clear()
                self._requested.clear()
                if location is not None and self._active is not None:
                    self._requested.add(self._active.id)  # (the recording goes on)
            self._change(changes)

    def set_auto_record(self, on: bool, min_elevation: float) -> None:
        """The same as :meth:`set_satellite`, for the space station."""
        with self._lock:
            s = self._settings.of(ISS)
            self.set_satellite(ISS, s.shown, s.downlink, on, min_elevation)

    def set_satellite(
        self,
        satellite: str,
        shown: bool,
        downlink: str | None,
        auto_record: bool | None = None,
        min_elevation: float | None = None,
    ) -> None:
        """Choose whether a satellite is shown, what to receive from it, and when.

        ``None`` leaves the last two as they are.
        """
        known = self._satellites.get(satellite)
        if known is None or (downlink is not None and known.downlink(downlink).id != downlink):
            raise ValueError("There is no such satellite or downlink.")
        with self._lock:
            before = self._settings.of(satellite)
            on = before.auto_record if auto_record is None else auto_record
            if on and self._settings.location is None:
                raise ValueError("Enter your location first.")
            if not shown and satellite != ISS:  # nothing is known about its passes then
                on = False
                if self._active is not None and self._active.satellite == known:
                    self._requested.add(self._active.id)  # (the recording goes on)
            chosen = SatelliteSettings(
                shown=shown,
                downlink=downlink,
                auto_record=on,
                min_elevation=before.min_elevation if min_elevation is None else min_elevation,
            )
            # Decide again about a pass under way.
            again = on and not before.auto_record
            for entry in self._skies[satellite].entries.values():
                if again or self._over.get(entry["id"]) == "failed":
                    self._over.pop(entry["id"], None)
            self._change({"satellites": {**self._settings.satellites, satellite: chosen}})

    def set_order(self, satellites: list[str]) -> None:
        """Choose which satellite is received if two pass at the same time: the first of these."""
        if sorted(satellites) != sorted(self._satellites):
            raise ValueError("The order must contain each satellite once.")
        self._change({"order": tuple(satellites)})

    def _change(self, changes: dict[str, Any]) -> None:
        with self._lock:
            settings = self._settings.model_copy(update=changes)
            self._store(settings)
            self._settings = settings
            self._notice = None
        self._tick()

    def record_pass(self, pass_id: str, on: bool) -> None:
        """Receive a pass, now or when it begins, or don't, even if it is being recorded.

        Raises:
            ValueError: There is no such pass.
        """
        with self._lock:
            found, active = self._find(pass_id), self._active
            if on and found is None:
                raise ValueError("This pass is over, or its times have changed.")
            self._notice = None
            if on:
                self._requested.add(pass_id)
                self._over.pop(pass_id, None)
                if (active and active.id == pass_id) and self._engine.pass_status != "recording":
                    self._end()  # it was stopped, and begins again
            else:
                self._requested.discard(pass_id)
                self._over.pop(pass_id, None)
                if found is not None and self._automatic(found[0].satellite.id, found[1]):
                    self._over[pass_id] = "declined"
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
        return self._settings.of(satellite).shown

    @property
    def _order(self) -> list[str]:
        """All satellites, the most important first."""
        wanted = [key for key in self._settings.order if key in self._satellites]
        return [*dict.fromkeys(wanted), *(key for key in self._satellites if key not in wanted)]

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
            plan = self._receive(now)
            self._publish(now, current)
            self._publish_satellites(plan)

    def _predict(self, sky: _Sky, now: dt.datetime) -> None:
        key = sky.satellite.id
        shown = self._shown(key) or (self._active is not None and self._active.satellite.id == key)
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
                self._recognize(sky)
            if not shown:
                sky.track = sky.track_time = None
            elif not fresh(sky.track_time, _TRACK_AFTER):
                sky.follow(now)
        except Exception:  # the others go on
            log.exception("%s: its passes can't be calculated", sky.satellite.name)
            sky.forget()

    def _recognize(self, sky: _Sky) -> None:
        """The pass being received keeps its id even if its times are quite different now, because
        the user has entered another location."""
        active = self._active
        if active is None or active.satellite != sky.satellite:
            return
        if all(e["id"] != active.id for e in sky.entries.values()):
            for p in sky.passes:
                if p.rise < active.passing.set and p.set > active.passing.rise:
                    sky.entries[p.rise]["id"] = active.id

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

    def _find(self, pass_id: str) -> tuple[_Sky, Pass] | None:
        for sky in self._skies.values():
            for p in sky.passes:
                if sky.entries[p.rise]["id"] == pass_id:
                    return sky, p
        return None

    def _automatic(self, satellite: str, passing: Pass) -> bool:
        s = self._settings.of(satellite)
        return s.auto_record and passing.max_elevation >= s.min_elevation

    def _still_wanted(self, active: _Reception) -> bool:
        return active.id not in self._over and (
            active.id in self._requested or self._automatic(active.satellite.id, active.passing)
        )

    def _wishes(self, now: dt.datetime) -> list[Wish]:
        """The passes that should be received, if they were the only ones."""
        active = self._active
        wishes = []
        if active is not None:
            p = active.passing
            wishes.append(Wish(active.id, p.rise, p.set, 0, requested=True, active=True))
        for rank, key in enumerate(self._order):
            sky = self._skies[key]
            for p in sky.passes:
                pass_id = sky.entries[p.rise]["id"]
                asked = pass_id in self._requested
                if (
                    p.set > now
                    and pass_id not in self._over
                    and (active is None or pass_id != active.id)
                    and (asked or self._automatic(key, p))
                ):
                    wishes.append(Wish(pass_id, p.rise, p.set, rank, asked))
        return wishes

    def _receive(self, now: dt.datetime) -> dict[str, dict[str, Any]]:
        """Begin and end passes. Returns what is planned for each pass, by id."""
        known = {e["id"] for sky in self._skies.values() for e in sky.entries.values()}
        if self._active is not None:
            known.add(self._active.id)
        self._requested &= known
        self._over = {k: v for k, v in self._over.items() if k in known}

        while True:
            wishes = self._wishes(now)
            chosen = choose(wishes)
            due = next(
                (
                    w
                    for w in wishes
                    if not w.active and chosen[w.id] is None and w.start - _MARGIN <= now
                ),
                None,
            )
            active = self._active
            if active is None:
                if due is None:
                    break
                self._begin(due.id)  # if it fails, it is out of the way, and another may be next
                continue
            taken = self._engine.pass_status in (None, "released")
            # (The margin at the end is left out if another satellite is rising.)
            over = now > active.passing.set + (dt.timedelta(0) if due else _MARGIN)
            if not taken and not over and self._still_wanted(active):
                break
            if taken:
                self._over.setdefault(active.id, "stopped")
            self._end()
        return self._plan(wishes, chosen)

    def _plan(
        self, wishes: list[Wish], chosen: dict[str, Wish | None]
    ) -> dict[str, dict[str, Any]]:
        plan: dict[str, dict[str, Any]] = {}
        for sky in self._skies.values():
            s = self._settings.of(sky.satellite.id)
            for p in sky.passes:
                pass_id = sky.entries[p.rise]["id"]
                if pass_id in self._over:
                    plan[pass_id] = {"status": "skipped", "reason": self._over[pass_id]}
                elif s.auto_record:  # (replaced below, unless it is too low)
                    plan[pass_id] = {"status": "skipped", "reason": "low"}
        for w in wishes:
            blocker = chosen[w.id]
            if w.active:
                stopped = self._engine.pass_status != "recording"
                plan[w.id] = {"status": "stopped" if stopped else "receiving"}
            elif blocker is None:
                plan[w.id] = {"status": "planned", "requested": w.requested}
            else:
                plan[w.id] = {
                    "status": "skipped",
                    "reason": "overlap",
                    "by": blocker.id,
                    "requested": w.requested,
                }
        return plan

    def _begin(self, pass_id: str) -> None:
        found = self._find(pass_id)
        assert found is not None
        sky, passing = found
        satellite = sky.satellite
        downlink = satellite.downlink(self._settings.of(satellite.id).downlink)
        info = PassInfo(
            satellite=satellite.id,
            name=satellite.name,
            catalog_number=satellite.catalog_number,
            downlink=downlink.id,
            type=downlink.type,
            freq=downlink.freq,
            bandwidth_hz=downlink.bandwidth_hz,
            time=passing.rise.replace(second=0, microsecond=0),
        )
        target = PassTarget(
            downlink.freq,
            downlink.bandwidth_hz,
            label=f"{satellite.id}_{downlink.freq / 1e6:.10g}MHz",
            details={
                "pass": info.model_dump(mode="json"),
                "orbit": self._orbits[satellite.id].text,
            },
        )
        begun = self._engine.begin_pass(target)
        problem = self._problem_with(begun)
        if problem is not None and not begun.cancel():
            # The radio may be doing it, or have done it a moment ago: nobody else would end it.
            # (If it has refused, there is no pass to end.)
            self._engine.end_pass()
        if problem is None:
            if self._packets is not None and downlink.type == "packet":
                self._packets.listen(downlink.freq)
            self._notice = None
            self._active = _Reception(pass_id, satellite, downlink, passing)
        else:
            self._over[pass_id] = "failed"
            self._notice = (satellite.id, f"The pass is not being recorded. {problem}")

    def _end(self) -> None:
        active, self._active = self._active, None
        assert active is not None
        if self._packets is not None:
            self._packets.listen(None)
        problem = self._problem_with(self._engine.end_pass())
        if problem is not None:
            self._notice = (active.satellite.id, f"The radio could not be put back. {problem}")

    @staticmethod
    def _problem_with(command: Future[None]) -> str | None:
        """Wait for the engine to carry out a command. Returns what went wrong."""
        try:
            command.result(_COMMAND_TIMEOUT_S)
        except EngineError as exc:
            return str(exc)
        except TimeoutError:
            return "The radio is not responding."
        return None

    # -- output ----------------------------------------------------------------------------------
    def _downloads(self) -> dict[str, Any]:
        """What browsers need for offering a download."""
        return {
            "next_update": _stamp(self._orbits.next_allowed(self._needed())),
            "updating": self._updating is not None and self._updating.is_alive(),
        }

    def _publish_satellites(self, plan: dict[str, dict[str, Any]]) -> None:
        satellites = []
        for key in self._order:
            sky = self._skies[key]
            known, cache = sky.satellite, self._orbits[key]
            chosen = self._settings.of(key)
            satellites.append(
                {
                    **known.model_dump(mode="json"),
                    "shown": chosen.shown,
                    "downlink": known.downlink(chosen.downlink).id,
                    "auto_record": chosen.auto_record,
                    "min_elevation": chosen.min_elevation,
                    "epoch": _stamp(cache.orbit.epoch) if cache.orbit else None,
                    "problem": cache.problem,
                    "track": sky.track,
                }
            )
        # (Passes that will have the radio are in the list even if their satellite isn't shown.)
        using = ("receiving", "stopped", "planned")
        entries = [
            (rise, {**e, "plan": plan.get(e["id"])})
            for key, sky in self._skies.items()
            for rise, e in sky.entries.items()
            if self._shown(key) or plan.get(e["id"], {}).get("status") in using
        ]
        entries.sort(key=lambda x: x[0])
        active = self._active
        state = {
            "type": "satellites",
            "satellites": satellites,
            "passes": [e for _, e in entries[:_MAX_PASSES_OF_ALL]],
            "orbit": self._downloads(),
            "receiving": active
            and {
                "pass": active.id,
                "satellite": active.satellite.id,
                "downlink": active.downlink.id,
                "until": _stamp(active.passing.set + _MARGIN),
                "recording": plan.get(active.id, {}).get("status") == "receiving",
            },
            "notice": self._notice and {"satellite": self._notice[0], "message": self._notice[1]},
            "bytes_per_s": PASS_BYTES_PER_S,
            "margin_s": _MARGIN.total_seconds(),
        }
        if state != self._published_satellites:
            self._published_satellites = state
            self._listener.on_satellites(state)

    def _publish(self, now: dt.datetime, current: Pass | None) -> None:
        location, s = self._settings.location, self._settings.of(ISS)
        cache, sky, active = self._orbits[ISS], self._skies[ISS], self._active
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
            "location": location.model_dump() if location else None,
            "auto_record": s.auto_record,
            "min_elevation": s.min_elevation,
            "freq": sky.satellite.downlink(s.downlink).freq,
            "recording": active is not None and active.satellite.id == ISS,
            "notice": self._notice[1] if self._notice and self._notice[0] == ISS else None,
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
