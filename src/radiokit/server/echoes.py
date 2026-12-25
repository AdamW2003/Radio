"""Listening for meteors in the server: which echoes were heard, and what probably caused them.

(:mod:`radiokit.server.meteor` is about something else: images of the Meteor-M weather satellites.)

The engine tunes beside a transmitter's carrier (:meth:`Engine.start_echoes`) and offers the blocks
here. A thread of its own looks for echoes, whether or not a browser is connected.

The user's location is used for two things: to rank the transmitters, and to find out whether a
satellite explains an echo. Neither the location nor what follows from it is logged or stored.
"""

from __future__ import annotations

import base64
import itertools
import logging
import math
import struct
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from radiokit.meteors.channel import LISTEN_RATE, listening_center
from radiokit.meteors.classify import EchoKind, Judge, Verdict
from radiokit.meteors.clock import StreamClock
from radiokit.meteors.detector import ROW_DB, ROW_FLOOR_DB, ROW_S, Row
from radiokit.meteors.echo import Echo
from radiokit.meteors.geometry import Prospect, dipole_leg_m, rank
from radiokit.meteors.listener import OVERLOAD, Listener
from radiokit.meteors.transmitters import Transmitter, load_transmitters, user_transmitters_path
from radiokit.server.config import Location, SourceKind
from radiokit.server.orbit import Observer, Orbit
from radiokit.server.receiver import ReceiverSettings
from radiokit.server.reflections import satellite_behind
from radiokit.server.workers import BlockWorker, IqBlock

__all__ = [
    "ECHO_GAIN_DB",
    "ECHO_ROW_HEADER",
    "TONE_HZ",
    "EchoListener",
    "EchoService",
    "Listening",
    "listening_receiver",
]

log = logging.getLogger(__name__)

#: Gain while listening, unless the user has chosen one: VHF has strong neighbors. Never automatic,
#: because that would turn the gain down when an echo comes.
ECHO_GAIN_DB = 40.0
#: An echo exactly on the transmitter's frequency is heard as this tone.
TONE_HZ = 1000.0

#: Blocks waiting (~4 s) before some are skipped; a skipped block is a gap.
_QUEUE = 128
_PUBLISH_INTERVAL_S = 1.0
#: Echoes in the message for browsers. Older ones are in the history.
_SHOWN = 150
#: Echoes whose details are kept in memory.
_DETAILED = 400
#: Rows of the live spectrum for browsers that connect later: ten minutes.
_ROWS = round(600 / ROW_S)
_HOUR_S = 3600.0
#: For this long after the last overload, it is mentioned.
_OVERLOAD_S = 10.0

FRAME_ECHO_ROW = 4
ECHO_ROW_HEADER = struct.Struct("<BBHIdfff4x")

#: ``paused``: a satellite pass has the radio.
Listening = Literal["live", "paused", "stopped"]


class EchoListener(Protocol):
    """Receives what browsers need to know. Called from the service's own threads."""

    def on_echoes(self, state: dict[str, Any]) -> None: ...

    def on_echo_row(self, frame: bytes) -> None: ...


def listening_receiver(target: Transmitter) -> ReceiverSettings:
    """What one hears of a transmitter: a tone of about 1 kHz, or a station's program."""
    if target.kind == "fm":
        return ReceiverSettings(freq=target.freq, mode="wbfm", bandwidth_hz=100e3)
    return ReceiverSettings(freq=target.freq - TONE_HZ, mode="usb", bandwidth_hz=2.4e3)


