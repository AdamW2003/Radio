"""Weather balloons in the browser interface: finding them, the list, and the radio (no browser)."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Iterator
from functools import cache
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")

from fake_rtlsdr import FakeRtlSdr
from radiokit.adsb.cpr import distance_km
from radiokit.config.presets import load_presets
from radiokit.rs41 import Frame, Signal, read_frame
from radiokit.rs41 import encoder as enc
from radiokit.rs41.framing import Block, build_frame
from radiokit.server.aircraft import AircraftService
from radiokit.server.balloonplan import CLEAR_HZ, LOOK_S, USABLE_HZ, Hunt, best_center
from radiokit.server.balloons import BalloonService, receives_sondes
from radiokit.server.config import Location, SourceConfig, build_source, preset_summary
from radiokit.server.engine import Engine, EngineError, PassTarget
from radiokit.server.protocol import Track, parse_command
from radiokit.server.receiver import ReceiverSettings
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.scan import ScanService
from radiokit.server.scanplan import BANDS
from radiokit.server.ships import ShipService
from radiokit.server.workers import IqBlock
from radiokit.sinks import SigMFRecorder
from radiokit.sources import RtlSdrSource, SyntheticSource, Tone
from radiokit.sources.base import SampleSource
from radiokit.sources.synthetic import SimulatedSonde, default_scene
from test_rs41 import NOON, SERIAL, TABLE, frame, scene
from test_server_aircraft import AIRBAND, BEFORE, FM, GREENWICH, STATION, Clock
from test_server_engine import wait_for
from test_server_ships import ShipRecorder
from test_server_web import port, request, static, until, ws

__all__ = ["port", "static"]  # fixtures

RATE = 2.4e6


class BalloonRecorder(ShipRecorder):
    """Also remembers what is said about balloons, and when."""

    def __init__(self) -> None:
        super().__init__()
        self.balloons: list[dict[str, Any]] = []
        self.balloon_times: list[float] = []

    def on_balloons(self, state: dict[str, Any]) -> None:
        json.dumps(state)
        self.balloon_times.append(time.monotonic())
        self.balloons.append(state)


@pytest.fixture
def out() -> BalloonRecorder:
    return BalloonRecorder()


# -- where to listen -----------------------------------------------------------------------------
def listen(
    hunt: Hunt,
    seconds: int,
    read: dict[float, bool] | None = None,
    signals: list[float] | None = None,
) -> list[float]:
    """Let time pass with these transmitters: sondes, readable or not, and other signals.

    Returns where the radio was, second by second.
    """
    centers = []
    for _ in range(seconds):
        centers.append(hunt.center)

        def here(freq: float) -> bool:
            return CLEAR_HZ / 10 < abs(freq - hunt.center) < 1.15e6

        sondes = {f: ok for f, ok in (read or {}).items() if here(f)}
        hunt.listened(
            [f for f, ok in sondes.items() if ok],
            [f for f, ok in sondes.items() if not ok],
            [Signal(f, 10.0) for f in (signals or []) if here(f)],
        )
    return centers


SWEEP = 3 * LOOK_S


def test_the_whole_band_is_searched() -> None:
    hunt = Hunt()
    assert (hunt.phase, hunt.parts) == ("searching", 3)
    windows = []
    for _ in range(3):
        windows.append(hunt.window)
        listen(hunt, LOOK_S)
    assert windows[0][0] == 400.15e6 and windows[-1][1] == 406e6
    assert all(b[0] <= a[1] for a, b in pairwise(windows))
    # Nothing: it goes on, with the centers elsewhere, so that the DC spike covers nothing twice.
    assert (hunt.phase, hunt.sweeps, hunt.part) == ("searching", 1, 0)
    first, second = Hunt(), hunt
    a, b = set(listen(first, SWEEP)), set(listen(second, SWEEP))
    assert len(a) == len(b) == 3 and not a & b
    for f in np.arange(400.15e6, 406e6, 10e3):
        assert any(CLEAR_HZ / 2 <= abs(f - c) <= 1.1e6 for c in a | b)


def test_it_stays_where_the_most_are() -> None:
    sondes = {400.6e6: True, 403.1e6: True, 404.4e6: True}
    hunt = Hunt()
    listen(hunt, SWEEP, sondes)
    assert hunt.phase == "staying"
    inside = [f for f in sondes if abs(f - hunt.center) <= USABLE_HZ]
    assert inside == [403.1e6, 404.4e6]
    assert all(abs(f - hunt.center) >= CLEAR_HZ for f in inside)
    center = hunt.center
    # As long as one is received, it never leaves. Then it waits for three minutes.
    assert set(listen(hunt, 5000, {403.1e6: True})) == {center}
    assert hunt.patience_s == 180
    assert set(listen(hunt, 180)) == {center}
    assert hunt.phase == "searching"


def test_a_sonde_counts_more_than_other_signals() -> None:
    hunt = Hunt()
    listen(hunt, SWEEP, {405.8e6: True}, [401e6, 401.2e6, 401.4e6, 401.6e6])
    assert abs(hunt.center - 405.8e6) <= USABLE_HZ
    hunt = Hunt()
    listen(hunt, SWEEP, {405.8e6: False}, [401e6, 401.2e6, 401.4e6, 401.6e6])
    assert abs(hunt.center - 405.8e6) <= USABLE_HZ
    listen(hunt, 60, {405.8e6: False})
    assert hunt.phase == "searching"  # it couldn't be read for a minute


def test_what_is_no_sonde_is_left_out_for_some_time() -> None:
    hunt = Hunt()
    listen(hunt, SWEEP, signals=[401.4e6])
    assert (hunt.phase, hunt.patience_s) == ("staying", 15)
    assert hunt.sweeps == 1  # it isn't called a success: interference is often that wide
    listen(hunt, 15, signals=[401.4e6])
    assert hunt.phase == "searching"
    listen(hunt, 5 * SWEEP, signals=[401.4e6])
    assert (hunt.phase, hunt.sweeps) == ("searching", 6)
    phases = []
    for _ in range(600):
        listen(hunt, 1, signals=[401.4e6])
        phases.append(hunt.phase)
    assert phases.count("staying") == 15  # it has been looked at again
    # A sonde there is noticed all the same.
    listen(hunt, 40, {401.4e6: True}, [401.4e6])
    assert hunt.phase == "staying"
    assert (hunt.patience_s, hunt.sweeps) == (180, 0)


def test_short_and_weak_signals_do_not_count() -> None:
    hunt = Hunt()
    for i in range(SWEEP):
        hunt.listened([], [], [Signal(hunt.center + 200e3, 20.0)] if i % LOOK_S == 0 else [])
    for _ in range(SWEEP):
        hunt.listened([], [], [Signal(hunt.center + 200e3, 1.0)])
    assert (hunt.phase, hunt.sweeps) == ("searching", 2)


def test_a_frequency_that_was_typed_in() -> None:
    hunt = Hunt(405.9e6)
    assert (hunt.phase, hunt.patience_s) == ("manual", None)
    assert CLEAR_HZ < abs(hunt.center - 405.9e6) < USABLE_HZ
    assert len(set(listen(hunt, 10_000))) == 1
    assert hunt.window[1] == 406e6


def test_best_center() -> None:
    assert abs(best_center([(403e6, 1)]) - 403e6) == pytest.approx(CLEAR_HZ, abs=10e3)
    # On both sides of the spike.
    many = [(402e6 + 100e3 * i, 1) for i in range(19)]
    center = best_center(many)
    assert sum(CLEAR_HZ <= abs(f - center) <= USABLE_HZ for f, _ in many) >= 18
    # Too far apart: the more important one.
    assert abs(best_center([(401e6, 1), (405e6, 2)]) - 405e6) <= USABLE_HZ


# -- the list ------------------------------------------------------------------------------------
class Setup:
    """The service without an engine, at a time of the test's choosing."""

    def __init__(self, out: BalloonRecorder) -> None:
        self.clock = Clock()
        self.place: Location | None = None
        self.service = BalloonService(out, lambda: self.place, self.clock)
        self.tuned: list[float] = []
        self.service.tune = lambda hunt, center: self.tuned.append(center)
        self.service.launch()
        self.index = 0
        self.number = 0
        self.service.begin("rtlsdr", True)
        self.service.set_status("live", True)
        self.settle()

    def feed(self, iq: np.ndarray, center: float = 403e6, rate: float = 240e3) -> None:
        for i in range(0, iq.size, 4096):
            block = iq[i : i + 4096]
            self.service.offer(IqBlock(block, self.index, center, rate, 1))
            self.index += block.size
            if i % 409_600 == 0:
                self.settle()
        self.settle()

    def hear(self, *blocks: Block, after: float = 1.0, serial: str = SERIAL, **more: Any) -> None:
        """A frame without its signal."""
        self.clock.now += after
        self.number += 1
        data = build_frame([enc.status_block(serial, self.number, TABLE, **more), *blocks])
        report = read_frame(data)
        assert report is not None
        self.service._update((Frame(0, data, 0, 403.1e6, -40.0, 20.0), report), self.clock.now)

    def fly(self, altitude: float, climb: float, latitude: float = 51.0, **more: Any) -> None:
        self.hear(
            enc.gps_time_block(NOON),
            enc.position_block(latitude, 3.0, altitude, 12, 90, climb),
            **more,
        )

    def settle(self) -> None:
        done = threading.Event()
        self.service._worker.call(done.set)
        assert done.wait(20)
        assert self.service._worker.errors == 0

    @property
    def list(self) -> dict[str, dict[str, Any]]:
        return {b["serial"]: b for b in self.service.state()["balloons"]}

    @property
    def one(self) -> dict[str, Any]:
        (balloon,) = self.list.values()
        return balloon


