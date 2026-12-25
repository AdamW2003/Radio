"""What was heard over weeks and years, and when anyone was listening.

One SQLite file on this computer. Nothing is ever deleted from it. It holds what was measured of
each echo and what it probably was, but no location, no pictures and no sound. All times are
seconds since 1970, so neither midnight nor daylight saving time matters here.

Listening is recorded apart from echoes. That is what makes it possible to tell an hour without
echoes from an hour in which nobody listened.
"""

from __future__ import annotations

import csv
import datetime as dt
import os
import sqlite3
import threading
from collections.abc import Iterable, Iterator
from dataclasses import astuple, dataclass, fields
from io import StringIO
from pathlib import Path

from radiokit.meteors.classify import Verdict
from radiokit.meteors.echo import Echo
from radiokit.meteors.transmitters import TransmitterKind

__all__ = ["PIECE_S", "Channel", "Entry", "History", "Piece", "history_path"]

#: History is added up in pieces of this length. The local time everywhere is a whole number of
#: them away from UTC, so that local hours can be made of them.
PIECE_S = 900
_VERSION = 1

_SCHEMA = """
CREATE TABLE listening (
    id INTEGER PRIMARY KEY,
    start REAL NOT NULL,
    stop REAL NOT NULL,
    freq REAL NOT NULL,
    kind TEXT NOT NULL,
    transmitter TEXT NOT NULL
);
CREATE TABLE echoes (
    id INTEGER PRIMARY KEY,
    freq REAL NOT NULL,
    time REAL NOT NULL,
    length_s REAL NOT NULL,
    peak_db REAL NOT NULL,
    shift_hz REAL,
    drift_hz_s REAL,
    width_hz REAL,
    decay_db_s REAL,
    sweep_hz REAL,
    sweep_s REAL NOT NULL,
    type TEXT NOT NULL,
    reason TEXT NOT NULL,
    probable INTEGER NOT NULL
);
CREATE INDEX echo_times ON echoes (freq, time);
CREATE INDEX listening_times ON listening (freq, stop);
"""


def history_path() -> Path:
    """Where the history is kept."""
    folder = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return folder / "radiokit" / "meteors.sqlite3"


@dataclass(frozen=True)
class Entry:
    """An echo as it is listed and stored. The names are those of :class:`Echo`."""

    time: float
    length_s: float
    peak_db: float
    shift_hz: float | None
    drift_hz_s: float | None
    width_hz: float | None
    decay_db_s: float | None
    sweep_hz: float | None
    sweep_s: float
    type: str
    reason: str
    probable: bool

    @classmethod
    def of(cls, echo: Echo, verdict: Verdict, when: float) -> Entry:
        """Rounded to what can be measured."""
        return cls(
            time=round(when, 3),
            length_s=round(echo.length_s, 3),
            peak_db=round(echo.peak_db, 1),
            shift_hz=_rounded(echo.shift_hz),
            drift_hz_s=_rounded(echo.drift_hz_s),
            width_hz=_rounded(echo.width_hz),
            decay_db_s=_rounded(echo.decay_db_s),
            sweep_hz=_rounded(echo.sweep_hz),
            sweep_s=round(echo.sweep_s, 3),
            type=verdict.kind,
            reason=verdict.reason,
            probable=verdict.probable_meteor,
        )


def _rounded(value: float | None) -> float | None:
    return None if value is None else round(float(value), 1)


_COLUMNS = tuple(f.name for f in fields(Entry))


@dataclass(frozen=True)
class Channel:
    """A frequency that was listened to."""

    freq: float
    kind: TransmitterKind
    #: Its name when it was last listened to.
    transmitter: str
    first: float
    last: float
    listened_s: float


@dataclass(frozen=True)
class Piece:
    """A quarter of an hour in which someone was listening."""

    start: int
    listened_s: float
    probable: int
    others: int


