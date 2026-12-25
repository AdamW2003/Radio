"""Ships in the browser interface: the list, retuning and restoring the radio (no browser)."""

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
from radiokit.adsb.cpr import distance_km
from radiokit.ais import SAMPLE_RATE, Frame, Message
from radiokit.ais import encoder as enc
from radiokit.server.aircraft import AircraftService
from radiokit.server.config import Location, SourceConfig, build_source, preset_summary
from radiokit.server.engine import Engine, EngineError, PassTarget
from radiokit.server.hub import Hub
from radiokit.server.protocol import Track, parse_command
from radiokit.server.receiver import ReceiverSettings
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.scan import ScanService
from radiokit.server.scanplan import BANDS
from radiokit.server.ships import ShipService, is_ais
from radiokit.server.workers import IqBlock
from radiokit.sinks import SigMFRecorder
from radiokit.sources import RtlSdrSource, SyntheticSource, Tone
from radiokit.sources.base import SampleSource
from radiokit.sources.synthetic import default_scene
from test_ais import LONG, scene
from test_server_aircraft import AIRBAND, BEFORE, FM, GREENWICH, STATION, AircraftRecorder, Clock
from test_server_aircraft import TRACKING as AIRCRAFT
from test_server_engine import wait_for
from test_server_web import port, request, static, until, ws

__all__ = ["port", "static"]  # fixtures

SHIP, BOAT, BUOY = 900_000_001, 900_000_002, 999_000_001
SHIPS = (True, 162e6, 288e3, 161.975e6)
FS = int(SAMPLE_RATE)


class ShipRecorder(AircraftRecorder):
    """Also remembers what is said about ships and scanning, and when."""

    def __init__(self) -> None:
        super().__init__()
        self.ships: list[dict[str, Any]] = []
        self.ship_times: list[float] = []
        self.scans: list[dict[str, Any]] = []

    def on_ships(self, state: dict[str, Any]) -> None:
        json.dumps(state)
        self.ship_times.append(time.monotonic())
        self.ships.append(state)

    def on_scan(self, state: dict[str, Any]) -> None:
        self.scans.append(state)


@pytest.fixture
def out() -> ShipRecorder:
    return ShipRecorder()


# -- the list ------------------------------------------------------------------------------------
class Setup:
    """The service without an engine, at a time of the test's choosing."""

    def __init__(self, out: ShipRecorder) -> None:
        self.clock = Clock()
        self.place: Location | None = None
        self.service = ShipService(out, lambda: self.place, self.clock)
        self.service.launch()
        self.index = 0
        self.service.begin("rtlsdr", True)
        self.service.set_status("live", True)
        self.settle()

    def feed(self, iq: np.ndarray, center: float = 162e6, rate: float = FS) -> None:
        self.service.offer(IqBlock(iq, self.index, center, rate, 1))
        self.index += iq.size
        self.settle()

    def hear(self, *messages: bytes, after: float = 0.0) -> None:
        """Messages without their signal."""
        self.clock.now += after
        for data in messages:
            m = Message.parse(data)
            assert m is not None
            self.service._update((Frame(0, "A", data, -20.0, 0.0), m), self.clock.now)

    def settle(self) -> None:
        done = threading.Event()
        self.service._worker.call(done.set)
        assert done.wait(10)
        assert self.service._worker.errors == 0

    @property
    def list(self) -> dict[str, dict[str, Any]]:
        return {s["mmsi"]: s for s in self.service.state()["ships"]}

    @property
    def one(self) -> dict[str, Any]:
        (ship,) = self.list.values()
        return ship


@pytest.fixture
def setup(out: ShipRecorder) -> Iterator[Setup]:
    s = Setup(out)
    yield s
    s.service.close()


def at(lat: float, lon: float = 3.0, speed: float = 10.0, **more: Any) -> bytes:
    return enc.class_a_message(SHIP, lat, lon, speed_kn=speed, status=more.pop("status", 0), **more)


