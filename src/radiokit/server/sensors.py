"""Wireless sensors in the server: a list of what is heard nearby, decoded by rtl_433.

It works while the radio is tuned for it, or plays a recording made in one of the bands. What it has
in common with tracking aircraft and ships is in :mod:`radiokit.server.tracking`, and how sensors
are received in :mod:`radiokit.sensors`.

**Which sensor is which.** Told apart by model, number and channel. Two devices can have the same,
and some get a new number with a new battery.

**Other people's sensors** are only kept in memory, for ten minutes, and never logged or stored.
The numbers of tyre sensors in particular would tell whose car was where. Only sensors that the user
has named or marked are stored, in one file on this computer.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import statistics
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from radiokit.dsp.types import ComplexArray
from radiokit.sensors import BANDS, Band, SensorReceiver, rtl433
from radiokit.sensors.bands import RATE, covers
from radiokit.sensors.message import PSI_PER_BAR, Message, Reading, SensorType, classify
from radiokit.server.config import Location
from radiokit.server.tracking import Tracker, Tracking
from radiokit.server.workers import IqBlock

__all__ = [
    "MAX_NAME",
    "OwnSensor",
    "SensorError",
    "SensorListener",
    "SensorService",
    "sensor_options",
]

log = logging.getLogger(__name__)

_MAX_SENSORS = 200
_MAX_OWN = 100
_MAX_FIELDS = 40
MAX_NAME = 40
_REMOVE_AFTER_S = 600.0
#: Not heard for so long, or for three times as long as usual: it fades.
_STALE_AFTER_S = 300.0
_STALE_INTERVALS = 3
#: Sensors repeat what they send. Messages closer together than this are one transmission.
_ONE_TRANSMISSION_S = 2.0
_INTERVALS = 20
#: The usual interval needs so many of them, or it would only be a guess.
_MIN_INTERVALS = 3
#: For the charts: values per reading, and readings per sensor.
_MAX_POINTS = 120
_MAX_CHARTS = 8
#: ``battery_ok`` is 0 or 1 for most devices, and a level for some.
_LOW_BATTERY = 0.1
#: How often to look whether rtl_433 is installed.
_LOOK_INTERVAL_S = 2.0


class SensorListener(Protocol):
    """Receives what browsers need to know. Called from the service's own thread."""

    def on_sensors(self, state: dict[str, Any]) -> None: ...


class SensorError(Exception):
    """Something about a sensor could not be changed; the message is for the user."""


def sensor_options() -> dict[str, Any]:
    """The bands to choose from, and what else browsers need to know once."""
    return {
        "bands": [_describe_band(band) for band in BANDS.values()],
        "psi_per_bar": PSI_PER_BAR,
    }


def _describe_band(band: Band) -> dict[str, Any]:
    return {"id": band.id, "freq": band.freq, "name": band.name, "where": band.where}


class OwnSensor(BaseModel):
    """What the user has set for a sensor. The only thing about sensors that is stored."""

    model_config = ConfigDict(extra="ignore", frozen=True, allow_inf_nan=False)

    model: str = Field(min_length=1, max_length=64)
    id: str | None = Field(default=None, max_length=32)
    channel: str | None = Field(default=None, max_length=32)
    #: So that it can be shown before it is heard.
    type: SensorType = "other"
    name: str = Field(default="", max_length=MAX_NAME)
    mine: bool = False
    warn_battery: bool = True
    #: Warn if the pressure of a tyre is lower than this.
    min_pressure_bar: Annotated[float, Field(ge=0.5, le=15)] | None = None

    @field_validator("name")
    @classmethod
    def _printable(cls, v: str) -> str:
        return "".join(c for c in v if c.isprintable()).strip()

    @property
    def key(self) -> str:
        return key_of((self.model, self.id, self.channel))


def key_of(identity: tuple[str, str | None, str | None]) -> str:
    """A short name for commands and addresses. Always the same for the same sensor."""
    return hashlib.blake2b(json.dumps(identity).encode(), digest_size=6).hexdigest()


