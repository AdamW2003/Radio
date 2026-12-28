"""Orbit data, paths, passes, Doppler correction and automatic recording (no network)."""

from __future__ import annotations

import datetime as dt
import gzip
import http.server
import json
import stat
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")
pytest.importorskip("skyfield", reason="needs the 'ui' extra")

from radiokit.config.satellites import load_satellites
from radiokit.server.config import Location, SourceConfig, SstvSettings
from radiokit.server.engine import PASS_RATE, Engine, EngineError, PassTarget
from radiokit.server.gallery import Gallery
from radiokit.server.orbit import (
    FetchRefusedError,
    Observer,
    Orbit,
    OrbitCache,
    OrbitStore,
    Pass,
    Predictor,
    fetch,
    orbit_url,
)
from radiokit.server.passes import PassService
from radiokit.server.receiver import ReceiverSettings
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.sstv import SstvService
from radiokit.sources import SyntheticSource, Tone
from radiokit.sources.base import SampleSource
from radiokit.sources.file import read_recording_info
from test_server_engine import wait_for
from test_server_sstv import SstvRecorder
from test_server_web import port, request, static, until, ws

__all__ = ["port", "static"]  # fixtures

#: As sent by CelesTrak on 2026-12-24.
HEAD = (
    "OBJECT_NAME,OBJECT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,RA_OF_ASC_NODE,"
    "ARG_OF_PERICENTER,MEAN_ANOMALY,EPHEMERIS_TYPE,CLASSIFICATION_TYPE,NORAD_CAT_ID,"
    "ELEMENT_SET_NO,REV_AT_EPOCH,BSTAR,MEAN_MOTION_DOT,MEAN_MOTION_DDOT\r\n"
)
CSV = HEAD + (
    "ISS (ZARYA),1998-067A,2026-12-23T15:20:44.780352,15.49966089,.0006743,51.6328,82.4039,"
    "159.3593,200.7669,0,U,25544,999,60112,.84233E-4,.4349E-4,0\r\n"
)
METEOR_3 = HEAD + (
    "METEOR-M2 3,2023-091A,2026-12-24T18:56:50.678016,14.24059011,.000358,98.5839,"
    "49.6075,352.4995,7.6130,0,U,57166,999,18164,.19342E-4,.1E-7,0\r\n"
)
METEOR_4 = HEAD + (
    "METEOR-M2 4,2024-039A,2026-12-23T04:35:17.387808,14.22446726,.00069363,"
    "98.7301,314.3654,352.2989,7.8081,0,U,59051,999,14613,.5305294E-5,-.32E-6,0\r\n"
)
#: By catalog number.
ANSWERS = {25544: CSV, 57166: METEOR_3, 59051: METEOR_4}
SATELLITES = load_satellites()
GREENWICH = Location(latitude=51.4779, longitude=0.0, altitude_m=46)
OBSERVER = Observer(51.4779, 0.0, 46)
START = dt.datetime(2026, 12, 24, 1, 30, tzinfo=dt.UTC)
HOUR = dt.timedelta(hours=1)
SECOND = dt.timedelta(seconds=1)


class Clock:
    def __init__(self, now: dt.datetime = START) -> None:
        self.now = now

    def __call__(self) -> dt.datetime:
        return self.now


class Server:
    """Stands in for CelesTrak. ``answer`` is for the space station, ``others`` for the rest."""

    def __init__(self) -> None:
        self.asked: list[int] = []  # catalog numbers
        self.answer: str | Exception = CSV
        self.others: dict[int, str | Exception] = {}

    @property
    def requests(self) -> int:
        return len(self.asked)

    def __call__(self, url: str) -> str:
        number = int(url.split("CATNR=")[1].split("&")[0])
        assert url == orbit_url(number)
        self.asked.append(number)
        answer = self.answer if number == 25544 else self.others.get(number, ANSWERS[number])
        if isinstance(answer, Exception):
            raise answer
        return answer


def iss_cache(folder: Path, server: Server, clock: Clock | None = None) -> OrbitCache:
    return OrbitCache(SATELLITES["iss"], folder, server, clock or Clock())


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def server() -> Server:
    return Server()