def test_messages_are_put_together(setup: Setup) -> None:
    setup.feed(scene([(2000, "A", at(51.5, course=90, heading=92))], size=60_000))
    s = setup.one
    assert (s["mmsi"], s["kind"], s["station"], s["messages"]) == ("900000001", "ship", "A", 1)
    assert (s["latitude"], s["longitude"], s["speed_kn"]) == (51.5, 3.0, 10.0)
    assert (s["course"], s["heading"], s["status"]) == (90, 92, "under way using engine")
    for unknown in (
        "name", "callsign", "imo", "destination", "eta", "ship_type", "length_m", "beam_m",
        "draught_m", "virtual", "off_position", "turning", "altitude_m", "distance_km",
        "bearing_deg",
    ):  # fmt: skip
        assert s[unknown] is None, unknown  # never 0 or empty
    assert s["signal_db"] == pytest.approx(-20, abs=1)

    # The name comes later, on the other channel, and stays when the ship goes on.
    setup.feed(scene([(2000, "B", LONG)], size=60_000))
    setup.hear(at(51.501), after=10)
    s = setup.one
    assert (s["name"], s["callsign"], s["destination"]) == ("INVENTED SHIP", "TEST1", "NOWHERE")
    assert (s["length_m"], s["beam_m"], s["messages"], s["latitude"]) == (18, 18, 3, 51.501)
    state = setup.service.state()
    assert state["types"] == {"1": 2, "5": 1}
    assert state["messages"] == 3


def test_empty_static_data_does_not_erase_a_name(setup: Setup) -> None:
    setup.hear(LONG, enc.static_a_message(SHIP))
    assert setup.one["name"] == "INVENTED SHIP"
    setup.hear(enc.static_a_message(SHIP, name="RENAMED"))
    assert setup.one["name"] == "RENAMED"


def test_class_b(setup: Setup) -> None:
    a, b = enc.static_b_messages(
        BOAT, name="TEST BOAT", callsign="X1", ship_type=36, size=(5, 5, 2, 2)
    )
    setup.hear(b)
    assert (setup.one["ship_type"], setup.one["name"]) == ("sailing vessel", None)
    setup.hear(a, enc.class_b_message(BOAT, 51, 3, speed_kn=5))
    s = setup.one
    assert (s["name"], s["station"], s["length_m"], s["status"]) == ("TEST BOAT", "B", 10, None)


def test_other_senders(setup: Setup) -> None:
    setup.hear(
        enc.base_message(2_000_001, 51, 3),
        enc.aid_message(BUOY, 51, 3, name="BUOY", aid_type=30, virtual=True),
        enc.rescue_aircraft_message(111_900_001, 51, 3, altitude_m=100, speed_kn=120),
        enc.class_a_message(970_000_001, 51, 3, status=14),
    )
    kinds = {m: s["kind"] for m, s in setup.list.items()}
    assert kinds == {
        "002000001": "base", "999000001": "aid", "111900001": "sar", "970000001": "beacon",
    }  # fmt: skip
    buoy = setup.list["999000001"]
    assert (buoy["ship_type"], buoy["virtual"], buoy["name"]) == ("special mark", True, "BUOY")
    assert setup.list["111900001"]["altitude_m"] == 100


def test_types_that_are_not_read_are_only_counted(setup: Setup) -> None:
    other = enc.pack((8, 6), (0, 2), (SHIP, 30), (-1, 130))
    setup.hear(other)
    assert setup.list == {}
    setup.hear(at(51), other)
    assert setup.service.state()["types"] == {"1": 1, "8": 2}
    assert setup.one["messages"] == 2


def test_a_position_that_is_not_available(setup: Setup) -> None:
    setup.hear(enc.class_a_message(SHIP, status=5))
    s = setup.one
    assert (s["latitude"], s["longitude"], s["position_s"], s["trail"]) == (None, None, None, [])
    assert (s["speed_kn"], s["course"], s["heading"]) == (None, None, None)


