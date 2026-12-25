"""Receiving passes of several satellites: asked for, by themselves, and overlapping (no radio)."""

from __future__ import annotations

import datetime as dt
import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")
pytest.importorskip("skyfield", reason="needs the 'ui' extra")

from radiokit.server.config import Location, SourceConfig
from radiokit.server.engine import PASS_RATE, EngineError, PassTarget
from radiokit.server.passplan import Wish, choose
from radiokit.server.receiver import ReceiverSettings
from radiokit.server.recordings import PassInfo
from radiokit.sources import SyntheticSource, Tone
from radiokit.sources.base import SampleSource
from radiokit.sources.file import read_recording_info
from test_server_engine import wait_for
from test_server_passes import GREENWICH, METEOR_3, METEOR_4, SECOND, Clock, Server, Setup
from test_server_web import port, request, static, until, ws

__all__ = ["port", "static"]  # fixtures

ISS, M3, M4 = "iss", "meteor-m2-3", "meteor-m2-4"
MARGIN = 20 * SECOND


@pytest.fixture
def clock() -> Clock:
    return Clock(dt.datetime(2026, 12, 26, 1, 0, tzinfo=dt.UTC))


@pytest.fixture
def server() -> Server:
    return Server()


@pytest.fixture
def setup(tmp_path: Path, clock: Clock, server: Server) -> Iterator[Setup]:
    s = Setup(tmp_path, clock, server)
    s.locate()
    s.engine.start(s.config).result(5)
    yield s
    s.service.close()
    s.engine.close()


def passes(setup: Setup, satellite: str) -> list[dict[str, Any]]:
    return [p for p in setup.sky["passes"] if p["satellite"] == satellite]


def when(entry: dict[str, Any], event: str = "rise") -> dt.datetime:
    return dt.datetime.fromisoformat(entry[event])


def plan(setup: Setup, entry: dict[str, Any]) -> dict[str, Any]:
    found = next((p for p in setup.sky["passes"] if p["id"] == entry["id"]), None)
    return (found or {}).get("plan") or {}


def overlap(setup: Setup) -> tuple[dict[str, Any], dict[str, Any]]:
    """Meteor-M N2-4 rises, and a minute later the space station."""
    weather = next(p for p in passes(setup, M4) if p["rise"].startswith("2026-12-26T03:57"))
    station = next(p for p in passes(setup, ISS) if p["rise"].startswith("2026-12-26T03:58"))
    return weather, station


def tuned(setup: Setup) -> float:
    return float(setup.out.states[-1]["receiver"]["freq"])


def recording(setup: Setup) -> bool:
    return setup.out.states[-1]["recording"] is not None


# -- choosing ------------------------------------------------------------------------------------
def wish(name: str, start: int, end: int, rank: int = 0, **more: bool) -> Wish:
    begin = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
    minute = dt.timedelta(minutes=1)
    return Wish(name, begin + start * minute, begin + end * minute, rank, **more)


def blockers(*wishes: Wish) -> dict[str, str | None]:
    return {k: w and w.id for k, w in choose(wishes).items()}


def test_the_order_of_the_satellites_decides() -> None:
    a, b = wish("a", 0, 10, rank=1), wish("b", 5, 15, rank=0)
    assert blockers(a, b) == {"a": "b", "b": None}


def test_a_pass_that_is_not_received_is_in_nobodys_way() -> None:
    a, b, c = wish("a", 0, 10, 0), wish("b", 8, 20, 1), wish("c", 18, 30, 2)
    assert blockers(a, b, c) == {"a": None, "b": "a", "c": None}


def test_what_is_being_received_is_finished_and_requests_come_before_the_rest() -> None:
    a = wish("a", 0, 10, 2, active=True)
    b = wish("b", 5, 15, 1, requested=True)
    c = wish("c", 12, 20, 0)
    assert blockers(a, b, c) == {"a": None, "b": "a", "c": None}
    assert blockers(b, c) == {"b": None, "c": "b"}


def test_one_after_the_other_is_no_overlap() -> None:
    assert blockers(wish("a", 0, 10), wish("b", 10, 20)) == {"a": None, "b": None}