# -- the cache and CelesTrak's rules -------------------------------------------------------------
def test_data_is_kept_and_not_downloaded_again_too_soon(
    tmp_path: Path, clock: Clock, server: Server
) -> None:
    cache = iss_cache(tmp_path, server, clock)
    assert cache.orbit is None
    assert cache.due()
    assert cache.update()
    assert not cache.update()
    clock.now += 1.9 * HOUR
    assert not cache.update()
    # A restart doesn't reset the clock, and works without a connection.
    cache = iss_cache(tmp_path, server, clock)
    assert cache.orbit is not None
    assert not cache.update()
    assert server.requests == 1
    clock.now += 0.2 * HOUR
    assert not cache.due()  # allowed, but there is no need
    assert cache.update()
    clock.now += 13 * HOUR
    assert cache.due()


@pytest.mark.parametrize(
    "answer", [FetchRefusedError("HTTP 403"), "No GP data found", "<html>", "NORAD_CAT_ID\n1\n"]
)
def test_after_a_refusal_nothing_is_requested_unasked(
    tmp_path: Path, clock: Clock, server: Server, answer: str | Exception
) -> None:
    cache = iss_cache(tmp_path, server, clock)
    cache.update()
    server.answer = answer
    clock.now += 13 * HOUR
    assert not cache.update()
    assert "did not send orbit data" in (cache.problem or "")
    assert cache.orbit is not None  # the old data stays in use
    for restarted in (cache, iss_cache(tmp_path, server, clock)):
        clock.now += 48 * HOUR
        assert not restarted.due()
    server.answer = CSV
    assert cache.update()  # asked for by the user
    assert cache.problem is None


def test_without_a_connection_it_tries_again_later(
    tmp_path: Path, clock: Clock, server: Server
) -> None:
    server.answer = OSError("no route")
    cache = iss_cache(tmp_path, server, clock)
    assert not cache.update()
    assert "could not be reached" in (cache.problem or "")
    assert not cache.due()
    clock.now += 0.6 * HOUR
    assert cache.due()


def test_a_folder_that_cannot_be_written_stops_downloads(tmp_path: Path, server: Server) -> None:
    """Attempts that can't be remembered could add up to too many."""
    (tmp_path / "file").write_text("")
    cache = iss_cache(tmp_path / "file", server)
    assert not cache.update()
    assert server.requests == 0


def test_a_damaged_cache_is_ignored(tmp_path: Path, server: Server) -> None:
    for text in ("{", "[]", '{"text": 5}', '{"text": "x", "fetched": "yesterday"}'):
        (tmp_path / "iss-orbit.json").write_text(text)
        assert iss_cache(tmp_path, server).orbit is None


def test_the_request_tells_nothing_about_the_user() -> None:
    seen: list[tuple[str, dict[str, str]]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append((self.path, dict(self.headers)))
            if self.path == "/no":
                self.send_error(403)
                return
            data = gzip.compress(CSV.encode())
            self.send_response(200)
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: Any) -> None:
            pass

    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as httpd:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{httpd.server_port}"
        assert fetch(base + "/gp") == CSV
        with pytest.raises(FetchRefusedError, match="403"):
            fetch(base + "/no")
        httpd.shutdown()
    names = {k.lower() for k in seen[0][1]}
    assert names <= {"host", "user-agent", "accept-encoding", "connection"}
    assert orbit_url(25544).endswith("gp.php?CATNR=25544&FORMAT=csv")


# -- prediction ----------------------------------------------------------------------------------
def test_passes() -> None:
    predictor = Predictor(Orbit.parse(CSV, 25544), OBSERVER)
    passes = predictor.passes(START, 2)
    assert len(passes) >= 10
    for p in passes:
        assert p.rise < p.culmination < p.set
        assert p.set - p.rise < dt.timedelta(minutes=12)
        for when, height in ((p.rise, 0.0), (p.culmination, p.max_elevation), (p.set, 0.0)):
            assert predictor.position(when).elevation == pytest.approx(height, abs=0.1)
        for other in (-30, 30):
            near = predictor.position(p.culmination + other * SECOND)
            assert near.elevation < p.max_elevation
        # The shift falls from positive to negative and is zero near the highest point.
        assert 0 < p.doppler_hz(145.8e6) < 3500
        assert predictor.position(p.set).doppler_hz(145.8e6) < 0
        assert abs(predictor.position(p.culmination).doppler_hz(145.8e6)) < 150