@dataclass(frozen=True)
class Heard:
    """An echo with the time it was heard and what it probably was."""

    id: int
    time: float
    echo: Echo
    verdict: Verdict
    freq: float
    #: Name of the satellite that explains it, if one does. Only shown, never stored.
    satellite: str | None = None

    def summary(self) -> dict[str, Any]:
        """An entry of the list for browsers."""
        e = self.echo
        reason = self.verdict.reason
        if self.satellite is not None:
            reason = f"Its frequency moved as calculated for {self.satellite} from orbit data."
        return {
            "id": self.id,
            "time": round(self.time, 3),
            "length_s": round(e.length_s, 3),
            "peak_db": round(e.peak_db, 1),
            "shift_hz": _rounded(e.shift_hz),
            "drift_hz_s": _rounded(e.drift_hz_s),
            "width_hz": _rounded(e.width_hz),
            "decay_db_s": _rounded(e.decay_db_s),
            "sweep_hz": _rounded(e.sweep_hz),
            "sweep_s": round(e.sweep_s, 3),
            "type": self.verdict.kind,
            "reason": reason,
            "probable": self.verdict.probable_meteor,
        }

    def details(self) -> dict[str, Any]:
        """The same with everything else that was measured."""
        e, p = self.echo, self.echo.picture
        return self.summary() | {
            "freq": self.freq,
            "curve": {
                "start_s": round(e.curve_start_s, 4),
                "step_s": e.curve_step_s,
                "db": list(e.curve),
            },
            "path": [list(point) for point in e.path],
            "picture": p
            and {
                "data": base64.b64encode(p.data).decode("ascii"),
                "width": p.width,
                "low_hz": p.low_hz,
                "high_hz": p.high_hz,
                "start_s": p.start_s,
                "step_s": p.step_s,
                "floor_db": ROW_FLOOR_DB,
                "db_per_step": ROW_DB,
            },
        }


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


@dataclass
class _Run:
    """Listening without interruption, as far as the worker knows."""

    target: Transmitter
    source: SourceKind
    epoch: int
    listener: Listener
    clock: StreamClock = field(default_factory=StreamClock)
    #: Index of the first sample, and of the next.
    first: int = 0
    expected: int = 0
    #: Seconds of the stream up to which listening was reported.
    counted_s: float = 0.0


