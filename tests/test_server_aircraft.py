"""Aircraft in the browser interface: the list, retuning and restoring the radio (no browser)."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")

from fake_rtlsdr import FakeRtlSdr
from radiokit.adsb import encoder as enc
from radiokit.adsb.cpr import distance_km
from radiokit.dsp.types import ComplexArray
from radiokit.server.aircraft import AircraftService, is_adsb
from radiokit.server.config import Location, SourceConfig, build_source, preset_summary
from radiokit.server.engine import Engine, EngineError, PassTarget
from radiokit.server.hub import ClientChannel, Hub
from radiokit.server.receiver import ReceiverSettings
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.workers import IqBlock
from radiokit.sinks import SigMFRecorder
from radiokit.sources import RtlSdrSource, SyntheticSource, Tone
from radiokit.sources.base import SampleSource
from radiokit.sources.synthetic import default_scene
from test_adsb import signal, traffic
from test_server_engine import Recorder, wait_for
from test_server_web import port, request, static, until, ws

__all__ = ["port", "static"]  # fixtures

ADSB = SourceConfig(kind="simulated", center_freq=1090e6, sample_rate=2e6)
FM = SourceConfig(kind="simulated", center_freq=100.35e6, sample_rate=2.048e6, gain=30)
STATION = ReceiverSettings(freq=100.1e6, mode="wbfm", squelch_db=-70)
AIRBAND = SourceConfig(kind="simulated", center_freq=121.7e6, sample_rate=1.024e6)
GREENWICH = Location(latitude=51.4779, longitude=0.0)


class AircraftRecorder(Recorder):
    """Also remembers what is said about aircraft, and when."""

    def __init__(self) -> None:
        super().__init__()
        self.aircraft: list[dict[str, Any]] = []
        self.times: list[float] = []

    def on_aircraft(self, state: dict[str, Any]) -> None:
        json.dumps(state)
        self.times.append(time.monotonic())
        self.aircraft.append(state)

    @property
    def status(self) -> str | None:
        return self.aircraft[-1]["status"] if self.aircraft else None


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def out() -> AircraftRecorder:
    return AircraftRecorder()


# -- the list ------------------------------------------------------------------------------------
class Setup:
    """The service without an engine, at a time of the test's choosing."""

    def __init__(self, out: AircraftRecorder) -> None:
        self.out = out
        self.clock = Clock()
        self.place: Location | None = None
        self.service = AircraftService(out, lambda: self.place, self.clock)
        self.service.launch()
        self.index = 0
        self.service.begin("rtlsdr", True)
        self.service.set_status("live", True)
        self.settle()  # starting clears the list

    def feed(self, iq: ComplexArray, center: float = 1090e6, rate: float = 2e6) -> None:
        self.service.offer(IqBlock(iq, self.index, center, rate, 1))
        self.index += iq.size
        self.settle()

    def send(self, *messages: bytes) -> None:
        at = [(0.0005 * (i + 1), m) for i, m in enumerate(messages)]
        self.feed(signal(at, 0.0005 * (len(messages) + 2)))

    def update(self, fields: dict[str, Any]) -> None:
        """As if a message with this in it had been decoded."""
        found = type("D", (), {"fields": fields})()
        with self.service._lock:
            self.service._update(found, self.clock.now)

    def settle(self) -> None:
        done = threading.Event()
        self.service._worker.call(done.set)
        assert done.wait(10)
        assert self.service._worker.errors == 0

    @property
    def list(self) -> dict[str, dict[str, Any]]:
        return {a["icao"]: a for a in self.service.state()["aircraft"]}


@pytest.fixture
def setup(out: AircraftRecorder) -> Iterator[Setup]:
    s = Setup(out)
    yield s
    s.service.close()


def pos(icao: int, lat: float, lon: float, odd: bool, altitude: float = 30_000) -> bytes:
    return enc.position_message(icao, lat, lon, altitude, odd)


def pair(icao: int, lat: float, lon: float) -> tuple[bytes, bytes]:
    return pos(icao, lat, lon, False), pos(icao, lat, lon, True)


