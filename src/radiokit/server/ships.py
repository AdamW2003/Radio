"""Ships in the server: decodes AIS and keeps a picture of what is sent nearby.

It works whenever the radio is at 162 MHz and 288 kS/s. See :mod:`radiokit.server.tracking`.

A ship's position comes every few seconds to minutes, its name and size in other messages every six
minutes. They are put together here by the ship's number (MMSI). All of it is what a transmitter
claims.
"""

from __future__ import annotations

import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from radiokit.adsb.cpr import distance_km
from radiokit.ais.demod import FREQ_HZ, SAMPLE_RATE, Frame, FrameFinder
from radiokit.ais.message import AID_TYPES, STATUS_NAMES, Eta, Kind, Message, ship_type_name
from radiokit.dsp.types import ComplexArray
from radiokit.server.config import Location
from radiokit.server.tracking import Tracker, from_here

__all__ = ["ShipListener", "ShipService", "is_ais"]

#: How long after the last message something fades and then leaves the list, in seconds. It
#: depends on how often it reports (ITU-R M.1371-6, annex 1, tables 1 and 2). Under way that is
#: every 2 to 10 s, or every 30 s with class B. At anchor, moored, or with class B below 2 knots,
#: and for aids to navigation, it is every 3 minutes. Several reports in a row can be missed.
_MOVING = (120.0, 600.0)
_STILL = (600.0, 1800.0)
_STILL_STATUS = (1, 5, 6)  # at anchor, moored, aground
_CLASS_B_STILL_KN = 2.0

_MAX_SHIPS = 300
#: A trail has at most this many points, at least so far apart in time and distance.
_TRAIL_POINTS = 40
_TRAIL_STEP_S = 30.0
_TRAIL_STEP_KM = 0.05

#: Farther than this in the time since the last position is impossible: some distance for
#: inaccuracy, plus 100 knots for ships and 300 for aircraft.
_SLACK_KM = 0.5
_KM_PER_S_PER_KN = 1.852 / 3600
_MAX_KN = 100.0
_MAX_AIRCRAFT_KN = 300.0


class ShipListener(Protocol):
    """Receives what browsers need to know. Called from the service's own thread."""

    def on_ships(self, state: dict[str, Any]) -> None: ...


def is_ais(center_freq: float, sample_rate: float) -> bool:
    """Whether AIS is decoded from this band."""
    return abs(center_freq - FREQ_HZ) < 1 and abs(sample_rate - SAMPLE_RATE) < 1


@dataclass
class _Ship:
    """What is known about one sender. ``None`` is unknown. Times are from the service's clock."""

    mmsi: str
    kind: Kind
    seen: float
    messages: int = 0
    signal_db: float | None = None
    station: str | None = None
    # from messages about where it is
    position: tuple[float, float] | None = None
    position_seen: float = 0.0
    speed_kn: float | None = None
    course: float | None = None
    heading: int | None = None
    turning: str | None = None
    status: int | None = None
    altitude_m: int | None = None
    # from messages about what it is
    name: str | None = None
    callsign: str | None = None
    imo: int | None = None
    ship_type: int | None = None
    length_m: int | None = None
    beam_m: int | None = None
    draught_m: float | None = None
    destination: str | None = None
    eta: Eta | None = None
    aid_type: int | None = None
    virtual: bool | None = None
    off_position: bool | None = None

    trail: deque[tuple[float, float]] = field(default_factory=lambda: deque(maxlen=_TRAIL_POINTS))
    trail_seen: float = 0.0
    #: The last position that was too far away to be true, and when.
    doubted: tuple[tuple[float, float], float] | None = None

    def update(self, m: Message, now: float) -> None:
        """Take over what a message says."""
        self.seen = now
        self.messages += 1
        self.kind = m.kind if m.type in (4, 9, 21) else self.kind
        self.station = m.station or self.station
        for name in (
            "name", "callsign", "imo", "ship_type", "length_m", "beam_m", "draught_m",
            "destination", "eta", "aid_type", "virtual",
        ):  # fmt: skip
            value = getattr(m, name)
            if value is not None:
                setattr(self, name, value)
        if m.type not in (1, 2, 3, 4, 9, 11, 18, 19, 21):
            return
        for name in ("speed_kn", "course", "heading", "turning", "altitude_m", "off_position"):
            setattr(self, name, getattr(m, name))
        if m.station == "A":
            self.status = m.status
        if m.latitude is not None and m.longitude is not None:
            self._move((m.latitude, m.longitude), now)

    def _move(self, position: tuple[float, float], now: float) -> None:
        if self.position is not None and not self._possible(self.position, self.position_seen,
                                                            position, now):  # fmt: skip
            # One wrong position doesn't move a ship. But if the next one agrees with it, then
            # the earlier ones were wrong.
            doubted, self.doubted = self.doubted, (position, now)
            if doubted is None or not self._possible(*doubted, position, now):
                return
            self.trail.clear()
        self.position, self.position_seen, self.doubted = position, now, None
        if not self.trail or (
            now - self.trail_seen >= _TRAIL_STEP_S
            and distance_km(self.trail[-1], position) >= _TRAIL_STEP_KM
        ):
            self.trail.append((round(position[0], 5), round(position[1], 5)))
            self.trail_seen = now

    def _possible(
        self, before: tuple[float, float], then: float, position: tuple[float, float], now: float
    ) -> bool:
        fastest = _MAX_AIRCRAFT_KN if self.kind == "sar" else _MAX_KN
        limit = _SLACK_KM + fastest * _KM_PER_S_PER_KN * (now - then)
        return distance_km(before, position) <= limit

    @property
    def patience(self) -> tuple[float, float]:
        """Seconds of silence after which it fades and is removed."""
        if self.kind in ("base", "sar"):
            return _MOVING
        if self.station == "A" and self.status is not None:
            return _STILL if self.status in _STILL_STATUS else _MOVING
        if self.station == "B" and self.speed_kn is not None:
            return _MOVING if self.speed_kn >= _CLASS_B_STILL_KN else _STILL
        return _STILL