# How long after its last message a sender fades and leaves.
REMOVAL = {
    "under way": (at(51), 120, 600),
    "at anchor": (at(51, speed=0, status=1), 600, 1800),
    "moored": (at(51, speed=0, status=5), 600, 1800),
    "status unknown": (at(51, status=15), 600, 1800),
    "only a name": (LONG, 600, 1800),
    "class B moving": (enc.class_b_message(BOAT, 51, 3, speed_kn=5), 120, 600),
    "class B still": (enc.class_b_message(BOAT, 51, 3, speed_kn=0.4), 600, 1800),
    "buoy": (enc.aid_message(BUOY, 51, 3), 600, 1800),
    "base station": (enc.base_message(2_000_001, 51, 3), 120, 600),
    "rescue aircraft": (enc.rescue_aircraft_message(111_900_001, 51, 3), 120, 600),
}


@pytest.mark.parametrize("name", REMOVAL)
def test_fading_and_leaving(setup: Setup, name: str) -> None:
    message, fade, remove = REMOVAL[name]
    setup.hear(message)
    setup.clock.now += fade
    assert not setup.one["stale"]
    setup.clock.now += 1
    assert setup.one["stale"]
    setup.clock.now += remove - fade - 1
    assert setup.one["seen_s"] == remove
    setup.clock.now += 1
    assert setup.list == {}


def test_an_anchored_ship_stays_between_its_reports(setup: Setup) -> None:
    for _ in range(10):
        setup.hear(at(51, speed=0, status=1), after=180)
        setup.clock.now += 179
        assert not setup.one["stale"]
        setup.clock.now -= 179


def test_an_old_position_is_forgotten(setup: Setup) -> None:
    setup.hear(at(51))
    for _ in range(3):
        setup.hear(LONG, after=250)
    assert (setup.one["latitude"], setup.one["trail"]) == (None, [])


def test_impossible_positions(setup: Setup) -> None:
    setup.hear(at(51))
    setup.hear(at(55), after=10)
    assert setup.one["latitude"] == 51  # one wrong position
    setup.hear(at(51.001), after=10)
    setup.hear(at(55), after=10)
    assert setup.one["latitude"] == 51.001  # and another one
    # Two in a row that agree: the first was wrong, and the ship isn't locked out.
    setup.hear(at(55.0005), after=10)
    assert setup.one["latitude"] == 55.0005
    assert setup.one["trail"] == [[55.0005, 3.0]]
    # Wrong ones that don't agree with each other change nothing.
    for lat in (10, 20, 30, 40):
        setup.hear(at(lat), after=10)
    assert setup.one["latitude"] == 55.0005


def test_an_anchored_ship_whose_first_position_was_wrong(setup: Setup) -> None:
    setup.hear(at(10, speed=0, status=1))
    setup.hear(at(51, speed=0, status=1), after=180)
    setup.hear(at(51, speed=0, status=1), after=180)
    assert setup.one["latitude"] == 51


def test_fast_ones_are_believed(setup: Setup) -> None:
    for i in range(20):  # 45 knots
        setup.hear(at(51 + i * 45 * 1.852 / 111.2 / 360, speed=45), after=10)
    assert setup.one["latitude"] == pytest.approx(51.0396, abs=1e-3)
    for i in range(20):  # 250 knots
        lat = 51 + i * 250 * 1.852 / 111.2 / 360
        setup.hear(enc.rescue_aircraft_message(111_900_001, lat, 3), after=10)
        assert setup.list["111900001"]["latitude"] == pytest.approx(lat, abs=1e-5)


def test_trails_are_short_and_only_for_what_moves(setup: Setup) -> None:
    for i in range(1000):
        setup.hear(at(51 + i / 2000), at_anchor(i), after=10)
    trail = setup.list["900000001"]["trail"]
    assert len(trail) == 40
    assert trail == sorted(trail)
    assert len(setup.list["900000002"]["trail"]) == 1


def at_anchor(i: int) -> bytes:
    return enc.class_a_message(BOAT, 51 + (i % 3) * 1e-5, 3, speed_kn=0, status=1)


