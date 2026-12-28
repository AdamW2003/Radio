"""Listening for meteors in the server: the service, sharing the radio, and the API (no network)."""

from __future__ import annotations

import base64
import datetime as dt
import io
import json
import re
import sqlite3
import threading
import urllib.request
import wave
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")

from radiokit.meteors.channel import LISTEN_RATE, listening_center
from radiokit.meteors.classify import Judge
from radiokit.meteors.echo import Echo
from radiokit.meteors.history import Entry, History, history_path
from radiokit.meteors.simulation import EchoTraffic, SimulatedEcho
from radiokit.meteors.transmitters import Transmitter, load_transmitters, user_transmitters_path
from radiokit.server import echoes
from radiokit.server.config import Location, SourceConfig, build_source
from radiokit.server.echoclips import ClipSettings, EchoClips
from radiokit.server.echoes import ECHO_GAIN_DB, ECHO_ROW_HEADER, EchoService, Listening
from radiokit.server.engine import Engine, EngineError, PassTarget
from radiokit.server.orbit import Observer, Orbit, Predictor
from radiokit.server.receiver import ReceiverSettings
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.reflections import satellite_behind
from radiokit.server.workers import IqBlock
from radiokit.sources import SyntheticSource
from test_server_engine import Recorder, wait_for
from test_server_passes import CSV
from test_server_web import get, port, request, static, until, ws

__all__ = ["port", "static"]  # fixtures

GRAVES = load_transmitters()["graves"]
GREENWICH = Location(latitude=51.4779, longitude=0.0, altitude_m=46)
BLOCK = 8192
#: An arbitrary time, seconds since 1970.
T0 = 1_800_000_000.0


class EchoRecorder(Recorder):
    """Remembers what the service sends as well."""

    def __init__(self) -> None:
        super().__init__()
        self.echoes: list[dict[str, Any]] = []
        self.echo_rows: list[bytes] = []

    def on_echoes(self, state: dict[str, Any]) -> None:
        json.dumps(state)
        self.echoes.append(state)

    def on_echo_row(self, frame: bytes) -> None:
        self.echo_rows.append(frame)

    @property
    def status(self) -> str:
        return str(self.echoes[-1]["status"]) if self.echoes else ""


class Bench:
    """The service without an engine. Time goes by as fast as samples are given to it."""

    def __init__(self, history: Path | None = None, clips: Path = Path("nowhere")) -> None:
        self.now = T0
        self.out = EchoRecorder()
        self.service = EchoService(self.out, clock=lambda: self.now, history=history, clips=clips)
        self.service.launch()
        self.epoch = 0
        self.index = 0

    def begin(self, target: Transmitter = GRAVES, source: str = "rtlsdr") -> None:
        self.service.aim(target)
        self.service.set_status("live")
        self.service.begin(source)  # type: ignore[arg-type]
        self.epoch += 1

    def send(
        self,
        seconds: float,
        echoes: tuple[SimulatedEcho, ...] = (),
        seed: int = 0,
        target: Transmitter = GRAVES,
    ) -> None:
        """Receive ``echoes``, whose times count from the start of this piece."""
        center = listening_center(target.freq)
        source = SyntheticSource(
            LISTEN_RATE,
            center,
            [EchoTraffic(freq=GRAVES.freq, echoes=echoes)] if echoes else [],
            noise_dbfs=-42.0,
            num_samples=int(seconds * LISTEN_RATE),
            seed=seed,
        )
        for samples in source.stream(BLOCK):
            block = IqBlock(samples, self.index, center, LISTEN_RATE, self.epoch)
            self.index += samples.size
            self.settle()  # never so many blocks that some are skipped
            self.now += samples.size / LISTEN_RATE
            self.service.offer(block)
        self.settle()

    def settle(self) -> None:
        done = threading.Event()
        self.service._worker.call(done.set)
        assert done.wait(10)

    @property
    def state(self) -> dict[str, Any]:
        self.settle()
        return self.service.state()


