"""Sensors in the browser interface: the list, one's own, retuning the radio (no browser)."""

from __future__ import annotations

import json
import logging
import os
import stat
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")

import fake_rtl433
from fake_rtlsdr import FakeRtlSdr
from radiokit.sensors import BANDS, custom_band, rtl433
from radiokit.sensors.bands import RATE
from radiokit.sensors.message import parse
from radiokit.server import tracking
from radiokit.server.config import SourceConfig, build_source
from radiokit.server.engine import Engine, EngineError, PassTarget
from radiokit.server.protocol import SetSensor, Track, parse_command
from radiokit.server.receiver import ReceiverSettings
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.sensors import SensorError, SensorService
from radiokit.server.ships import ShipService
from radiokit.server.workers import IqBlock
from radiokit.sinks import SigMFRecorder
from radiokit.sources import RtlSdrSource
from radiokit.sources.base import SampleSource
from test_sensors import alive, signal_of
from test_server_aircraft import BEFORE, FM, STATION, Clock
from test_server_engine import wait_for
from test_server_ships import SHIPS, ShipRecorder
from test_server_web import get, port, request, static, until, ws

__all__ = ["port", "static"]  # fixtures

BAND = BANDS["433"]
SENSORS = (True, BAND.center, RATE, BAND.freq)
TYRE, THERMOMETER = fake_rtl433.TYRE, fake_rtl433.THERMOMETER
#: Everything at once, over and over, and with less waiting than in the simulated traffic.
BUSY = [(0.05, 0.5, TYRE), (0.05, 0.5, THERMOMETER)]


class SensorRecorder(ShipRecorder):
    """Also remembers what is said about sensors."""

    def __init__(self) -> None:
        super().__init__()
        self.sensors: list[dict[str, Any]] = []

    def on_sensors(self, state: dict[str, Any]) -> None:
        json.dumps(state)
        self.sensors.append(state)

    def said(self, status: str, sensors: int) -> bool:
        """Whether this is what browsers were told last."""
        last = self.sensors[-1] if self.sensors else {"status": None, "sensors": []}
        return (last["status"], len(last["sensors"])) == (status, sensors)


@pytest.fixture
def out() -> SensorRecorder:
    return SensorRecorder()


@pytest.fixture
def program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    return fake_rtl433.install(tmp_path / "bin", traffic=BUSY)


@pytest.fixture
def without_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rtl433, "find", lambda: None)


# -- the list ------------------------------------------------------------------------------------
class Setup:
    """The service without an engine, at a time of the test's choosing."""

    def __init__(self, out: SensorRecorder, folder: Path) -> None:
        self.clock = Clock()
        self.file = folder / "config" / "sensors.json"
        self.service = SensorService(out, self.file, self.clock)
        self.service.launch()
        self.index = 0
        self.service.begin("rtlsdr", True)
        self.service.set_status("live", True)
        self.settle()

    def feed(self, seconds: float) -> None:
        iq = signal_of(seconds)
        self.service.offer(IqBlock(iq, self.index, BAND.center, RATE, 1))
        self.index += iq.size
        self.settle()

    def hear(self, message: dict[str, Any], after: float = 0.0, **changes: Any) -> None:
        """A message without its signal."""
        self.clock.now += after
        m = parse(json.dumps(message | changes))
        assert m is not None
        self.service._update(m, self.clock.now)

    def settle(self) -> None:
        done = threading.Event()
        self.service._worker.call(done.set)
        assert done.wait(10)
        assert self.service._worker.errors == 0

    @property
    def list(self) -> dict[str, dict[str, Any]]:
        return {f"{s['model']} {s['id']}": s for s in self.service.state()["sensors"]}

    @property
    def one(self) -> dict[str, Any]:
        (sensor,) = self.list.values()
        return sensor

    def own(self, **settings: Any) -> None:
        self.service.set_own(self.one["key"], {"mine": True} | settings)


@pytest.fixture
def setup(out: SensorRecorder, tmp_path: Path) -> Iterator[Setup]:
    s = Setup(out, tmp_path)
    yield s
    s.service.close()