def test_one_record_per_address(setup: Setup) -> None:
    setup.send(enc.identification_message(0xABC123, "TEST1"))
    a = setup.list["ABC123"]
    assert (a["callsign"], a["messages"], a["stale"]) == ("TEST1", 1, False)
    unknown = (
        "latitude longitude altitude_ft speed_kt speed_type track_deg track_type "
        "vertical_rate_fpm position_s distance_km bearing_deg category gnss_minus_baro_ft squawk "
        "emergency selected_altitude_ft selected_by selected_heading_deg pressure_hpa modes "
        "adsb_version accuracy_m"
    )
    assert {k: a[k] for k in unknown.split()} == dict.fromkeys(unknown.split())  # never 0
    assert a["trail"] == []
    assert a["signal_db"] == pytest.approx(-14, abs=1)

    setup.clock.now += 2
    setup.send(*pair(0xABC123, 51, 1), enc.velocity_message(0xABC123, 300, 45, -640))
    setup.clock.now += 1.5
    a = setup.list["ABC123"]
    assert (a["callsign"], a["messages"], a["altitude_ft"]) == ("TEST1", 4, 30_000)
    assert (a["latitude"], a["longitude"]) == pytest.approx((51, 1), abs=1e-3)
    assert a["speed_kt"] == pytest.approx(300, abs=1)
    assert (a["speed_type"], a["track_type"], a["vertical_rate_fpm"]) == ("ground", "track", -640)
    assert (a["seen_s"], a["position_s"]) == (1.5, 1.5)
    setup.send(enc.airspeed_message(0xABC123, 280, 50, 0))
    a = setup.list["ABC123"]
    assert (a["speed_type"], a["track_type"], a["vertical_rate_fpm"]) == ("true", "heading", 0)
    assert len(setup.list) == 1


def test_what_else_aircraft_say(setup: Setup) -> None:
    setup.send(
        *pair(1, 51, 1),
        enc.identification_message(1, "TEST1", "A5"),
        enc.status_message(1, "7700", 1),
        enc.autopilot_message(1, 32_000, 1013.6, 90),
        enc.equipment_message(1, 2, 10),
        enc.velocity_message(1, 300, 45, 0, -125),
    )
    a = setup.list["000001"]
    assert (a["category"], a["squawk"], a["emergency"]) == ("A5", "7700", "general")
    assert (a["selected_altitude_ft"], a["selected_by"], a["pressure_hpa"]) == (
        32_000,
        "pilot",
        1013.6,
    )
    assert a["modes"] == ("autopilot", "collision avoidance")
    assert (a["adsb_version"], a["accuracy_m"], a["gnss_minus_baro_ft"]) == (2, 10, -125)
    # None of these messages changes where it is.
    assert (a["on_ground"], a["altitude_ft"], a["latitude"]) == (
        False,
        30_000,
        pytest.approx(51, abs=1e-3),
    )
    assert a["trail"] == [[a["latitude"], a["longitude"], 30_000]]

    # What isn't repeated no longer holds; what doesn't change stays.
    for _ in range(5):
        setup.clock.now += 13
        setup.send(enc.velocity_message(1, 300, 0, 0))
    a = setup.list["000001"]
    assert (a["squawk"], a["emergency"], a["selected_altitude_ft"], a["modes"]) == (None,) * 4
    assert a["category"] == "A5"


def test_reach_in_each_direction(setup: Setup) -> None:
    def reach() -> list[float | None] | None:
        found: list[float | None] | None = setup.service.state()["reach_km"]
        return found

    setup.send(*pair(1, 52, 0))
    assert reach() is None  # from where?
    setup.place = GREENWICH
    setup.send(*pair(1, 52, 0), *pair(2, 51.4779, 1))
    found = reach()
    assert found is not None
    assert len(found) == 36
    assert {i: km for i, km in enumerate(found) if km} == {
        0: pytest.approx(58, abs=0.5),
        9: pytest.approx(69, abs=0.5),
    }
    setup.send(pos(2, 51.4779, 0.99, True))  # nearer is no record
    assert reach() == found
    setup.place = Location(latitude=51.0, longitude=0.0)
    assert reach() is None
    setup.send(pos(1, 52.0, 0, True))
    assert reach() is not None
    setup.service.begin("simulated", True)
    setup.settle()
    assert reach() is None


