"""Aircraft in the server: decodes ADS-B and keeps a picture of what is flying nearby.

It works whenever the radio is at 1090 MHz and 2 MS/s. See :mod:`radiokit.server.tracking`.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from radiokit.adsb.demod import FREQ_HZ, SAMPLE_RATE
from radiokit.decoders.adsb import AdsbDecoder
from radiokit.decoders.base import Detection
from radiokit.dsp.types import ComplexArray
from radiokit.server.config import Location
from radiokit.server.tracking import Tracker

__all__ = ["AircraftListener", "AircraftService", "is_adsb"]

_STALE_S = 15.0
_REMOVE_S = 60.0
_MAX_AIRCRAFT = 300
#: A trail has at most this many points, at least this far apart: the last four minutes.
_TRAIL_POINTS = 60
_TRAIL_STEP_S = 4.0
#: What the autopilot is set to, squawks and emergencies are no longer true if not repeated.
_FORGET_S = 60.0
#: The farthest aircraft are kept for each of this many equal parts of the horizon.
_SECTORS = 36
#: Nothing is received from farther than this: the position is wrong, or not from here.
_FARTHEST_KM = 800.0
_AUTOPILOT = (
    "selected_altitude_ft",
    "selected_by",
    "selected_heading_deg",
    "pressure_hpa",
    "modes",
)


class AircraftListener(Protocol):
    """Receives what browsers need to know. Called from the service's own thread."""

    def on_aircraft(self, state: dict[str, Any]) -> None: ...


def is_adsb(center_freq: float, sample_rate: float) -> bool:
    """Whether ADS-B can be decoded from this band."""
    return abs(center_freq - FREQ_HZ) < 1 and abs(sample_rate - SAMPLE_RATE) < 1


@dataclass
class _Aircraft:
    """What is known about one aircraft. ``None`` is unknown. Times are from the service's clock."""

    icao: str
    seen: float
    messages: int = 0
    signal_db: float | None = None
    callsign: str | None = None
    position: tuple[float, float] | None = None
    position_seen: float | None = None
    on_ground: bool = False
    altitude_ft: int | None = None
    speed_kt: float | None = None
    speed_type: str | None = None
    track_deg: float | None = None
    track_type: str | None = None
    vertical_rate_fpm: int | None = None
    gnss_minus_baro_ft: int | None = None
    category: str | None = None
    squawk: str | None = None
    emergency: str | None = None
    status_seen: float = 0.0
    autopilot: dict[str, Any] = field(default_factory=dict)
    autopilot_seen: float = 0.0
    adsb_version: int | None = None
    accuracy_m: int | None = None
    trail: deque[tuple[float, float, int | None]] = field(
        default_factory=lambda: deque(maxlen=_TRAIL_POINTS)
    )
    trail_seen: float = 0.0

    def update(self, fields: dict[str, Any], now: float) -> None:
        """Take over what a message says."""
        self.seen = now
        self.messages += 1
        self.signal_db = fields["signal_db"]
        kind = fields["type"]
        if kind == "identification":
            self.callsign = fields["callsign"] or self.callsign
            self.category = fields.get("category") or self.category
            return
        if kind == "status":
            self.squawk, self.emergency = fields["squawk"], fields["emergency"]
            self.status_seen = now
            return
        if kind in ("autopilot", "equipment"):
            self.accuracy_m = fields["accuracy_m"]
            if kind == "equipment":
                self.adsb_version = fields["adsb_version"]
            else:
                self.autopilot = {name: fields[name] for name in _AUTOPILOT}
                self.autopilot_seen = now
            return
        if kind == "velocity":
            self._move(fields)
            self.vertical_rate_fpm = fields["vertical_rate_fpm"]
            self.gnss_minus_baro_ft = fields["gnss_minus_baro_ft"]
            return
        self.on_ground = kind == "surface position"
        self.altitude_ft = fields["altitude_ft"]
        if self.on_ground:
            self._move(fields)
            self.vertical_rate_fpm = None
        if fields["latitude"] is not None:
            self.position = (fields["latitude"], fields["longitude"])
            self.position_seen = now
            if not self.trail or now - self.trail_seen >= _TRAIL_STEP_S:
                self.trail.append((*self.position, self.altitude_ft))
                self.trail_seen = now

    def _move(self, fields: dict[str, Any]) -> None:
        for name in ("speed_kt", "speed_type", "track_deg", "track_type"):
            setattr(self, name, fields[name])