class History:
    """Safe to use from several threads.

    Args:
        path: The file, or ``None`` to keep everything in memory, as for simulated echoes.

    Raises:
        sqlite3.Error: The file can't be used, or is from a newer version.
        OSError: The folder can't be made.
    """

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._lock = threading.RLock()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path or ":memory:", check_same_thread=False, timeout=2)
        try:
            version = self._db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                self._db.executescript(f"BEGIN;{_SCHEMA}PRAGMA user_version={_VERSION};COMMIT;")
            elif version != _VERSION:
                raise sqlite3.DatabaseError("the history is from a newer version of radiokit")
        except sqlite3.Error:
            self._db.close()
            raise

    # -- writing ---------------------------------------------------------------------------------
    # (Each is on the disk when it returns, so that the file is never locked for long. Another
    # radiokit may be using it.)
    def begin(self, freq: float, kind: TransmitterKind, transmitter: str, when: float) -> int:
        """Someone listens from ``when`` on. Returns a number for :meth:`extend`."""
        with self._lock, self._db:
            row = self._db.execute(
                "INSERT INTO listening (start, stop, freq, kind, transmitter) VALUES (?,?,?,?,?)",
                (when, when, freq, kind, transmitter),
            )
            return int(row.lastrowid or 0)

    def extend(self, listening: int, until: float) -> None:
        """They still listened at ``until``."""
        with self._lock, self._db:
            self._db.execute(
                "UPDATE listening SET stop = max(stop, ?) WHERE id = ?", (until, listening)
            )

    def add(self, freq: float, entry: Entry) -> int:
        """Store an echo. Returns its number."""
        with self._lock, self._db:
            row = self._db.execute(_INSERT, (freq, *astuple(entry)))
            return int(row.lastrowid or 0)

    def add_many(self, freq: float, entries: Iterable[Entry]) -> None:
        """Store many at once."""
        with self._lock, self._db:
            self._db.executemany(_INSERT, ((freq, *astuple(e)) for e in entries))

    def close(self) -> None:
        """Let go of the file."""
        with self._lock:
            self._db.close()

    # -- reading ---------------------------------------------------------------------------------
    def channels(self) -> list[Channel]:
        """The frequencies that were listened to, the latest first."""
        with self._lock:
            rows = self._db.execute(
                # (The other columns are from the row with the greatest `stop`: a rule of SQLite.)
                "SELECT freq, kind, transmitter, min(start), sum(stop - start), max(stop)"
                " FROM listening GROUP BY freq ORDER BY max(stop) DESC"
            ).fetchall()
        return [Channel(f, kind, name, first, last, s) for f, kind, name, first, s, last in rows]

    def latest(self, freq: float, count: int) -> list[tuple[int, Entry]]:
        """The latest echoes with their numbers, the oldest first."""
        with self._lock:
            rows = self._db.execute(
                f"SELECT id, {', '.join(_COLUMNS)} FROM echoes WHERE freq = ?"
                " ORDER BY time DESC LIMIT ?",
                (freq, count),
            ).fetchall()
        return [(row[0], _entry(row[1:])) for row in reversed(rows)]

    def since(self, freq: float, when: float) -> list[tuple[float, bool]]:
        """Of all echoes after ``when``: their time, and whether each was probably a meteor."""
        with self._lock:
            rows = self._db.execute(
                "SELECT time, probable FROM echoes WHERE freq = ? AND time > ? ORDER BY time",
                (freq, when),
            ).fetchall()
        return [(time, bool(probable)) for time, probable in rows]

    def listened(self, freq: float, since: float, until: float) -> list[tuple[float, float]]:
        """When someone listened, as beginnings and ends."""
        with self._lock:
            rows = self._db.execute(
                "SELECT max(start, ?), min(stop, ?) FROM listening"
                " WHERE freq = ? AND stop > ? AND start < ? ORDER BY start",
                (since, until, freq, since, until),
            ).fetchall()
        return [(start, stop) for start, stop in rows if stop > start]

    def pieces(self, freq: float, since: float, until: float) -> list[Piece]:
        """Quarters of an hour with any listening, in order. All others are gaps."""
        seconds: dict[int, float] = {}
        for start, stop in self.listened(freq, since, until):
            for piece in range(int(start // PIECE_S), int(stop // PIECE_S) + 1):
                inside = min(stop, (piece + 1) * PIECE_S) - max(start, piece * PIECE_S)
                if inside > 0:
                    seconds[piece] = min(PIECE_S, seconds.get(piece, 0.0) + inside)
        with self._lock:
            rows = self._db.execute(
                "SELECT CAST(time / ? AS INTEGER) AS piece, sum(probable), sum(1 - probable)"
                " FROM echoes WHERE freq = ? AND time >= ? AND time < ? GROUP BY piece",
                (PIECE_S, freq, since, until),
            ).fetchall()
        counts = {piece: (probable, others) for piece, probable, others in rows}
        return [
            Piece(piece * PIECE_S, round(s, 1), *counts.get(piece, (0, 0)))
            for piece, s in sorted(seconds.items())
        ]

    # -- export ----------------------------------------------------------------------------------
    def echoes_csv(self, freq: float) -> Iterator[str]:
        """All echoes on a frequency as CSV, in pieces."""
        names = [name for name in _COLUMNS if name not in ("time", "reason")]
        yield _csv([["time_utc", "transmitter_hz", *names]])
        last = 0
        while True:
            with self._lock:
                rows = self._db.execute(
                    f"SELECT id, time, {', '.join(names)} FROM echoes"
                    " WHERE freq = ? AND id > ? ORDER BY id LIMIT 2000",
                    (freq, last),
                ).fetchall()
            if not rows:
                return
            last = rows[-1][0]
            yield _csv([_utc(row[1]), round(freq), *row[2:]] for row in rows)

    def hours_csv(self, freq: float) -> Iterator[str]:
        """Echoes per hour (UTC) as CSV. Hours without listening aren't in it."""
        yield _csv(
            [["hour_utc", "transmitter_hz", "listened_s", "probable_meteors", "others", "per_hour"]]
        )
        channel = next((c for c in self.channels() if c.freq == freq), None)
        if channel is None:
            return
        hours: dict[int, list[float]] = {}
        for piece in self.pieces(freq, channel.first, channel.last + 1):
            total = hours.setdefault(piece.start // 3600, [0.0, 0, 0])
            total[0] += piece.listened_s
            total[1] += piece.probable
            total[2] += piece.others
        yield _csv(
            [
                _utc(hour * 3600, "minutes"),
                round(freq),
                round(listened),
                probable,
                others,
                round(probable * 3600 / listened, 1) if listened >= 60 else None,
            ]
            for hour, (listened, probable, others) in sorted(hours.items())
        )


_INSERT = f"INSERT INTO echoes (freq, {', '.join(_COLUMNS)}) VALUES (?{', ?' * len(_COLUMNS)})"


def _entry(row: tuple[object, ...]) -> Entry:
    values = dict(zip(_COLUMNS, row, strict=True))
    return Entry(**values | {"probable": bool(values["probable"])})  # type: ignore[arg-type]


def _utc(when: float, precision: str = "milliseconds") -> str:
    text = dt.datetime.fromtimestamp(when, dt.UTC).isoformat(timespec=precision)
    return text.replace("+00:00", "Z")


def _csv(rows: Iterable[Iterable[object]]) -> str:
    out = StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue()
