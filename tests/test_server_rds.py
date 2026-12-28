"""RDS in the server: following the receiver, and forgetting in time (no browser)."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")

from radiokit.dsp.types import ComplexArray
from radiokit.rds import encoder as enc
from radiokit.server.config import SourceConfig
from radiokit.server.engine import Engine, PassTarget
from radiokit.server.rds import RdsService
from radiokit.server.receiver import ReceiverSettings
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.scan import ScanService
from radiokit.server.scanplan import custom_band
from radiokit.server.workers import IqBlock
from radiokit.sinks import SigMFRecorder
from radiokit.sources import SyntheticSource
from radiokit.sources.base import SampleSource
from radiokit.sources.synthetic import FmStation, default_scene
from test_server_engine import Recorder, wait_for
from test_server_web import port, request, static, until, ws

__all__ = ["port", "static"]  # fixtures

FS = 512e3
BLOCK = 8192
CENTER = 100e6
ONE, TWO = 99.9e6, 100.1e6
QUIET = 100e6
WBFM = ReceiverSettings(freq=ONE, mode="wbfm")


class Listener:
    def __init__(self) -> None:
        self.states: list[dict[str, Any]] = []
        self.times: list[float] = []

    def on_rds(self, state: dict[str, Any]) -> None:
        json.dumps(state)
        self.times.append(time.monotonic())
        self.states.append(state)


@pytest.fixture
def out() -> Listener:
    return Listener()


@pytest.fixture
def service(out: Listener) -> Iterator[RdsService]:
    s = RdsService(out)
    s.launch()
    yield s
    s.close()


def groups(pi: int, name: str, text: str) -> list[enc.Data]:
    return enc.programme(
        enc.name_groups(pi, name, programme_type=10), enc.text_groups(pi, text, programme_type=10)
    )


@cache
def band(seconds: float = 3.0) -> ComplexArray:
    """Two stations next to each other, with other names."""
    rng = np.random.default_rng(1)
    t = np.arange(round(seconds * FS)) / FS
    out = 1e-3 * (rng.standard_normal(t.size) + 1j * rng.standard_normal(t.size))
    for freq, pi, name in ((ONE, 0x0F01, "FIRST"), (TWO, 0x0F02, "SECOND")):
        sent = groups(pi, name, f"This is {name}")
        out += FmStation(freq, rds=lambda i, sent=sent: sent[i % len(sent)]).render(t, CENTER, FS)  # type: ignore[misc]
    return out.astype(np.complex64)


def settle(service: RdsService) -> None:
    done = threading.Event()
    service._worker.call(done.set)
    assert done.wait(20)


class Feed:
    """Gives a service blocks as the engine would, without a gap."""

    def __init__(self, service: RdsService) -> None:
        self.service, self.index, self.epoch = service, 0, 1

    def __call__(self, seconds: float, iq: ComplexArray | None = None) -> None:
        iq = band() if iq is None else iq
        for i in range(round(seconds * FS / BLOCK)):
            at = i * BLOCK % (iq.size - BLOCK)
            self.service.offer(IqBlock(iq[at : at + BLOCK], self.index, CENTER, FS, self.epoch))
            self.index += BLOCK
            if i % 32 == 31:
                settle(self.service)
        settle(self.service)


NOISE = 1e-3 * np.random.default_rng(2).standard_normal(1_000_000).astype(np.complex64)


# -- the service ---------------------------------------------------------------------------------
def test_a_station(service: RdsService) -> None:
    feed = Feed(service)
    assert service.state()["status"] == "off"
    feed(0.5)  # nobody listens
    service.follow(WBFM)
    assert service.state()["status"] == "searching"
    feed(2.8)
    state = service.state()
    assert (state["status"], state["freq"]) == ("receiving", ONE)
    assert state["quality"] in (90, 95, 100)  # less than 5 seconds count, and some are the first
    assert (state["pi"], state["name"], state["text"]) == ("0F01", "FIRST", "This is FIRST")
    assert (state["programme_type_name"], state["names_from"]) == ("Pop music", "RDS")
    # What the type is called follows the setting, and nothing is forgotten.
    service.follow(WBFM.model_copy(update={"deemphasis_us": 75}))
    state = service.state()
    assert (state["programme_type_name"], state["names_from"]) == ("Country", "RBDS")
    assert state["name"] == "FIRST"
    # Nor with other settings for listening.
    service.follow(WBFM.model_copy(update={"bandwidth_hz": 60e3, "squelch_db": -20.0}))
    feed(0.2)
    assert service.state()["name"] == "FIRST"


def test_another_frequency_is_empty_at_once(service: RdsService, out: Listener) -> None:
    feed = Feed(service)
    service.follow(WBFM)
    feed(2.8)
    wait_for(lambda: out.states[-1]["name"] == "FIRST")
    asked = time.monotonic()
    service.follow(WBFM.model_copy(update={"freq": TWO}))
    state = service.state()
    assert (state["status"], state["freq"]) == ("searching", TWO)
    assert all(state[k] is None for k in ("pi", "name", "text", "programme_type", "clock"))
    # The browser hears of it at once, and not after a second.
    wait_for(lambda: out.states[-1]["freq"] == TWO)
    assert out.times[-1] - asked < 0.5
    feed(2.8)
    wait_for(lambda: out.states[-1]["name"] == "SECOND")
    # No message ever had a name on the wrong frequency.
    pairs = {(s["freq"], s["name"]) for s in out.states if s["name"]}
    assert pairs == {(ONE, "FIRST"), (TWO, "SECOND")}
    pairs = {(s["freq"], s["pi"]) for s in out.states if s["pi"]}
    assert pairs == {(ONE, "0F01"), (TWO, "0F02")}


def test_tuning_quickly(service: RdsService) -> None:
    """To and fro while blocks are waiting and being worked on."""
    stop = threading.Event()
    seen = set()

    def look() -> None:
        while not stop.is_set():
            state = service.state()
            seen.add((state["freq"], state["pi"], state["name"]))
            time.sleep(0.001)

    def tune() -> None:
        rng = np.random.default_rng(3)
        while not stop.is_set():
            service.follow(WBFM.model_copy(update={"freq": float(rng.choice([ONE, TWO]))}))
            time.sleep(float(rng.uniform(0, 0.3)))

    threads = [threading.Thread(target=f) for f in (tune, look)]
    for thread in threads:
        thread.start()
    Feed(service)(40)
    stop.set()
    for thread in threads:
        thread.join()
    assert seen - {(None, None, None)} <= {
        (ONE, None, None),
        (TWO, None, None),
        (ONE, "0F01", None),
        (ONE, "0F01", "FIRST"),
        (TWO, "0F02", None),
        (TWO, "0F02", "SECOND"),
    }
    assert {(ONE, "0F01", None), (TWO, "0F02", None)} <= seen


def test_nothing_there_is_said_plainly(service: RdsService) -> None:
    feed = Feed(service)
    service.follow(WBFM.model_copy(update={"freq": QUIET}))
    feed(4, NOISE)
    assert service.state()["status"] == "searching"
    feed(2, NOISE)
    state = service.state()
    assert (state["status"], state["pi"], state["quality"]) == ("none", None, None)


def test_a_station_that_goes_away(service: RdsService) -> None:
    feed = Feed(service)
    service.follow(WBFM)
    feed(2.8)
    feed(10, NOISE)
    state = service.state()  # a tunnel, perhaps
    assert (state["status"], state["name"], state["quality"]) == ("receiving", "FIRST", 0)
    feed(28, NOISE)
    state = service.state()
    assert (state["status"], state["name"], state["quality"]) == ("none", None, None)
    feed(3)
    assert service.state()["name"] == "FIRST"


def test_the_edge_of_the_band(service: RdsService) -> None:
    feed = Feed(service)
    # 60 kHz of bandwidth fit there, but not a whole station.
    settings = ReceiverSettings(freq=CENTER + 200e3, mode="wbfm", bandwidth_hz=60e3)
    service.follow(settings)
    feed(0.4)  # this could be from before the hardware was tuned
    assert service.state()["status"] == "searching"
    feed(0.2)
    assert service.state()["status"] == "edge"
    # The center moves: now it is in the band, and there is nothing.
    for i in range(6):
        block = NOISE[i * BLOCK : (i + 1) * BLOCK]
        service.offer(IqBlock(block, feed.index + i * BLOCK, CENTER + 200e3, FS, 1))
    settle(service)
    assert service.state()["status"] == "searching"
    service.follow(WBFM)
    feed(2.8)
    assert service.state()["status"] == "receiving"


def test_only_wbfm(service: RdsService) -> None:
    feed = Feed(service)
    service.follow(WBFM)
    feed(2.8)
    service.follow(WBFM.model_copy(update={"mode": "nbfm", "bandwidth_hz": None}))
    state = service.state()
    assert (state["status"], state["freq"], state["name"]) == ("off", None, None)
    skipped = service._worker.skipped
    feed(1)
    assert service.state()["status"] == "off" and service._worker.skipped == skipped


def test_lost_samples_and_a_new_stream(service: RdsService) -> None:
    feed = Feed(service)
    service.follow(WBFM)
    feed(2.8)
    feed.index += 12_345
    feed(1)
    assert service.state()["name"] == "FIRST"
    # Paused and continued: the same station.
    feed.epoch, feed.index = 2, 0
    feed(0.1)
    assert service.state()["name"] == "FIRST"
    # Another recording, or another place in it
    service.begin()
    assert service.state()["name"] is None
    feed.epoch += 1
    feed(2.8)
    assert service.state()["name"] == "FIRST"


def test_a_text_without_an_end_mark(service: RdsService) -> None:
    """Groups come at irregular times, some blocks late. That must not look like a loss."""
    sent = enc.programme(
        enc.name_groups(0x0F01, "FIRST"), enc.text_groups(0x0F01, "No end mark.", end_mark=False)
    )
    t = np.arange(round(4 * FS)) / FS
    station = FmStation(ONE, rds=lambda i: sent[i % len(sent)])
    service.follow(WBFM)
    Feed(service)(3, station.render(t, CENTER, FS).astype(np.complex64))
    assert service.state()["text"] == "No end mark."


def test_messages_are_few(service: RdsService, out: Listener) -> None:
    feed = Feed(service)
    service.follow(WBFM)
    for _ in range(8):
        feed(1)
        time.sleep(0.3)
    gaps = np.diff(out.times[1:])  # (the first two come at once: off, searching)
    assert len(out.states) >= 3
    assert (gaps > 0.95).all()
    assert all(a != b for a, b in zip(out.states, out.states[1:], strict=False))


def test_a_full_queue_costs_groups_and_nothing_else(service: RdsService) -> None:
    service.follow(WBFM)
    settle(service)
    begin = time.monotonic()
    iq = band()
    for i in range(2000):
        at = i * BLOCK % (iq.size - BLOCK)
        service.offer(IqBlock(iq[at : at + BLOCK], i * BLOCK, CENTER, FS, 1))
    assert time.monotonic() - begin < 0.5  # it never waits
    settle(service)
    assert service._worker.skipped > 0 and service._worker.errors == 0
    assert service.state()["name"] in (None, "FIRST")


# -- with the engine -----------------------------------------------------------------------------
class Both(Recorder):
    def __init__(self) -> None:
        super().__init__()
        self.rds: list[dict[str, Any]] = []

    def on_scan(self, state: dict[str, Any]) -> None:
        pass

    def on_rds(self, state: dict[str, Any]) -> None:
        json.dumps(state)
        self.rds.append(state)


def fm_scene(config: SourceConfig) -> SampleSource:
    return SyntheticSource(config.sample_rate, config.center_freq, default_scene(), realtime=True)


@pytest.fixture
def start(tmp_path: Path) -> Iterator[Callable[..., tuple[Engine, Both]]]:
    engines: list[Engine] = []

    def make(receiver: ReceiverSettings, rate: float = 1.024e6) -> tuple[Engine, Both]:
        out = Both()
        engine = Engine(
            out,
            source_factory=fm_scene,
            library=RecordingLibrary(tmp_path / "recordings", min_free_bytes=0),
            rds=RdsService(out),
            scanner=ScanService(out),
        )
        engine.launch()
        engines.append(engine)
        config = SourceConfig(kind="simulated", center_freq=100.35e6, sample_rate=rate)
        engine.start(config, receiver).result(5)
        return engine, out

    yield make
    for e in engines:
        e.close()


def name(out: Both) -> Any:
    return out.rds[-1]["name"]


SIM_ONE = ReceiverSettings(freq=100.1e6, mode="wbfm")


def test_the_engine_follows_the_receiver(start: Callable[..., tuple[Engine, Both]]) -> None:
    engine, out = start(SIM_ONE)
    wait_for(lambda: name(out) == "SIM ONE", 8)
    # Within the same band, the station without RDS
    engine.set_receiver(ReceiverSettings(freq=99.95e6, mode="wbfm")).result(5)
    wait_for(lambda: out.rds[-1]["freq"] == 99.95e6)
    assert name(out) is None
    # The hardware moves.
    engine.set_receiver(ReceiverSettings(freq=94.9e6, mode="wbfm")).result(5)
    wait_for(lambda: name(out) == "CAFÉ SIM", 8)
    engine.set_receiver(ReceiverSettings(freq=94.9e6, mode="nbfm")).result(5)
    wait_for(lambda: out.rds[-1]["status"] == "off")
    engine.set_receiver(ReceiverSettings(freq=94.9e6, mode="wbfm")).result(5)
    wait_for(lambda: out.rds[-1]["status"] == "receiving", 8)
    engine.stop().result(5)
    wait_for(lambda: out.rds[-1]["status"] == "off")
    assert {(s["freq"], s["name"]) for s in out.rds if s["name"]} == {
        (100.1e6, "SIM ONE"),
        (94.9e6, "CAFÉ SIM"),
    }


def test_nothing_is_received_while_scanning(start: Callable[..., tuple[Engine, Both]]) -> None:
    engine, out = start(SIM_ONE)
    wait_for(lambda: out.rds[-1]["status"] == "receiving", 8)
    engine.start_scanning(custom_band(88e6, 108e6, "wbfm"), 10).result(5)
    wait_for(lambda: out.rds[-1]["status"] == "off")
    engine.stop_scanning().result(5)
    wait_for(lambda: out.rds[-1]["freq"] == 100.1e6)


def test_a_pass_that_is_data_is_no_station(start: Callable[..., tuple[Engine, Both]]) -> None:
    """Meteor-M is received like WBFM, but isn't FM."""
    engine, out = start(SIM_ONE)
    wait_for(lambda: out.rds[-1]["status"] == "receiving", 8)
    engine.begin_pass(PassTarget(137.9e6, 140e3)).result(5)
    wait_for(lambda: out.rds[-1]["status"] == "off")
    engine.end_pass().result(5)
    wait_for(lambda: out.rds[-1]["freq"] == 100.1e6)