def test_speed_is_the_change_of_distance() -> None:
    predictor = Predictor(Orbit.parse(CSV, 25544), OBSERVER)
    when = predictor.passes(START, 1)[0].rise
    a, b = (predictor.position(when + s * SECOND).range_km for s in (-0.5, 0.5))
    # (km are rounded nowhere, so a one-second difference is precise)
    assert predictor.position(when).range_rate == pytest.approx((b - a) * 1000, abs=1)


def test_a_pass_under_way_is_included() -> None:
    predictor = Predictor(Orbit.parse(CSV, 25544), OBSERVER)
    first = predictor.passes(START, 1)[0]
    now = predictor.passes(first.culmination, 1)[0]
    assert abs(now.rise - first.rise) < SECOND
    assert predictor.passes(first.set + SECOND, 1)[0].rise > first.set


# -- the service ---------------------------------------------------------------------------------
class PassRecorder(SstvRecorder):
    def __init__(self) -> None:
        super().__init__()
        self.passes: list[dict[str, Any]] = []
        self.satellites: list[dict[str, Any]] = []

    def on_passes(self, state: dict[str, Any]) -> None:
        json.dumps(state)
        self.passes.append(state)

    def on_satellites(self, state: dict[str, Any]) -> None:
        json.dumps(state, allow_nan=False)
        self.satellites.append(state)


def simulated(config: SourceConfig) -> SampleSource:
    return SyntheticSource(
        config.sample_rate, config.center_freq, [Tone(145.8e6)], noise_dbfs=-60, realtime=True
    )


class Setup:
    """A pass service whose clock and ticks are under the test's control."""

    def __init__(self, folder: Path, clock: Clock, server: Server) -> None:
        self.out = PassRecorder()
        self.clock = clock
        self.folder = folder
        self.library = RecordingLibrary(folder / "recordings", min_free_bytes=0)
        self.sstv = SstvService(self.out, self.library, Gallery(folder / "sstv"))
        self.config = SourceConfig(kind="simulated", center_freq=100e6, sample_rate=2.048e6)
        self.receiver = ReceiverSettings(freq=100.2e6, mode="wbfm")
        self.source: Callable[[SourceConfig], SampleSource] = simulated
        self.engine = Engine(
            self.out, lambda c: self.source(c), self.config, self.receiver, self.library, self.sstv
        )
        self.orbits = OrbitStore(SATELLITES, folder / "cache", server, clock)
        self.file = folder / "config" / "station.json"
        self.service = self.new_service()
        self.engine.launch()

    def new_service(self) -> PassService:
        return PassService(self.out, self.engine, self.sstv, self.orbits, self.file, self.clock)

    @property
    def state(self) -> dict[str, Any]:
        return self.out.passes[-1]

    @property
    def sky(self) -> dict[str, Any]:
        return self.out.satellites[-1]

    def at(self, when: dt.datetime) -> None:
        self.clock.now = when
        self.service._tick()

    def locate(self) -> list[Pass]:
        self.service.set_location(GREENWICH)
        wait_for(lambda: all(self.orbits[k].orbit for k in SATELLITES))
        wait_for(lambda: not self.service._downloads()["updating"])
        self.service._tick()
        return list(self.service._skies["iss"].passes)

    def recordings(self) -> list[dict[str, Any]]:
        return self.library.list()


@pytest.fixture
def setup(tmp_path: Path, clock: Clock, server: Server) -> Iterator[Setup]:
    s = Setup(tmp_path, clock, server)
    yield s
    s.service.close()
    s.engine.close()


def test_nothing_is_downloaded_without_a_location(setup: Setup, server: Server) -> None:
    setup.service._tick()
    time.sleep(0.05)
    assert server.requests == 0
    assert setup.state["passes"] == []