@pytest.fixture
def setup(out: BalloonRecorder) -> Iterator[Setup]:
    s = Setup(out)
    yield s
    s.service.close()


def test_what_is_received_and_what_is_not(setup: Setup) -> None:
    setup.feed(scene([(0.1, 20e3, frame(7))], seconds=2.2))
    b = setup.one
    assert (b["serial"], b["kind"], b["frame"], b["frames"]) == (SERIAL, "RS41", 7, 1)
    assert (b["latitude"], b["longitude"]) == (50.5, 8.25)
    assert b["altitude_m"] == pytest.approx(12_345, abs=0.1)
    assert (b["speed_ms"], b["track"], b["climb_ms"], b["satellites"]) == (20, 100, 5.5, 9)
    assert (b["time"], b["time_scale"]) == ("2026-01-01T12:00:00.000", "GPS")
    assert b["freq"] == pytest.approx(403.02e6, abs=50)
    assert (b["corrected"], b["flight"], b["stale"]) == (0, "ascending", False)
    for unknown in (
        "temperature_c", "humidity", "pressure_hpa", "kill_countdown_s", "kill_after_s",
        "set_freq", "distance_km", "bearing_deg", "elevation_deg",
    ):  # fmt: skip
        assert b[unknown] is None, unknown  # never 0 or empty
    # Calculated, and therefore somewhere else.
    assert b["estimated_pressure_hpa"] == pytest.approx(183, abs=2)


