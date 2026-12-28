"""Listening for meteors in the server: which echoes were heard, and what probably caused them.

(:mod:`radiokit.server.meteor` is about something else: images of the Meteor-M weather satellites.)

The engine tunes beside a transmitter's carrier (:meth:`Engine.start_echoes`) and offers the blocks
here. A thread of its own looks for echoes, whether or not a browser is connected.

What is received goes into the history (:mod:`radiokit.meteors.history`). Simulated echoes have one
of their own, in memory.

The user's location is used for two things: to rank the transmitters, and to find out whether a
satellite explains an echo. Neither the location nor what follows from it is logged or stored.
"""

from __future__ import annotations

import base64
import datetime as dt
import itertools
import logging
import math
import sqlite3
import struct
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from radiokit.meteors.channel import LISTEN_RATE, listening_center
from radiokit.meteors.classify import Judge
from radiokit.meteors.clips import TONE_HZ, ClipFolder, Tape, as_wav
from radiokit.meteors.clock import StreamClock
from radiokit.meteors.detector import ROW_DB, ROW_FLOOR_DB, ROW_S, Row
from radiokit.meteors.echo import Echo
from radiokit.meteors.geometry import Prospect, dipole_leg_m, rank
from radiokit.meteors.history import PIECE_S, Entry, History, history_path
from radiokit.meteors.listener import OVERLOAD, Listener
from radiokit.meteors.showers import CREDITS, Outlook, daily_rhythm, outlook, sky
from radiokit.meteors.simulation import simulated_past
from radiokit.meteors.transmitters import Transmitter, load_transmitters, user_transmitters_path
from radiokit.server.config import Location, SourceKind
from radiokit.server.echoclips import ClipSettings, EchoClips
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

#: Blocks waiting (~4 s) before some are skipped; a skipped block is a gap.
_QUEUE = 128
_PUBLISH_INTERVAL_S = 1.0
#: Echoes in the message for browsers. Older ones are in the history.
_SHOWN = 150
#: Echoes whose details are kept in memory.
_DETAILED = 400
#: Listening is written down this often. A pause in the samples longer than the other is a gap.
_NOTE_S = 10.0
_GAP_S = 5.0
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
    """An echo in the list."""

    id: int
    entry: Entry
    freq: float
    #: What was measured, while it is kept.
    echo: Echo | None = None
    #: Name of the satellite that explains it, if one does. Only shown, never stored.
    satellite: str | None = None

    def summary(self) -> dict[str, Any]:
        """An entry of the list for browsers."""
        out = asdict(self.entry) | {"id": self.id, "detailed": self.echo is not None}
        if self.satellite is not None:
            out["reason"] = (
                f"Its frequency moved as calculated for {self.satellite} from orbit data."
            )
        return out

    def details(self) -> dict[str, Any] | None:
        """The same with everything else that was measured."""
        e = self.echo
        if e is None:
            return None
        p = e.picture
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