# -- receiving one pass --------------------------------------------------------------------------
def test_a_requested_pass_is_waited_for_recorded_and_the_radio_put_back(setup: Setup) -> None:
    entry = passes(setup, M4)[1]
    assert entry["plan"] is None
    setup.service.record_pass(entry["id"], True)
    assert plan(setup, entry) == {"status": "planned", "requested": True}
    assert setup.sky["receiving"] is None
    setup.at(when(entry) - 60 * SECOND)
    assert not recording(setup)
    setup.at(when(entry) - 15 * SECOND)
    assert plan(setup, entry) == {"status": "receiving"}
    assert setup.sky["receiving"] == {
        "pass": entry["id"],
        "satellite": M4,
        "downlink": "lrpt-137.9",
        "until": (when(entry, "set") + MARGIN).isoformat(),
        "recording": True,
    }
    state = setup.out.states[-1]
    assert state["recording"] == {"iq": True, "audio": False}
    assert state["source"]["sample_rate"] == PASS_RATE
    # All of the signal is in the band, with its Doppler shift, and not in the middle.
    offset = abs(state["source"]["center_freq"] - 137.9e6)
    assert offset - 75e3 - 4e3 > 50e3
    assert offset + 75e3 + 4e3 < 0.45 * PASS_RATE
    time.sleep(0.3)
    setup.at(when(entry, "set") + 15 * SECOND)
    assert recording(setup)
    setup.at(when(entry, "set") + 25 * SECOND)
    assert not recording(setup)
    assert setup.sky["receiving"] is None
    assert tuned(setup) == 100.2e6
    assert setup.out.states[-1]["source"]["sample_rate"] == 2.048e6


def test_the_label_says_which_pass_but_not_where(setup: Setup) -> None:
    setup.service.set_location(Location(latitude=51.4779, longitude=0.0123, altitude_m=46))
    setup.service.set_satellite(M3, True, "lrpt-137.1")
    entry = passes(setup, M3)[1]
    setup.at(when(entry) + 60 * SECOND)
    setup.service.record_pass(entry["id"], True)
    time.sleep(0.3)
    setup.service.record_pass(entry["id"], False)
    wait_for(lambda: len(setup.recordings()) == 1)
    (found,) = setup.recordings()
    assert found["name"].startswith("meteor-m2-3_137.1MHz_20")
    assert found["pass"] == {
        "satellite": M3,
        "name": "Meteor-M N2-3",
        "catalog_number": 57166,
        "downlink": "lrpt-137.1",
        "type": "lrpt",
        "freq": 137.1e6,
        "bandwidth_hz": 150e3,
        "time": when(entry).replace(second=0).isoformat().replace("+00:00", "Z"),
    }
    text = setup.library.files(found["id"])["meta"].read_text()
    stored = json.loads(text)["global"]
    assert stored["radiokit:orbit"] == METEOR_3  # public, and needed to place the image later
    for secret in ("51.47", "0.0123", "latitude", "elevation", "azimuth"):
        assert secret not in text


def test_a_request_can_be_cancelled_before_and_during_the_pass(setup: Setup) -> None:
    entry = passes(setup, M4)[1]
    setup.service.record_pass(entry["id"], True)
    setup.service.record_pass(entry["id"], False)
    assert plan(setup, entry) == {}
    setup.at(when(entry) + 10 * SECOND)
    assert not recording(setup)
    setup.service.record_pass(entry["id"], True)  # begins at once
    assert recording(setup)
    setup.service.record_pass(entry["id"], False)
    assert not recording(setup)
    assert tuned(setup) == 100.2e6
    setup.at(when(entry) + 20 * SECOND)
    assert not recording(setup)


def test_a_pass_that_is_over_cannot_be_received(setup: Setup) -> None:
    entry = passes(setup, M4)[0]
    setup.at(when(entry, "set") + 60 * SECOND)
    with pytest.raises(ValueError, match="is over"):
        setup.service.record_pass(entry["id"], True)
    with pytest.raises(ValueError, match="is over"):
        setup.service.record_pass("nonsense", True)
    setup.service.record_pass("nonsense", False)