def test_silent_aircraft_fade_and_leave(setup: Setup) -> None:
    setup.send(*pair(1, 51, 1), enc.identification_message(2, "TEST2"))
    setup.clock.now += 14
    assert not setup.list["000001"]["stale"]
    setup.clock.now += 2
    setup.send(enc.identification_message(2, "TEST2"))
    assert setup.list["000001"]["stale"]
    assert not setup.list["000002"]["stale"]
    setup.clock.now += 45
    assert set(setup.list) == {"000002"}


def test_an_old_position_is_forgotten(setup: Setup) -> None:
    setup.send(*pair(1, 51, 1))
    for _ in range(5):
        setup.clock.now += 13
        setup.send(enc.velocity_message(1, 300, 0, 0))
    a = setup.list["000001"]
    assert (a["latitude"], a["position_s"], a["trail"]) == (None, None, [])


def test_the_picture_stays_when_tracking_stops(setup: Setup, out: AircraftRecorder) -> None:
    setup.send(*pair(1, 51, 1))
    setup.clock.now += 3
    setup.service.set_status("stopped", False)
    before = setup.service.state()
    setup.clock.now += 1000
    assert setup.service.state() == before
    assert before["status"] == "stopped"
    assert before["aircraft"][0]["seen_s"] == 3
    # It can be compared with a location typed in afterwards.
    setup.place = GREENWICH
    assert setup.list["000001"]["distance_km"] == pytest.approx(87, abs=1)
    # Tracking again: what is old by now leaves, as it would have meanwhile.
    setup.service.set_status("live", True)
    assert setup.list == {}


def test_simulated_and_recorded_aircraft_start_afresh(setup: Setup) -> None:
    setup.send(*pair(1, 51, 1))
    setup.service.begin("rtlsdr", True)
    setup.settle()
    assert setup.list  # the same sky a moment later
    setup.service.begin("simulated", False)  # not at 1090 MHz: the picture stays
    setup.settle()
    assert setup.list
    setup.send(enc.identification_message(5, "TEST5"))
    assert set(setup.list) == {"000005"}
    assert setup.service.state()["source"] == "simulated"
    setup.service.begin("simulated", True)
    setup.settle()
    assert setup.list == {}


def test_distance_and_bearing_need_a_location(setup: Setup) -> None:
    setup.send(*pair(1, 52, 0))
    assert setup.list["000001"]["distance_km"] is None
    setup.place = GREENWICH
    a = setup.list["000001"]
    assert a["distance_km"] == pytest.approx(58, abs=0.5)
    assert a["bearing_deg"] == 0