class _Histories:
    """The history of what was really received, and one of what was simulated."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._open: dict[bool, History] = {}
        self._unusable = False
        #: Why echoes aren't stored.
        self.problem: str | None = None

    def get(self, source: SourceKind) -> History:
        """Where echoes of this kind of source go. Without a usable file, that is only memory."""
        real = source == "rtlsdr"
        with self._lock:
            if real not in self._open:
                try:
                    self._open[real] = History(self._path if real else None)
                except (OSError, sqlite3.Error) as exc:
                    self.fail(exc)
                    self._unusable = True
                    self._open[real] = History()
            return self._open[real]

    def find(self, source: SourceKind) -> History | None:
        """The same, but nothing is created only to look."""
        real = source == "rtlsdr"
        if real not in self._open and not (real and self._path.is_file()):
            return None
        return self.get(source)

    def fail(self, exc: Exception) -> None:
        log.warning("the history of echoes can't be written: %s", exc)
        self.problem = f"Echoes aren't being saved: {exc}. ({self._path})"

    def worked(self) -> None:
        """Something was written."""
        if not self._unusable:
            self.problem = None

    def close(self) -> None:
        with self._lock:
            for history in self._open.values():
                try:
                    history.close()
                except sqlite3.Error as exc:
                    self.fail(exc)
            self._open.clear()  # (closing twice is fine)


@dataclass
class _Run:
    """Listening without interruption, as far as the worker knows."""

    target: Transmitter
    source: SourceKind
    epoch: int
    listener: Listener
    #: What was heard lately.
    tape: Tape
    clock: StreamClock = field(default_factory=StreamClock)
    #: Index of the next sample.
    expected: int = 0
    #: Seconds of the stream up to which listening was reported.
    counted_s: float = 0.0
    #: When the last block came, since when someone listens, and the entry for it in the history.
    heard_at: float = 0.0
    since: float | None = None
    listening: int | None = None
    noted_at: float = 0.0


class EchoService:
    """Owns the detector and what was heard.

    Args:
        publish: Where status, echoes and rows go; the status at most once a second.
        location: Where the antenna is, if known. Asked every time.
        orbits: Orbits of known satellites by name. Likewise.
        clock: Seconds since 1970 (a hook for tests).
        history: The file for what is received.
        clips: The folder for clips, if the user wants them.
    """

    def __init__(
        self,
        publish: EchoListener,
        location: Callable[[], Location | None] = lambda: None,
        orbits: Callable[[], Mapping[str, Orbit]] = dict,
        clock: Callable[[], float] = time.time,
        history: Path | None = None,
        clips: Path = Path("recordings/echoes"),
    ) -> None:
        self.location = location
        self.orbits = orbits
        self._publish = publish
        self._clock = clock
        self._histories = _Histories(history or history_path())
        self._clips = EchoClips(clips)
        self._lock = threading.Lock()  # guards everything up to the next comment
        self._target: Transmitter | None = None
        self._status: Listening = "stopped"
        self._problem: str | None = None
        # Of what is in the list:
        self._source: SourceKind | None = None
        self._freq: float | None = None
        self._heard: deque[Heard] = deque(maxlen=_DETAILED)
        self._recent: deque[tuple[float, bool]] = deque()  # when, and whether probably a meteor
        self._ids = itertools.count(-1, -1)  # for echoes that couldn't be stored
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
        self._judge: tuple[Transmitter, SourceKind, Judge] | None = None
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
        self._histories.close()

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

    def recalibrate(self) -> None:
        """The receiver's frequency was corrected, so trails are somewhere else from now on."""

        def change() -> None:
            if self._judge is not None:
                target, source, _ = self._judge
                self._judge = (target, source, Judge(target.freq, target.kind))

        self._worker.call(change)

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

    def set_clips(self, settings: ClipSettings) -> None:
        """Choose whether clips of probable meteors are saved, and how much.

        Raises:
            OSError: The choice could not be stored.
        """
        self._clips.configure(settings)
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
        now = self._clock()
        if (
            run is None
            or run.epoch != block.epoch
            or run.target != target
            or abs(now - run.heard_at) > _GAP_S  # the computer slept, or its clock was set
        ):
            self._end_run()
            run = self._start_run(target, block)
        elif block.sample_index != run.expected:
            lost = max(0, block.sample_index - run.expected)
            self._take(run, run.listener.skip(lost))
        run.heard_at = now
        run.expected = block.end_index
        echoes = run.listener.process(block.samples)
        run.clock.arrived(run.listener.received_s, now)
        self._note(run, now)
        self._take(run, echoes)
        rows = run.listener.detector.rows
        while rows:
            self._send_row(run, rows.popleft())

    def _start_run(self, target: Transmitter, block: IqBlock) -> _Run:
        tape = Tape(target.kind)
        listener = Listener(
            LISTEN_RATE,
            target.freq - block.center_freq,
            target.kind,
            on_narrow=lambda narrow: tape.add(narrow, listener.detector.position_s),
        )
        source = self._next_source
        run = _Run(target, source, block.epoch, listener, tape)
        self._run = run
        if self._judge is None or self._judge[:2] != (target, source):
            self._judge = (target, source, Judge(target.freq, target.kind))
        # What the simulated radio sends must never mix with what was really received, and echoes
        # of different transmitters can't be compared.
        if (self._source, self._freq) != (source, target.freq):
            self._recall(target, source)
        with self._lock:
            self._ready = False
        return run

    def _recall(self, target: Transmitter, source: SourceKind) -> None:
        """Begin the list with what the history has."""
        self._clips.forget()
        now = self._clock()
        heard: list[Heard] = []
        listened: list[tuple[float, float]] = []
        recent: list[tuple[float, bool]] = []
        try:
            history = self._histories.get(source)
            if source == "simulated":
                if not history.listened(target.freq, 0, now):
                    simulated_past(history, target, now)
            else:  # (what is invented has a place in the history, but not in the list)
                latest = history.latest(target.freq, _SHOWN)
                heard = [Heard(i, e, target.freq) for i, e in latest]
                recent = history.since(target.freq, now - _HOUR_S)
                listened = history.listened(target.freq, now - _HOUR_S, now)
        except sqlite3.Error as exc:
            self._histories.fail(exc)
        with self._lock:
            self._source, self._freq = source, target.freq
            self._heard = deque(heard, maxlen=_DETAILED)
            self._recent = deque(recent)
            self._listened = deque([begin, end] for begin, end in listened)
            self._usual_shift = None
            self._rows.clear()
            # What was said about the signal was about another one.
            self._ready, self._noise_db, self._following = False, None, 0
            self._overloaded_at = -math.inf

    def _end_run(self) -> None:
        run, self._run = self._run, None
        if run is None:
            return
        self._take(run, run.listener.flush())
        self._write(run, run.heard_at)
        self._dirty.set()

    def _take(self, run: _Run, echoes: list[Echo]) -> None:
        if not echoes or self._judge is None:
            return
        judge = self._judge[2]
        for echo in echoes:
            when = run.clock.time_of(echo.start_s)
            entry = Entry.of(echo, judge.judge(echo), when)
            satellite = self._satellite(run, echo, entry.type, when)
            try:
                number = self._histories.get(run.source).add(run.target.freq, entry)
            except sqlite3.Error as exc:
                self._histories.fail(exc)
                number = next(self._ids)
            sound = as_wav(run.tape.cut(echo.start_s, echo.end_s))
            self._clips.keep(number, run.source, entry.time, run.target.freq, sound, entry.probable)
            with self._lock:
                self._heard.append(Heard(number, entry, run.target.freq, echo, satellite))
                self._recent.append((when, entry.probable))
                self._usual_shift = judge.usual_shift_hz
        self._dirty.set()

    def _write(self, run: _Run, until: float) -> None:
        """Note in the history that someone listened until then."""
        run.noted_at = until
        if run.since is None:
            return
        target = run.target
        try:
            history = self._histories.get(run.source)
            if run.listening is None:  # also if that failed the last time
                run.listening = history.begin(target.freq, target.kind, target.name, run.since)
            history.extend(run.listening, until)
            self._histories.worked()
        except sqlite3.Error as exc:
            self._histories.fail(exc)

    def _satellite(self, run: _Run, echo: Echo, kind: str, when: float) -> str | None:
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
        position = run.listener.received_s
        with self._lock:
            if run.listener.clipped > OVERLOAD:
                self._overloaded_at = now
            noise = detector.noise_db
            self._noise_db = None if noise is None else round(2 * noise) / 2
            self._following = detector.following
            if not detector.ready:
                return
            lost = position - run.counted_s > 1.5
            new = run.since is None or lost
            if new:
                self._listened.append([now, now])
            self._ready = True
            self._listened[-1][1] = now
            while self._listened and self._listened[0][1] < now - _HOUR_S:
                self._listened.popleft()
        if new:
            if run.since is not None:
                self._write(run, max(run.noted_at, now - (position - run.counted_s)))
            run.since, run.listening = now, None
            self._write(run, now)
        elif now - run.noted_at > _NOTE_S:
            self._write(run, now)
        run.counted_s = position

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
            current = self._is_current()
            recent = self._recent if current else ()
            probable = sum(is_probable for _, is_probable in recent)
            listened = sum(
                max(0.0, end - max(begin, now - _HOUR_S))
                for begin, end in (self._listened if current else ())
            )
            live = self._status == "live" and current
            return {
                "type": "echoes",
                "status": self._status,
                "problem": self._problem,
                "history_problem": self._histories.problem,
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
                "following": self._following if current else 0,
                "usual_shift_hz": _rounded(self._usual_shift) if current else None,
                "last_hour": {
                    "probable": probable,
                    "others": len(recent) - probable,
                    # In steps, so that nothing is sent only because time goes by.
                    "listened_s": min(10 * round(listened / 10), 3600),
                },
                "clips": self._clips.state(self._source or "rtlsdr"),
                "echoes": [
                    h.summary() | {"clip": self._clips.has(*self._where(h))}
                    for h in (list(self._heard)[-_SHOWN:] if current else ())
                ],
            }

    def _is_current(self) -> bool:  # with the lock held
        """Whether what is in the list is of the chosen transmitter.

        After :meth:`aim`, the worker still has to begin a new one. If the radio can't be tuned
        there, it never does.
        """
        return self._target is not None and self._target.freq == self._freq

    def _where(self, h: Heard) -> tuple[int, SourceKind, float, float]:
        return h.id, self._source or "rtlsdr", h.entry.time, h.freq

    def clip(self, echo_id: int) -> tuple[str, bytes] | None:
        """The sound of an echo in the list as a WAV file, and its name, while there is one."""
        with self._lock:
            heard = next((h for h in self._heard if h.id == echo_id), None)
            if heard is None:
                return None
            where = self._where(heard)
        wav = self._clips.get(*where)
        return (ClipFolder.name(heard.entry.time, heard.freq), wav) if wav else None

    def details(self, echo_id: int) -> dict[str, Any] | None:
        """Everything that was measured of one echo, while it is kept."""
        with self._lock:
            return next((h.details() for h in self._heard if h.id == echo_id), None)

    def history(self, source: SourceKind, freq: float | None, days: int) -> dict[str, Any]:
        """What was heard in the last days, in pieces that can be added up to hours.

        Args:
            freq: Of which transmitter, or ``None`` for the last one.
        """
        now = self._clock()
        history = self._histories.find(source)
        channels = history.channels() if history else []
        chosen = next((c for c in channels if freq in (None, c.freq)), None)
        since = now - days * 86400
        pieces = history.pieces(chosen.freq, since, now) if history and chosen else []
        return {
            "source": source,
            "now": now,
            "piece_s": PIECE_S,
            "days": days,
            "channels": [asdict(c) for c in channels],
            "freq": chosen and chosen.freq,
            "pieces": [[p.start, p.listened_s, p.probable, p.others] for p in pieces],
        }

    def export(
        self, what: Literal["echoes", "hours"], source: SourceKind, freq: float
    ) -> Iterator[str]:
        """CSV, in pieces. Contains neither the location nor the transmitter's name."""
        history = self._histories.find(source)
        if history is None:
            return iter(())
        return history.echoes_csv(freq) if what == "echoes" else history.hours_csv(freq)

    def rows(self) -> bytes:
        """The last minutes of the live spectrum, for browsers that connect later."""
        with self._lock:
            return b"".join(self._rows) if self._is_current() else b""

    def showers(self) -> dict[str, Any]:
        """The calendar of meteor showers, and what it means for the stored location."""
        now = dt.datetime.fromtimestamp(self._clock(), dt.UTC)
        place = self.location()
        return {
            "now": now.timestamp(),
            "credits": [{"text": text, "url": url} for text, url in CREDITS],
            "located": place is not None,
            "showers": [_describe_shower(o, now, place) for o in outlook(now)],
            "rhythm": place and daily_rhythm(place.latitude, place.longitude, now),
        }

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


def _describe_shower(o: Outlook, now: dt.datetime, place: Location | None) -> dict[str, Any]:
    active = o.active(now)
    # The next 24 hours of one that is active, or else those around its peak.
    begin = now if active else o.peak - dt.timedelta(hours=12)
    return {
        **o.shower.model_dump(
            mode="json",
            include={"code", "name", "radiant", "speed_km_s", "zhr", "variable", "daytime"},
        ),
        "active": active,
        "begin": o.begin.timestamp(),
        "peak": o.peak.timestamp(),
        "end": o.end.timestamp(),
        "sky": place and asdict(sky(o.shower, place.latitude, place.longitude, begin)),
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