def test_the_signal_is_measured_and_is_not_heard(setup: Setup) -> None:
    def source(c: SourceConfig) -> SampleSource:
        tone = Tone(137.92e6, power_dbfs=-20)
        return SyntheticSource(c.sample_rate, c.center_freq, [tone], noise_dbfs=-20, realtime=True)

    setup.source = source
    entry = passes(setup, M4)[1]
    setup.at(when(entry) + 10 * SECOND)
    assert setup.out.meters == [] or setup.out.meters[-1]["snr_db"] is None
    setup.service.record_pass(entry["id"], True)
    # In its 157 kHz there is 8.1 dB less noise than in all of the band.
    wait_for(lambda: (setup.out.meters[-1]["snr_db"] or 0) == pytest.approx(8.1, abs=0.6))
    setup.out.audio.clear()
    wait_for(lambda: len(setup.out.audio) > 5)
    assert not any(any(frame[16:]) for _, frame in setup.out.audio)
    setup.service.record_pass(entry["id"], False)
    wait_for(lambda: len(setup.recordings()) == 1)
    info = read_recording_info(setup.library.files(setup.recordings()[0]["id"])["meta"])
    assert info.global_meta["radiokit:best_snr_db"] == pytest.approx(8.1, abs=0.8)
    wait_for(lambda: setup.out.meters[-1]["snr_db"] is None)


def test_nothing_but_noise_is_not_a_signal(setup: Setup) -> None:
    entry = passes(setup, M4)[1]
    setup.at(when(entry) + 10 * SECOND)
    setup.service.record_pass(entry["id"], True)
    wait_for(lambda: setup.out.meters[-1]["snr_db"] is not None)
    time.sleep(0.5)
    assert setup.out.meters[-1]["snr_db"] < 0


# -- several satellites --------------------------------------------------------------------------
def test_the_users_order_decides_between_overlapping_passes(setup: Setup) -> None:
    weather, station = overlap(setup)
    for key, link in ((ISS, "sstv"), (M4, "lrpt-137.9")):
        setup.service.set_satellite(key, True, link, True, 20)
    assert plan(setup, station) == {"status": "planned", "requested": False}
    assert plan(setup, weather) == {
        "status": "skipped",
        "reason": "overlap",
        "by": station["id"],
        "requested": False,
    }
    setup.service.set_order([M4, M3, ISS])
    assert [s["id"] for s in setup.sky["satellites"]] == [M4, M3, ISS]
    assert plan(setup, weather)["status"] == "planned"
    assert plan(setup, station)["by"] == weather["id"]
    assert setup.new_service().settings.order == (M4, M3, ISS)
    setup.at(when(station) + 30 * SECOND)
    assert tuned(setup) == 137.9e6
    setup.at(when(weather, "set") + 30 * SECOND)
    assert not recording(setup)
    with pytest.raises(ValueError, match="each satellite once"):
        setup.service.set_order([M4, ISS])


def test_a_pass_being_recorded_is_finished(setup: Setup) -> None:
    weather, station = overlap(setup)
    setup.service.set_satellite(ISS, True, "sstv", True, 20)
    setup.at(when(weather))
    setup.service.record_pass(weather["id"], True)
    assert tuned(setup) == 137.9e6
    setup.at(when(station) + 30 * SECOND)
    assert tuned(setup) == 137.9e6
    assert plan(setup, station) == {
        "status": "skipped",
        "reason": "overlap",
        "by": weather["id"],
        "requested": False,
    }
    # Without the first, the other one gets its turn.
    setup.service.record_pass(weather["id"], False)
    assert tuned(setup) == 145.8e6
    assert recording(setup)


def test_a_request_comes_before_automatic_recording(setup: Setup) -> None:
    weather, station = overlap(setup)
    setup.service.set_satellite(ISS, True, "sstv", True, 20)
    setup.service.record_pass(weather["id"], True)
    assert plan(setup, weather) == {"status": "planned", "requested": True}
    assert plan(setup, station)["reason"] == "overlap"