def test_location_is_stored_here_and_only_here(setup: Setup) -> None:
    passes = setup.locate()
    assert len(setup.state["passes"]) == 12 <= len(passes)
    assert setup.state["location"]["latitude"] == 51.4779
    assert stat.S_IMODE(setup.file.stat().st_mode) == 0o600
    assert setup.new_service().settings.location == GREENWICH
    assert "51.4" not in (setup.folder / "cache" / "iss-orbit.json").read_text()
    setup.service.set_location(None)
    assert setup.state["passes"] == []
    assert "51.4" not in setup.file.read_text()


def test_damaged_settings_are_ignored(setup: Setup) -> None:
    setup.file.parent.mkdir(parents=True)
    for text in ("", "{", '{"location": {"latitude": 95, "longitude": 0}}'):
        setup.file.write_text(text)
        assert setup.new_service().settings.location is None


def test_updating_too_soon_is_refused(setup: Setup, server: Server) -> None:
    setup.locate()
    with pytest.raises(ValueError, match="two hours"):
        setup.service.update_orbit()
    assert server.requests == 3


def test_position_is_reported_during_a_pass(setup: Setup) -> None:
    first = setup.locate()[0]
    assert setup.state["position"] is None
    setup.at(first.culmination)
    assert setup.state["position"]["elevation"] == pytest.approx(first.max_elevation, abs=0.1)
    setup.at(first.set + 60 * SECOND)
    assert setup.state["position"] is None
    assert setup.state["passes"][0]["rise"] > first.set.isoformat()


def test_doppler_correction_is_for_the_dongle_only(setup: Setup) -> None:
    first = setup.locate()[0]
    setup.sstv.configure(SstvSettings(on=True))
    setup.engine.start(setup.config).result(5)
    setup.at(first.rise + 10 * SECOND)
    assert setup.out.sstv[-1]["shift_hz"] == 0  # the simulated station doesn't move
    config = setup.config.model_copy(update={"kind": "rtlsdr"})
    setup.engine.start(config).result(5)
    setup.at(first.rise + 11 * SECOND)
    assert setup.sstv._shift_hz == pytest.approx(first.doppler_hz(145.8e6), abs=40)
    setup.sstv.configure(SstvSettings(on=True, freq=144.5e6))  # not the space station
    setup.at(first.rise + 12 * SECOND)
    assert setup.sstv._shift_hz == 0


def test_a_pass_is_recorded_and_the_radio_put_back(setup: Setup) -> None:
    first = setup.locate()[0]
    setup.service.set_auto_record(True, 20)
    setup.engine.start(setup.config).result(5)
    setup.at(first.rise - 60 * SECOND)
    assert not setup.state["recording"]
    setup.at(first.rise - 10 * SECOND)
    assert setup.state["recording"]
    state = setup.out.states[-1]
    assert state["recording"] == {"iq": True, "audio": False}
    assert state["receiver"]["freq"] == 145.8e6
    time.sleep(0.3)
    setup.at(first.set + 10 * SECOND)
    assert setup.state["recording"]
    setup.at(first.set + 30 * SECOND)
    assert not setup.state["recording"]
    state = setup.out.states[-1]
    assert state["running"]
    assert state["recording"] is None
    assert state["source"]["center_freq"] == 100e6
    assert state["source"]["sample_rate"] == 2.048e6
    assert state["receiver"]["freq"] == 100.2e6
    wait_for(lambda: len(setup.recordings()) == 1)
    (entry,) = setup.recordings()
    info = read_recording_info(setup.library.files(entry["id"])["meta"])
    assert info.sample_rate == 1.024e6
    assert abs(info.center_freq - 145.8e6) > 50e3  # clear of the DC spike
    assert "51.4" not in setup.library.files(entry["id"])["meta"].read_text()


