"""What tracking aircraft, ships and weather balloons, and listening for sensors, has in common.

Decoding is one more consumer of the engine's blocks, with its own thread and queue. It works
whenever the radio is at the right frequency and sample rate, whether tracking was started here, a
preset was chosen or a recording made there is being played. The engine says which of these it is.

Times are the computer's, not the signal's, so what is in the picture also ages while nothing is
received.

The user's location is only used to calculate distances. It isn't kept or logged here, nor part of
the messages.
"""

from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any, ClassVar, Generic, Literal, TypeVar

from radiokit.adsb.cpr import bearing_deg, distance_km
from radiokit.dsp.types import ComplexArray
from radiokit.server.config import Location, SourceKind
from radiokit.server.workers import BlockWorker, IqBlock

__all__ = ["Tracked", "Tracker", "Tracking", "from_here"]

#: Blocks waiting before some are skipped; a skipped block costs the messages in it.
_QUEUE = 256
_PUBLISH_INTERVAL_S = 1.0

Tracked = Literal["aircraft", "ships", "balloons", "sensors"]

#: ``live``: receiving. ``paused``: a pass of the space station has the radio. ``playback``: the
#: signal comes from a recording. ``stopped``: the radio is off or elsewhere.
Tracking = Literal["live", "paused", "playback", "stopped"]

Item = TypeVar("Item")
Found = TypeVar("Found")


