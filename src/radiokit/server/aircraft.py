"""Aircraft in the server: decodes ADS-B and keeps a picture of what is flying nearby.

Decoding is one more consumer of the engine's blocks, with its own thread and queue. It works
whenever the radio is at 1090 MHz and 2 MS/s, whether tracking was started here, a preset was chosen
or a recording made there is being played. The engine says which of these it is.

Times are the computer's, not the signal's, so aircraft also age while nothing is received.

The user's location is only used to calculate distances. It isn't kept or logged here, nor part of
the messages.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from radiokit.adsb.cpr import bearing_deg, distance_km
from radiokit.adsb.demod import FREQ_HZ, SAMPLE_RATE
from radiokit.decoders.adsb import AdsbDecoder
from radiokit.decoders.base import Detection
from radiokit.server.config import Location, SourceKind
from radiokit.server.workers import BlockWorker, IqBlock

__all__ = ["AircraftListener", "AircraftService", "Tracking", "is_adsb"]

#: Blocks waiting (~3 s) before some are skipped; a skipped block costs the messages in it.
_QUEUE = 256
_STALE_S = 15.0
_REMOVE_S = 60.0
_MAX_AIRCRAFT = 300
#: A trail has at most this many points, at least this far apart: the last four minutes.
_TRAIL_POINTS = 60
_TRAIL_STEP_S = 4.0
_PUBLISH_INTERVAL_S = 1.0

#: ``live``: receiving. ``paused``: a pass of the space station has the radio. ``playback``: the
#: signal comes from a recording. ``stopped``: the radio is off or elsewhere.
Tracking = Literal["live", "paused", "playback", "stopped"]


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
    trail: deque[tuple[float, float]] = field(default_factory=lambda: deque(maxlen=_TRAIL_POINTS))
    trail_seen: float = 0.0

    def update(self, fields: dict[str, Any], now: float) -> None:
        """Take over what a message says."""
        self.seen = now
        self.messages += 1
        self.signal_db = fields["signal_db"]
        kind = fields["type"]
        if kind == "identification":
            self.callsign = fields["callsign"] or self.callsign
            return
        if kind == "velocity":
            self._move(fields)
            self.vertical_rate_fpm = fields["vertical_rate_fpm"]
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
                self.trail.append(self.position)
                self.trail_seen = now

    def _move(self, fields: dict[str, Any]) -> None:
        for name in ("speed_kt", "speed_type", "track_deg", "track_type"):
            setattr(self, name, fields[name])


class AircraftService:
    """Owns the ADS-B decoder and the list of aircraft.

    Args:
        listener: Where the picture goes, at most once a second.
        location: Where the antenna is, if known. Asked every time.
        clock: Seconds, never going backwards (a hook for tests).
    """

    def __init__(
        self,
        listener: AircraftListener,
        location: Callable[[], Location | None] = lambda: None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.location = location
        self._listener = listener
        self._clock = clock
        self._lock = threading.Lock()  # guards everything up to the next comment
        self._status: Tracking = "stopped"
        self._started_here = False
        self._aircraft: dict[str, _Aircraft] = {}
        self._messages = 0
        self._source: SourceKind | None = None  # of the aircraft in the list
        self._next_source: SourceKind | None = None  # of the stream that has begun
        self._as_of = clock()  # when the picture was last live
        self._updated: float | None = None  # the same as time of day

        # Only touched by the worker's thread.
        self._worker = BlockWorker("aircraft", self._decode, _QUEUE)
        self._decoder = AdsbDecoder(SAMPLE_RATE)
        self._begun = False
        self._expected: int | None = None
        self._epoch = 0

        self._dirty = threading.Event()
        self._closed = threading.Event()
        self._publisher = threading.Thread(
            target=self._run_publisher, name="radiokit-aircraft-list", daemon=True
        )

    # -- called by the engine; never blocks ------------------------------------------------------
    def launch(self) -> None:
        """Start the threads."""
        self._worker.start()
        self._publisher.start()

    def close(self) -> None:
        """End the threads."""
        self._worker.stop()
        self._closed.set()
        self._dirty.set()
        if self._publisher.is_alive():
            self._publisher.join(5)

    def begin(self, source: SourceKind, adsb: bool) -> None:
        """A new, unrelated stream follows. ``adsb``: it starts at the right frequency."""

        def change() -> None:
            self._begun = True
            with self._lock:
                self._next_source = source
            if adsb:
                self._start_stream()

        self._worker.call(change)

    def offer(self, block: IqBlock) -> None:
        """Queue a block if ADS-B can be decoded from it."""
        if is_adsb(block.center_freq, block.sample_rate):
            self._worker.offer(block)

    def end(self) -> None:
        """The stream has ended."""
        self._worker.call(self._forget_partial)

    def set_status(self, status: Tracking, started_here: bool) -> None:
        """What the radio is doing.

        ``started_here``: by the command to track aircraft, which can therefore be undone.
        """
        with self._lock:
            if (status, started_here) == (self._status, self._started_here):
                return
            if self._live and self._aircraft:
                self._touch()
            self._status, self._started_here = status, started_here
        self._dirty.set()

    # -- decoding (worker thread) ----------------------------------------------------------------
    def _forget_partial(self) -> None:
        self._expected = None

    def _decode(self, block: IqBlock) -> None:
        if self._begun:  # the radio has been tuned here since
            self._start_stream()
        if self._expected is None or block.epoch != self._epoch:
            self._decoder.skip(0)
        elif block.sample_index != self._expected:
            self._decoder.skip(max(0, block.sample_index - self._expected))
        self._expected, self._epoch = block.end_index, block.epoch
        place = self.location()
        self._decoder.location = (place.latitude, place.longitude) if place else None
        found = self._decoder.process(block.samples)
        if found:
            now = self._clock()
            with self._lock:
                for d in found:
                    self._update(d, now)

    def _start_stream(self) -> None:
        self._begun = False
        self._decoder.reset()
        self._expected = None
        with self._lock:
            # Real aircraft fly on while the radio is elsewhere, and old ones leave the list by
            # themselves. Simulated ones start again, and recordings are of another time.
            if self._next_source != "rtlsdr" or self._source != "rtlsdr":
                self._aircraft.clear()
            self._messages = 0
            self._source = self._next_source
        self._dirty.set()

    def _update(self, d: Detection, now: float) -> None:  # with the lock held
        icao = d.fields["icao"]
        aircraft = self._aircraft.get(icao)
        if aircraft is None:
            if len(self._aircraft) >= _MAX_AIRCRAFT:
                oldest = min(self._aircraft.values(), key=lambda a: a.seen)
                del self._aircraft[oldest.icao]
            aircraft = self._aircraft[icao] = _Aircraft(icao, now)
        aircraft.update(d.fields, now)
        self._messages += 1

    # -- output (publisher thread) ---------------------------------------------------------------
    @property
    def _live(self) -> bool:
        return self._status in ("live", "playback")

    def _touch(self) -> None:  # with the lock held
        """The picture is right as of now."""
        self._as_of, self._updated = self._clock(), time.time()

    def _run_publisher(self) -> None:
        """Send the picture when it has changed, at most once a second.

        A change of status is sent at once, unless the last message is less than a second old.
        """
        published: dict[str, Any] | None = None
        allowed = time.monotonic()
        while not self._closed.wait(max(0, allowed - time.monotonic())):
            self._dirty.clear()
            state = self.state()
            if state != published:
                published = state
                self._listener.on_aircraft(state)
                allowed = time.monotonic() + _PUBLISH_INTERVAL_S
            self._dirty.wait(_PUBLISH_INTERVAL_S)

    def state(self) -> dict[str, Any]:
        """The message for browsers."""
        place = self.location()
        with self._lock:
            if self._live:
                self._touch()
                self._remove_old()
            return {
                "type": "aircraft",
                "status": self._status,
                "started_here": self._started_here,
                "source": self._source,
                "messages": self._messages,
                "time": None if self._updated is None else round(self._updated, 1),
                "aircraft": [
                    self._describe(a, place)
                    for a in sorted(self._aircraft.values(), key=lambda a: a.icao)
                ],
            }

    def _remove_old(self) -> None:
        gone = [a.icao for a in self._aircraft.values() if self._as_of - a.seen > _REMOVE_S]
        for icao in gone:
            del self._aircraft[icao]
        for a in self._aircraft.values():
            if a.position_seen is not None and self._as_of - a.position_seen > _REMOVE_S:
                a.position = a.position_seen = None  # still heard, but it is no longer there
                a.trail.clear()

    def _describe(self, a: _Aircraft, place: Location | None) -> dict[str, Any]:
        def age(when: float | None) -> float | None:
            return None if when is None else round(max(0.0, self._as_of - when), 1)

        distance = bearing = None
        if place is not None and a.position is not None:
            here = (place.latitude, place.longitude)
            distance = round(distance_km(here, a.position), 1)
            bearing = round(bearing_deg(here, a.position)) % 360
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
            "signal_db": a.signal_db,
            "messages": a.messages,
            "seen_s": age(a.seen),
            "position_s": age(a.position_seen),
            "stale": self._as_of - a.seen > _STALE_S,
            "distance_km": distance,
            "bearing_deg": bearing,
            "trail": [list(p) for p in a.trail],
        }
