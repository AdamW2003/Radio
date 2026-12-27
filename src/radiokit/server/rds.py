"""RDS in the server: what the FM station that is listened to says about itself.

It follows the receiver. Whenever that is in WBFM, RDS is received from the same blocks as the
sound, but in a thread of its own and with its own filter, so neither can disturb the other, and a
narrower bandwidth for listening doesn't matter here.

Another frequency is another station: everything known is forgotten at that moment, and what is
still being worked on is thrown away. The message also says which frequency it is about, so a
browser never shows a name next to a frequency that it doesn't belong to.

Nothing of it is stored or logged.
"""

from __future__ import annotations

import threading
from typing import Any, Literal, Protocol

from radiokit.rds import CHANNEL_HZ, RdsReceiver, Station, describe, region_for
from radiokit.server.receiver import ReceiverSettings, channel_fits
from radiokit.server.workers import BlockWorker, IqBlock

__all__ = ["RdsListener", "RdsService", "RdsStatus"]

#: Blocks waiting (~0.9 s) before some are skipped. That costs little, as everything is repeated.
_QUEUE = 64
_PUBLISH_INTERVAL_S = 1.0
#: Without RDS for so long, a station probably has none, or is too weak. The first groups of a good
#: signal take a third of a second.
_NONE_AFTER_S = 5.0
_EDGE_AFTER_S = 0.5
#: Without a single good block for so long, what was received before is forgotten.
_FORGET_AFTER_S = 30.0

RdsStatus = Literal["off", "edge", "searching", "none", "receiving"]


class RdsListener(Protocol):
    """Receives what browsers need to know. Called from the service's own thread."""

    def on_rds(self, state: dict[str, Any]) -> None: ...


class RdsService:
    """Receives RDS from the station that the receiver is on.

    Args:
        listener: Where the picture goes, at most once a second, except that a change of frequency
            is told at once.
    """

    def __init__(self, listener: RdsListener) -> None:
        self._listener = listener
        self._lock = threading.Lock()  # guards everything up to the next comment
        self._wanted: ReceiverSettings | None = None
        #: Counts up whenever everything is forgotten. What was begun before then doesn't count.
        self._generation = 0
        self._status: RdsStatus = "off"
        self._station = Station()  # shared with the worker, which only changes it with the lock
        self._quality: int | None = None

        # Only touched by the worker's thread
        self._worker = BlockWorker("rds", self._receive, _QUEUE)
        self._receiver: RdsReceiver | None = None
        self._active: tuple[int, int, float, float] | None = None
        self._expected = 0
        self._begun = 0  # generation that these belong to
        self._time_s = 0.0  # of the signal, since everything was forgotten
        self._began_s = 0.0  # when the receiver was made
        self._silent_s = 0.0  # without a good block
        self._outside_s = 0.0  # with too little of the band around the station

        self._dirty = threading.Event()
        self._urgent = threading.Event()
        self._closed = threading.Event()
        self._publisher = threading.Thread(
            target=self._run_publisher, name="radiokit-rds-list", daemon=True
        )

    # -- any thread ------------------------------------------------------------------------------
    def launch(self) -> None:
        """Start the threads."""
        self._worker.start()
        self._publisher.start()

    def close(self) -> None:
        """End the threads."""
        self._worker.stop()
        self._closed.set()
        self._urgent.set()
        self._dirty.set()
        if self._publisher.is_alive():
            self._publisher.join(5)

    def follow(self, receiver: ReceiverSettings | None) -> None:
        """Receive RDS from this station, or from none."""
        if receiver is not None and receiver.mode != "wbfm":
            receiver = None
        with self._lock:
            before, self._wanted = self._wanted, receiver
            if receiver == before:
                return
            if receiver is None or before is None or receiver.freq != before.freq:
                self._forget()
        self._dirty.set()  # (the names of types depend on the settings, too)

    def begin(self) -> None:
        """A stream follows that has nothing to do with the one before."""

        def forget() -> None:
            with self._lock:
                self._forget()

        forget()
        self._worker.call(forget)  # after what is still waiting of the old one

    def offer(self, block: IqBlock) -> None:
        """Queue a block if there is something to receive. Never blocks."""
        if self._wanted is not None:
            self._worker.offer(block)

    def _forget(self) -> None:  # with the lock held
        self._generation += 1
        self._station = Station()
        self._quality = None
        self._status = "off" if self._wanted is None else "searching"
        self._dirty.set()
        self._urgent.set()

    # -- receiving (worker thread) ---------------------------------------------------------------
    def _receive(self, block: IqBlock) -> None:
        with self._lock:
            wanted, generation, station = self._wanted, self._generation, self._station
        if wanted is None:
            self._receiver = self._active = None
            return
        if generation != self._begun:
            self._begun = generation
            self._time_s = self._silent_s = self._outside_s = 0.0
        if not channel_fits(wanted.freq, CHANNEL_HZ, block.center_freq, block.sample_rate):
            self._receiver = self._active = None
            # (After tuning, some blocks from before it are still waiting.)
            self._outside_s += block.samples.size / block.sample_rate
            if self._outside_s > _EDGE_AFTER_S:
                self._report(generation, "edge", None)
            return
        self._outside_s = 0.0
        key = (generation, block.epoch, block.center_freq, block.sample_rate)
        if key != self._active or self._receiver is None or block.sample_index < self._expected:
            self._receiver = RdsReceiver(block.sample_rate, wanted.freq - block.center_freq)
            self._active, self._began_s = key, self._time_s
        elif block.sample_index > self._expected:
            lost = block.sample_index - self._expected
            self._receiver.skip(lost)
            self._time_s += lost / block.sample_rate
        self._expected = block.end_index
        self._time_s += block.samples.size / block.sample_rate
        for group in self._receiver.receive(block.samples):
            with self._lock:
                if generation != self._generation:
                    return
                station.update(group, self._began_s + group.at / block.sample_rate)

        quality = self._receiver.groups.quality
        self._silent_s = 0.0 if quality else self._silent_s + block.samples.size / block.sample_rate
        if station.pi is not None and self._silent_s > _FORGET_AFTER_S:
            with self._lock:
                if generation == self._generation:
                    self._forget()
                    self._status = "none"
                    # It is the same frequency, so waiting doesn't begin again.
                    self._begun, self._silent_s = self._generation, 0.0
            return
        if station.pi is not None:
            self._report(generation, "receiving", 5 * round(20 * quality))
        else:
            waited = self._time_s >= _NONE_AFTER_S
            self._report(generation, "none" if waited else "searching", None)

    def _report(self, generation: int, status: RdsStatus, quality: int | None) -> None:
        with self._lock:
            if generation == self._generation:
                self._status, self._quality = status, quality
        self._dirty.set()

    # -- output (publisher thread) ---------------------------------------------------------------
    def _run_publisher(self) -> None:
        published: dict[str, Any] | None = None
        while True:
            self._urgent.clear()
            self._dirty.clear()
            if self._closed.is_set():
                return
            state = self.state()
            if state != published:
                published = state
                self._listener.on_rds(state)
                self._urgent.wait(_PUBLISH_INTERVAL_S)
            self._dirty.wait()

    def state(self) -> dict[str, Any]:
        """The message for browsers."""
        with self._lock:
            wanted = self._wanted
            return {
                "type": "rds",
                "status": self._status,
                "freq": None if wanted is None else wanted.freq,
                "quality": self._quality,
                **describe(self._station, region_for(_deemphasis(wanted))),
            }


def _deemphasis(receiver: ReceiverSettings | None) -> float:
    return 0 if receiver is None else receiver.deemphasis_us