def test_a_whole_flight(setup: Setup) -> None:
    """Two hours, with a burst: the trail stays short and keeps the highest point."""
    seen = []
    altitude = 100.0
    for _ in range(6000):
        altitude += 5
        setup.fly(altitude, 5)
    assert setup.one["flight"] == "ascending"
    top = altitude
    while altitude > 500:
        fall = 6 + 50 * altitude / top
        altitude -= fall
        setup.fly(altitude, -fall, descending=True)
        seen.append(setup.service._items[SERIAL].flight(setup.clock.now))
    b = setup.one
    assert seen[10] == "burst"
    assert (seen[-1], b["burst"], b["noticed_descent"]) == ("descending", True, True)
    assert b["highest_m"] == pytest.approx(top, abs=0.1)
    trail = b["trail"]
    assert 100 < len(trail) <= 240
    assert trail[0][2] == 105
    assert max(p[2] for p in trail) == pytest.approx(top, abs=200)
    assert trail[-1][2] < 2000


def test_a_sonde_that_only_falls_has_not_been_seen_bursting(setup: Setup) -> None:
    for i in range(10):
        setup.fly(20_000 - 30 * i, -30)
    assert (setup.one["flight"], setup.one["burst"]) == ("descending", False)
    for _ in range(10):
        setup.fly(200, 0.1)
    assert setup.one["flight"] == "level"


def test_the_last_position_stays_for_hours(setup: Setup) -> None:
    setup.fly(900, -7)
    setup.clock.now += 30
    assert not setup.one["stale"]
    setup.clock.now += 1
    assert setup.one["stale"]
    setup.clock.now += 3 * 3600 - 31
    b = setup.one
    assert (b["latitude"], b["seen_s"], b["position_s"]) == (51, 10_800, 10_800)
    setup.clock.now += 1
    assert setup.list == {}


def test_a_sonde_that_loses_its_position(setup: Setup) -> None:
    setup.fly(9000, 5)
    setup.hear(enc.position_block(0, 0, 0, satellites=0), after=5)
    b = setup.one
    assert (b["latitude"], b["position_s"], b["satellites"]) == (51, 5, 0)
    assert b["climb_ms"] is None


