"""Packet radio in the server: during passes, from recordings, and over the web (no browser)."""

from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")
pytest.importorskip("skyfield", reason="needs the 'ui' extra")

from conftest import SAMPLES_DIR
from radiokit.dsp.types import ComplexArray
from radiokit.packet import encoder as enc
from radiokit.server.config import Location, SourceConfig
from radiokit.server.filejob import JobError
from radiokit.server.packets import PacketService
from radiokit.server.passes import PassService
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.sstv import StreamOrigin
from radiokit.server.workers import IqBlock
from radiokit.sinks import SigMFRecorder
from radiokit.sources.synthetic import PacketTraffic, SyntheticSource
from test_server_engine import wait_for
from test_server_passes import SECOND, Clock, Server, Setup
from test_server_web import port, request, static, until, ws

__all__ = ["port", "static"]  # fixtures

FS = 96_000
UHF, VHF = 437.825e6, 145.825e6
NOON = dt.datetime(2026, 12, 25, 12, tzinfo=dt.UTC)
GREENWICH = Location(latitude=51.4779, longitude=0.0)

HOUSE = enc.frame("TEST1", "CQ", "SIMSAT*", "=" + enc.position(48.86, 2.35) + "Hello")
STATUS = enc.frame("TEST1", "CQ", "SIMSAT*", ">Busy")
BALLOON = enc.frame("FAKE4", "CQ", "", ";BALLOON  *251200z" + enc.position(47.4, 8.5, "/O"))
GONE = enc.frame("FAKE4", "CQ", "", ";BALLOON  _251200z" + enc.position(47.4, 8.5, "/O"))


class Listener:
    def __init__(self) -> None:
        self.states: list[dict[str, Any]] = []

    def on_packets(self, state: dict[str, Any]) -> None:
        json.dumps(state)
        self.states.append(state)


@pytest.fixture
def out() -> Listener:
    return Listener()


@pytest.fixture
def service(out: Listener, tmp_path: Path) -> Iterator[PacketService]:
    s = PacketService(out, RecordingLibrary(tmp_path), lambda: GREENWICH)
    s.launch()
    yield s
    s.close()