@dataclass
class _Sensor:
    """What is known about one sensor. Times are from the service's clock."""

    key: str
    model: str
    id: str | None
    channel: str | None
    tyre: bool
    seen: float
    transmissions: int = 0
    began: float = 0.0  # the last transmission
    intervals: deque[float] = field(default_factory=lambda: deque(maxlen=_INTERVALS))
    #: By name, with when it was received. Weather stations send them in several messages.
    readings: dict[str, tuple[Reading, float]] = field(default_factory=dict)
    flags: dict[str, tuple[bool, bool]] = field(default_factory=dict)
    others: dict[str, str] = field(default_factory=dict)
    battery: float | None = None
    checked: str | None = None
    freq: float | None = None
    signal_db: float | None = None
    snr_db: float | None = None
    history: dict[str, list[tuple[float, float]]] = field(default_factory=dict)

    def update(self, m: Message, now: float) -> None:
        """Take over what a message says."""
        first = self.transmissions == 0
        if first or now - self.seen >= _ONE_TRANSMISSION_S:
            if not first:
                self.intervals.append(now - self.began)
            self.began = now
            self.transmissions += 1
        self.seen = now
        for name, reading in m.readings.items():
            if name in self.readings or len(self.readings) < _MAX_FIELDS:
                self.readings[name] = (reading, now)
                self._remember(name, reading.value)
        for label, is_so, matters in m.flags:
            self.flags[label] = (is_so, matters)
        for name, text in m.others.items():
            if name in self.others or len(self.others) < _MAX_FIELDS:
                self.others[name] = text
        if m.battery is not None:
            self.battery = m.battery
        self.checked = m.checked
        self.freq, self.signal_db, self.snr_db = m.freq, m.signal_db, m.snr_db

    def _remember(self, name: str, value: float) -> None:
        points = self.history.get(name)
        if points is None:
            if len(self.history) >= _MAX_CHARTS:
                return
            points = self.history[name] = []
        if points and points[-1][0] == self.began:
            points[-1] = (self.began, value)  # a repetition
            return
        if len(points) >= _MAX_POINTS:
            del points[1:-1:2]  # keep all of the time, with every other point
        points.append((self.began, value))

    @property
    def interval_s(self) -> float | None:
        """The usual time from one transmission to the next. A few that were missed don't matter."""
        return statistics.median(self.intervals) if len(self.intervals) >= _MIN_INTERVALS else None

    @property
    def patience_s(self) -> float:
        """Seconds of silence after which it fades."""
        usual = self.interval_s
        return _STALE_AFTER_S if usual is None else min(_STALE_AFTER_S, _STALE_INTERVALS * usual)

    @property
    def type(self) -> SensorType:
        readings = [r for r, _ in self.readings.values()]
        return classify(self.model, self.tyre, readings, self.flags, self.others)


class _OwnSensors:
    """The sensors that the user has named or marked, in a file that only the user can read."""

    def __init__(self, file: Path | None) -> None:
        self._file = file
        self.by_key: dict[str, OwnSensor] = self._load()

    def _load(self) -> dict[str, OwnSensor]:
        if self._file is None:
            return {}
        try:
            entries = json.loads(self._file.read_text("utf-8"))["sensors"]
            if not isinstance(entries, list):
                raise ValueError("not a list")
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("%s can't be read and is ignored", self._file)
            return {}
        found: dict[str, OwnSensor] = {}
        for entry in entries[:_MAX_OWN]:
            with contextlib.suppress(
                ValidationError
            ):  # one that is damaged doesn't cost the others
                own = OwnSensor.model_validate(entry)
                found[own.key] = own
        return found

    def put(self, own: OwnSensor) -> None:
        """Remember what is set for a sensor, or forget it if that is nothing."""
        changed = {k: v for k, v in self.by_key.items() if k != own.key}
        if own.name or own.mine:
            if len(changed) >= _MAX_OWN:
                raise SensorError(f"No more than {_MAX_OWN} sensors can be named.")
            changed[own.key] = own
        try:
            self._store(changed)
        except OSError as exc:
            raise SensorError(f"Could not store it: {exc.strerror or exc}") from exc
        self.by_key = changed

    def _store(self, sensors: dict[str, OwnSensor]) -> None:
        if self._file is None:
            return
        self._file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._file.with_suffix(".tmp")
        temporary.unlink(missing_ok=True)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            entries = [own.model_dump(mode="json") for own in sensors.values()]
            f.write(json.dumps({"sensors": entries}, indent=2, ensure_ascii=False) + "\n")
        temporary.replace(self._file)