def test_one_satellite_right_after_the_other(setup: Setup) -> None:
    """Meteor-M N2-4 rises 11 seconds after N2-3 has set."""
    setup.at(dt.datetime(2026, 12, 24, 10, 0, tzinfo=dt.UTC))
    first = next(p for p in passes(setup, M3) if p["rise"].startswith("2026-12-24T10:58"))
    second = next(p for p in passes(setup, M4) if p["rise"].startswith("2026-12-24T11:12"))
    for entry in (first, second):
        setup.service.record_pass(entry["id"], True)
        assert plan(setup, entry)["status"] == "planned"
    setup.at(when(first, "set") - SECOND)
    assert setup.sky["receiving"]["pass"] == first["id"]
    time.sleep(0.2)
    setup.at(when(first, "set") + 2 * SECOND)
    assert setup.sky["receiving"]["pass"] == second["id"]
    assert recording(setup)
    setup.at(when(second, "set") + 30 * SECOND)
    assert tuned(setup) == 100.2e6  # and not where the first one was
    wait_for(lambda: len(setup.recordings()) == 2)


def test_automatic_recording_has_a_lowest_elevation_for_each_satellite(setup: Setup) -> None:
    setup.service.set_satellite(M4, True, "lrpt-137.9", True, 50)
    setup.service.set_satellite(M3, True, "lrpt-137.9", True, 0)
    for entry in setup.sky["passes"]:
        limit = {M4: 50, M3: 0}.get(entry["satellite"])
        if limit is None:
            assert entry["plan"] is None
        elif entry["max_elevation"] < limit - 0.1:
            assert entry["plan"] == {"status": "skipped", "reason": "low"}
        elif entry["max_elevation"] > limit + 0.1:
            assert entry["plan"]["status"] == "planned" or entry["plan"]["reason"] == "overlap"


def test_one_of_the_automatic_passes_can_be_left_out(setup: Setup) -> None:
    setup.service.set_satellite(M4, True, "lrpt-137.9", True, 0)
    entry, other = passes(setup, M4)[1:3]
    setup.service.record_pass(entry["id"], False)
    assert plan(setup, entry) == {"status": "skipped", "reason": "declined"}
    assert plan(setup, other)["status"] == "planned"
    setup.at(when(entry) + 10 * SECOND)
    assert not recording(setup)
    setup.service.set_satellite(M4, True, "lrpt-137.9", None, 5)  # has nothing to do with it
    assert not recording(setup)


def test_hiding_a_satellite_ends_its_automatic_recording_but_not_the_present_one(
    setup: Setup,
) -> None:
    setup.service.set_satellite(M4, True, "lrpt-137.9", True, 0)
    entry = passes(setup, M4)[1]
    setup.at(when(entry) + 10 * SECOND)
    setup.service.set_satellite(M4, False, "lrpt-137.9")
    assert recording(setup)
    assert setup.sky["receiving"]["pass"] == entry["id"]
    assert [p["id"] for p in passes(setup, M4)] == [entry["id"]]
    setup.at(when(entry, "set") + 30 * SECOND)
    assert not recording(setup)
    assert passes(setup, M4) == []
    assert not setup.service.settings.of(M4).auto_record


def test_passes_of_the_hidden_station_that_will_have_the_radio_are_listed(setup: Setup) -> None:
    setup.service.set_satellite(ISS, False, "sstv", True, 30)
    assert passes(setup, ISS)
    assert all(p["plan"]["status"] == "planned" for p in passes(setup, ISS))


def test_nothing_is_recorded_without_a_location(setup: Setup) -> None:
    entry = passes(setup, M4)[1]
    setup.service.record_pass(entry["id"], True)
    setup.at(when(entry) + 10 * SECOND)
    assert recording(setup)
    setup.service.set_location(None)
    assert not recording(setup)
    assert setup.sky["passes"] == []
    with pytest.raises(ValueError, match="location first"):
        setup.service.set_satellite(M4, True, "lrpt-137.9", True, 20)
    with pytest.raises(ValueError, match="is over"):
        setup.service.record_pass(entry["id"], True)