def test_the_list_and_its_message_are_bounded(setup: Setup) -> None:
    # The most there can be of everything.
    text = '"' * 20
    for i in range(400):
        mmsi = 900_000_000 + i
        static = enc.static_a_message(
            mmsi, name=text, callsign='"' * 7, destination=text, ship_type=59, imo=9074729,
            size=(511, 511, 63, 63), draught_m=25.5, eta=(12, 31, 23, 59),
        )  # fmt: skip
        setup.hear(static, after=0.01)
    for step in range(45):
        for i in range(100, 400):
            setup.hear(
                enc.class_a_message(900_000_000 + i, -51.12345 - step / 1000, -151.12345, status=3)
            )
        setup.clock.now += 31
    assert len(setup.list) == 300
    assert "900000000" not in setup.list
    assert all(len(s["trail"]) == 40 for s in setup.list.values())
    assert len(json.dumps(setup.service.state())) < 600_000


def test_the_picture_stays_when_tracking_stops(setup: Setup) -> None:
    setup.hear(at(51), after=3)
    setup.service.set_status("stopped", False)
    before = setup.service.state()
    setup.clock.now += 10_000
    assert setup.service.state() == before
    setup.place = GREENWICH
    assert setup.one["distance_km"] == pytest.approx(distance_km((51.4779, 0), (51, 3)), abs=0.1)
    setup.service.set_status("live", True)
    assert setup.list == {}