def test_a_recording(start: Callable[..., tuple[Engine, Both]], tmp_path: Path) -> None:
    engine, out = start(SIM_ONE)
    source = SyntheticSource(250e3, 100.1e6, default_scene())
    path = tmp_path / "recordings" / "fm"
    path.parent.mkdir(exist_ok=True)
    with SigMFRecorder.from_source_info(path, source.info()) as rec:
        rec.write(source.generate(round(3.5 * 250e3)))
    engine.start(SourceConfig(kind="recording", recording="fm.sigmf-meta"), SIM_ONE).result(5)
    wait_for(lambda: name(out) == "SIM ONE", 8)
    # Another place: everything begins again.
    engine.set_playback(None, 0.0).result(5)
    wait_for(lambda: name(out) is None)


def test_over_the_web(port: int) -> None:
    with ws(port) as conn:
        request(conn, cmd="receiver", settings={"freq": 100.1e6, "mode": "wbfm"})
        while (state := until(conn, "rds"))["name"] is None:
            assert state["freq"] in (None, 100.1e6)
        assert (state["name"], state["status"]) == ("SIM ONE", "receiving")
        # A browser that comes later knows it, too.
        with ws(port) as other:
            assert until(other, "rds")["name"] == "SIM ONE"
        # (Not with request(): what is new often comes before the reply, and that would skip it.)
        settings = {"freq": 99.8e6, "mode": "wbfm"}
        conn.send(json.dumps({"id": 8, "cmd": "receiver", "settings": settings}))
        while (state := until(conn, "rds"))["freq"] != 99.8e6:
            pass
        assert state["name"] is None and state["pi"] is None