def test_a_sensor(setup: Setup) -> None:
    setup.hear(TYRE)
    s = setup.one
    assert (s["model"], s["id"], s["channel"], s["type"]) == ("Ford", "f0000001", None, "tyre")
    values = {r["name"]: (r["label"], r["value"], r["unit"]) for r in s["readings"]}
    assert values == {
        "pressure": ("Pressure", 2.396, "bar"), "temperature": ("Temperature", 21, "°C"),
    }  # fmt: skip
    assert s["flags"] == [{"label": "Moving", "on": True, "matters": False}]
    assert (s["battery"], s["battery_low"], s["checked"]) == (None, None, "CHECKSUM")
    assert (s["transmissions"], s["interval_s"], s["seen_s"]) == (1, None, 0)
    assert (s["mine"], s["name"], s["warnings"]) == (False, "", [])
    assert "8b4d46" not in json.dumps(setup.service.state())


def test_sensors_are_told_apart_by_model_number_and_channel(setup: Setup) -> None:
    for changes in ({}, {"id": 91}, {"channel": 2}, {"model": "Other"}, {"id": None}):
        setup.hear(THERMOMETER, **changes)
    assert len(setup.service.state()["sensors"]) == 5
    assert len({s["key"] for s in setup.service.state()["sensors"]}) == 5


def test_repetitions_are_one_transmission(setup: Setup) -> None:
    for _ in range(5):
        for _ in range(4):
            setup.hear(TYRE, after=0.1)
        setup.clock.now += 29.6
    s = setup.one
    assert s["transmissions"] == 5
    assert s["interval_s"] == 30
    [pressure, _] = setup.service.history(s["key"]) or []
    assert len(pressure["points"]) == 5
    assert setup.service.state()["messages"] == 20


def test_the_usual_interval_survives_missed_messages(setup: Setup) -> None:
    for after in (0, 48, 48, 96, 48, 48, 144, 48):
        setup.hear(THERMOMETER, after=after)
    assert setup.one["interval_s"] == 48


def test_messages_of_a_weather_station_are_put_together(setup: Setup) -> None:
    base = {"model": "Station", "id": 1}
    setup.hear(base, temperature_C=11.0, battery_ok=1)
    setup.hear(base, after=12, wind_avg_m_s=5, rain_mm=3.2)
    s = setup.one
    assert {r["name"]: r["seen_s"] for r in s["readings"]} == {
        "temperature": 12, "wind_avg": 0, "rain": 0,
    }  # fmt: skip
    assert (s["type"], s["battery"]) == ("weather", 1)


def test_fading_and_leaving(setup: Setup) -> None:
    setup.hear(TYRE)
    setup.clock.now += 300
    assert not setup.one["stale"]
    setup.clock.now += 1
    assert setup.one["stale"]
    setup.clock.now += 299
    assert setup.one["seen_s"] == 600
    setup.clock.now += 1
    assert setup.list == {}


def test_one_that_sends_often_fades_sooner(setup: Setup) -> None:
    for _ in range(5):
        setup.hear(THERMOMETER, after=30)
    setup.clock.now += 91
    assert setup.one["stale"]


def test_those_of_others_leave_even_when_not_listening(setup: Setup) -> None:
    setup.hear(TYRE)
    setup.service.set_status("stopped", False)
    assert setup.one
    setup.clock.now += 601
    assert setup.list == {}
    assert setup.service.history(setup.service._items.get("x") or "x") is None  # type: ignore[arg-type]


def test_everything_is_bounded(setup: Setup) -> None:
    many = {f"temperature_{i}_C": 12.34 for i in range(35)}
    for step in range(130):
        for i in range(3):
            setup.hear({"model": "M" * 64, "id": i, **many}, after=5)
        setup.hear({"model": "Changes", "id": 1, f"rain_{step}_mm": 1, f"note{step}": "x" * 64})
    for i in range(400):
        setup.hear({"model": "M" * 64, "id": f"{i:032}", **many}, after=0.01)
    state = setup.service.state()
    assert len(state["sensors"]) == 200
    assert len(json.dumps(state)) < 1_500_000
    for sensor in setup.service._items.values():
        assert len(sensor.readings) <= 40
        assert len(sensor.others) <= 40
        assert len(sensor.history) <= 8
        assert all(len(points) <= 120 for points in sensor.history.values())