@pytest.mark.parametrize("begun", [False, True])
def test_a_pass_that_begins_too_late_is_not_recorded(
    setup: Setup, monkeypatch: pytest.MonkeyPatch, begun: bool
) -> None:
    """It is reported as failed, so nobody would end it."""
    first = setup.locate()[0]
    setup.service.set_auto_record(True, 0)
    setup.engine.start(setup.config, setup.receiver).result(5)
    monkeypatch.setattr("radiokit.server.passes._COMMAND_TIMEOUT_S", 0.2)
    busy, go_on = threading.Event(), threading.Event()

    def wait() -> None:
        busy.set()
        assert go_on.wait(10)

    def slow(config: SourceConfig) -> SampleSource:
        if config.sample_rate == PASS_RATE:
            wait()
        return simulated(config)

    begin = setup.engine.begin_pass

    def begin_and_open(target: PassTarget) -> Future[None]:
        done = begin(target)
        assert busy.wait(5)  # from here on, time counts
        return done

    if begun:  # the dongle takes its time
        setup.source = slow
        monkeypatch.setattr(setup.engine, "begin_pass", begin_and_open)
    else:  # something else does
        setup.engine._submit(wait)
        assert busy.wait(5)
    setup.at(first.culmination)
    assert busy.is_set()
    assert "not responding" in setup.state["notice"]
    go_on.set()
    setup.engine._submit(lambda: None).result(5)
    assert setup.engine.pass_status is None
    state = setup.out.states[-1]
    assert state["recording"] is None and state["running"]
    assert state["source"]["center_freq"] == 100e6


def test_an_idle_radio_uses_the_dongle_and_stops_again(setup: Setup) -> None:
    first = setup.locate()[0]
    setup.service.set_auto_record(True, 0)
    setup.at(first.culmination)  # switched on halfway through
    assert setup.out.states[-1]["source"]["kind"] == "rtlsdr"
    setup.at(first.set + 30 * SECOND)
    assert not setup.out.states[-1]["running"]
    assert setup.out.states[-1]["source"]["kind"] == "simulated"  # as it was


def test_low_passes_are_left_out(setup: Setup) -> None:
    low = next(p for p in setup.locate() if p.max_elevation < 19)
    setup.service.set_auto_record(True, 20)
    setup.at(low.culmination)
    assert not setup.state["recording"]


def test_the_users_recording_is_not_interrupted(setup: Setup) -> None:
    first = setup.locate()[0]
    setup.service.set_auto_record(True, 0)
    setup.engine.start(setup.config).result(5)
    setup.engine.start_recording(iq=False, audio=True).result(5)
    setup.at(first.culmination)
    assert "Another recording is running" in setup.state["notice"]
    assert setup.out.states[-1]["recording"] == {"iq": False, "audio": True}
    assert setup.out.states[-1]["source"]["center_freq"] == 100e6


def test_stopping_it_by_hand_is_respected(setup: Setup) -> None:
    first = setup.locate()[0]
    setup.service.set_auto_record(True, 0)
    setup.at(first.rise)
    setup.engine.stop_recording().result(5)
    setup.engine.start(setup.config, setup.receiver).result(5)
    setup.at(first.culmination)
    assert setup.out.states[-1]["recording"] is None
    setup.at(first.set + 30 * SECOND)
    assert setup.out.states[-1]["running"]
    assert setup.out.states[-1]["source"]["center_freq"] == 100e6


def test_switching_it_off_ends_the_recording(setup: Setup) -> None:
    first = setup.locate()[0]
    setup.service.set_auto_record(True, 0)
    setup.at(first.culmination)
    assert setup.state["recording"]
    setup.service.set_auto_record(False, 0)
    assert not setup.state["recording"]
    assert setup.out.states[-1]["recording"] is None


def test_a_missing_dongle_is_reported_once(setup: Setup) -> None:
    attempts = []

    def missing(config: SourceConfig) -> SampleSource:
        attempts.append(config)
        raise EngineError("no_device", "No dongle found.")

    first = setup.locate()[0]
    setup.service.set_auto_record(True, 0)
    setup.source = missing
    for s in range(3):
        setup.at(first.culmination + s * SECOND)
    assert len(attempts) == 1
    assert "not being recorded" in setup.state["notice"]


def test_commands(port: int) -> None:
    with ws(port) as conn:
        assert until(conn, "passes")["location"] is None
        assert "location first" in str(request(conn, cmd="auto_record", on=True, min_elevation=20))
        bad = {"latitude": 91, "longitude": 0}
        assert not request(conn, cmd="location", location=bad)["ok"]
        assert request(conn, cmd="location", location=None)["ok"]