def test_where_it_will_land(setup: Setup) -> None:
    """A whole simulated flight, a frame every four seconds: the estimate comes true."""
    sonde = SimulatedSonde(402.7e6, 7, 51.2, 1.5, begin_s=0, burst_m=22_000)
    end = sonde.position(sonde._FLIGHT_S - 1)
    setup.place = Location(latitude=51.0, longitude=3.0)
    assert sonde.burst_s == 4400
    estimates: dict[int, dict[str, Any]] = {}
    second = 0
    while (data := sonde.frame(second)) is not None:
        report = read_frame(data)
        assert report is not None
        setup.clock.now += 4
        setup.service._update((Frame(0, data, 0, 402.7e6, -40.0, 20.0), report), setup.clock.now)
        if second in (20, 2000, 4300, 4700, 6000):
            estimates[second] = setup.one["landing"]
        second += 4
    assert estimates[20] is None  # too early
    errors = {
        s: distance_km((e["latitude"], e["longitude"]), end) for s, e in estimates.items() if e
    }
    for s, e in errors.items():
        assert e < 1.2 * estimates[s]["radius_km"], s
    assert errors[4700] < 12 and errors[6000] < 4
    assert estimates[2000]["burst_m"] > 10_000 and estimates[4700]["burst_m"] is None
    assert estimates[2000]["wind_known"] < 0.6 < 0.95 < estimates[4700]["wind_known"]
    late = estimates[6000]
    early, latest = late["between_s"]
    assert early < late["in_s"] < latest
    assert early - 60 <= second - 6000 <= latest + 60
    there = distance_km((51.0, 3.0), (late["latitude"], late["longitude"]))
    assert late["distance_km"] == pytest.approx(there, rel=0.02)
    assert (len(late["half"]), len(late["most"]), len(late["points"])) == (36, 36, 50)
    # It is silent now. The estimate stays, and its time passes.
    setup.clock.now += 3600
    b = setup.one
    assert b["stale"] and b["landing"]["in_s"] < 0
    assert distance_km((b["landing"]["latitude"], b["landing"]["longitude"]), end) < 0.5


def test_landed_and_still_heard(setup: Setup) -> None:
    for i in range(40):
        setup.fly(900 - 20 * i, -20)
    assert setup.one["landing"] is not None
    for _ in range(12):
        setup.hear(enc.gps_time_block(NOON), enc.position_block(51.0, 3.0, 95, 0.1, 0, 0.0))
    b = setup.one
    assert (b["flight"], b["landing"]) == ("landed", None)


def test_no_landing_without_a_flight(setup: Setup) -> None:
    for _ in range(30):
        setup.hear(enc.gps_time_block(NOON), enc.position_block(51.0, 3.0, 20, 0, 0, 0.0))
    assert (setup.one["flight"], setup.one["landing"]) == ("level", None)


def test_impossible_positions(setup: Setup) -> None:
    setup.fly(9000, 5)
    setup.fly(9005, 5, latitude=55)
    assert (setup.one["latitude"], setup.one["climb_ms"]) == (51, None)
    setup.fly(29_000, 5)  # so far up in a second
    assert setup.one["altitude_m"] == pytest.approx(9000, abs=0.1)
    setup.fly(9015, 5)
    assert setup.one["altitude_m"] == pytest.approx(9015, abs=0.1)
    # Two in a row that agree: the first was wrong.
    setup.fly(9000, 5, latitude=55)
    setup.fly(9005, 5, latitude=55)
    assert setup.one["latitude"] == 55
    assert [p[0] for p in setup.one["trail"]] == [55]
    # After minutes of silence, it can be far away.
    setup.fly(9000 + 5 * 300, 5, latitude=55.3, after=300)
    assert setup.one["latitude"] == 55.3


def test_a_frame_of_which_only_a_part_is_right(setup: Setup) -> None:
    setup.fly(9000, 5)
    setup.clock.now += 1
    report = read_frame(build_frame([enc.status_block(SERIAL, 9, TABLE)]))
    assert report is not None
    part = Frame(0, b"", None, 403.1e6, -50.0, 5.0)
    setup.service._update((part, report), setup.clock.now)
    b = setup.one
    assert (b["frame"], b["climb_ms"], b["time"]) == (9, 5, "2026-01-01T12:00:00.000")
    assert (b["frames"], b["corrected"]) == (2, 0)


def test_an_encrypted_one(setup: Setup) -> None:
    setup.hear(enc.encrypted_block(1), encrypted=True)
    b = setup.one
    assert (b["encrypted"], b["battery_v"], b["frames"]) == (True, 2.9, 1)
    assert b["latitude"] is b["flight"] is b["highest_m"] is b["estimated_pressure_hpa"] is None
    assert b["trail"] == []


def test_the_list_and_its_message_are_bounded(setup: Setup) -> None:
    text = '"' * 120
    for step in range(260):
        for i in range(60 if step == 0 else 50):
            setup.hear(
                enc.position_block(-51.12345 - step / 1000, -151.12345, 30_000 + step),
                *([enc.xdata_block(text)] if step == 259 else []),
                after=0.0 if i else 6.0,
                serial=f"X{i:07d}" if step == 0 else f"X{i + 10:07d}",
            )
    assert len(setup.list) == 50
    assert all(len(b["trail"]) <= 240 for b in setup.list.values())
    assert len(json.dumps(setup.service.state())) < 600_000


def test_from_here(setup: Setup) -> None:
    setup.fly(30_000, 5)
    setup.place = GREENWICH
    b = setup.one
    assert b["distance_km"] == pytest.approx(distance_km((51.4779, 0), (51, 3)), abs=0.1)
    assert b["elevation_deg"] == pytest.approx(6.5, abs=0.5)