class Tracker(ABC, Generic[Item, Found]):
    """Decodes messages and keeps a picture of who sent them.

    Args:
        publish: Where the picture goes, at most once a second. Called from an own thread.
        location: Where the antenna is, if known. Asked every time.
        clock: Seconds, never going backwards (a hook for tests).
    """

    #: Name of the message for browsers, and of the list in it.
    kind: ClassVar[Tracked]

    def __init__(
        self,
        publish: Callable[[dict[str, Any]], None],
        location: Callable[[], Location | None],
        clock: Callable[[], float],
    ) -> None:
        self.location = location
        self._publish = publish
        self._clock = clock
        self._lock = threading.RLock()  # guards everything up to the next comment
        self._status: Tracking = "stopped"
        self._started_here = False
        self._items: dict[str, Item] = {}
        self._messages = 0
        self._source: SourceKind | None = None  # of what is in the list
        self._next_source: SourceKind | None = None  # of the stream that has begun
        self._announced = 0  # streams, by the engine
        self._listed = 0  # the one of them that the list is of
        self._as_of = clock()  # when the picture was last live
        self._updated: float | None = None  # the same as time of day

        # Only touched by the worker's thread.
        self._worker = BlockWorker(self.kind, self._decode, _QUEUE)
        self._begun = False
        self._stream = 0
        self._expected: int | None = None
        self._epoch = 0

        self._dirty = threading.Event()
        self._closed = threading.Event()
        self._publisher = threading.Thread(
            target=self._run_publisher, name=f"radiokit-{self.kind}-list", daemon=True
        )

    # -- what is different (the first four on the worker's thread) -------------------------------
    @abstractmethod
    def receives(self, center_freq: float, sample_rate: float) -> bool:
        """Whether the messages can be decoded from this band."""

    @abstractmethod
    def _reset(self) -> None:
        """An unrelated stream begins."""

    @abstractmethod
    def _skip(self, samples: int) -> None:
        """Samples are missing."""

    @abstractmethod
    def _find(self, iq: ComplexArray) -> list[Found]:
        """Messages in the next samples."""

    def _finish(self) -> list[Found]:
        """Messages at the very end of a stream."""
        return []

    @abstractmethod
    def _update(self, found: Found, now: float) -> None:
        """Take over what a message says. With the lock held, as in what follows."""

    @abstractmethod
    def _remove_old(self) -> None:
        """Remove what hasn't been heard for long."""

    @abstractmethod
    def _describe(self, item: Item, place: Location | None) -> dict[str, Any]:
        """An entry of the list for browsers."""

    def _clear(self) -> None:
        """What follows was received elsewhere or at another time. With the lock held."""
        self._items.clear()

    def _more(self) -> dict[str, Any]:
        """What else to tell browsers."""
        return {}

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

    def begin(self, source: SourceKind, receives: bool) -> None:
        """A new, unrelated stream follows. ``receives``: it starts at the right frequency."""
        with self._lock:
            self._announced += 1
            stream = self._announced

        def change() -> None:
            self._begun = True
            self._stream = stream
            with self._lock:
                self._next_source = source
            if receives:
                self._start_stream()

        self._worker.call(change)

    def offer(self, block: IqBlock) -> None:
        """Queue a block if something can be decoded from it."""
        if self.receives(block.center_freq, block.sample_rate):
            self._worker.offer(block)

    def end(self) -> None:
        """The stream has ended."""
        self._worker.call(self._end_stream)

    def set_status(self, status: Tracking, started_here: bool) -> None:
        """What the radio is doing.

        ``started_here``: by the command to track, which can therefore be undone.
        """
        with self._lock:
            if (status, started_here) == (self._status, self._started_here):
                return
            if self._live and self._items:
                self._touch()
            self._status, self._started_here = status, started_here
        self._dirty.set()

    # -- decoding (worker thread) ----------------------------------------------------------------
    def _decode(self, block: IqBlock) -> None:
        if self._begun:  # the radio has been tuned here since
            self._start_stream()
        if self._expected is None or block.epoch != self._epoch:
            self._skip(0)
        elif block.sample_index != self._expected:
            self._skip(max(0, block.sample_index - self._expected))
        self._expected, self._epoch = block.end_index, block.epoch
        self._take(self._find(block.samples))

    def _take(self, found: list[Found]) -> None:
        if found:
            now = self._clock()
            with self._lock:
                for one in found:
                    self._update(one, now)

    def _end_stream(self) -> None:
        if self._expected is not None:
            self._take(self._finish())
        self._expected = None

    def _start_stream(self) -> None:
        self._begun = False
        self._reset()
        self._expected = None
        with self._lock:
            # Real aircraft and ships move on while the radio is elsewhere, and old ones leave the
            # list by themselves. Simulated ones start again, and recordings are of another time.
            if self._next_source != "rtlsdr" or self._source != "rtlsdr":
                self._clear()
            self._messages = 0
            self._source = self._next_source
            self._listed = self._stream
        self._dirty.set()

    # -- output (publisher thread) ---------------------------------------------------------------
    @property
    def _live(self) -> bool:
        return self._status in ("live", "playback")

    def _touch(self) -> None:  # with the lock held
        """The picture is right as of now."""
        self._as_of, self._updated = self._clock(), time.time()

    def _run_publisher(self) -> None:
        """Send the picture when it has changed, at most once a second.

        A change of status is sent at once, unless the last message is less than a second old. Only
        that a new stream is received waits for the worker to begin its list: until then, what was
        received before would look like part of it.
        """
        published: dict[str, Any] | None = None
        allowed = time.monotonic()
        while not self._closed.wait(max(0, allowed - time.monotonic())):
            self._dirty.clear()
            with self._lock:
                outdated = self._live and self._listed != self._announced
                state = published if outdated else self.state()
            if state is not None and state != published:
                published = state
                self._publish(state)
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
                "type": self.kind,
                "status": self._status,
                "started_here": self._started_here,
                "source": self._source,
                "messages": self._messages,
                "time": None if self._updated is None else round(self._updated, 1),
                **self._more(),
                self.kind: [self._describe(self._items[key], place) for key in sorted(self._items)],
            }

    def _age(self, when: float | None) -> float | None:
        """Seconds from ``when`` until the picture was last live."""
        return None if when is None else round(max(0.0, self._as_of - when), 1)


def from_here(
    place: Location | None, position: tuple[float, float] | None
) -> tuple[float, int] | tuple[None, None]:
    """Distance in km and bearing in degrees."""
    if place is None or position is None:
        return None, None
    here = (place.latitude, place.longitude)
    return round(distance_km(here, position), 1), round(bearing_deg(here, position)) % 360