def test_correcting_the_location_does_not_end_a_recording(setup: Setup) -> None:
    entry = passes(setup, M4)[1]
    setup.at(when(entry) + 60 * SECOND)
    setup.service.record_pass(entry["id"], True)
    setup.service.set_location(GREENWICH.model_copy(update={"latitude": 51.5}))
    assert recording(setup)
    assert setup.sky["receiving"]["pass"] == entry["id"]


def test_the_pass_being_recorded_is_recognized_after_moving_far_away(setup: Setup) -> None:
    entry = passes(setup, M4)[1]
    setup.at(when(entry, "set") - 30 * SECOND)
    setup.service.record_pass(entry["id"], True)
    (track,) = [s["track"] for s in setup.sky["satellites"] if s["id"] == M4]
    later = (when(entry, "set") + 300 * SECOND).timestamp()
    ahead = track["points"][round((later - track["start"]) / track["step_s"])]
    setup.service.set_location(Location(latitude=ahead[0], longitude=ahead[1]))
    (now,) = [p for p in passes(setup, M4) if when(p) <= setup.clock.now <= when(p, "set")]
    assert when(now) - when(entry) > 600 * SECOND
    assert now["id"] == entry["id"]
    assert now["plan"] == {"status": "receiving"}


def test_new_orbit_data_during_a_pass_changes_nothing(setup: Setup, server: Server) -> None:
    setup.service.set_satellite(M4, True, "lrpt-137.9", True, 0)
    entry = passes(setup, M4)[1]
    setup.at(when(entry) + 60 * SECOND)
    server.others[59051] = METEOR_4.replace("7.8081", "7.9081")
    setup.clock.now += dt.timedelta(hours=3)
    assert setup.orbits[M4].update()
    setup.at(when(entry) + 70 * SECOND)
    assert recording(setup)
    assert setup.sky["receiving"]["pass"] == entry["id"]


# -- the user and the radio ----------------------------------------------------------------------
def test_the_users_recording_and_playback_are_left_alone(setup: Setup) -> None:
    entry = passes(setup, M4)[1]
    setup.engine.start_recording(iq=True, audio=False).result(5)
    time.sleep(0.3)
    setup.at(when(entry) + 10 * SECOND)
    setup.service.record_pass(entry["id"], True)
    notice = setup.sky["notice"]
    assert notice["satellite"] == M4
    assert "Another recording is running" in notice["message"]
    assert setup.state["notice"] is None  # that one is about the space station
    assert plan(setup, entry) == {"status": "skipped", "reason": "failed"}
    assert tuned(setup) == 100.2e6
    setup.engine.stop_recording().result(5)
    wait_for(lambda: len(setup.recordings()) == 1)
    setup.at(when(entry) + 20 * SECOND)
    assert not recording(setup)  # one attempt
    played = SourceConfig(kind="recording", recording=setup.recordings()[0]["id"])
    setup.engine.start(played).result(5)
    setup.service.record_pass(entry["id"], True)  # asked for again
    assert "being played" in setup.sky["notice"]["message"]
    assert setup.out.states[-1]["source"]["kind"] == "recording"


def test_the_hardware_is_locked_but_listening_elsewhere_in_the_band_is_possible(
    setup: Setup,
) -> None:
    entry = passes(setup, M4)[1]
    setup.at(when(entry) + 10 * SECOND)
    setup.service.record_pass(entry["id"], True)
    with pytest.raises(EngineError, match="locked"):
        setup.engine.set_center(100e6).result(5)
    with pytest.raises(EngineError, match="outside the band"):
        setup.engine.set_receiver(setup.receiver).result(5)
    setup.engine.set_receiver(ReceiverSettings(freq=137.95e6, mode="nbfm")).result(5)
    setup.at(when(entry) + 20 * SECOND)
    assert setup.sky["receiving"]["recording"]
    setup.at(when(entry, "set") + 30 * SECOND)
    assert tuned(setup) == 100.2e6