def test_the_location_is_neither_sent_nor_logged(
    setup: Setup, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    setup.place = Location(latitude=12.3456, longitude=65.4321)
    setup.fly(9000, 5)
    text = json.dumps(setup.service.state()) + caplog.text
    assert "12.34" not in text and "65.43" not in text
    assert SERIAL not in caplog.text


def test_which_bands_are_decoded(setup: Setup) -> None:
    for center, rate in ((403e6, 2.4e6), (399.6e6, 2.048e6), (406.4e6, 1.024e6), (403e6, 48e3)):
        assert receives_sondes(center, rate)
    for center, rate in ((100e6, 2.4e6), (433.9e6, 2.4e6), (399e6, 2.048e6), (403e6, 16e3)):
        assert not receives_sondes(center, rate)
        setup.feed(np.zeros(8192, np.complex64), center, rate)
    assert setup.service._where is None


def test_any_rate_and_center(setup: Setup) -> None:
    iq = scene([(0.1 + i, 20e3, frame(i)) for i in range(2)], seconds=2.2)
    setup.feed(iq, 403.4e6)
    # Tuned elsewhere: what is received next is at other frequencies.
    setup.feed(iq, 404.4e6)
    assert setup.one["freq"] == pytest.approx(404.42e6, abs=50)
    assert setup.one["frames"] >= 3
    state = setup.service.state()
    assert state["search"]["phase"] == "fixed"
    assert state["search"]["window"] == [404.4e6 - 108e3, 404.4e6 + 108e3]


def test_a_gap_between_blocks(setup: Setup) -> None:
    iq = scene([(0.1 + i, 20e3, frame(i)) for i in range(4)], seconds=4.2)
    setup.feed(iq[:350_000])
    setup.index += 24_000
    setup.feed(iq[374_000:])
    assert 2 <= setup.one["frames"] <= 3


def test_signals_that_cannot_be_read(setup: Setup) -> None:
    rng = np.random.default_rng(1)
    n = 3 * 240_000
    parts = np.zeros(n, complex)
    parts[np.arange(-31_000 * 3, -25_000 * 3)] = rng.standard_normal(18_000)
    other = np.fft.ifft(parts) * n / 150
    iq = scene([(0.1 + i, 20e3, frame(i)) for i in range(3)], seconds=3)
    setup.feed((iq + 0.05 * other).astype(np.complex64))
    (signal,) = setup.service.state()["signals"]
    assert signal["freq"] == pytest.approx(402.972e6, abs=1000)


def test_a_search_asks_to_tune(setup: Setup) -> None:
    @cache
    def piece(center: float) -> np.ndarray:
        source = SyntheticSource(RATE, center, default_scene(), noise_dbfs=-42)
        return source.generate(round(3.2 * RATE))

    hunt = Hunt()
    setup.service.follow(hunt)
    first = hunt.center
    centers = [first]
    for _ in range(4):
        setup.feed(piece(centers[-1]), centers[-1], RATE)
        assert hunt.center != centers[-1]
        assert setup.tuned[-1] == hunt.center
        centers.append(hunt.center)
        if hunt.phase == "staying":
            break
    assert hunt.phase == "staying"
    for f in (402.7e6, 403.31e6, 404.2e6):
        assert CLEAR_HZ <= abs(f - hunt.center) <= USABLE_HZ
    # Not tuned yet, for example because of a pass: it asks again, but not with every block.
    asked = len(setup.tuned)
    setup.feed(np.zeros(round(2.5 * RATE), np.complex64), centers[-2], RATE)
    assert asked + 2 <= len(setup.tuned) <= asked + 3
    # When tracking ends, it stops asking.
    setup.service.set_status("live", False)
    asked = len(setup.tuned)
    setup.feed(np.zeros(round(1.5 * RATE), np.complex64), centers[-2], RATE)
    assert len(setup.tuned) == asked
    assert setup.service.state()["search"]["phase"] == "fixed"


def test_a_slow_decoder_does_not_hold_up_the_engine(setup: Setup) -> None:
    hold = threading.Event()
    setup.service._worker.call(lambda: hold.wait(10) and None)
    block = IqBlock(np.zeros(32_768, np.complex64), 0, 403e6, RATE, 1)
    t0 = time.perf_counter()
    for _ in range(2000):
        setup.service.offer(block)
    assert time.perf_counter() - t0 < 1
    assert len(setup.service._worker._queue) <= 257
    hold.set()


# -- the radio -----------------------------------------------------------------------------------
class Radio:
    """An engine that can track everything, and scan."""

    def __init__(
        self,
        out: BalloonRecorder,
        folder: Path,
        factory: Callable[[SourceConfig], SampleSource] = build_source,
        config: SourceConfig = FM,
    ) -> None:
        self.out = out
        self.library = RecordingLibrary(folder / "recordings", min_free_bytes=0)
        self.engine = Engine(
            out,
            factory,
            config,
            STATION,
            self.library,
            aircraft=AircraftService(out),
            scanner=ScanService(out),
            ships=ShipService(out),
            balloons=BalloonService(out),
        )
        self.engine.launch()

    def track(self, freq: float | None = None, what: Any = "balloons") -> None:
        self.engine.start_tracking(what, freq).result(5)

    def stop(self, what: Any = "balloons") -> None:
        self.engine.stop_tracking(what).result(5)

    @property
    def state(self) -> dict[str, Any]:
        return self.out.states[-1]

    @property
    def tuned(self) -> tuple[bool, float, float, float]:
        s = self.state
        source = s["source"]
        return s["running"], source["center_freq"], source["sample_rate"], s["receiver"]["freq"]

    @property
    def last(self) -> dict[str, Any]:
        return self.out.balloons[-1]

    def status(self, status: str, started_here: bool | None = None) -> None:
        wait_for(
            lambda: (
                bool(self.out.balloons)
                and self.last["status"] == status
                and started_here in (None, self.last["started_here"])
            )
        )

    def phase(self, phase: str | None, timeout: float = 5) -> None:
        wait_for(lambda: self.last["search"]["phase"] == phase, timeout)

    @property
    def serials(self) -> set[str]:
        return {b["serial"] for b in self.last["balloons"]}


@pytest.fixture
def radio(out: BalloonRecorder, tmp_path: Path) -> Iterator[Radio]:
    r = Radio(out, tmp_path)
    yield r
    r.engine.close()


SEARCH = Hunt().center
SEARCHING = (True, SEARCH, RATE, SEARCH + 100e3)
THREE = {"X0000001", "X0000002", "X0000003"}


def test_search_stay_and_back(radio: Radio, out: BalloonRecorder) -> None:
    radio.engine.start(FM).result(5)
    radio.status("stopped")
    radio.track()
    assert radio.tuned == SEARCHING
    assert radio.state["source"]["gain"] == 40
    radio.status("live", True)
    radio.phase("searching")
    with pytest.raises(EngineError, match="searching for balloons"):
        radio.engine.start_recording(iq=True, audio=False).result(5)
    radio.phase("staying", 14)
    parts = {s["search"]["part"] for s in out.balloons if s["search"]["phase"] == "searching"}
    assert parts == {1, 2, 3}
    wait_for(lambda: radio.serials >= THREE and all(not b["stale"] for b in radio.last["balloons"]))
    center = radio.tuned[1]
    assert radio.tuned == (True, center, RATE, center + 100e3)
    for freq in (402.7e6, 403.31e6, 404.2e6):
        assert CLEAR_HZ <= abs(freq - center) <= USABLE_HZ
    assert radio.last["source"] == "simulated"
    # Search again: the list stays.
    seen = len(out.states)
    radio.track()
    radio.phase("searching")
    assert radio.serials >= THREE
    assert all(s["running"] for s in out.states[seen:])
    radio.stop()
    assert radio.tuned == BEFORE
    assert radio.state["source"]["gain"] == 30
    assert radio.state["receiver"]["squelch_db"] == -70
    radio.status("stopped", False)
    assert radio.last["search"]["phase"] is None
    assert radio.serials >= THREE  # the last picture


def test_a_frequency_of_ones_choice(radio: Radio) -> None:
    radio.track(405.5e6)
    radio.phase("manual")
    assert radio.last["search"]["freq"] == 405.5e6
    wait_for(lambda: radio.serials == {"X0000004"}, 6)
    # From one to another. The list stays.
    radio.track(403.3e6)
    wait_for(lambda: radio.serials == {"X0000004", *THREE}, 6)
    assert abs(radio.tuned[1] - 403.3e6) == 250e3
    # The one that is out of the window now isn't moved to a wrong frequency.
    far = next(b for b in radio.last["balloons"] if b["serial"] == "X0000004")
    assert far["freq"] == pytest.approx(405.5e6, abs=200)
    # While receiving, the radio stands still and can record.
    radio.engine.start_recording(iq=True, audio=False).result(5)
    with pytest.raises(EngineError, match=r"A recording is running.*tracking balloons"):
        radio.track()
    with pytest.raises(EngineError, match="locked"):
        radio.stop()
    radio.engine.stop_recording().result(5)
    radio.stop()
    assert radio.tuned == (False, *BEFORE[1:])


def test_what_the_dongle_is_told(out: BalloonRecorder, tmp_path: Path) -> None:
    fakes: list[FakeRtlSdr] = []

    def dongle(c: SourceConfig) -> SampleSource:
        fakes.append(FakeRtlSdr(callback_interval_s=0.005))
        fake = fakes[-1]
        return RtlSdrSource(
            c.center_freq, c.sample_rate, c.gain, sdr_factory=lambda: fake, read_timeout_s=1
        )

    config = FM.model_copy(update={"kind": "rtlsdr"})
    radio = Radio(out, tmp_path, dongle, config)
    try:
        radio.engine.start(config).result(5)
        radio.track()
        calls = dict(fakes[-1].calls)
        assert (calls["center_freq"], calls["sample_rate"]) == (SEARCH, 2.4e6)
        assert calls["gain"] == pytest.approx(40, abs=1.5)
        # Searching tunes the open dongle and doesn't open it again.
        opened = len(fakes)
        radio.track(403e6)
        wait_for(lambda: dict(fakes[-1].calls)["center_freq"] == 403.25e6)
        assert len(fakes) == opened
        radio.stop()
        assert dict(fakes[-1].calls)["center_freq"] == 100.35e6
        assert not any(name == "bias_tee" and on for f in fakes for name, on in f.calls)
    finally:
        radio.engine.close()


def test_a_dongle_that_refuses_to_tune(out: BalloonRecorder, tmp_path: Path) -> None:
    class Stubborn(SyntheticSource):
        def tune(self, freq_hz: float) -> None:
            raise OSError("no")

    radio = Radio(out, tmp_path, lambda c: Stubborn(c.sample_rate, c.center_freq, realtime=True))
    try:
        radio.engine.start(FM).result(5)
        radio.track(402e6)
        radio.track(403e6)
        wait_for(lambda: bool(radio.last["problem"]))
        radio.status("stopped", False)
        assert "refused 403.250 MHz" in radio.last["problem"]
        assert radio.tuned == BEFORE
    finally:
        radio.engine.close()


def test_switching_between_all(radio: Radio, out: BalloonRecorder) -> None:
    radio.engine.start(FM).result(5)

    def scan() -> None:
        radio.engine.start_scanning(BANDS["airband"], 10).result(5)

    start = {
        "balloons": radio.track,
        "ships": lambda: radio.track(what="ships"),
        "aircraft": lambda: radio.track(what="aircraft"),
        "scan": scan,
    }
    stop = {
        "balloons": radio.stop,
        "ships": lambda: radio.stop("ships"),
        "aircraft": lambda: radio.stop("aircraft"),
        "scan": lambda: radio.engine.stop_scanning().result(5),
    }

    def doing() -> set[str]:
        lists = {"balloons": out.balloons, "ships": out.ships, "aircraft": out.aircraft}
        found = {name for name, states in lists.items() if states and states[-1]["started_here"]}
        return found | ({"scan"} if radio.state["scanning"] else set())

    for other in ("ships", "aircraft", "scan"):
        for what in ("balloons", other, "balloons"):
            start[what]()
            wait_for(lambda what=what: doing() == {what})  # type: ignore[misc]
        assert radio.tuned == SEARCHING
        stop[other]()  # it isn't running
        assert radio.tuned == SEARCHING
        start[other]()
        stop[other]()
        assert radio.tuned == BEFORE
        assert radio.state["source"]["gain"] == 30


def test_the_radio_is_left_alone_if_used_for_something_else(radio: Radio) -> None:
    airband = ReceiverSettings(freq=121.5e6, mode="am")
    uses: list[Callable[[], Any]] = [
        lambda: radio.engine.start(AIRBAND, airband),
        lambda: radio.engine.set_center(145e6),
        lambda: radio.engine.set_receiver(airband),
        lambda: radio.engine.set_center(403.5e6),  # by hand, though in the same band
    ]
    for use in uses:
        radio.engine.start(FM, STATION).result(5)
        radio.track()
        use().result(5)
        wait_for(lambda: not radio.last["started_here"])
        now = radio.tuned
        assert now != BEFORE
        time.sleep(0.1)
        radio.stop()
        assert radio.tuned == now


def test_stopping_the_radio_ends_tracking(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.track()
    radio.engine.stop().result(5)
    assert radio.tuned == (False, *BEFORE[1:])
    radio.status("stopped", False)


def test_the_preset_works_without_the_command(radio: Radio) -> None:
    summary = preset_summary(load_presets()["rs41"])
    assert summary["decoder"] == "rs41"
    config = SourceConfig(**{**summary["source"], "kind": "simulated"})
    radio.engine.start(config, ReceiverSettings(freq=summary["freq"])).result(5)
    radio.status("live", False)
    radio.phase("fixed")
    wait_for(lambda: bool(radio.serials), 6)
    # Unlike with ships, the command does something here: it searches.
    radio.track()
    radio.status("live", True)
    assert radio.tuned == SEARCHING


def test_a_pass_interrupts_and_the_search_goes_on(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.track()
    radio.phase("searching")
    radio.engine.begin_pass(PassTarget(145.8e6)).result(5)
    radio.status("paused", True)
    with pytest.raises(EngineError, match="satellite pass"):
        radio.track()
    radio.engine.end_pass().result(5)
    radio.status("live", True)
    wait_for(lambda: radio.last["search"]["part"] == 2, 6)
    # Stopped while the pass has the radio: it goes back to what was before.
    radio.engine.begin_pass(PassTarget(145.8e6)).result(5)
    radio.stop()
    radio.status("stopped", False)
    radio.engine.end_pass().result(5)
    assert radio.tuned == BEFORE


def test_playing_a_recording(radio: Radio) -> None:
    folder = radio.library.folder
    folder.mkdir(parents=True, exist_ok=True)
    source = SyntheticSource(1.024e6, 402.9e6, default_scene(), noise_dbfs=-45)
    with SigMFRecorder.from_source_info(folder / "sky", source.info()) as rec:
        rec.write(source.generate(round(3.2 * 1.024e6)))
    (recording,) = (r["id"] for r in radio.library.list())
    radio.engine.start(FM).result(5)
    radio.track(405.5e6)
    wait_for(lambda: bool(radio.serials), 6)
    config = SourceConfig(kind="recording", recording=recording, center_freq=402.9e6)
    radio.engine.start(config).result(5)
    radio.status("playback", False)
    # A recording is of another time, so what was received live isn't in its list.
    wait_for(lambda: radio.serials == {"X0000001", "X0000002"}, 8)
    assert radio.last["source"] == "recording"
    with pytest.raises(EngineError, match="A recording is being played"):
        radio.track()


# -- the command and the server ------------------------------------------------------------------
def test_the_command() -> None:
    def track(**more: Any) -> str:
        return json.dumps({"id": 1, "cmd": "track", "on": True, **more})

    cmd = parse_command(track(what="balloons", freq=403.01e6))
    assert isinstance(cmd, Track)
    assert cmd.freq == 403.01e6
    for wrong in (
        {"what": "balloons", "freq": 433e6},
        {"what": "balloons", "freq": float("nan")},
        {"what": "ships", "freq": 403e6},
    ):
        with pytest.raises(ValueError):
            parse_command(track(**wrong))


def test_not_available(out: BalloonRecorder, tmp_path: Path) -> None:
    engine = Engine(out, library=RecordingLibrary(tmp_path))
    engine.launch()
    try:
        with pytest.raises(EngineError, match="not available"):
            engine.start_tracking("balloons").result(5)
    finally:
        engine.close()


def test_a_missing_dongle(out: BalloonRecorder, tmp_path: Path) -> None:
    def missing() -> Any:
        raise RuntimeError("no RTL-SDR found")

    def dongle(c: SourceConfig) -> SampleSource:
        return RtlSdrSource(c.center_freq, c.sample_rate, sdr_factory=missing)

    radio = Radio(out, tmp_path, dongle, FM.model_copy(update={"kind": "rtlsdr"}))
    try:
        with pytest.raises(EngineError) as error:
            radio.track()
        assert error.value.code == "no_device"
        assert radio.tuned == (False, *BEFORE[1:])
        radio.status("stopped", False)
        assert radio.last["search"]["phase"] is None
    finally:
        radio.engine.close()


def test_unplugging_while_tracking(out: BalloonRecorder, tmp_path: Path) -> None:
    def short(c: SourceConfig) -> SampleSource:
        n = 1_000_000 if c.sample_rate == RATE else None
        return SyntheticSource(c.sample_rate, c.center_freq, [Tone(1e9)], num_samples=n)

    radio = Radio(out, tmp_path, short)
    try:
        radio.engine.start(FM).result(5)
        radio.track()
        wait_for(lambda: radio.state["error"] is not None)
        assert radio.state["error"]["code"] == "device_lost"
        assert radio.tuned == (False, *BEFORE[1:])
        radio.status("stopped", False)
    finally:
        radio.engine.close()


def test_from_a_browser(port: int) -> None:
    with ws(port) as conn:
        assert until(conn, "balloons")["status"] == "stopped"
        location = {"latitude": 51.4779, "longitude": 0.0, "altitude_m": 0}
        assert request(conn, cmd="location", location=location)["ok"]
        reply = request(conn, cmd="track", on=True, what="balloons", freq=100e6)
        assert not reply["ok"]
        assert "between 400.15 and 406 MHz" in json.dumps(reply)
        assert request(conn, cmd="track", on=True, what="balloons", freq=403e6)["ok"]
        placed: list[dict[str, Any]] = []
        for _ in range(12):
            state = until(conn, "balloons")
            placed = [b for b in state["balloons"] if b["distance_km"] is not None]
            if placed:
                break
        assert (state["status"], state["search"]["phase"]) == ("live", "manual")
        for b in placed:
            there = (b["latitude"], b["longitude"])
            assert b["distance_km"] == pytest.approx(distance_km((51.4779, 0), there), abs=0.1)
            assert 0 < b["elevation_deg"] < 90
        assert request(conn, cmd="track", on=False, what="balloons")["ok"]
        assert request(conn, cmd="location", location=None)["ok"]