@pytest.fixture
def bench() -> Iterator[Bench]:
    b = Bench()
    yield b
    b.service.close()


SHORT = SimulatedEcho("short", 6.0, 0.5, 20.0, 12.0)


def test_an_echo_is_listed_with_its_time(bench: Bench) -> None:
    bench.begin()
    bench.send(12, (SHORT,))
    state = bench.state
    assert state["ready"]
    (echo,) = state["echoes"]
    assert echo["time"] == pytest.approx(T0 + 6.0, abs=0.1)
    assert (echo["type"], echo["probable"]) == ("short", True)
    assert echo["shift_hz"] == pytest.approx(12, abs=5)
    assert state["last_hour"]["probable"] == 1
    assert state["transmitter"] == {
        "id": "graves",
        "name": GRAVES.name,
        "freq": GRAVES.freq,
        "kind": "carrier",
    }


def test_details_have_a_curve_and_a_picture(bench: Bench) -> None:
    bench.begin()
    bench.send(12, (SHORT,))
    details = bench.service.details(bench.state["echoes"][0]["id"])
    assert details is not None
    assert max(details["curve"]["db"]) == pytest.approx(details["peak_db"], abs=3)
    picture = details["picture"]
    data = np.frombuffer(base64.b64decode(picture["data"]), np.uint8)
    assert data.size % picture["width"] == 0
    assert bench.service.details(12345) is None


def test_rows_say_when_and_which_frequencies(bench: Bench) -> None:
    bench.begin()
    bench.send(8)
    rows = bench.out.echo_rows
    assert len(rows) > 15
    assert bench.service.rows() == b"".join(rows)
    kind, version, width, _, when, half, floor, step = ECHO_ROW_HEADER.unpack_from(rows[-1])
    assert (kind, version, len(rows[-1])) == (4, 1, ECHO_ROW_HEADER.size + width)
    assert T0 < when <= bench.now
    assert half == pytest.approx(6000, abs=20)
    level = floor + step * np.frombuffer(rows[-1], np.uint8, offset=ECHO_ROW_HEADER.size)
    assert -5 < np.median(level) < 10


def test_time_without_listening_is_not_counted(bench: Bench) -> None:
    bench.begin()
    bench.send(24)
    listened = bench.state["last_hour"]["listened_s"]
    assert listened == 20  # the first seconds are needed to measure the noise
    bench.service.set_status("paused")
    bench.now += 600
    assert bench.state["last_hour"]["listened_s"] == listened
    assert not bench.state["ready"]
    bench.service.set_status("live")
    bench.begin()
    bench.send(14)
    assert bench.state["last_hour"]["listened_s"] == 30
    bench.now += 3700
    assert bench.state["last_hour"] == {"probable": 0, "others": 0, "listened_s": 0}


def test_lost_samples_are_a_gap(bench: Bench) -> None:
    bench.begin()
    bench.send(10)
    bench.index += int(100 * LISTEN_RATE)  # the computer was busy for 100 s
    bench.now += 100
    bench.send(6)
    assert bench.state["last_hour"]["listened_s"] <= 20
    assert not bench.state["echoes"]


def test_what_one_transmitter_brought_is_never_shown_under_another(bench: Bench) -> None:
    """Whether the radio is tuned to it in a moment, or can't be."""
    other = next(t for t in load_transmitters().values() if t.freq != GRAVES.freq)
    bench.begin()
    bench.send(12, (SHORT,))
    assert len(bench.state["echoes"]) == 1
    assert bench.service.rows()
    bench.service.aim(other)
    statuses: list[Listening] = ["live", "stopped"]
    for status in statuses:
        bench.service.set_status(status)
        state = bench.state
        assert state["transmitter"]["id"] == other.id
        assert state["echoes"] == []
        assert state["last_hour"] == {"probable": 0, "others": 0, "listened_s": 0}
        assert not state["ready"] and state["noise_db"] is None
        assert state["usual_shift_hz"] is None
        assert bench.service.rows() == b""
    bench.begin()  # and back
    bench.send(2)
    assert len(bench.state["echoes"]) == 1