class SensorService(Tracker[_Sensor, Message]):
    """Owns rtl_433 and the list of sensors.

    Args:
        listener: Where the list goes, at most once a second.
        file: Where the user's own sensors are stored. ``None``: nowhere.
        clock: Seconds, never going backwards (a hook for tests).
    """

    kind = "sensors"

    def __init__(
        self,
        listener: SensorListener,
        file: Path | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(listener.on_sensors, lambda: None, clock)
        #: What the radio is tuned to for sensors, or was last. Set by the engine.
        self.band: Band = BANDS["433"]
        #: A recording is being played. Set by the engine.
        self.playing = False
        # Guarded by the lock:
        self._own = _OwnSensors(file)
        self._receiving: Band | None = None  # in a recording it can be another one than ``band``
        self._listened_s = 0.0
        self._lost_s = 0.0
        self._malformed = 0
        self._problem: str | None = None
        self._version: str | None = None
        # Only touched by the worker's thread.
        self._receiver: SensorReceiver | None = None
        self._format = (0.0, 0.0)
        self._early: list[Message] = []
        # When it was last looked for rtl_433, and whether it was there. (Two threads may do so.)
        self._looked: tuple[float, bool] = (-_LOOK_INTERVAL_S, False)

    # -- asked by the engine ---------------------------------------------------------------------
    @property
    def installed(self) -> bool:
        """Whether rtl_433 is there. It can be installed while radiokit runs."""
        if time.monotonic() - self._looked[0] < _LOOK_INTERVAL_S:
            return self._looked[1]
        return self.look()

    def look(self) -> bool:
        """Look for rtl_433 right now: it may have been installed a moment ago."""
        self._looked = (time.monotonic(), rtl433.find() is not None)
        return self._looked[1]

    @property
    def gave_up(self) -> bool:
        """rtl_433 failed again and again. Listening has to be started anew."""
        receiver = self._receiver
        return receiver is not None and receiver.gave_up

    def receives(self, center_freq: float, sample_rate: float) -> bool:
        return self._band_in(center_freq, sample_rate) is not None

    def _band_in(self, center_freq: float, sample_rate: float) -> Band | None:
        """Which band to decode from what is received."""
        if not self.playing:  # just listening nearby doesn't start another program
            tuned = abs(center_freq - self.band.center) < 1 and abs(sample_rate - RATE) < 1
            return self.band if tuned else None
        bands = (self.band, *BANDS.values())
        return next((b for b in bands if covers(b, center_freq, sample_rate)), None)

    def set_status(self, status: Tracking, started_here: bool) -> None:
        super().set_status(status, started_here)
        if status in ("stopped", "paused"):
            self._worker.call(self._end_stream)  # the radio may only have been tuned elsewhere

    def close(self) -> None:
        super().close()
        if self._receiver is not None:
            self._receiver.close()

    # -- decoding (worker thread) ----------------------------------------------------------------
    def _decode(self, block: IqBlock) -> None:
        if self._format != (block.center_freq, block.sample_rate):
            self._close_receiver()
            self._format = (block.center_freq, block.sample_rate)
        super()._decode(block)

    def _close_receiver(self) -> None:
        receiver, self._receiver = self._receiver, None
        if receiver is not None:
            receiver.close()

    def _reset(self) -> None:
        self._close_receiver()
        with self._lock:
            # Perhaps another band: the list has what was heard in the time that is shown with it.
            self._clear()
            self._listened_s = self._lost_s = 0.0
            self._malformed = 0
            self._problem = self._receiving = None

    def _skip(self, samples: int) -> None:
        if self._receiver is not None:
            self._early += self._receiver.skip(samples)
        with self._lock:
            self._lost_s += samples / self._format[1]

    def _find(self, iq: ComplexArray) -> list[Message]:
        if self._receiver is None:
            band = self._band_in(*self._format)
            if band is None or not self.installed:
                return []
            self._receiver = SensorReceiver(band, *self._format)
            with self._lock:
                self._receiving = band
        receiver = self._receiver
        found = self._early + receiver.process(iq)
        self._early = []
        with self._lock:
            self._problem = receiver.problem
            self._malformed = receiver.malformed
            self._version = receiver.version or self._version
            if receiver.problem is None:
                self._listened_s += iq.size / self._format[1]
        return found

    def _finish(self) -> list[Message]:
        receiver, self._receiver = self._receiver, None
        return [] if receiver is None else receiver.finish()

    # -- the list (with the lock held) -----------------------------------------------------------
    def _update(self, found: Message, now: float) -> None:
        self._messages += 1
        key = key_of(found.key)
        sensor = self._items.get(key)
        if sensor is None:
            if len(self._items) >= _MAX_SENSORS:
                others = [s for s in self._items.values() if s.key not in self._own.by_key]
                if not others:
                    return
                del self._items[min(others, key=lambda s: s.seen).key]
            sensor = self._items[key] = _Sensor(key, *found.key, tyre=found.tyre, seen=now)
        sensor.update(found, now)

    def _remove_old(self) -> None:
        for sensor in list(self._items.values()):
            # One's own stay: that one of them is silent is worth knowing.
            if self._clock() - sensor.seen > _REMOVE_AFTER_S and sensor.key not in self._own.by_key:
                del self._items[sensor.key]

    def state(self) -> dict[str, Any]:
        with self._lock:
            self._remove_old()  # also while the radio does something else
        state = super().state()
        with self._lock:
            silent = [own for key, own in self._own.by_key.items() if key not in self._items]
        state[self.kind] += [_not_heard(own) for own in silent]
        return state

    def _more(self) -> dict[str, Any]:
        band = self._receiving if self._live and self._receiving else self.band
        return {
            "band": _describe_band(band),
            "installed": self.installed,
            "version": self._version,
            "problem": self._problem,
            "gave_up": self._problem is not None and self.gave_up,
            "listened_s": int(self._listened_s),
            "lost_s": round(self._lost_s, 1),
            "malformed": self._malformed,
        }

    def _describe(self, item: _Sensor, place: Location | None) -> dict[str, Any]:
        s, own = item, self._own.by_key.get(item.key)
        pressure = s.readings.get("pressure")
        warnings = []
        if own is not None and own.mine:
            if own.warn_battery and s.battery is not None and s.battery <= _LOW_BATTERY:
                warnings.append("battery")
            limit = own.min_pressure_bar
            bar = pressure[0].value if pressure and pressure[0].unit == "bar" else None
            if limit is not None and bar is not None and bar < limit:
                warnings.append("pressure")
        usual = s.interval_s
        return {
            "key": s.key,
            "model": s.model,
            "id": s.id,
            "channel": s.channel,
            "type": s.type,
            **_settings(own),
            "warnings": warnings,
            "readings": [
                {
                    "name": r.name,
                    "label": r.label,
                    "value": r.value,
                    "unit": r.unit,
                    "seen_s": self._age(when),
                    "points": len(s.history.get(r.name, ())),
                }
                for r, when in s.readings.values()
            ],
            "flags": [
                {"label": label, "on": is_so, "matters": matters}
                for label, (is_so, matters) in s.flags.items()
            ],
            "others": dict(s.others),
            "battery": s.battery,
            "battery_low": None if s.battery is None else s.battery <= _LOW_BATTERY,
            "checked": s.checked,
            "freq": s.freq,
            "signal_db": s.signal_db,
            "snr_db": s.snr_db,
            "transmissions": s.transmissions,
            "interval_s": None if usual is None else round(usual, 1),
            "seen_s": self._age(s.seen),
            "stale": self._as_of - s.seen > s.patience_s,
        }

    # -- asked by browsers (any thread) ----------------------------------------------------------
    def history(self, key: str) -> list[dict[str, Any]] | None:
        """The values for charts, oldest first, with times in seconds since 1970."""
        with self._lock:
            sensor = self._items.get(key)
            if sensor is None:
                return None
            since = time.time() - self._clock()
            return [
                {
                    "name": name,
                    "label": sensor.readings[name][0].label,
                    "unit": sensor.readings[name][0].unit,
                    "points": [[round(since + when, 1), value] for when, value in points],
                }
                for name, points in sensor.history.items()
            ]

    def set_own(
        self,
        key: str,
        changes: Mapping[str, Any],
    ) -> None:
        """Name a sensor, or mark it as one's own. With neither, it is forgotten.

        ``changes``: only what changes, of the settings of :class:`OwnSensor`. (Browsers may not
        know yet what was set a moment ago.)

        Raises:
            SensorError: There is no such sensor, or it can't be stored.
        """
        with self._lock:
            before = self._own.by_key.get(key)
            known = before or self._items.get(key)
            if known is None:
                raise SensorError("This sensor is no longer in the list.")
            try:
                own = OwnSensor(
                    model=known.model,
                    id=known.id,
                    channel=known.channel,
                    type=known.type,
                    **(_settings(before) | dict(changes)),
                )
            except ValidationError as exc:
                raise SensorError("These settings make no sense.") from exc
            self._own.put(own)
        self._publisher.changed()


def _settings(own: OwnSensor | None) -> dict[str, Any]:
    """What the user has set, for browsers."""
    return {
        "name": own.name if own else "",
        "mine": own.mine if own else False,
        "warn_battery": own.warn_battery if own else True,
        "min_pressure_bar": own.min_pressure_bar if own else None,
    }


def _not_heard(own: OwnSensor) -> dict[str, Any]:
    """An entry of the list for a sensor that hasn't been heard since listening was started."""
    unknown = ("battery", "battery_low", "checked", "freq", "signal_db", "snr_db", "interval_s")
    return {
        "key": own.key,
        "model": own.model,
        "id": own.id,
        "channel": own.channel,
        "type": own.type,
        **_settings(own),
        "warnings": [],
        "readings": [],
        "flags": [],
        "others": {},
        **dict.fromkeys(unknown),
        "transmissions": 0,
        "seen_s": None,
        "stale": True,
    }