def test_the_location_is_neither_sent_nor_logged(
    setup: Setup, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    setup.place = Location(latitude=12.3456, longitude=65.4321)
    setup.feed(scene([(2000, "A", at(51))], size=60_000))
    text = json.dumps(setup.service.state()) + caplog.text
    assert "12.34" not in text and "65.43" not in text
    assert "900000001" not in caplog.text


def test_other_blocks_are_ignored(setup: Setup) -> None:
    iq = scene([(2000, "A", at(51))], size=60_000)
    for center, rate in ((162e6, 250e3), (162.025e6, 288e3), (100e6, 288e3)):
        assert not is_ais(center, rate)
        setup.feed(iq, center, rate)
    assert setup.list == {}


def test_a_gap_between_blocks_does_not_join_messages(setup: Setup) -> None:
    iq = scene([(2000, "A", at(51))], size=60_000)
    setup.feed(iq[:5000])
    setup.index += 10_000
    setup.feed(iq[5000:])
    assert setup.list == {}
    setup.feed(iq[:5000])
    setup.feed(iq[5000:])
    assert setup.list


def test_the_last_message_of_a_stream(setup: Setup) -> None:
    setup.feed(scene([(2000, "A", at(51))], size=12_000))
    assert setup.list == {}  # a longer message could still be coming
    setup.service.end()
    setup.settle()
    assert setup.list


def test_at_most_one_message_a_second(setup: Setup, out: ShipRecorder) -> None:
    end = time.monotonic() + 3.3
    while time.monotonic() < end:
        with setup.service._lock:
            setup.hear(at(51), after=0.02)
        setup.service.set_status("live", bool(len(out.ship_times) % 2))
        time.sleep(0.01)
    assert 3 <= len(out.ship_times) <= 5
    assert np.diff(out.ship_times).min() > 0.95


def test_a_slow_decoder_does_not_hold_up_the_engine(setup: Setup) -> None:
    hold = threading.Event()
    setup.service._worker.call(lambda: hold.wait(10) and None)
    block = IqBlock(np.zeros(8192, np.complex64), 0, 162e6, 288e3, 1)
    t0 = time.perf_counter()
    for _ in range(2000):
        setup.service.offer(block)
    assert time.perf_counter() - t0 < 1
    assert len(setup.service._worker._queue) <= 257
    hold.set()


# -- the radio -----------------------------------------------------------------------------------
class Radio:
    """An engine that can track aircraft and ships, and scan."""

    def __init__(
        self,
        out: ShipRecorder,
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
        )
        self.engine.launch()

    def track(self, what: Any = "ships") -> None:
        self.engine.start_tracking(what).result(5)

    def stop(self, what: Any = "ships") -> None:
        self.engine.stop_tracking(what).result(5)

    @property
    def state(self) -> dict[str, Any]:
        return self.out.states[-1]

    @property
    def tuned(self) -> tuple[bool, float, float, float]:
        s = self.state
        source = s["source"]
        return s["running"], source["center_freq"], source["sample_rate"], s["receiver"]["freq"]

    def status(self, status: str, started_here: bool | None = None) -> None:
        wait_for(
            lambda: (
                bool(self.out.ships)
                and self.out.ships[-1]["status"] == status
                and started_here in (None, self.out.ships[-1]["started_here"])
            )
        )


@pytest.fixture
def radio(out: ShipRecorder, tmp_path: Path) -> Iterator[Radio]:
    r = Radio(out, tmp_path)
    yield r
    r.engine.close()


def test_tracking_and_back(radio: Radio, out: ShipRecorder) -> None:
    radio.engine.start(FM).result(5)
    radio.status("stopped")
    radio.track()
    assert radio.tuned == SHIPS
    assert radio.state["source"]["gain"] == 40
    radio.status("live", True)
    wait_for(lambda: {"TEST FERRY", None} <= {s["name"] for s in out.ships[-1]["ships"]}, 9)
    assert len(out.ships[-1]["ships"]) >= 6
    assert out.ships[-1]["source"] == "simulated"
    radio.track()  # nothing new
    radio.stop()
    assert radio.tuned == BEFORE
    assert radio.state["source"]["gain"] == 30
    assert radio.state["receiver"]["squelch_db"] == -70
    assert radio.state["receiver"]["mode"] == "wbfm"
    radio.status("stopped", False)
    assert len(out.ships[-1]["ships"]) >= 6  # the last picture
    radio.stop()
    assert radio.tuned == BEFORE


def test_what_the_dongle_is_told(out: ShipRecorder, tmp_path: Path) -> None:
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
        assert (calls["center_freq"], calls["sample_rate"]) == (162e6, 288e3)
        assert calls["gain"] == pytest.approx(40, abs=1.5)
        radio.stop()
        assert dict(fakes[-1].calls)["center_freq"] == 100.35e6
        assert not any(name == "bias_tee" and on for f in fakes for name, on in f.calls)
    finally:
        radio.engine.close()


def test_a_stopped_radio_stops_again(radio: Radio) -> None:
    radio.track()
    assert radio.tuned == SHIPS
    radio.stop()
    assert radio.tuned == (False, *BEFORE[1:])


def test_switching_between_all_three(radio: Radio, out: ShipRecorder) -> None:
    radio.engine.start(FM).result(5)

    def scan() -> None:
        radio.engine.start_scanning(BANDS["airband"], 10).result(5)

    def doing() -> tuple[bool, bool, bool]:
        return (
            out.ships[-1]["started_here"],
            out.aircraft[-1]["started_here"],
            radio.state["scanning"],
        )

    start = {"ships": radio.track, "aircraft": lambda: radio.track("aircraft"), "scan": scan}
    stop = {
        "ships": radio.stop,
        "aircraft": lambda: radio.stop("aircraft"),
        "scan": lambda: radio.engine.stop_scanning().result(5),
    }
    # Every change from one to another.
    order = ["ships", "aircraft", "ships", "scan", "aircraft", "scan", "ships"]
    for what in order:
        start[what]()
        expected = (what == "ships", what == "aircraft", what == "scan")
        wait_for(lambda expected=expected: doing() == expected)  # type: ignore[misc]
        if what != "scan":
            assert radio.tuned == {"ships": SHIPS, "aircraft": AIRCRAFT}[what]
    # Stopping what isn't running changes nothing.
    stop["aircraft"]()
    stop["scan"]()
    assert radio.tuned == SHIPS
    stop["ships"]()
    assert radio.tuned == BEFORE
    assert radio.state["source"]["gain"] == 30
    for last in ("aircraft", "scan"):
        start["ships"]()
        start[last]()
        stop[last]()
        assert radio.tuned == BEFORE


def test_the_radio_is_left_alone_if_used_for_something_else(radio: Radio) -> None:
    airband = ReceiverSettings(freq=121.5e6, mode="am")
    uses: list[Callable[[], Any]] = [
        lambda: radio.engine.start(AIRBAND, airband),
        lambda: radio.engine.set_center(145e6),
        lambda: radio.engine.set_receiver(airband),
        lambda: radio.engine.start(
            SourceConfig(kind="simulated", center_freq=1090e6, sample_rate=2e6)
        ),
    ]
    for use in uses:
        radio.engine.start(FM, STATION).result(5)
        radio.track()
        use().result(5)
        radio.status("stopped", False)
        now = radio.tuned
        assert now != BEFORE
        radio.stop()
        assert radio.tuned == now


def test_the_other_channel_can_be_chosen(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.track()
    radio.engine.set_receiver(ReceiverSettings(freq=162.025e6, mode="nbfm")).result(5)
    radio.status("live", True)
    radio.stop()
    assert radio.tuned == BEFORE


def test_stopping_the_radio_ends_tracking(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.track()
    radio.engine.stop().result(5)
    assert radio.tuned == (False, *BEFORE[1:])
    radio.status("stopped", False)


def test_the_preset_works_without_the_command(radio: Radio, out: ShipRecorder) -> None:
    from radiokit.config.presets import load_presets

    summary = preset_summary(load_presets()["ais"])
    assert summary["decoder"] == "ais"
    source = summary["source"]
    assert is_ais(source["center_freq"], source["sample_rate"])
    # As the page does it. Nothing moves the hardware away from the middle of the two channels.
    config = SourceConfig(**{**source, "kind": "simulated"})
    assert summary["receiver"] is None
    radio.engine.start(config, ReceiverSettings(freq=summary["freq"])).result(5)
    radio.status("live", False)
    wait_for(lambda: bool(out.ships[-1]["ships"]))
    radio.track()  # it already does
    assert not out.ships[-1]["started_here"]


def test_no_tracking_while_recording(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    for iq in (True, False):
        radio.engine.start_recording(iq=iq, audio=not iq).result(5)
        with pytest.raises(EngineError, match=r"A recording is running.*tracking ships"):
            radio.track()
        assert radio.tuned == BEFORE
        radio.engine.stop_recording().result(5)
    radio.track()
    radio.engine.start_recording(iq=True, audio=False).result(5)
    with pytest.raises(EngineError, match="locked"):
        radio.stop()
    radio.engine.stop_recording().result(5)
    radio.stop()
    assert radio.tuned == BEFORE


def test_playing_a_recording(radio: Radio, out: ShipRecorder) -> None:
    folder = radio.library.folder
    folder.mkdir(parents=True, exist_ok=True)
    source = SyntheticSource(288e3, 162e6, default_scene(), emulate_rtlsdr=True)
    with SigMFRecorder.from_source_info(folder / "sea", source.info()) as rec:
        rec.write(source.generate(round(3.6 * FS)))
    (recording,) = (r["id"] for r in radio.library.list())
    radio.engine.start(FM).result(5)
    radio.track()
    radio.engine.start(SourceConfig(kind="recording", recording=recording)).result(5)
    radio.status("playback", False)
    with pytest.raises(EngineError, match=r"recording is being played.*track ships"):
        radio.track()
    radio.status("stopped")  # the end of the recording
    wait_for(lambda: len(out.ships[-1]["ships"]) == 8)  # also the message that it ends with
    assert out.ships[-1]["source"] == "recording"
    live = SourceConfig(**radio.state["live"])
    radio.engine.start(live).result(5)
    assert radio.tuned == BEFORE


def test_a_pass_interrupts_tracking(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.track()
    radio.status("live", True)
    radio.engine.begin_pass(PassTarget(145.8e6)).result(5)
    assert radio.state["recording"]["iq"]
    radio.status("paused", True)
    with pytest.raises(EngineError, match="pass is being recorded"):
        radio.track("aircraft")
    radio.engine.end_pass().result(5)
    assert radio.tuned == SHIPS
    radio.status("live", True)
    radio.stop()
    assert radio.tuned == BEFORE


def test_tracking_can_be_stopped_during_a_pass(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.track()
    radio.engine.begin_pass(PassTarget(145.8e6)).result(5)
    radio.stop()
    assert radio.state["recording"]["iq"]  # the pass goes on
    radio.status("stopped", False)
    radio.engine.end_pass().result(5)
    assert radio.tuned == BEFORE


def test_using_the_radio_during_a_pass_ends_tracking(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.track()
    radio.engine.begin_pass(PassTarget(145.8e6)).result(5)
    radio.engine.stop_recording().result(5)
    radio.engine.start_recording(iq=False, audio=True).result(5)
    radio.engine.end_pass().result(5)
    assert radio.tuned[1] != 162e6
    radio.status("stopped", False)


def test_a_missing_dongle(out: ShipRecorder, tmp_path: Path) -> None:
    def missing() -> Any:
        raise RuntimeError("no RTL-SDR found")

    def dongle(c: SourceConfig) -> SampleSource:
        return RtlSdrSource(c.center_freq, c.sample_rate, sdr_factory=missing)

    radio = Radio(out, tmp_path, dongle, FM.model_copy(update={"kind": "rtlsdr"}))
    try:
        with pytest.raises(EngineError) as error:
            radio.track()
        assert error.value.code == "no_device"
        assert radio.state["error"]["code"] == "no_device"
        assert radio.tuned == (False, *BEFORE[1:])
        radio.status("stopped", False)
    finally:
        radio.engine.close()


def test_unplugging_while_tracking(out: ShipRecorder, tmp_path: Path) -> None:
    def short(c: SourceConfig) -> SampleSource:
        n = 100_000 if c.center_freq == 162e6 else None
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


def test_tracking_is_silent(radio: Radio, out: ShipRecorder) -> None:
    radio.engine.start(FM).result(5)
    radio.track()
    time.sleep(0.3)
    out.audio.clear()
    wait_for(lambda: len(out.audio) > 5)
    assert not any(np.frombuffer(f, np.float32, offset=16).any() for _, f in out.audio)


def test_an_engine_without_ships(out: ShipRecorder, tmp_path: Path) -> None:
    engine = Engine(
        out, config=FM, library=RecordingLibrary(tmp_path), aircraft=AircraftService(out)
    )
    engine.launch()
    with pytest.raises(EngineError, match="Tracking ships is not available"):
        engine.start_tracking("ships").result(5)
    engine.close()


# -- over the network ----------------------------------------------------------------------------
def test_new_browsers_get_the_picture() -> None:
    hub = Hub()
    hub.on_ships({"type": "ships", "ships": []})
    assert "ships" in hub._current


def test_the_command_is_checked() -> None:
    def track(**fields: Any) -> Any:
        return parse_command(json.dumps({"cmd": "track", "id": 1, **fields}))

    assert track(on=True) == Track(cmd="track", id=1, on=True, what="aircraft")
    assert track(on=True, what="ships").what == "ships"
    with pytest.raises(ValueError):
        track(on=True, what="submarines")


def test_from_a_browser(port: int) -> None:
    with ws(port) as conn:
        assert until(conn, "ships")["status"] == "stopped"
        location = {"latitude": 51.4779, "longitude": 0.0, "altitude_m": 0}
        assert request(conn, cmd="location", location=location)["ok"]
        assert request(conn, cmd="track", on=True, what="ships")["ok"]
        for _ in range(10):
            state = until(conn, "ships")
            placed = [s for s in state["ships"] if s["distance_km"] is not None]
            if placed:
                break
        assert state["status"] == "live"
        for s in placed:
            there = (s["latitude"], s["longitude"])
            assert s["distance_km"] == pytest.approx(distance_km((51.4779, 0), there), abs=0.1)
        assert request(conn, cmd="track", on=False, what="ships")["ok"]
        assert request(conn, cmd="location", location=None)["ok"]