def on_air(*frames: bytes, offset: float = 0.0) -> ComplexArray:
    pause = np.zeros(FS // 5, np.complex64)
    parts = [pause]
    for frame in frames:
        parts += [0.1 * enc.modulate(frame, FS), pause]
    x = np.concatenate(parts)
    shift = np.exp(2j * np.pi * offset / FS * np.arange(x.size))
    return (x * shift).astype(np.complex64)


def feed(
    service: PacketService, iq: ComplexArray, center: float = UHF, first: int = 0, epoch: int = 1
) -> None:
    size = 4096
    for i in range(0, iq.size - size + 1, size):
        service.offer(IqBlock(iq[i : i + size], first + i, center, FS, epoch))
    settle(service)


def settle(service: PacketService) -> None:
    done = threading.Event()
    service._worker.call(done.set)
    assert done.wait(20)


def names(state: dict[str, Any]) -> list[str]:
    return [s["name"] for s in state["stations"]]


# -- live ----------------------------------------------------------------------------------------
def test_nothing_is_read_without_a_pass(service: PacketService) -> None:
    feed(service, on_air(HOUSE))
    state = service.state()
    assert (state["receiving"], state["from"], state["count"]) == (None, None, 0)


def test_stations_are_put_together_from_their_packets(service: PacketService) -> None:
    service.begin(StreamOrigin("rtlsdr"))
    service.listen(UHF)
    feed(service, on_air(HOUSE, BALLOON, STATUS, offset=8000))
    service.end()
    settle(service)
    state = service.state()
    assert state["receiving"] == UHF
    assert (state["from"]["recording"], state["from"]["simulated"]) == (None, False)
    assert [p["report"] for p in state["packets"]] == ["status", "object", "position"]
    assert [p["id"] for p in state["packets"]] == [3, 2, 1]
    assert state["packets"][0]["offset_hz"] == pytest.approx(8000, abs=50)
    # The latest first. The balloon isn't a station: somebody says where it is.
    assert names(state) == ["TEST1", "BALLOON", "FAKE4"]
    house, balloon, reporter = state["stations"]
    assert (house["packets"], house["latitude"], house["text"]) == (2, 48.86, "Hello")
    assert house["relayed_by"] == ["SIMSAT"]
    assert house["distance_km"] == pytest.approx(334, abs=3)
    assert house["reporter"] is None
    assert (balloon["reporter"], balloon["symbol"]) == ("FAKE4", "balloon")
    assert reporter["latitude"] is None

    # What is gone is taken off the list, but not who said so.
    feed(service, on_air(GONE), first=10**6)
    service.listen(None)
    settle(service)
    state = service.state()
    assert names(state) == ["FAKE4", "TEST1"]
    assert state["receiving"] is None
    # The next pass begins with an empty list.
    service.listen(VHF)
    assert service.state()["stations"] == []
    assert service.state()["from"]["freq"] == VHF


def test_times_are_when_a_packet_was_received(service: PacketService) -> None:
    service.listen(UHF)
    feed(service, on_air(HOUSE, STATUS))
    service.end()
    settle(service)
    times = [dt.datetime.fromisoformat(p["time"]) for p in service.state()["packets"]]
    now = dt.datetime.now(dt.UTC)
    assert all(dt.timedelta(seconds=-1) <= now - t < dt.timedelta(seconds=20) for t in times)


def test_the_user_tunes_away_and_back(service: PacketService) -> None:
    service.listen(UHF)
    feed(service, on_air(HOUSE))
    feed(service, on_air(STATUS), center=100e6, first=10**6)
    feed(service, on_air(STATUS), center=UHF + 20e3, first=2 * 10**6)  # its edge isn't in the band
    assert service.state()["count"] == 1
    feed(service, on_air(BALLOON), first=3 * 10**6)
    assert service.state()["count"] == 2


def test_lost_blocks_and_a_restart(service: PacketService) -> None:
    service.listen(UHF)
    x = on_air(HOUSE, STATUS)
    size = 4096
    for i in range(0, x.size - size, size):
        if i // size != 14:  # 0.6 s from the start, in the first packet
            service.offer(IqBlock(x[i : i + size], i, UHF, FS, 1))
    settle(service)
    assert [p["report"] for p in service.state()["packets"]] == ["status"]
    service.begin(StreamOrigin("rtlsdr"))
    feed(service, on_air(HOUSE), epoch=2)
    assert service.state()["count"] == 2


def test_hostile_text_is_short_and_harmless(service: PacketService) -> None:
    service.listen(UHF)
    evil = enc.frame("TEST1", "CQ", "", ">" + "<script>\x1b[2J\u202e" + "x" * 230)
    named = enc.frame("TEST1", "CQ", "", ";<b>\x07\x00 it *251200z" + enc.position(1, 1))
    feed(service, on_air(evil, named))
    service.end()
    settle(service)
    state = service.state()
    assert state["count"] == 2
    for text in [p["text"] for p in state["packets"]] + names(state):
        assert text.isprintable()
        assert len(text) <= 200
    assert all(len(name) <= 9 for name in names(state))
    # Ids are used in the page, so they never contain a name.
    assert all(re.fullmatch(r"heard-\d+", s["id"]) for s in state["stations"])


def test_the_lists_have_an_end(service: PacketService) -> None:
    from radiokit.decoders.packet import PacketDecoder

    decoder = PacketDecoder(FS)
    x = on_air(HOUSE)
    (one,) = decoder.process(x) + decoder.flush()
    service.listen(UHF)
    for i in range(300):
        one.fields["source"] = f"T{i}"
        service._add([one], NOON)
    state = service.state()
    assert (state["count"], len(state["packets"]), len(state["stations"])) == (300, 60, 200)
    assert names(state)[0] == "T299"


def test_without_a_location_there_is_no_distance(out: Listener, tmp_path: Path) -> None:
    service = PacketService(out, RecordingLibrary(tmp_path))
    service.launch()
    service.listen(UHF)
    feed(service, on_air(HOUSE))
    (station,) = service.state()["stations"]
    assert (station["latitude"], station["distance_km"]) == (48.86, None)
    service.close()


# -- during a pass -------------------------------------------------------------------------------
@pytest.fixture
def clock() -> Clock:
    return Clock(dt.datetime(2026, 12, 26, 1, 0, tzinfo=dt.UTC))


@pytest.fixture
def setup(tmp_path: Path, clock: Clock, out: Listener) -> Iterator[Setup]:
    s = Setup(tmp_path, clock, Server())
    packets = PacketService(out, s.library)
    s.engine._readers.append(packets)
    packets.launch()
    s.service = PassService(s.out, s.engine, s.sstv, s.orbits, s.file, clock, packets=packets)

    def source(config: SourceConfig) -> SyntheticSource:
        traffic = [PacketTraffic(f, [HOUSE, STATUS], every_s=1.0) for f in (UHF, VHF)]
        return SyntheticSource(
            config.sample_rate, config.center_freq, traffic, noise_dbfs=-60, realtime=True
        )

    s.source = source
    s.locate()
    s.engine.start(s.config).result(5)
    yield s
    s.service.close()
    s.engine.close()


@pytest.mark.parametrize(("downlink", "freq"), [("packet-70cm", UHF), ("packet-2m", VHF)])
def test_packets_are_read_during_a_pass_and_again_from_its_recording(
    setup: Setup, out: Listener, downlink: str, freq: float
) -> None:
    setup.service.set_satellite("iss", True, downlink)
    entry = next(p for p in setup.sky["passes"] if p["satellite"] == "iss")
    setup.service.record_pass(entry["id"], True)
    setup.at(dt.datetime.fromisoformat(entry["rise"]) + 60 * SECOND)
    assert setup.sky["receiving"]["downlink"] == downlink
    wait_for(lambda: bool(out.states) and out.states[-1]["count"] >= 2, 15)
    state = out.states[-1]
    assert state["receiving"] == freq
    assert state["from"]["simulated"]
    assert names(state) == ["TEST1"]
    packets = setup.engine._readers[-1]
    assert isinstance(packets, PacketService)
    with pytest.raises(JobError, match="when the pass is over"):
        packets.decode_file("anything")

    setup.service.record_pass(entry["id"], False)
    wait_for(lambda: out.states[-1]["receiving"] is None)
    wait_for(lambda: len(setup.recordings()) == 1)
    (recording,) = setup.recordings()
    assert recording["pass"]["type"] == "packet"
    packets.decode_file(recording["id"])
    wait_for(lambda: finished(out), 30)
    state = out.states[-1]
    assert state["from"]["recording"] == recording["id"]
    assert state["job"]["freq"] == freq
    assert state["job"]["found"] == state["count"] >= 2


def test_other_downlinks_are_not_searched_for_packets(setup: Setup, out: Listener) -> None:
    entry = next(p for p in setup.sky["passes"] if p["satellite"] == "iss")
    setup.at(dt.datetime.fromisoformat(entry["rise"]) + 60 * SECOND)
    setup.service.record_pass(entry["id"], True)
    assert setup.sky["receiving"]["downlink"] == "sstv"
    assert all(s["receiving"] is None for s in out.states)


# -- recordings ----------------------------------------------------------------------------------
def finished(out: Listener) -> bool:
    job = out.states[-1]["job"]
    return bool(job) and not job["running"]


def record(folder: Path, name: str, center: float, iq: ComplexArray) -> str:
    with SigMFRecorder(folder / name, FS, center) as rec:
        rec.write(iq)
    return f"{name}.sigmf-meta"


def test_a_recording_with_doppler_shift(
    service: PacketService, out: Listener, tmp_path: Path
) -> None:
    name = record(tmp_path, "iss_20261225T120000Z", UHF + 15e3, on_air(HOUSE, offset=-15e3 + 9e3))
    service.decode_file(name)
    wait_for(lambda: finished(out), 30)
    state = out.states[-1]
    assert (state["job"]["found"], state["job"]["problem"]) == (1, None)
    assert state["from"]["freq"] == UHF
    assert state["packets"][0]["offset_hz"] == pytest.approx(9e3, abs=50)


def test_nothing_found_is_no_failure(service: PacketService, out: Listener, tmp_path: Path) -> None:
    name = record(tmp_path, "empty", VHF, np.zeros(FS, np.complex64))
    service.decode_file(name)
    wait_for(lambda: finished(out), 30)
    state = out.states[-1]
    assert (state["job"]["found"], state["job"]["problem"]) == (0, None)
    assert state["from"]["recording"] == name


def test_a_pass_goes_before_a_recording(
    service: PacketService, out: Listener, tmp_path: Path
) -> None:
    name = record(tmp_path, "long", UHF, on_air(*[HOUSE] * 40))
    service.decode_file(name)
    with pytest.raises(JobError, match="Another recording"):
        service.decode_file(name)
    service.listen(VHF)
    state = service.state()
    assert (state["job"]["running"], state["from"]["recording"], state["count"]) == (False, None, 0)


@pytest.mark.parametrize("name", ["missing.wav", "../secret.wav", "broken.wav"])
def test_unusable_recordings_are_refused(service: PacketService, tmp_path: Path, name: str) -> None:
    (tmp_path / "broken.wav").write_bytes(b"RIFF")
    with pytest.raises(JobError, match="can't be decoded"):
        service.decode_file(name)


def test_a_recording_that_vanishes_is_refused(
    service: PacketService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleted after it was found, by another browser or program."""
    shutil.copy(SAMPLES_DIR / "sstv_robot36_wikipedia.wav", tmp_path / "a.wav")

    def gone(recording_id: str) -> None:
        raise FileNotFoundError("this recording no longer exists")

    monkeypatch.setattr(service._library, "started", gone)
    with pytest.raises(JobError, match="can't be decoded: this recording no longer exists"):
        service.decode_file("a.wav")


def test_over_the_web(port: int, tmp_path: Path) -> None:
    folder = tmp_path / "recordings"
    folder.mkdir(exist_ok=True)
    name = record(folder, "iss", UHF, on_air(HOUSE))
    with ws(port) as conn:
        assert until(conn, "packets")["stations"] == []
        assert not request(conn, cmd="packets", recording="../iss.sigmf-meta")["ok"]
        assert request(conn, cmd="packets_cancel")["ok"]
        assert request(conn, cmd="packets", recording=name)["ok"]
        while (state := until(conn, "packets"))["job"] is None or state["job"]["running"]:
            pass
        assert names(state) == ["TEST1"]