def test_the_location_is_neither_sent_nor_logged(
    setup: Setup, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    setup.place = Location(latitude=12.3456, longitude=65.4321)
    setup.send(*pair(1, 52, 0))
    assert "12.34" not in json.dumps(setup.service.state()) + caplog.text


def test_trails_are_short(setup: Setup) -> None:
    """One message per second for ten minutes."""
    for i in range(600):
        setup.clock.now += 1
        fields = {"type": "position", "altitude_ft": None, "signal_db": -20.0}
        place = {"latitude": 50 + i / 1000, "longitude": 1.0}
        setup.update({"icao": "1", **fields, **place})
    trail = setup.list["1"]["trail"]
    assert len(trail) == 60
    assert trail == sorted(trail)
    assert trail[-1][0] >= 50.59


def test_the_list_is_bounded(setup: Setup) -> None:
    for i in range(400):
        setup.clock.now += 0.01
        fields = {"icao": f"{i:06X}", "type": "identification", "callsign": "X", "signal_db": 0.0}
        setup.update(fields)
    assert len(setup.list) == 300
    assert "000000" not in setup.list


def test_other_blocks_are_ignored(setup: Setup) -> None:
    message = enc.identification_message(1, "TEST1")
    iq = signal([(0.0001, message)], 0.001)
    for center, rate in ((1090e6, 2.4e6), (1090.1e6, 2e6), (100e6, 2e6)):
        assert not is_adsb(center, rate)
        setup.feed(iq, center, rate)
    assert setup.list == {}
    setup.feed(iq)
    assert set(setup.list) == {"000001"}


def test_a_gap_between_blocks_does_not_join_messages(setup: Setup) -> None:
    iq = signal([(0.0005, enc.identification_message(1, "TEST1"))], 0.002)
    setup.feed(iq[:1100])
    setup.index += 24_576
    setup.feed(iq[1100:])
    assert setup.list == {}
    setup.feed(iq[:1100])
    setup.feed(iq[1100:])
    assert setup.list


def test_at_most_one_message_a_second(setup: Setup, out: AircraftRecorder) -> None:
    end = time.monotonic() + 3.3
    while time.monotonic() < end:
        setup.clock.now += 0.02
        setup.send(enc.identification_message(1, "TEST1"))
        setup.service.set_status("live", bool(len(out.times) % 2))
        time.sleep(0.01)
    gaps = np.diff(out.times)
    assert 3 <= len(out.times) <= 5
    assert gaps.min() > 0.95


def test_nothing_is_sent_while_nothing_changes(setup: Setup, out: AircraftRecorder) -> None:
    setup.settle()
    setup.service.set_status("stopped", False)
    wait_for(lambda: out.status == "stopped" and out.aircraft[-1]["source"] == "rtlsdr")
    n = len(out.aircraft)
    time.sleep(1.5)
    assert len(out.aircraft) == n


def test_a_slow_decoder_does_not_hold_up_the_engine(setup: Setup) -> None:
    hold = threading.Event()
    setup.service._worker.call(lambda: hold.wait(10) and None)
    block = IqBlock(np.zeros(24_576, np.complex64), 0, 1090e6, 2e6, 1)
    t0 = time.perf_counter()
    for _ in range(2000):
        setup.service.offer(block)
    assert time.perf_counter() - t0 < 1
    assert len(setup.service._worker._queue) <= 257
    assert setup.service._worker.skipped > 1700
    hold.set()


# -- the radio -----------------------------------------------------------------------------------
class Radio:
    """An engine with a tracker."""

    def __init__(
        self,
        out: AircraftRecorder,
        folder: Path,
        factory: Callable[[SourceConfig], SampleSource] = build_source,
        config: SourceConfig = FM,
    ) -> None:
        self.out = out
        self.library = RecordingLibrary(folder / "recordings", min_free_bytes=0)
        self.engine = Engine(
            out, factory, config, STATION, self.library, aircraft=AircraftService(out)
        )
        self.engine.launch()

    @property
    def state(self) -> dict[str, Any]:
        return self.out.states[-1]

    @property
    def tuned(self) -> tuple[bool, float, float, float]:
        """Running, hardware frequency, sample rate, receiver frequency."""
        s = self.state
        source = s["source"]
        return s["running"], source["center_freq"], source["sample_rate"], s["receiver"]["freq"]

    def status(self, status: str, started_here: bool | None = None) -> None:
        wait_for(
            lambda: (
                self.out.status == status
                and started_here in (None, self.out.aircraft[-1]["started_here"])
            )
        )


BEFORE = (True, 100.35e6, 2.048e6, 100.1e6)
TRACKING = (True, 1090e6, 2e6, 1090e6)


@pytest.fixture
def radio(out: AircraftRecorder, tmp_path: Path) -> Iterator[Radio]:
    r = Radio(out, tmp_path)
    yield r
    r.engine.close()


def test_tracking_and_back(radio: Radio, out: AircraftRecorder) -> None:
    radio.engine.start(FM).result(5)
    radio.status("stopped")
    radio.engine.start_tracking().result(5)
    assert radio.tuned == TRACKING
    assert radio.state["source"]["gain"] == 49.6
    radio.status("live", True)
    wait_for(lambda: sum(a["latitude"] is not None for a in out.aircraft[-1]["aircraft"]) == 5, 9)
    planes = out.aircraft[-1]["aircraft"]
    assert len(planes) == 6
    assert out.aircraft[-1]["source"] == "simulated"
    radio.engine.start_tracking().result(5)  # nothing new
    radio.engine.stop_tracking().result(5)
    assert radio.tuned == BEFORE
    assert radio.state["source"]["gain"] == 30
    assert radio.state["receiver"]["squelch_db"] == -70
    radio.status("stopped", False)
    assert len(out.aircraft[-1]["aircraft"]) == 6  # the last picture
    radio.engine.stop_tracking().result(5)
    assert radio.tuned == BEFORE


def test_the_hardware_really_goes_to_1090(out: AircraftRecorder, tmp_path: Path) -> None:
    """Without a receiver there, the engine would move the hardware back to the old station."""
    fakes: list[FakeRtlSdr] = []

    def dongle(c: SourceConfig) -> SampleSource:
        fakes.append(FakeRtlSdr(callback_interval_s=0.005))
        fake = fakes[-1]
        return RtlSdrSource(
            c.center_freq, c.sample_rate, c.gain, sdr_factory=lambda: fake, read_timeout_s=1
        )

    radio = Radio(out, tmp_path, dongle, FM.model_copy(update={"kind": "rtlsdr"}))
    try:
        radio.engine.start(FM.model_copy(update={"kind": "rtlsdr"})).result(5)
        radio.engine.start_tracking().result(5)
        calls = dict(fakes[-1].calls)
        assert (calls["center_freq"], calls["sample_rate"], calls["gain"]) == (1090e6, 2e6, 49.6)
        radio.engine.stop_tracking().result(5)
        assert dict(fakes[-1].calls)["center_freq"] == 100.35e6
        assert len(fakes) == 3
        assert all(f.closed for f in fakes[:2])
        assert not any(name == "bias_tee" and on for f in fakes for name, on in f.calls)
    finally:
        radio.engine.close()


def test_a_stopped_radio_stops_again(radio: Radio) -> None:
    radio.engine.start_tracking().result(5)
    assert radio.tuned == TRACKING
    radio.engine.stop_tracking().result(5)
    assert radio.tuned == (False, *BEFORE[1:])


def test_the_radio_is_left_alone_if_used_for_something_else(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    airband = ReceiverSettings(freq=121.5e6, mode="am")
    uses: list[Callable[[], Any]] = [
        lambda: radio.engine.start(AIRBAND, airband),
        lambda: radio.engine.set_center(145e6),
        lambda: radio.engine.set_receiver(airband),
    ]
    for use in uses:
        radio.engine.start(FM, STATION).result(5)
        radio.engine.start_tracking().result(5)
        use().result(5)
        radio.status("stopped", False)
        now = radio.tuned
        assert now != BEFORE
        radio.engine.stop_tracking().result(5)
        assert radio.tuned == now


def test_small_changes_do_not_end_tracking(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.engine.start_tracking().result(5)
    radio.engine.set_receiver(ReceiverSettings(freq=1090.4e6, mode="am")).result(5)
    radio.status("live", True)
    radio.engine.stop_tracking().result(5)
    assert radio.tuned == BEFORE


def test_stopping_the_radio_ends_tracking(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.engine.start_tracking().result(5)
    radio.engine.stop().result(5)
    assert radio.tuned == (False, *BEFORE[1:])  # ready to go on with the old station
    radio.status("stopped", False)


def test_the_preset_works_without_the_command(radio: Radio, out: AircraftRecorder) -> None:
    radio.engine.start(ADSB, ReceiverSettings(freq=1090e6, mode="am")).result(5)
    radio.status("live", False)
    wait_for(lambda: bool(out.aircraft[-1]["aircraft"]))
    radio.engine.start_tracking().result(5)  # it already does
    assert not out.aircraft[-1]["started_here"]


def test_no_tracking_while_recording(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    for iq in (True, False):
        radio.engine.start_recording(iq=iq, audio=not iq).result(5)
        with pytest.raises(EngineError, match="A recording is running"):
            radio.engine.start_tracking().result(5)
        assert radio.tuned == BEFORE
        radio.engine.stop_recording().result(5)
    radio.engine.start_tracking().result(5)
    # The signal at 1090 MHz can be recorded. It isn't cut short by stopping.
    radio.engine.start_recording(iq=True, audio=False).result(5)
    with pytest.raises(EngineError, match="locked"):
        radio.engine.stop_tracking().result(5)
    assert radio.state["recording"]
    radio.status("live", True)
    radio.engine.stop_recording().result(5)
    radio.engine.stop_tracking().result(5)
    assert radio.tuned == BEFORE


def test_playing_a_recording(radio: Radio, out: AircraftRecorder) -> None:
    folder = radio.library.folder
    folder.mkdir(parents=True, exist_ok=True)
    for name, center in (("air", 1090e6), ("fm", 100e6)):
        info = SyntheticSource(2e6, center, emulate_rtlsdr=True).info()
        with SigMFRecorder.from_source_info(folder / name, info) as rec:
            rec.write(traffic())
    ids = {r["id"][:3]: r["id"] for r in radio.library.list()}
    radio.engine.start(FM).result(5)
    radio.engine.start_tracking().result(5)
    play = SourceConfig(kind="recording", recording=ids["air"])
    radio.engine.start(play).result(5)
    radio.status("playback", False)
    with pytest.raises(EngineError, match="recording is being played"):
        radio.engine.start_tracking().result(5)
    wait_for(lambda: len(out.aircraft[-1]["aircraft"]) == 6, 6)
    assert out.aircraft[-1]["source"] == "recording"
    radio.status("stopped")  # the end of the recording
    assert len(out.aircraft[-1]["aircraft"]) == 6
    with pytest.raises(EngineError, match="recording is being played"):
        radio.engine.start_tracking().result(5)
    live = SourceConfig(**radio.state["live"])
    assert live.center_freq == 100.35e6  # "Back to the radio" is not back to 1090 MHz
    radio.engine.start(play.model_copy(update={"recording": ids["fm."]})).result(5)
    time.sleep(1.2)
    assert out.status == "stopped"
    radio.engine.start(live).result(5)
    assert radio.tuned == BEFORE


def test_a_pass_interrupts_tracking(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.engine.start_tracking().result(5)
    radio.status("live", True)
    radio.engine.begin_pass(PassTarget(145.8e6)).result(5)
    assert radio.state["recording"]["iq"]
    radio.status("paused", True)
    radio.engine.end_pass().result(5)
    assert radio.tuned == TRACKING
    radio.status("live", True)
    radio.engine.stop_tracking().result(5)
    assert radio.tuned == BEFORE


def test_tracking_can_be_stopped_during_a_pass(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.engine.start_tracking().result(5)
    radio.engine.begin_pass(PassTarget(145.8e6)).result(5)
    radio.engine.stop_tracking().result(5)
    assert radio.state["recording"]["iq"]  # the pass goes on
    radio.status("stopped", False)
    with pytest.raises(EngineError, match="pass is being recorded"):
        radio.engine.start_tracking().result(5)
    radio.engine.end_pass().result(5)
    assert radio.tuned == BEFORE


def test_using_the_radio_during_a_pass_ends_tracking(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.engine.start_tracking().result(5)
    radio.engine.begin_pass(PassTarget(145.8e6)).result(5)
    radio.engine.stop_recording().result(5)
    radio.engine.start_recording(iq=False, audio=True).result(5)  # stays on this frequency
    radio.engine.end_pass().result(5)
    assert radio.tuned[1] != 1090e6
    radio.status("stopped", False)


def test_a_missing_dongle(out: AircraftRecorder, tmp_path: Path) -> None:
    plugged = False

    def dongle(c: SourceConfig) -> SampleSource:
        if not plugged:
            raise_in = RtlSdrSource(c.center_freq, c.sample_rate, sdr_factory=missing)
            return raise_in
        return SyntheticSource(c.sample_rate, c.center_freq, default_scene(), realtime=True)

    def missing() -> Any:
        raise RuntimeError("no RTL-SDR found")

    config = FM.model_copy(update={"kind": "rtlsdr"})
    radio = Radio(out, tmp_path, dongle, config)
    try:
        with pytest.raises(EngineError) as error:
            radio.engine.start_tracking().result(5)
        assert error.value.code == "no_device"
        assert radio.state["error"]["code"] == "no_device"
        assert radio.tuned == (False, *BEFORE[1:])
        radio.status("stopped", False)
        plugged = True
        radio.engine.start_tracking().result(5)
        assert radio.state["error"] is None
        radio.engine.stop_tracking().result(5)
        assert radio.tuned == (False, *BEFORE[1:])
    finally:
        radio.engine.close()


def test_unplugging_while_tracking(out: AircraftRecorder, tmp_path: Path) -> None:
    def short(c: SourceConfig) -> SampleSource:
        n = None if c.center_freq < 1e9 else 200_000
        return SyntheticSource(c.sample_rate, c.center_freq, [Tone(1e9)], num_samples=n)

    radio = Radio(out, tmp_path, short)
    try:
        radio.engine.start(FM).result(5)
        radio.engine.start_tracking().result(5)
        wait_for(lambda: radio.state["error"] is not None)
        assert radio.state["error"]["code"] == "device_lost"
        assert radio.tuned == (False, *BEFORE[1:])
        radio.status("stopped", False)
    finally:
        radio.engine.close()


def test_tracking_is_silent(radio: Radio, out: AircraftRecorder) -> None:
    """The noise at 1090 MHz isn't played to someone who was listening to a station."""
    radio.engine.start(FM).result(5)
    wait_for(lambda: any(np.frombuffer(f, np.float32, offset=16).any() for _, f in out.audio))
    radio.engine.start_tracking().result(5)
    time.sleep(0.3)
    out.audio.clear()
    wait_for(lambda: len(out.audio) > 5)
    assert not any(np.frombuffer(f, np.float32, offset=16).any() for _, f in out.audio)
    radio.engine.stop_tracking().result(5)
    time.sleep(0.3)
    out.audio.clear()
    wait_for(lambda: any(np.frombuffer(f, np.float32, offset=16).any() for _, f in out.audio))


def test_an_engine_without_a_tracker(tmp_path: Path) -> None:
    engine = Engine(Recorder(), config=FM, library=RecordingLibrary(tmp_path))
    engine.launch()
    with pytest.raises(EngineError, match="not available"):
        engine.start_tracking().result(5)
    engine.close()


# -- over the network ----------------------------------------------------------------------------
def test_new_browsers_get_the_picture() -> None:
    import asyncio

    async def check() -> list[str]:
        hub = Hub()
        hub.on_aircraft({"type": "aircraft", "aircraft": []})
        client = ClientChannel(asyncio.get_running_loop())
        hub.connect(client)
        return [m for m in await client.next_messages() if isinstance(m, str)]

    assert json.loads(asyncio.run(check())[0])["type"] == "aircraft"


def test_commands(port: int) -> None:
    with ws(port) as conn:
        assert until(conn, "aircraft")["status"] == "stopped"
        assert not request(conn, cmd="track")["ok"]
        location = {"latitude": 51.4779, "longitude": 0.0, "altitude_m": 0}
        assert request(conn, cmd="location", location=location)["ok"]
        assert request(conn, cmd="track", on=True)["ok"]
        for _ in range(10):
            state = until(conn, "aircraft")
            placed = [a for a in state["aircraft"] if a["distance_km"] is not None]
            if placed:
                break
        assert state["status"] == "live"
        here = (location["latitude"], location["longitude"])
        for a in placed:
            there = (a["latitude"], a["longitude"])
            assert a["distance_km"] == pytest.approx(distance_km(here, there), abs=0.1)
        assert request(conn, cmd="track", on=False)["ok"]
        assert request(conn, cmd="location", location=None)["ok"]


def test_the_preset_names_its_decoder() -> None:
    from radiokit.config.presets import load_presets

    summary = preset_summary(load_presets()["adsb_1090"])
    assert summary["decoder"] == "adsb"
    assert is_adsb(summary["source"]["center_freq"], summary["source"]["sample_rate"])