class ShipService(Tracker[_Ship, tuple[Frame, Message]]):
    """Owns the AIS decoder and the list of ships.

    Args:
        listener: Where the picture goes, at most once a second.
        location: Where the antenna is, if known. Asked every time.
        clock: Seconds, never going backwards (a hook for tests).
    """

    kind = "ships"

    def __init__(
        self,
        listener: ShipListener,
        location: Callable[[], Location | None] = lambda: None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(listener.on_ships, location, clock)
        self._finder = FrameFinder(SAMPLE_RATE)
        self._types: Counter[int] = Counter()  # guarded by the lock

    @staticmethod
    def receives(center_freq: float, sample_rate: float) -> bool:
        return is_ais(center_freq, sample_rate)

    def _reset(self) -> None:
        self._finder.reset()
        with self._lock:
            self._types.clear()

    def _skip(self, samples: int) -> None:
        self._finder.skip(samples)

    def _find(self, iq: ComplexArray) -> list[tuple[Frame, Message]]:
        return self._parse(self._finder.process(iq))

    def _finish(self) -> list[tuple[Frame, Message]]:
        return self._parse(self._finder.flush())

    @staticmethod
    def _parse(frames: list[Frame]) -> list[tuple[Frame, Message]]:
        messages = ((frame, Message.parse(frame.data)) for frame in frames)
        return [(frame, m) for frame, m in messages if m is not None]

    def _update(self, found: tuple[Frame, Message], now: float) -> None:
        frame, m = found
        self._messages += 1
        self._types[m.type] += 1
        ship = self._items.get(m.id)
        if ship is None:
            if not m.understood:
                return  # its contents aren't read, so there would be nothing to show
            if len(self._items) >= _MAX_SHIPS:
                del self._items[min(self._items.values(), key=lambda s: s.seen).mmsi]
            ship = self._items[m.id] = _Ship(m.id, m.kind, now)
        ship.signal_db = frame.signal_db
        ship.update(m, now)

    def _remove_old(self) -> None:
        for ship in list(self._items.values()):
            _, remove = ship.patience
            if self._as_of - ship.seen > remove:
                del self._items[ship.mmsi]
            elif ship.position is not None and self._as_of - ship.position_seen > remove:
                ship.position = ship.doubted = None  # still heard, but it may be elsewhere by now
                ship.trail.clear()

    def _more(self) -> dict[str, Any]:
        return {"types": {str(kind): n for kind, n in sorted(self._types.items())}}

    def _describe(self, item: _Ship, place: Location | None) -> dict[str, Any]:
        s = item
        distance, bearing = from_here(place, s.position)
        kind = None
        if s.kind == "aid":
            kind = None if s.aid_type is None else AID_TYPES[s.aid_type]
        elif s.ship_type is not None:
            kind = ship_type_name(s.ship_type)
        return {
            "mmsi": s.mmsi,
            "kind": s.kind,
            "station": s.station,
            "name": s.name,
            "callsign": s.callsign,
            "imo": s.imo,
            "ship_type": kind,
            "length_m": s.length_m,
            "beam_m": s.beam_m,
            "draught_m": s.draught_m,
            "destination": s.destination,
            "eta": None if s.eta is None else str(s.eta),
            "virtual": s.virtual,
            "off_position": s.off_position,
            "latitude": s.position and s.position[0],
            "longitude": s.position and s.position[1],
            "speed_kn": s.speed_kn,
            "course": s.course,
            "heading": s.heading,
            "turning": s.turning,
            "status": None if s.status is None else STATUS_NAMES[s.status],
            "altitude_m": s.altitude_m,
            "signal_db": s.signal_db,
            "messages": s.messages,
            "seen_s": self._age(s.seen),
            "position_s": None if s.position is None else self._age(s.position_seen),
            "stale": self._as_of - s.seen > s.patience[0],
            "distance_km": distance,
            "bearing_deg": bearing,
            "trail": [list(p) for p in s.trail],
        }
