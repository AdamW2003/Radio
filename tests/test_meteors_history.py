"""The history of echoes: gaps, borders of hours, restarts, export and size (no network)."""

from __future__ import annotations

import csv
import datetime as dt
import io
import sqlite3
from pathlib import Path

import pytest

from radiokit.meteors.history import PIECE_S, Entry, History
from radiokit.meteors.simulation import simulated_past
from radiokit.meteors.transmitters import load_transmitters

FREQ = 143.05e6
#: Noon, so far from midnight.
NOON = dt.datetime(2026, 3, 14, 12, tzinfo=dt.UTC).timestamp()
HOUR = 3600.0


def entry(when: float, probable: bool = True, reason: str = "Short.") -> Entry:
    kind = "short" if probable else "moving"
    return Entry(when, 0.4, 17.5, 12.0, None, 8.0, None, None, 0.0, kind, reason, probable)


def listen(history: History, start: float, stop: float, freq: float = FREQ) -> None:
    history.extend(history.begin(freq, "carrier", "Somewhere", start), stop)


@pytest.fixture
def history(tmp_path: Path) -> History:
    return History(tmp_path / "data" / "meteors.sqlite3")


def test_no_echoes_and_nobody_listening_are_different(history: History) -> None:
    listen(history, NOON, NOON + HOUR)
    listen(history, NOON + 2 * HOUR, NOON + 3 * HOUR)
    history.add(FREQ, entry(NOON + 10))
    pieces = history.pieces(FREQ, NOON - 10 * HOUR, NOON + 10 * HOUR)
    assert [p.start for p in pieces] == [
        int(NOON + k * PIECE_S) for k in (0, 1, 2, 3, 8, 9, 10, 11)
    ]
    assert [p.probable for p in pieces] == [1, 0, 0, 0, 0, 0, 0, 0]
    assert all(p.listened_s == PIECE_S for p in pieces)


def test_pieces_across_midnight_and_the_end_of_the_year(history: History) -> None:
    midnight = dt.datetime(2027, 1, 1, tzinfo=dt.UTC).timestamp()
    listen(history, midnight - 600, midnight + 300)
    history.add(FREQ, entry(midnight - 0.001))
    history.add(FREQ, entry(midnight))
    history.add(FREQ, entry(midnight + 1, probable=False))
    before, after = history.pieces(FREQ, midnight - HOUR, midnight + HOUR)
    assert (before.start, before.listened_s, before.probable) == (midnight - 900, 600, 1)
    assert (after.start, after.listened_s, after.probable, after.others) == (midnight, 300, 1, 1)


def test_overlapping_times_count_once(history: History) -> None:
    """As after the computer's clock was set back."""
    listen(history, NOON, NOON + 800)
    listen(history, NOON + 100, NOON + 900)
    (piece,) = history.pieces(FREQ, NOON, NOON + HOUR)
    assert piece.listened_s == PIECE_S


def test_it_is_kept_over_a_restart(history: History) -> None:
    listen(history, NOON, NOON + 100)
    numbers = [history.add(FREQ, entry(NOON + k)) for k in range(5)]
    history.close()
    assert history.path is not None
    again = History(history.path)
    assert [n for n, _ in again.latest(FREQ, 3)] == numbers[2:]
    assert again.latest(FREQ, 1)[0][1] == entry(NOON + 4)
    listen(again, NOON + 500, NOON + 600)
    (piece,) = again.pieces(FREQ, NOON, NOON + HOUR)
    assert (piece.listened_s, piece.probable) == (200, 5)
    again.close()


def test_everything_is_written_at_once_so_that_another_radiokit_can_write_too(
    history: History,
) -> None:
    listen(history, NOON, NOON + 100)
    history.add(FREQ, entry(NOON))
    assert history.path is not None
    other = History(history.path)  # what is on the disk
    assert len(other.pieces(FREQ, NOON, NOON + HOUR)) == 1
    assert other.latest(FREQ, 5) == [(1, entry(NOON))]
    assert other.add(FREQ, entry(NOON + 1)) == 2
    assert history.add(FREQ, entry(NOON + 2)) == 3
    assert history.since(FREQ, NOON) == [(NOON + 1, True), (NOON + 2, True)]
    other.close()


def test_frequencies_are_kept_apart(history: History) -> None:
    listen(history, NOON, NOON + 100)
    listen(history, NOON + 200, NOON + 350, freq=49.97e6)
    history.add(FREQ, entry(NOON + 5))
    assert [(c.freq, c.listened_s) for c in history.channels()] == [(49.97e6, 150), (FREQ, 100)]
    assert history.latest(49.97e6, 5) == []


def test_a_newer_file_is_left_alone(history: History) -> None:
    history.close()
    assert history.path is not None
    with sqlite3.connect(history.path) as db:
        db.execute("PRAGMA user_version=99")
    before = history.path.read_bytes()
    with pytest.raises(sqlite3.DatabaseError, match="newer version"):
        History(history.path)
    assert history.path.read_bytes() == before


def rows(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


def test_csv(history: History) -> None:
    listen(history, NOON + 1800, NOON + 3600)
    listen(history, NOON + 7200, NOON + 7230)
    for k in range(6):
        history.add(FREQ, entry(NOON + 1800 + k, probable=k > 0, reason="Near you"))
    echoes = rows("".join(history.echoes_csv(FREQ)))
    assert len(echoes) == 6
    assert echoes[1] | {"length_s": "0.4"} == echoes[1]
    assert (echoes[1]["time_utc"], echoes[1]["type"]) == ("2026-03-14T12:30:01.000Z", "short")
    assert echoes[1]["drift_hz_s"] == ""  # not measured, which isn't 0
    assert "reason" not in echoes[1]
    hours = rows("".join(history.hours_csv(FREQ)))
    assert [(h["hour_utc"], h["listened_s"], h["per_hour"]) for h in hours] == [
        ("2026-03-14T12:00Z", "1800", "10.0"),
        ("2026-03-14T14:00Z", "30", ""),  # too short for a rate
    ]
    assert "Somewhere" not in "".join([*history.echoes_csv(FREQ), *history.hours_csv(FREQ)])


def test_a_year_takes_little_room(history: History) -> None:
    """docs/meteors.md says how much: 50 echoes per hour, all day, all year."""
    count = 20_000
    text = "Its frequency stayed near the frequency of most trails for 12 s."
    history.add_many(FREQ, (entry(NOON + 72 * k, reason=text) for k in range(count)))
    history.close()
    assert history.path is not None
    per_echo = history.path.stat().st_size / count
    assert per_echo < 260
    print(f"{per_echo:.0f} bytes per echo, {per_echo * 50 * 24 * 365 / 1e6:.0f} MB per year")


def test_the_simulated_past_has_gaps_and_a_daily_rhythm() -> None:
    history = History()
    graves = load_transmitters()["graves"]
    simulated_past(history, graves, NOON)
    pieces = history.pieces(graves.freq, 0, NOON)
    assert 0.8 < sum(p.listened_s for p in pieces) / (45 * 24 * HOUR) < 0.97
    assert pieces[-1].start < NOON
    by_hour = [0] * 24
    for p in pieces:
        by_hour[dt.datetime.fromtimestamp(p.start).hour] += p.probable
    assert sum(by_hour[4:8]) > 2 * sum(by_hour[16:20])


def test_the_simulated_past_never_gets_into_a_file(history: History) -> None:
    with pytest.raises(ValueError, match="don't belong"):
        simulated_past(history, load_transmitters()["graves"], NOON)