class EchoService:
    """Owns the detector and what was heard.

    Args:
        publish: Where status, echoes and rows go; the status at most once a second.
        location: Where the antenna is, if known. Asked every time.
        orbits: Orbits of known satellites by name. Likewise.
        clock: Seconds since 1970 (a hook for tests).
    """

    def __init__(
        self,
        publish: EchoListener,
        location: Callable[[], Location | None] = lambda: None,
        orbits: Callable[[], Mapping[str, Orbit]] = dict,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.location = location
        self.orbits = orbits
        self._publish = publish
        self._clock = clock
        self._lock = threading.Lock()  # guards everything up to the next comment
        self._target: Transmitter | None = None
        self._status: Listening = "stopped"
        self._problem: str | None = None
        self._source: SourceKind | None = None  # of what is in the list
        self._heard: deque[Heard] = deque(maxlen=_DETAILED)
        self._recent: deque[tuple[float, bool]] = deque()  # when, and whether probably a meteor
        self._ids = itertools.count(1)
        #: When it was listening, as pairs of Unix times. The last one may be growing.
        self._listened: deque[list[float]] = deque()
        self._ready = False
        self._noise_db: float | None = None
        self._following = 0
        self._overloaded_at = -math.inf
        self._usual_shift: float | None = None
        self._rows: deque[bytes] = deque(maxlen=_ROWS)

        # Only touched by the worker's thread.
        self._worker = BlockWorker("echoes", self._listen, _QUEUE)
        self._run: _Run | None = None
        self._judge: tuple[Transmitter, Judge] | None = None
        self._next_source: SourceKind = "rtlsdr"
        self._row_number = 0

        self._dirty = threading.Event()
        self._closed = threading.Event()
        self._publisher = threading.Thread(
            target=self._run_publisher, name="radiokit-echo-list", daemon=True
        )

    # -- any thread; never blocks ----------------------------------------------------------------
    def launch(self) -> None:
        """Start the threads."""
        self._worker.start()
        self._publisher.start()

    def close(self) -> None:
        """End the threads."""
        self._worker.call(self._end_run)
        self._worker.stop()
        self._closed.set()
        self._dirty.set()
        if self._publisher.is_alive():
            self._publisher.join(5)

    @property
    def target(self) -> Transmitter | None:
        """The transmitter listened to, or the last one."""
        return self._target

    def aim(self, target: Transmitter) -> None:
        """Listen to this transmitter from now on (called by the engine before it tunes)."""
        with self._lock:
            self._target = target
            self._problem = None
        self._dirty.set()

    def receives(self, center_freq: float, sample_rate: float) -> bool:
        """Whether the radio is where it has to be for the chosen transmitter."""
        target = self._target
        return (
            target is not None
            and sample_rate == LISTEN_RATE
            and abs(center_freq - listening_center(target.freq)) < 1
        )

    def begin(self, source: SourceKind) -> None:
        """A new, unrelated stream follows."""

        def change() -> None:
            self._end_run()
            self._next_source = source

        self._worker.call(change)

    def offer(self, block: IqBlock) -> None:
        """Queue a block. Only called while the radio is listening for echoes."""
        self._worker.offer(block)

    def end(self) -> None:
        """The stream has ended."""
        self._worker.call(self._end_run)

    def set_status(self, status: Listening) -> None:
        """What the radio is doing."""
        with self._lock:
            if status == self._status:
                return
            self._status = status
            if status != "live":
                self._ready, self._following = False, 0
        if status != "live":
            self._worker.call(self._end_run)
        self._dirty.set()

    def report(self, problem: str) -> None:
        """Listening has ended by itself, and why."""
        with self._lock:
            self._problem = problem
        self._dirty.set()

    # -- worker thread ---------------------------------------------------------------------------
    def _listen(self, block: IqBlock) -> None:
        run = self._run
        target = self._target
        if target is None or not self.receives(block.center_freq, block.sample_rate):
            return
        if run is None or run.epoch != block.epoch or run.target != target:
            self._end_run()
            run = self._start_run(target, block)
        elif block.sample_index != run.expected:
            lost = max(0, block.sample_index - run.expected)
            self._take(run, run.listener.skip(lost))
        run.expected = block.end_index
        echoes = run.listener.process(block.samples)
        now = self._clock()
        run.clock.arrived(run.listener.received_s, now)
        self._take(run, echoes)
        rows = run.listener.detector.rows
        while rows:
            self._send_row(run, rows.popleft())
        self._note(run, now)

    def _start_run(self, target: Transmitter, block: IqBlock) -> _Run:
        listener = Listener(LISTEN_RATE, target.freq - block.center_freq, target.kind)
        run = _Run(target, self._next_source, block.epoch, listener, first=block.sample_index)
        self._run = run
        if self._judge is None or self._judge[0] != target:
            self._judge = (target, Judge(target.freq, target.kind))
        with self._lock:
            # What the simulated radio sends must never mix with what was really received.
            if self._source != run.source:
                self._heard.clear()
                self._recent.clear()
                self._listened.clear()
                self._rows.clear()
            self._source = run.source
            self._ready = False
        return run

    def _end_run(self) -> None:
        run, self._run = self._run, None
        if run is not None:
            self._take(run, run.listener.flush())
            self._dirty.set()

    def _take(self, run: _Run, echoes: list[Echo]) -> None:
        if not echoes or self._judge is None:
            return
        judge = self._judge[1]
        for echo in echoes:
            verdict = judge.judge(echo)
            when = run.clock.time_of(echo.start_s)
            satellite = self._satellite(run, echo, verdict.kind, when)
            with self._lock:
                self._heard.append(
                    Heard(next(self._ids), when, echo, verdict, run.target.freq, satellite)
                )
                self._recent.append((when, verdict.probable_meteor))
                self._usual_shift = judge.usual_shift_hz
        self._dirty.set()

    def _satellite(self, run: _Run, echo: Echo, kind: EchoKind, when: float) -> str | None:
        """The known satellite that explains this echo, if there is one."""
        place, there = self.location(), run.target.position
        if kind != "moving" or place is None or there is None:
            return None
        path = [(when + t, shift) for t, shift in echo.path]
        try:
            return satellite_behind(
                self.orbits(),
                Observer(place.latitude, place.longitude, place.altitude_m),
                Observer(*there),
                run.target.freq,
                path,
            )
        except (ValueError, ArithmeticError):  # orbit data that leads nowhere
            log.debug("no satellite could be calculated")
            return None

    def _send_row(self, run: _Run, row: Row) -> None:
        ended, data = row
        detector = run.listener.detector
        self._row_number += 1
        header = ECHO_ROW_HEADER.pack(
            FRAME_ECHO_ROW,
            1,
            data.size,
            self._row_number & 0xFFFFFFFF,
            run.clock.time_of(ended),
            detector.half_width_hz,
            ROW_FLOOR_DB,
            ROW_DB,
        )
        frame = header + data.tobytes()
        with self._lock:
            self._rows.append(frame)
        self._publish.on_echo_row(frame)

    def _note(self, run: _Run, now: float) -> None:
        """Remember what the status says, and that it was listening."""
        detector = run.listener.detector
        with self._lock:
            if run.listener.clipped > OVERLOAD:
                self._overloaded_at = now
            noise = detector.noise_db
            self._noise_db = None if noise is None else round(2 * noise) / 2
            self._following = detector.following
            if not detector.ready:
                return
            position = run.listener.received_s
            if not self._ready or not self._listened:
                self._listened.append([now, now])
                self._ready = True
            elif position - run.counted_s > 1.5:  # samples were lost, which is a gap
                self._listened[-1][1] = now - (position - run.counted_s)
                self._listened.append([now, now])
            self._listened[-1][1] = now
            run.counted_s = position
            while self._listened and self._listened[0][1] < now - _HOUR_S:
                self._listened.popleft()

    # -- output ----------------------------------------------------------------------------------
    def _run_publisher(self) -> None:
        """Send the state when it has changed, at most once a second."""
        published: dict[str, Any] | None = None
        while not self._closed.is_set():
            self._dirty.clear()
            state = self.state()
            if state != published:
                published = state
                self._publish.on_echoes(state)
                self._closed.wait(_PUBLISH_INTERVAL_S)
            self._dirty.wait(_PUBLISH_INTERVAL_S)

    def state(self) -> dict[str, Any]:
        """The message for browsers."""
        now = self._clock()
        with self._lock:
            target = self._target
            while self._recent and self._recent[0][0] < now - _HOUR_S:
                self._recent.popleft()
            probable = sum(is_probable for _, is_probable in self._recent)
            listened = sum(
                max(0.0, end - max(begin, now - _HOUR_S)) for begin, end in self._listened
            )
            live = self._status == "live"
            return {
                "type": "echoes",
                "status": self._status,
                "problem": self._problem,
                "transmitter": target
                and {
                    "id": target.id,
                    "name": target.name,
                    "freq": target.freq,
                    "kind": target.kind,
                },
                "source": self._source,
                "ready": live and self._ready,
                "noise_db": self._noise_db if live else None,
                "overloaded": live and now - self._overloaded_at < _OVERLOAD_S,
                "following": self._following,
                "usual_shift_hz": _rounded(self._usual_shift),
                "last_hour": {
                    "probable": probable,
                    "others": len(self._recent) - probable,
                    # In steps, so that nothing is sent only because time goes by.
                    "listened_s": 10 * round(listened / 10),
                },
                "echoes": [h.summary() for h in list(self._heard)[-_SHOWN:]],
            }

    def details(self, echo_id: int) -> dict[str, Any] | None:
        """Everything that is known about one echo."""
        with self._lock:
            return next((h.details() for h in self._heard if h.id == echo_id), None)

    def rows(self) -> bytes:
        """The last minutes of the live spectrum, for browsers that connect later."""
        with self._lock:
            return b"".join(self._rows)

    def transmitters(self) -> dict[str, Any]:
        """All transmitters, the most suitable for the stored location first."""
        problem = None
        try:
            known = load_transmitters()
        except ValueError as exc:
            problem = str(exc)
            known = load_transmitters(own=False)
        place = self.location()
        prospects: list[Prospect | None] = [None] * len(known)
        everyone = list(known.values())
        if place is not None:
            ranked = rank(everyone, (place.latitude, place.longitude))
            everyone = [p.transmitter for p in ranked]
            prospects = list(ranked)
        return {
            "file": str(user_transmitters_path()),
            "problem": problem,
            "transmitters": [_describe(t, p) for t, p in zip(everyone, prospects, strict=True)],
        }


def _describe(t: Transmitter, prospect: Prospect | None) -> dict[str, Any]:
    p = prospect
    return {
        **t.model_dump(mode="json"),
        "leg_m": round(dipole_leg_m(t.freq), 3),
        "prospect": p
        and {
            "score": round(p.score, 3),
            "sentence": p.sentence,
            "distance_km": p.distance_km and round(p.distance_km),
            "bearing_deg": p.bearing_deg and round(p.bearing_deg) % 360,
            "face_deg": None if p.face_deg is None else round(p.face_deg) % 360,
            "area": p.area
            and {
                "center": list(p.area.center),
                "outline": [list(point) for point in p.area.outline],
                "size_km2": round(p.area.size_km2, -3),
            },
        },
    }