def test_history_keeps_all_of_the_time(setup: Setup) -> None:
    for i in range(1000):
        setup.hear(THERMOMETER, after=30, temperature_C=i / 10)
    [temperature, humidity] = setup.service.history(setup.one["key"]) or []
    assert (temperature["name"], temperature["unit"]) == ("temperature", "°C")
    assert humidity["label"] == "Humidity"
    times, values = zip(*temperature["points"], strict=True)
    assert 60 <= len(values) <= 120
    assert (values[0], values[-1]) == (0, 99.9)
    assert list(times) == sorted(times)
    assert times[-1] == pytest.approx(time.time(), abs=5)
    assert times[-1] - times[0] == pytest.approx(999 * 30, abs=1)
    assert setup.service.history("0" * 12) is None


# -- one's own -----------------------------------------------------------------------------------
def test_nothing_of_others_is_stored_or_logged(
    setup: Setup, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    setup.hear(TYRE)
    setup.hear(THERMOMETER)
    key = setup.list["Nexus-TH 90"]["key"]
    setup.service.set_own(key, {"name": "Garden", "mine": True})
    setup.service.close()
    written = "".join(p.read_text() for p in tmp_path.rglob("*") if p.is_file())
    assert "Garden" in written
    for theirs in ("f0000001", "Ford", setup.list["Ford f0000001"]["key"]):
        assert theirs not in written
        assert theirs not in caplog.text
    assert "18.5" not in written  # nor what one's own measures


def test_what_was_heard_before_is_never_shown_as_live(
    setup: Setup, out: SensorRecorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A name given to it then would be lost, because the server has begun a new list."""
    monkeypatch.setattr(tracking, "_PUBLISH_INTERVAL_S", 0.01)
    setup.hear(TYRE)
    setup.service.set_status("stopped", False)
    wait_for(lambda: out.said("stopped", 1))
    before = len(out.sensors)

    busy = threading.Event()
    setup.service._worker.call(lambda: busy.wait(10) and None)
    setup.service.begin("rtlsdr", True)
    setup.service.set_status("live", True)
    time.sleep(0.2)  # many times what the list needs to be sent
    assert out.sensors[before:] == []
    busy.set()
    wait_for(lambda: out.said("live", 0))
    assert all(s["sensors"] == [] for s in out.sensors[before:])


def test_tuning_in_later_begins_a_new_list_first(
    setup: Setup, out: SensorRecorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tracking, "_PUBLISH_INTERVAL_S", 0.01)
    setup.hear(TYRE)
    setup.service.set_status("stopped", False)
    setup.service.begin("rtlsdr", False)  # elsewhere
    setup.settle()
    wait_for(lambda: out.said("stopped", 1))
    before = len(out.sensors)
    setup.service.set_status("live", False)
    time.sleep(0.2)
    assert out.sensors[before:] == []
    setup.feed(0.1)
    wait_for(lambda: out.said("live", 0))
    assert all(s["sensors"] == [] for s in out.sensors[before:])


def test_naming_and_marking(setup: Setup, out: SensorRecorder) -> None:
    setup.hear(TYRE)
    setup.own(name=" Front\x1b left\n ", min_pressure_bar=2.0)
    s = setup.one
    assert (s["name"], s["mine"], s["min_pressure_bar"]) == ("Front left", True, 2.0)
    assert stat.S_IMODE(setup.file.stat().st_mode) == 0o600
    stored = json.loads(setup.file.read_text())["sensors"]
    assert [(e["model"], e["id"], e["name"]) for e in stored] == [
        ("Ford", "f0000001", "Front left")
    ]

    # It is known again after a restart, before it has been heard.
    again = SensorService(out, setup.file, setup.clock)
    [s] = again.state()["sensors"]
    assert (s["name"], s["type"], s["seen_s"], s["transmissions"]) == (
        "Front left",
        "tyre",
        None,
        0,
    )
    # With neither a name nor a mark it is forgotten.
    again.set_own(s["key"], {"name": "", "mine": False})
    assert again.state()["sensors"] == []
    assert json.loads(setup.file.read_text())["sensors"] == []


def test_settings_that_follow_quickly_dont_undo_each_other(setup: Setup) -> None:
    setup.hear(TYRE)
    key = setup.one["key"]
    # As browsers send them, before they know that the one before has been carried out.
    for change in ({"name": "Front left"}, {"mine": True}, {"min_pressure_bar": 2.5}):
        cmd = parse_command(json.dumps({"id": 1, "cmd": "sensor", "key": key, **change}))
        assert isinstance(cmd, SetSensor)
        assert cmd.changes == change
        setup.service.set_own(key, cmd.changes)
    s = setup.one
    assert (s["name"], s["mine"], s["min_pressure_bar"]) == ("Front left", True, 2.5)
    setup.service.set_own(key, {"min_pressure_bar": None})
    assert (setup.one["name"], setup.one["min_pressure_bar"]) == ("Front left", None)


def test_ones_own_stay_in_the_list(setup: Setup) -> None:
    setup.hear(TYRE)
    setup.own(name="Mine")
    setup.clock.now += 100_000
    s = setup.one
    assert (s["seen_s"], s["stale"], s["name"]) == (100_000, True, "Mine")
    for i in range(300):
        setup.hear(THERMOMETER, id=i)
    assert len(setup.list) == 200
    assert "Ford f0000001" in setup.list


@pytest.mark.parametrize(
    ("settings", "message", "expected"),
    [
        ({}, {"battery_ok": 0}, ["battery"]),
        ({}, {"battery_ok": 0.1}, ["battery"]),
        ({}, {"battery_ok": 1}, []),
        ({"warn_battery": False}, {"battery_ok": 0}, []),
        ({"min_pressure_bar": 2.5}, {}, ["pressure"]),
        ({"min_pressure_bar": 2.5}, {"battery_ok": 0}, ["battery", "pressure"]),
        ({"min_pressure_bar": 2.3}, {}, []),
        ({"min_pressure_bar": 2.5, "mine": False, "name": "Next door"}, {}, []),
    ],
)
def test_warnings(
    setup: Setup, settings: dict[str, Any], message: dict[str, Any], expected: list[str]
) -> None:
    setup.hear(TYRE, **message)
    assert setup.one["warnings"] == []  # only for one's own
    setup.own(**settings)
    assert setup.one["warnings"] == expected


def test_what_cant_be_set(setup: Setup, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(SensorError, match="no longer"):
        setup.service.set_own("0" * 12, {"name": "x"})
    setup.hear(TYRE)
    with pytest.raises(SensorError, match="sense"):
        setup.own(min_pressure_bar=99.0)

    def full(*_: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "open", full)
    with pytest.raises(SensorError, match="No space"):
        setup.own(name="x")
    assert setup.one["name"] == ""


@pytest.mark.parametrize(
    "text", ["", "{", "[]", '{"sensors": 5}', '{"sensors": [5, {"model": ""}, {"id": "1"}]}']
)
def test_a_damaged_file_is_ignored(out: SensorRecorder, tmp_path: Path, text: str) -> None:
    file = tmp_path / "sensors.json"
    file.write_text(text)
    assert SensorService(out, file).state()["sensors"] == []


# -- with the program ----------------------------------------------------------------------------
def test_listening(program: str, setup: Setup) -> None:
    for _ in range(4):
        setup.feed(0.25)
        time.sleep(0.05)
    setup.service.end()
    setup.settle()
    assert set(setup.list) == {"Ford f0000001", "Nexus-TH 90"}
    state = setup.service.state()
    assert (state["installed"], state["version"], state["problem"]) == (True, "25.12", None)
    assert state["listened_s"] == 1
    assert state["band"] == {
        "id": "433", "freq": 433.92e6, "name": "433.92 MHz",
        "where": "UK and Europe, with most car tyres there",
    }  # fmt: skip
    [call] = fake_rtl433.calls(program)
    assert not alive(call["pid"])


def test_lost_samples_are_counted(program: str, setup: Setup) -> None:
    setup.feed(0.1)
    setup.index += round(2 * RATE)
    setup.feed(0.1)
    assert setup.service.state()["lost_s"] == 2


def test_without_the_program(without_program: None, setup: Setup) -> None:
    setup.feed(0.1)
    state = setup.service.state()
    assert (state["installed"], state["listened_s"], state["sensors"]) == (False, 0, [])


def test_a_program_that_crashes(
    out: SensorRecorder, tmp_path: Path, program: str, caplog: pytest.LogCaptureFixture
) -> None:
    fake_rtl433.install(tmp_path / "bin", crash_after=0.1, traffic=BUSY)
    setup = Setup(out, tmp_path)
    for _ in range(100):
        setup.feed(0.05)
        if setup.service.state()["problem"]:
            break
        time.sleep(0.01)
    assert "ended unexpectedly" in setup.service.state()["problem"]
    assert "Ford f0000001" in setup.list  # what it said before
    # Somewhat later it is started again, and what is wrong is no longer said.
    fake_rtl433.install(tmp_path / "bin", traffic=BUSY)
    time.sleep(1.05)
    setup.feed(0.05)
    assert setup.service.state()["problem"] is None
    setup.service.close()
    assert not any(alive(call["pid"]) for call in fake_rtl433.calls(program))
    assert "f0000001" not in caplog.text


def test_a_program_that_hangs_does_not_hold_up_the_engine(
    out: SensorRecorder, tmp_path: Path, program: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rtl433.Rtl433.__init__, "__defaults__", (0.5,))
    fake_rtl433.install(tmp_path / "bin", hang_after=0.05, traffic=[])
    setup = Setup(out, tmp_path)
    block = IqBlock(np.zeros(16_384, np.complex64), 0, BAND.center, RATE, 1)
    began = time.perf_counter()
    for _ in range(2000):
        setup.service.offer(block)
    assert time.perf_counter() - began < 1
    assert len(setup.service._worker._queue) <= 257
    wait_for(lambda: "respond" in (setup.service.state()["problem"] or ""), 10)
    setup.service.close()
    assert not any(alive(call["pid"]) for call in fake_rtl433.calls(program))


# -- the radio -----------------------------------------------------------------------------------
class Radio:
    """An engine that can listen for sensors and track ships."""

    def __init__(
        self,
        out: SensorRecorder,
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
            ships=ShipService(out),
            sensors=SensorService(out),
        )
        self.engine.launch()

    def listen(self, band: str = "433") -> None:
        self.engine.start_sensors(BANDS[band]).result(5)

    def stop(self) -> None:
        self.engine.stop_tracking("sensors").result(5)

    @property
    def tuned(self) -> tuple[bool, float, float, float]:
        s = self.out.states[-1]
        source = s["source"]
        return s["running"], source["center_freq"], source["sample_rate"], s["receiver"]["freq"]

    def status(self, status: str, started_here: bool) -> None:
        wait_for(
            lambda: (
                bool(self.out.sensors)
                and (self.out.sensors[-1]["status"], self.out.sensors[-1]["started_here"])
                == (status, started_here)
            )
        )


@pytest.fixture
def radio(out: SensorRecorder, tmp_path: Path, program: str) -> Iterator[Radio]:
    r = Radio(out, tmp_path)
    yield r
    r.engine.close()
    assert not any(alive(call["pid"]) for call in fake_rtl433.calls(program))


def heard(out: SensorRecorder) -> set[str]:
    return {s["model"] for s in out.sensors[-1]["sensors"]} if out.sensors else set()


def test_listening_and_back(radio: Radio, out: SensorRecorder, program: str) -> None:
    radio.engine.start(FM).result(5)
    assert fake_rtl433.calls(program) == []  # nothing runs unless it is asked for
    radio.listen()
    assert radio.tuned == SENSORS
    assert out.states[-1]["source"]["gain"] == 40
    radio.status("live", True)
    wait_for(lambda: heard(out) == {"Ford", "Nexus-TH"}, 9)
    assert out.sensors[-1]["source"] == "simulated"
    radio.listen()  # nothing new
    assert len(fake_rtl433.calls(program)) == 1
    radio.stop()
    assert radio.tuned == BEFORE
    assert out.states[-1]["source"]["gain"] == 30
    radio.status("stopped", False)
    assert heard(out) == {"Ford", "Nexus-TH"}  # the last picture
    [call] = fake_rtl433.calls(program)
    wait_for(lambda: not alive(call["pid"]))
    radio.stop()
    assert radio.tuned == BEFORE


def test_other_bands(radio: Radio, out: SensorRecorder, program: str) -> None:
    radio.engine.start(FM).result(5)
    for i, band in enumerate(("868", "315", "915", "433"), 1):
        radio.listen(band)
        assert radio.tuned[1:3] == (BANDS[band].center, RATE)
        wait_for(lambda band=band: out.sensors[-1]["band"]["id"] == band)  # type: ignore[misc]
        wait_for(lambda i=i: len(fake_rtl433.calls(program)) == i)  # type: ignore[misc]
    rates = [c["args"][c["args"].index("-s") + 1] for c in fake_rtl433.calls(program)]
    assert rates == ["512000", "256000", "512000", "256000"]
    radio.engine.start_sensors(custom_band(434.4e6)).result(5)
    assert radio.tuned[1] == 434.65e6
    radio.stop()
    assert radio.tuned == BEFORE  # where it was before all of them


def test_what_the_dongle_is_told(out: SensorRecorder, tmp_path: Path, program: str) -> None:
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
        radio.listen()
        calls = dict(fakes[-1].calls)
        assert (calls["center_freq"], calls["sample_rate"]) == (434.17e6, 1.024e6)
        assert calls["gain"] == pytest.approx(40, abs=1.5)
        radio.stop()
        assert dict(fakes[-1].calls)["center_freq"] == 100.35e6
        assert not any(name == "bias_tee" and on for f in fakes for name, on in f.calls)
    finally:
        radio.engine.close()


def test_the_list_is_of_the_band_that_is_received(
    out: SensorRecorder, tmp_path: Path, program: str
) -> None:
    # With a dongle: what it has heard stays when it goes from ships to something else and back.
    def dongle(c: SourceConfig) -> SampleSource:
        return RtlSdrSource(
            c.center_freq,
            c.sample_rate,
            c.gain,
            sdr_factory=lambda: FakeRtlSdr(callback_interval_s=0.005),
            read_timeout_s=1,
        )

    radio = Radio(out, tmp_path, dongle, FM.model_copy(update={"kind": "rtlsdr"}))
    try:
        radio.listen("433")
        wait_for(lambda: heard(out) == {"Ford", "Nexus-TH"}, 9)
        fake_rtl433.install(tmp_path / "bin", traffic=[])
        radio.listen("868")
        wait_for(lambda: out.sensors[-1]["band"]["id"] == "868")
        wait_for(lambda: heard(out) == set())
        time.sleep(1.2)
        assert heard(out) == set()
    finally:
        radio.engine.close()


def test_going_from_ships_to_sensors_and_back(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.engine.start_tracking("ships").result(5)
    radio.listen()
    assert radio.tuned == SENSORS
    radio.engine.start_tracking("ships").result(5)
    assert radio.tuned == SHIPS
    radio.status("stopped", False)
    radio.engine.stop_tracking("ships").result(5)
    assert radio.tuned == BEFORE


def test_using_the_radio_for_something_else_ends_it(radio: Radio, program: str) -> None:
    radio.engine.start(FM).result(5)
    radio.listen()
    wait_for(lambda: len(fake_rtl433.calls(program)) == 1)
    radio.engine.set_receiver(ReceiverSettings(freq=145.8e6, mode="nbfm")).result(5)
    radio.status("stopped", False)
    [call] = fake_rtl433.calls(program)
    wait_for(lambda: not alive(call["pid"]))
    now = radio.tuned
    radio.stop()
    assert radio.tuned == now


def test_a_stopped_radio_stops_again(radio: Radio) -> None:
    radio.listen()
    assert radio.tuned == SENSORS
    radio.stop()
    assert radio.tuned == (False, *BEFORE[1:])


def test_refused_during_a_recording(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.engine.start_recording(iq=True, audio=False).result(5)
    with pytest.raises(EngineError, match="recording is running"):
        radio.listen()
    radio.engine.stop_recording().result(5)
    assert radio.tuned == BEFORE


def test_refused_without_the_program(radio: Radio, without_program: None) -> None:
    radio.engine.start(FM).result(5)
    with pytest.raises(EngineError, match="sudo apt install rtl-433"):
        radio.listen()
    assert radio.tuned == BEFORE
    radio.engine.start_tracking("ships").result(5)  # all else works
    assert radio.tuned == SHIPS


def test_paused_during_a_satellite_pass(radio: Radio, program: str) -> None:
    radio.engine.start(FM).result(5)
    radio.listen()
    wait_for(lambda: len(fake_rtl433.calls(program)) == 1)
    radio.engine.begin_pass(PassTarget(145.8e6)).result(5)
    radio.status("paused", True)
    wait_for(lambda: not alive(fake_rtl433.calls(program)[0]["pid"]))
    with pytest.raises(EngineError, match="satellite pass"):
        radio.listen("868")
    radio.engine.end_pass().result(5)
    radio.status("live", True)
    assert radio.tuned == SENSORS
    wait_for(lambda: len(fake_rtl433.calls(program)) == 2)


@pytest.mark.parametrize(
    ("center", "rate", "band"),
    [(433.92e6, 250e3, "433"), (868.55e6, 1.024e6, "868"), (434.2e6, 2.4e6, "433")],
)
def test_recordings(
    radio: Radio, out: SensorRecorder, program: str, center: float, rate: float, band: str
) -> None:
    with SigMFRecorder(radio.library.folder / "made_before", rate, center) as recorder:
        recorder.write(np.zeros(round(1.5 * rate), np.complex64))
    config = SourceConfig(kind="recording", recording="made_before.sigmf-meta")
    radio.engine.start(config).result(5)
    radio.status("playback", False)
    wait_for(lambda: heard(out) == {"Ford", "Nexus-TH"}, 9)
    assert out.sensors[-1]["band"]["id"] == band
    assert out.sensors[-1]["source"] == "recording"
    with pytest.raises(EngineError, match="being played"):
        radio.listen()
    radio.engine.start(FM).result(5)
    radio.status("stopped", False)


def test_a_recording_without_sensors(radio: Radio, out: SensorRecorder, program: str) -> None:
    with SigMFRecorder(radio.library.folder / "fm", 1.024e6, 100e6) as recorder:
        recorder.write(signal_of(0.5))
    radio.engine.start(SourceConfig(kind="recording", recording="fm.sigmf-meta")).result(5)
    wait_for(lambda: bool(out.states[-1]["playback"]))
    assert fake_rtl433.calls(program) == []


# -- commands ------------------------------------------------------------------------------------
def test_commands() -> None:
    def track(**fields: Any) -> Track:
        cmd = parse_command(json.dumps({"id": 1, "cmd": "track", "what": "sensors", **fields}))
        assert isinstance(cmd, Track)
        return cmd

    assert track(on=True, band="868").sensor_band is BANDS["868"]
    assert track(on=True, freq=434.4e6).sensor_band.center == 434.65e6
    assert not track(on=False).on
    for wrong in (
        {"on": True}, {"on": True, "band": "27"}, {"on": True, "band": "433", "freq": 434e6},
        {"on": True, "freq": 5e6}, {"on": True, "freq": 1765.9e6},
        {"on": True, "what": "ships", "band": "433"},
    ):  # fmt: skip
        with pytest.raises(ValueError, match="validation error"):
            track(**wrong)
    cmd = parse_command('{"id": 1, "cmd": "sensor", "key": "0123456789ab", "name": "x"}')
    assert isinstance(cmd, SetSensor)
    for wrong in ({"key": "../../etc"}, {"min_pressure_bar": 99}, {"name": "x" * 41}):
        fields = {"id": 1, "cmd": "sensor", "key": "0123456789ab", **wrong}
        with pytest.raises(ValueError, match="validation error"):
            parse_command(json.dumps(fields))


def test_over_the_web(program: str, port: int) -> None:
    with ws(port) as conn:
        hello = json.loads(conn.recv(timeout=5))
        assert [b["id"] for b in hello["sensors"]["bands"]] == ["433", "868", "315", "915"]
        reply = request(conn, cmd="track", on=True, what="sensors", band="433")
        assert reply["ok"], reply
        while not (state := until(conn, "sensors"))["sensors"]:
            pass
        [key] = [s["key"] for s in state["sensors"] if s["type"] == "tyre"]
        assert request(conn, cmd="sensor", key=key, name="Mine", mine=True)["ok"]
        while not any(s["name"] == "Mine" for s in until(conn, "sensors")["sensors"]):
            pass
        code, headers, body = get(port, f"/api/sensors/{key}/history")
        assert code == 200
        assert headers["cache-control"] == "no-store"
        assert {r["name"] for r in json.loads(body)} == {"pressure", "temperature"}
        assert get(port, "/api/sensors/000000000000/history")[0] == 404
        assert not request(conn, cmd="sensor", key="000000000000", name="x")["ok"]
    config = Path(os.environ["XDG_CONFIG_HOME"]) / "radiokit" / "sensors.json"
    assert "Mine" in config.read_text()