class AircraftService(Tracker[_Aircraft, Detection]):
    """Owns the ADS-B decoder and the list of aircraft.

    Args:
        listener: Where the picture goes, at most once a second.
        location: Where the antenna is, if known. Asked every time.
        clock: Seconds, never going backwards (a hook for tests).
    """

    kind = "aircraft"

    def __init__(
        self,
        listener: AircraftListener,
        location: Callable[[], Location | None] = lambda: None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(listener.on_aircraft, location, clock)
        self._decoder = AdsbDecoder(SAMPLE_RATE)
        #: Farthest distance in km received in each direction, and where from.
        self._reach: list[float] = [0.0] * _SECTORS
        self._reach_from: Location | None = None

    @staticmethod
    def receives(center_freq: float, sample_rate: float) -> bool:
        return is_adsb(center_freq, sample_rate)

    def _reset(self) -> None:
        self._decoder.reset()

    def _skip(self, samples: int) -> None:
        self._decoder.skip(samples)

    def _find(self, iq: ComplexArray) -> list[Detection]:
        place = self.location()
        self._decoder.location = (place.latitude, place.longitude) if place else None
        return self._decoder.process(iq)

    def _update(self, found: Detection, now: float) -> None:
        icao = found.fields["icao"]
        aircraft = self._items.get(icao)
        if aircraft is None:
            if len(self._items) >= _MAX_AIRCRAFT:
                oldest = min(self._items.values(), key=lambda a: a.seen)
                del self._items[oldest.icao]
            aircraft = self._items[icao] = _Aircraft(icao, now)
        aircraft.update(found.fields, now)
        self._messages += 1
        if found.fields.get("latitude") is not None:
            self._measure(aircraft.position)

    def _measure(self, position: tuple[float, float] | None) -> None:
        """Remember how far away it was, if that is a record for its direction."""
        place = self.location()
        if place != self._reach_from:
            self._reach, self._reach_from = [0.0] * _SECTORS, place
        distance, bearing = self._from_here(place, position)
        if distance is not None and bearing is not None and distance <= _FARTHEST_KM:
            sector = bearing * _SECTORS // 360
            self._reach[sector] = max(self._reach[sector], distance)

    def _clear(self) -> None:
        super()._clear()
        self._reach = [0.0] * _SECTORS

    def _more(self) -> dict[str, Any]:
        # Measured from another place, it means nothing.
        known = any(self._reach) and self.location() == self._reach_from
        return {"reach_km": [km or None for km in self._reach] if known else None}

    def _remove_old(self) -> None:
        gone = [a.icao for a in self._items.values() if self._as_of - a.seen > _REMOVE_S]
        for icao in gone:
            del self._items[icao]
        for a in self._items.values():
            if a.position_seen is not None and self._as_of - a.position_seen > _REMOVE_S:
                a.position = a.position_seen = None  # still heard, but it is no longer there
                a.trail.clear()

    def _describe(self, item: _Aircraft, place: Location | None) -> dict[str, Any]:
        a = item
        distance, bearing = self._from_here(place, a.position)

        def current(seen: float) -> bool:
            return self._as_of - seen <= _FORGET_S

        return {
            "icao": a.icao,
            "callsign": a.callsign,
            "latitude": a.position and a.position[0],
            "longitude": a.position and a.position[1],
            "on_ground": a.on_ground,
            "altitude_ft": a.altitude_ft,
            "speed_kt": a.speed_kt,
            "speed_type": a.speed_type,
            "track_deg": a.track_deg,
            "track_type": a.track_type,
            "vertical_rate_fpm": a.vertical_rate_fpm,
            "category": a.category,
            "gnss_minus_baro_ft": a.gnss_minus_baro_ft,
            "squawk": a.squawk if current(a.status_seen) else None,
            "emergency": a.emergency if current(a.status_seen) else None,
            **{n: a.autopilot.get(n) if current(a.autopilot_seen) else None for n in _AUTOPILOT},
            "adsb_version": a.adsb_version,
            "accuracy_m": a.accuracy_m,
            "signal_db": a.signal_db,
            "messages": a.messages,
            "seen_s": self._age(a.seen),
            "position_s": self._age(a.position_seen),
            "stale": self._as_of - a.seen > _STALE_S,
            "distance_km": distance,
            "bearing_deg": bearing,
            "trail": [list(p) for p in a.trail],
        }