def test_the_radio_stays_where_the_user_has_taken_it(setup: Setup) -> None:
    entry = passes(setup, M4)[1]
    setup.at(when(entry) + 10 * SECOND)
    setup.service.record_pass(entry["id"], True)
    setup.engine.stop_recording().result(5)
    setup.at(when(entry) + 20 * SECOND)
    assert plan(setup, entry) == {"status": "stopped"}  # the radio is still there
    assert not setup.sky["receiving"]["recording"]
    elsewhere = ReceiverSettings(freq=94.9e6, mode="wbfm")
    setup.engine.set_receiver(elsewhere).result(5)
    setup.at(when(entry) + 30 * SECOND)
    assert setup.sky["receiving"] is None
    assert plan(setup, entry) == {"status": "skipped", "reason": "stopped"}
    setup.at(when(entry, "set") + 30 * SECOND)
    assert tuned(setup) == 94.9e6
    assert not recording(setup)


def test_a_stopped_pass_can_be_received_again(setup: Setup) -> None:
    entry = passes(setup, M4)[1]
    setup.at(when(entry) + 10 * SECOND)
    setup.service.record_pass(entry["id"], True)
    setup.engine.stop_recording().result(5)
    setup.service.record_pass(entry["id"], True)
    assert setup.sky["receiving"]["recording"]
    setup.at(when(entry, "set") + 30 * SECOND)
    assert tuned(setup) == 100.2e6


def test_the_dongle_is_unplugged_during_a_pass(setup: Setup) -> None:
    class Failing(SyntheticSource):
        def _stream(self, block_size: int) -> Iterator[Any]:
            for n, block in enumerate(super()._stream(block_size)):
                if n == 20:
                    raise OSError("gone")
                yield block

    setup.source = lambda c: Failing(c.sample_rate, c.center_freq, [], realtime=True)
    entry = passes(setup, M4)[1]
    setup.at(when(entry) + 10 * SECOND)
    setup.service.record_pass(entry["id"], True)
    wait_for(lambda: not setup.out.states[-1]["running"])
    wait_for(lambda: "radio stopped" in str(setup.out.states[-1]["recording_problem"]))
    setup.at(when(entry) + 20 * SECOND)
    assert setup.sky["receiving"] is None
    assert plan(setup, entry)["reason"] == "stopped"
    # Once it is back, the radio is offered as it was before.
    assert setup.out.states[-1]["source"]["center_freq"] == 100e6
    assert setup.out.states[-1]["error"]["code"] == "device_lost"


def test_the_bias_tee_is_never_switched_on(setup: Setup) -> None:
    entry = passes(setup, M4)[1]
    setup.at(when(entry) + 10 * SECOND)
    setup.service.record_pass(entry["id"], True)
    assert setup.engine._bias_tee is False
    assert PassTarget(137.9e6, 150e3).receiver.bandwidth_hz == 150e3


def test_damaged_details_of_a_recording_are_ignored(tmp_path: Path) -> None:
    class Info:
        def __init__(self, value: object) -> None:
            self.global_meta = {"radiokit:pass": value}

    good = {
        "satellite": "x",
        "name": "X",
        "catalog_number": 1,
        "downlink": "a",
        "type": "lrpt",
        "freq": 1e8,
        "bandwidth_hz": 1e5,
        "time": "2026-12-25T10:00:00Z",
    }
    assert PassInfo.of(Info(good)) is not None  # type: ignore[arg-type]
    for bad in (None, 5, {}, {**good, "satellite": "../x"}, {**good, "name": "x" * 100}):
        assert PassInfo.of(Info(bad)) is None  # type: ignore[arg-type]


def test_commands(port: int) -> None:
    with ws(port) as conn:
        state = until(conn, "satellites")
        assert (state["receiving"], state["notice"]) == (None, None)
        assert state["bytes_per_s"] == 2.048e6
        assert "is over" in str(request(conn, cmd="record_pass", pass_id="iss x", on=True))
        assert request(conn, cmd="record_pass", pass_id="iss x", on=False)["ok"]
        choice = {"cmd": "satellite", "satellite": M4, "shown": True, "downlink": "lrpt-137.9"}
        answer = request(conn, **choice, auto_record=True, min_elevation=20)
        assert "location first" in str(answer)
        assert not request(conn, **choice, min_elevation=95)["ok"]
        assert request(conn, cmd="satellite_order", satellites=[M4, ISS, M3])["ok"]
        assert not request(conn, cmd="satellite_order", satellites=[M4, M4, M3])["ok"]