def test_an_overload_is_only_of_the_transmitter_it_was_heard_with(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = next(t for t in load_transmitters().values() if t.freq != GRAVES.freq)
    bench.begin()
    with monkeypatch.context() as m:
        m.setattr(echoes, "OVERLOAD", -1.0)  # anything is too much
        bench.send(3)
    assert bench.state["overloaded"]
    bench.begin(other)
    bench.send(1, target=other)
    assert bench.state["transmitter"]["id"] == other.id
    assert not bench.state["overloaded"]


def test_simulated_and_real_echoes_never_mix(bench: Bench) -> None:
    bench.begin(source="simulated")
    bench.send(12, (SHORT,))
    assert len(bench.state["echoes"]) == 1  # without those of the invented past
    bench.begin(source="rtlsdr")
    bench.send(6)
    state = bench.state
    assert (state["source"], state["echoes"]) == ("rtlsdr", [])
    assert state["last_hour"]["probable"] == 0
    real = bench.service.history("rtlsdr", None, 35)
    assert sum(p[2] + p[3] for p in real["pieces"]) == 0
    simulated = bench.service.history("simulated", None, 35)
    assert len(simulated["pieces"]) > 2000
    assert not list(history_path().parent.glob("*simul*"))


def test_what_was_heard_stays_after_stopping(bench: Bench) -> None:
    bench.begin()
    bench.send(6.3, (SHORT,))  # stopped in the middle of the echo
    bench.service.set_status("stopped")
    state = bench.state
    assert (state["status"], len(state["echoes"])) == ("stopped", 1)
    assert state["noise_db"] is None


# -- history ---------------------------------------------------------------------------------------
def test_after_a_restart_the_list_and_the_last_hour_go_on(bench: Bench) -> None:
    bench.begin()
    bench.send(24, (SHORT,))
    bench.service.close()  # as when `radio ui` ends
    bench.service.close()  # (it does so twice)
    assert bench.service.state()["history_problem"] is None
    later = Bench()
    try:
        assert later.state["echoes"] == []  # nobody listens yet
        later.now = bench.now + 600
        later.begin()
        later.send(14)
        state = later.state
        (echo,) = state["echoes"]
        assert (echo["type"], echo["time"]) == ("short", pytest.approx(T0 + 6, abs=0.1))
        assert state["last_hour"] == {"probable": 1, "others": 0, "listened_s": 30}
        assert not echo["detailed"]
        assert later.service.details(echo["id"]) is None  # its picture isn't stored
        history = later.service.history("rtlsdr", None, 1)
        assert sum(p[1] for p in history["pieces"]) == pytest.approx(31, abs=3)
        assert [c["transmitter"] for c in history["channels"]] == ["GRAVES"]
    finally:
        later.service.close()


def test_a_sleeping_computer_did_not_listen(bench: Bench) -> None:
    bench.begin()
    bench.send(24)
    bench.now += 3 * 3600  # and the samples go on as if nothing had happened
    bench.send(24, (SHORT,))
    history = bench.service.history("rtlsdr", GRAVES.freq, 1)
    assert sum(p[1] for p in history["pieces"]) == pytest.approx(42, abs=4)
    assert bench.state["echoes"][0]["time"] == pytest.approx(bench.now - 18, abs=0.2)


def test_listening_is_recorded_although_the_file_was_locked_at_first(bench: Bench) -> None:
    bench.begin()
    bench.send(1)
    lock = sqlite3.connect(history_path(), isolation_level=None)
    lock.execute("BEGIN IMMEDIATE")
    bench.send(5)  # the noise becomes known, and that can't be written
    assert "locked" in bench.state["history_problem"]
    lock.execute("ROLLBACK")
    lock.close()
    bench.send(24)
    assert bench.state["history_problem"] is None
    bench.service.set_status("stopped")
    bench.settle()
    history = bench.service.history("rtlsdr", GRAVES.freq, 1)
    assert sum(p[1] for p in history["pieces"]) == pytest.approx(26, abs=3)


def test_the_last_hour_counts_more_than_what_is_listed(bench: Bench) -> None:
    store = History(history_path())
    one = Echo(0, 0.4, 20, shift_hz=0)
    verdict = Judge(GRAVES.freq).judge(one)
    store.add_many(GRAVES.freq, [Entry.of(one, verdict, T0 - 3000 + 10 * k) for k in range(300)])
    store.close()
    bench.begin()
    bench.send(1)
    assert len(bench.state["echoes"]) == 150
    assert bench.state["last_hour"]["probable"] == 300


def test_what_simulated_echoes_taught_does_not_count_for_real_ones(bench: Bench) -> None:
    trails = tuple(SimulatedEcho("short", 5.0 + 2 * k, 0.4, 24.0, 5.0) for k in range(9))
    bench.begin(source="simulated")
    bench.send(25, trails)
    assert bench.state["usual_shift_hz"] == pytest.approx(5, abs=5)
    bench.begin(source="rtlsdr")  # a dongle that is 2 ppm off
    off = SimulatedEcho("short", 6.0, 0.4, 24.0, 290.0)
    bench.send(10, (off,))
    assert [e["type"] for e in bench.state["echoes"]] == ["short"]
    # The same after another correction.
    bench.send(25, trails)
    bench.service.recalibrate()
    bench.send(10, (off,))
    assert bench.state["echoes"][-1]["type"] == "short"


def test_transmitters_are_kept_apart(bench: Bench) -> None:
    bench.begin()
    bench.send(12, (SHORT,))
    other = GRAVES.model_copy(update={"id": "other", "name": "Other", "freq": GRAVES.freq + 500})
    bench.service.aim(other)
    bench.send(8)
    # (The radio is still where it was, 500 Hz beside, so it doesn't receive the other one.)
    assert bench.state["echoes"] == []
    assert len(bench.service._heard) == 1  # nothing was added to those of the first
    assert bench.service.history("rtlsdr", other.freq, 1)["freq"] is None
    bench.service.aim(GRAVES)
    assert len(bench.state["echoes"]) == 1


def test_a_history_that_cannot_be_written_is_reported(tmp_path: Path) -> None:
    file = tmp_path / "broken.sqlite3"
    file.write_bytes(b"this is not a database, but it must not be overwritten" * 20)
    before = file.read_bytes()
    bench = Bench(file)
    try:
        bench.begin()
        bench.send(12, (SHORT,))
        state = bench.state
        assert len(state["echoes"]) == 1  # it listens all the same
        assert "aren't being saved" in state["history_problem"]
        assert file.read_bytes() == before
    finally:
        bench.service.close()


def test_history_and_csv_from_a_browser(port: int) -> None:
    assert fetch(port, "history")["pieces"] == []
    assert not history_path().exists()  # looking creates nothing
    with ws(port) as conn:
        assert request(conn, cmd="location", location=GREENWICH.model_dump())["ok"]
        assert request(conn, cmd="echoes", on=True, transmitter="graves")["ok"]
        while not until(conn, "echoes")["echoes"]:
            pass
    history = fetch(port, "history?source=simulated&days=40")
    assert history["freq"] == GRAVES.freq
    assert len(history["pieces"]) > 3000
    for what in ("echoes", "hours"):
        url = f"/api/echoes/export/{what}.csv?source=simulated&freq={GRAVES.freq}"
        status, headers, text = get(port, url)
        assert status == 200
        assert f"simulated-meteors-{what}-143.050MHz.csv" in headers["content-disposition"]
        assert text.count("\n") > 900
        for private in ("51.4779", "GRAVES", "latitude", "distance", "satellite"):
            assert private not in text
    assert get(port, f"/api/echoes/export/echoes.csv?freq={GRAVES.freq}")[2] == ""
    assert not history_path().exists()


# -- satellites ------------------------------------------------------------------------------------
def _pass_over(orbit: Orbit, *places: Observer) -> dt.datetime:
    """When all of ``places`` see the satellite well."""
    ends = [Predictor(orbit, p) for p in places]
    when = dt.datetime(2026, 12, 24, tzinfo=dt.UTC)
    for _ in range(3000):
        if all(e.position(when).elevation > 15 for e in ends):
            return when
        when += dt.timedelta(seconds=30)
    raise AssertionError("never seen")


def test_a_known_satellite_explains_its_echo() -> None:
    orbit = Orbit.parse(CSV, 25544)
    here, there = Observer(51.4779, 0.0, 46), Observer(*GRAVES.position)  # type: ignore[misc]
    ends = [Predictor(orbit, here), Predictor(orbit, there)]
    middle = _pass_over(orbit, here, there)
    path = []
    for i in range(-10, 11):
        when = middle + dt.timedelta(seconds=i / 2)
        shift = sum(e.position(when).doppler_hz(GRAVES.freq) for e in ends)
        path.append((when.timestamp(), shift + 200))  # the receiver is off a little
    orbits = {"ISS": orbit}
    assert satellite_behind(orbits, here, there, GRAVES.freq, path) == "ISS"
    backwards = [(t, -shift) for t, shift in path]
    assert satellite_behind(orbits, here, there, GRAVES.freq, backwards) is None
    steady = [(t, 100.0) for t, _ in path]
    assert satellite_behind(orbits, here, there, GRAVES.freq, steady) is None
    later = [(t + 3000, shift) for t, shift in path]  # it is somewhere else by now
    assert satellite_behind(orbits, here, there, GRAVES.freq, later) is None
    assert satellite_behind({}, here, there, GRAVES.freq, path) is None


# -- sharing the radio -----------------------------------------------------------------------------
FM = SourceConfig(kind="simulated", center_freq=100.35e6, sample_rate=2.048e6)
STATION = ReceiverSettings(freq=100.1e6, mode="wbfm")
BEFORE = (True, 100.35e6, 2.048e6, 100.1e6)
LISTENING = (True, listening_center(GRAVES.freq), LISTEN_RATE, GRAVES.freq - 1000)


class Radio:
    """An engine that can listen for echoes."""

    def __init__(self, folder: Path) -> None:
        self.out = EchoRecorder()
        self.echoes = EchoService(self.out)
        library = RecordingLibrary(folder / "recordings", min_free_bytes=0)
        self.engine = Engine(self.out, build_source, FM, STATION, library, echoes=self.echoes)
        self.engine.launch()
        self.engine.start(FM).result(5)

    @property
    def tuned(self) -> tuple[bool, float, float, float]:
        s = self.out.states[-1]
        source = s["source"]
        return s["running"], source["center_freq"], source["sample_rate"], s["receiver"]["freq"]

    def status(self, status: str) -> None:
        wait_for(lambda: self.out.status == status)


@pytest.fixture
def radio(tmp_path: Path) -> Iterator[Radio]:
    r = Radio(tmp_path)
    yield r
    r.engine.close()


def test_listening_takes_the_radio_and_gives_it_back(radio: Radio) -> None:
    radio.engine.start_echoes(GRAVES).result(5)
    assert radio.tuned == LISTENING
    assert radio.out.states[-1]["source"]["gain"] == ECHO_GAIN_DB
    radio.status("live")
    wait_for(lambda: len(radio.out.echo_rows) > 3)
    radio.engine.start_echoes(GRAVES).result(5)  # nothing new
    radio.engine.stop_echoes().result(5)
    assert radio.tuned == BEFORE
    radio.status("stopped")


def test_another_transmitter_keeps_the_way_back(radio: Radio) -> None:
    radio.engine.start_echoes(GRAVES).result(5)
    # As if the user had set another gain meanwhile, which needs a dongle.
    config = radio.engine._config.model_copy(update={"gain": 25.4})
    radio.engine._submit(lambda: setattr(radio.engine, "_config", config)).result(5)
    own = Transmitter(id="own", name="76.500 MHz", freq=76.5e6, kind="fm")
    radio.engine.start_echoes(own).result(5)
    assert radio.tuned[1] == listening_center(own.freq)
    assert radio.out.states[-1]["source"]["gain"] == 25.4
    assert radio.out.states[-1]["receiver"]["mode"] == "wbfm"
    radio.engine.stop_echoes().result(5)
    assert radio.tuned == BEFORE


def test_tuning_ends_listening(radio: Radio) -> None:
    for tune in (
        lambda: radio.engine.set_center(100e6),
        lambda: radio.engine.start(FM, STATION),
        lambda: radio.engine.stop(),
    ):
        radio.engine.start_echoes(GRAVES).result(5)
        radio.status("live")
        tune().result(5)
        radio.status("stopped")
        radio.engine.stop_echoes().result(5)  # nothing to go back to


def test_a_recording_is_never_interrupted(radio: Radio) -> None:
    radio.engine.start_recording(iq=True, audio=False).result(5)
    with pytest.raises(EngineError, match="A recording is running"):
        radio.engine.start_echoes(GRAVES).result(5)
    assert radio.tuned == BEFORE
    radio.engine.stop_recording().result(5)
    radio.engine.start_echoes(GRAVES).result(5)
    radio.engine.start_recording(iq=True, audio=False).result(5)
    with pytest.raises(EngineError, match="locked"):
        radio.engine.stop_echoes().result(5)
    radio.engine.stop_recording().result(5)


def test_a_pass_pauses_listening(radio: Radio) -> None:
    radio.engine.start_echoes(GRAVES).result(5)
    radio.status("live")
    radio.engine.begin_pass(PassTarget(145.8e6)).result(5)
    radio.status("paused")
    with pytest.raises(EngineError, match="pass is being recorded"):
        radio.engine.start_echoes(GRAVES).result(5)
    radio.engine.end_pass().result(5)
    assert radio.tuned == LISTENING
    radio.status("live")
    radio.engine.stop_echoes().result(5)
    assert radio.tuned == BEFORE


# -- the API ---------------------------------------------------------------------------------------
def fetch(port: int, path: str) -> Any:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/echoes/{path}", timeout=5) as r:
        assert r.headers["cache-control"] == "no-store"
        return json.load(r)


def test_listening_from_a_browser(port: int) -> None:
    with ws(port) as conn:
        assert until(conn, "echoes")["status"] == "stopped"
        assert request(conn, cmd="echoes", on=True, transmitter="graves")["ok"]
        while until(conn, "echoes")["status"] != "live":
            pass
        assert request(conn, cmd="echoes", on=False)["ok"]
        assert request(conn, cmd="echoes", on=True, freq=76.5e6, kind="fm")["ok"]
        for bad in ({}, {"transmitter": "nowhere"}, {"transmitter": "graves", "freq": 50e6}):
            assert not request(conn, cmd="echoes", on=True, **bad)["ok"]


def test_showers_for_a_place_and_without_one(port: int) -> None:
    calendar = fetch(port, "showers")
    assert not calendar["located"]
    assert calendar["rhythm"] is None
    assert all(s["sky"] is None and s["begin"] < s["peak"] < s["end"] for s in calendar["showers"])
    assert "(IMO)" in calendar["credits"][0]["text"]
    assert "(IAU)" in calendar["credits"][1]["text"]
    with ws(port) as conn:
        assert request(conn, cmd="location", location=GREENWICH.model_dump())["ok"]
        calendar = fetch(port, "showers")
        assert request(conn, cmd="location", location=None)["ok"]
    assert calendar["located"]
    assert len(calendar["rhythm"]) == 48
    by_code = {s["code"]: s for s in calendar["showers"]}
    assert by_code["ACE"]["sky"]["highest"] < 0
    assert by_code["ACE"]["sky"]["best"] is None
    geminids = by_code["GEM"]["sky"]
    assert geminids["highest"] > 65
    assert len(geminids["path"]) == 145
    assert geminids["best"][0] < geminids["best"][1]


def test_a_mistake_in_the_users_list_does_not_matter_for_the_others(port: int) -> None:
    path = user_transmitters_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[mine]\nfreq = nonsense\n")
    with ws(port) as conn:
        assert request(conn, cmd="echoes", on=True, transmitter="graves")["ok"]
        reply = request(conn, cmd="echoes", on=True, transmitter="mine")
        assert "meteors.toml" in reply["error"]["message"]
        assert request(conn, cmd="echoes", on=False)["ok"]


def test_transmitters_are_ranked_only_with_a_location(port: int) -> None:
    listed = fetch(port, "transmitters")
    assert listed["problem"] is None
    assert {"graves", "brams", "gb3mba"} <= {t["id"] for t in listed["transmitters"]}
    assert all(t["prospect"] is None and t["source"] for t in listed["transmitters"])
    with ws(port) as conn:
        place = GREENWICH.model_dump()
        assert request(conn, cmd="location", location=place)["ok"]
        listed = fetch(port, "transmitters")
        scores = [t["prospect"]["score"] for t in listed["transmitters"]]
        assert scores == sorted(scores, reverse=True)
        best = listed["transmitters"][0]["prospect"]
        assert best["area"]["outline"] and best["sentence"]


def test_a_mistake_in_the_own_file_is_explained(port: int) -> None:
    from radiokit.meteors.transmitters import user_transmitters_path

    path = user_transmitters_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[mine]\nfreq = 'many'\n")
    listed = fetch(port, "transmitters")
    assert "meteors.toml" in listed["problem"]
    assert listed["transmitters"]


# -- clips -----------------------------------------------------------------------------------------
@pytest.fixture
def clips(tmp_path: Path) -> Iterator[tuple[Bench, Path]]:
    folder = tmp_path / "echoes"
    b = Bench(clips=folder)
    yield b, folder
    b.service.close()


def test_the_latest_echoes_can_be_heard_and_nothing_is_saved(clips: tuple[Bench, Path]) -> None:
    bench, folder = clips
    bench.begin()
    bench.send(12, (SimulatedEcho("short", 6.0, 0.5, 30.0, 12.0),))
    (echo,) = bench.state["echoes"]
    assert echo["clip"]
    name, wav = bench.service.clip(echo["id"])  # type: ignore[misc]
    assert re.fullmatch(r"2027-01-15T08-00-0[56]\.\d\dZ_143\.050MHz\.wav", name)
    with wave.open(io.BytesIO(wav)) as w:
        assert w.getnframes() / w.getframerate() == pytest.approx(2.5, abs=0.4)
        sound = np.frombuffer(w.readframes(w.getnframes()), "<i2")
    # In the noise, only the echo is a tone, of 1012 Hz.
    middle = sound[w.getframerate() : round(1.4 * w.getframerate())]
    before = sound[: middle.size]
    tone, noise = (np.abs(np.fft.rfft(x * np.hanning(x.size))) for x in (middle, before))
    assert np.argmax(tone) * w.getframerate() / middle.size == pytest.approx(1012, abs=6)
    assert np.max(tone) > 3 * np.max(noise)
    assert bench.service.clip(99) is None
    assert not folder.exists()  # off unless the user wants it
    assert not bench.state["clips"]["on"]


def test_clips_of_probable_meteors_are_saved_up_to_the_limit(clips: tuple[Bench, Path]) -> None:
    bench, folder = clips
    bench.service.set_clips(ClipSettings(on=True, limit_mb=10))
    bench.begin()
    plane = SimulatedEcho("aircraft", 14.0, 12.0, 18.0, shift_hz=60, sweep_hz=320)
    bench.send(30, (SHORT, plane))
    state = bench.state
    assert [e["probable"] for e in state["echoes"]] == [True, False]
    (first,) = folder.iterdir()
    assert first.suffix == ".wav"
    assert state["clips"]["count"] == 1
    assert state["clips"]["problem"] is None
    # Now it is as good as full.
    (folder / "2020-01-01T00-00-00.00Z_143.050MHz.wav").write_bytes(b"x" * 9_800_000)
    bench.service.set_clips(ClipSettings(on=True, limit_mb=10))
    bench.send(12, (SHORT,))
    state = bench.state
    assert len(state["echoes"]) == 3
    assert "limit of 10 MB" in state["clips"]["problem"]
    assert "Nothing is deleted" in state["clips"]["problem"]
    assert len(list(folder.iterdir())) == 2
    bench.service.set_clips(ClipSettings(on=True, limit_mb=20))
    assert bench.state["clips"]["problem"] is None


def test_a_saved_clip_is_found_whatever_the_time_is_rounded_to(tmp_path: Path) -> None:
    clips = EchoClips(tmp_path)
    clips.configure(ClipSettings(on=True))
    echo = Echo(0, 0.4, 20, shift_hz=0)
    for k in range(200):
        entry = Entry.of(echo, Judge(GRAVES.freq).judge(echo), T0 + k + k / 2000)
        clips.keep(k, "rtlsdr", entry.time, GRAVES.freq, b"x", True)
    clips.forget()
    again = EchoClips(tmp_path)
    for k in range(200):
        time = Entry.of(echo, Judge(GRAVES.freq).judge(echo), T0 + k + k / 2000).time
        assert again.has(k, "rtlsdr", time, GRAVES.freq)


def test_the_choice_and_saved_clips_survive_a_restart(tmp_path: Path) -> None:
    folder, history = tmp_path / "echoes", tmp_path / "h.sqlite3"
    first = Bench(history, folder)
    first.service.set_clips(ClipSettings(on=True, limit_mb=50))
    first.begin()
    first.send(12, (SHORT,))
    first.service.close()
    again = Bench(history, folder)
    again.now = first.now
    again.begin()
    again.send(4)
    state = again.state
    assert (state["clips"]["on"], state["clips"]["limit_mb"]) == (True, 50)
    (echo,) = state["echoes"]
    assert (echo["detailed"], echo["clip"]) == (False, True)
    assert again.service.clip(echo["id"])[1][:4] == b"RIFF"  # type: ignore[index]
    for path in folder.iterdir():
        path.unlink()
    assert again.service.clip(echo["id"]) is None  # deleted by the user meanwhile
    again.service.close()


def test_simulated_clips_are_kept_apart(clips: tuple[Bench, Path]) -> None:
    bench, folder = clips
    bench.service.set_clips(ClipSettings(on=True))
    bench.begin(source="simulated")
    bench.send(12, (SHORT,))
    assert bench.state["clips"]["count"] == 1
    assert [p.name for p in folder.iterdir()] == ["simulated"]


def test_choosing_clips_from_a_browser(port: int) -> None:
    with ws(port) as conn:
        # (Not with request(): what is new can come before the reply, and that would skip it.)
        settings = {"on": True, "limit_mb": 100}
        conn.send(json.dumps({"id": 8, "cmd": "clips", "settings": settings}))
        shown = replied = False
        while not (shown and replied):
            message = conn.recv(timeout=5)
            state = json.loads(message) if isinstance(message, str) else {}
            shown = shown or (state.get("type") == "echoes" and state["clips"]["on"])
            replied = replied or (state.get("type") == "reply" and state["ok"])
        assert request(conn, cmd="clips", settings={"on": False, "limit_mb": 100})["ok"]
        assert not request(conn, cmd="clips", settings={"on": True, "limit_mb": 1})["ok"]
    assert get(port, "/api/echoes/12345/clip.wav")[0] == 404
