"""Several satellites: their data, positions, passes and settings (no network, no radio)."""

from __future__ import annotations

import datetime as dt
import json
import math
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path

import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")
pytest.importorskip("skyfield", reason="needs the 'ui' extra")

from radiokit.server.config import Location, PassSettings, SatelliteSettings, read_settings
from radiokit.server.orbit import (
    FetchRefusedError,
    Observer,
    Orbit,
    OrbitStore,
    Predictor,
    coverage_km,
    orbit_url,
)
from test_server_engine import wait_for
from test_server_passes import (
    ANSWERS,
    CSV,
    GREENWICH,
    HOUR,
    METEOR_3,
    OBSERVER,
    SATELLITES,
    SECOND,
    START,
    Clock,
    Server,
    Setup,
)
from test_server_web import port, request, static, until, ws

__all__ = ["port", "static"]  # fixtures

ALL = ["iss", "meteor-m2-3", "meteor-m2-4"]
MINUTE = dt.timedelta(minutes=1)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def server() -> Server:
    return Server()


@pytest.fixture
def setup(tmp_path: Path, clock: Clock, server: Server) -> Iterator[Setup]:
    s = Setup(tmp_path, clock, server)
    yield s
    s.service.close()
    s.engine.close()


def predictor(satellite: str, observer: Observer = OBSERVER) -> Predictor:
    number = SATELLITES[satellite].catalog_number
    return Predictor(Orbit.parse(ANSWERS[number], number), observer)


# -- the list of satellites ----------------------------------------------------------------------
def test_the_satellites_are_those_intended() -> None:
    assert list(SATELLITES) == ALL
    assert [s.catalog_number for s in SATELLITES.values()] == [25544, 57166, 59051]
    assert SATELLITES["iss"].downlink().freq == 145.8e6
    for key in ALL[1:]:
        assert [d.freq for d in SATELLITES[key].downlinks] == [137.9e6, 137.1e6]
        assert SATELLITES[key].downlink("lrpt-137.1").freq == 137.1e6
        assert SATELLITES[key].downlink("removed").freq == 137.9e6


# -- stored settings -----------------------------------------------------------------------------
def test_settings_of_older_versions_stay_valid(setup: Setup) -> None:
    """Exactly as written before there were several satellites."""
    setup.file.parent.mkdir(parents=True)
    setup.file.write_text(
        '{\n  "location": {\n    "latitude": 51.4779,\n    "longitude": 0.0,\n'
        '    "altitude_m": 46.0\n  },\n  "auto_record": true,\n  "min_elevation": 30.0\n}\n'
    )
    setup.service = setup.new_service()
    station = SatelliteSettings(auto_record=True, min_elevation=30)
    assert setup.service.settings == PassSettings(location=GREENWICH, satellites={"iss": station})
    assert not setup.service.settings.of("meteor-m2-3").auto_record
    # Stored in the new way with the next change, and still the same.
    setup.service.set_satellite("meteor-m2-4", True, "lrpt-137.1")
    again = setup.new_service().settings
    assert again.location == GREENWICH
    assert again.of("iss") == SatelliteSettings(downlink=None, auto_record=True, min_elevation=30)
    assert again.of("meteor-m2-4").downlink == "lrpt-137.1"


def test_settings_of_the_previous_version_stay_valid(setup: Setup) -> None:
    """Several satellites, and automatic recording for the space station only."""
    setup.file.parent.mkdir(parents=True)
    setup.file.write_text(
        '{"location": {"latitude": 51.4779, "longitude": 0.0, "altitude_m": 46.0},'
        ' "auto_record": true, "min_elevation": 45.0, "satellites": {'
        '"iss": {"shown": false, "downlink": "sstv"},'
        '"meteor-m2-3": {"shown": true, "downlink": "lrpt-137.1"}}}'
    )
    settings = setup.new_service().settings
    assert settings.location == GREENWICH
    assert settings.of("iss") == SatelliteSettings(
        shown=False, downlink="sstv", auto_record=True, min_elevation=45
    )
    assert settings.of("meteor-m2-3") == SatelliteSettings(downlink="lrpt-137.1")


@pytest.mark.parametrize(
    "more",
    [
        {"satellites": {"iss": {"shown": "perhaps"}}},
        {"satellites": 5},
        {"from_the_future": [1, 2]},
        {"min_elevation": 200},
    ],
)
def test_what_is_not_understood_does_not_cost_the_location(more: dict[str, object]) -> None:
    text = json.dumps({"location": GREENWICH.model_dump(), "auto_record": True, **more})
    settings, ignored = read_settings(text)
    assert settings.location == GREENWICH
    assert settings.of("iss").auto_record
    assert ignored == list(more)


def test_a_satellite_that_was_removed_is_no_problem(setup: Setup) -> None:
    setup.locate()
    setup.file.write_text(
        json.dumps({"location": GREENWICH.model_dump(), "satellites": {"noaa-19": {}}})
    )
    setup.service = setup.new_service()
    setup.service._tick()
    assert [s["id"] for s in setup.sky["satellites"]] == ALL


# -- downloads -----------------------------------------------------------------------------------
def store(folder: Path, server: Server, clock: Clock) -> OrbitStore:
    return OrbitStore(SATELLITES, folder, server, clock)


@pytest.mark.parametrize("answer", ["No GP data found", OSError("timed out")])
def test_one_satellite_failing_does_not_affect_the_others(
    tmp_path: Path, clock: Clock, server: Server, answer: str | Exception
) -> None:
    server.others[57166] = answer
    orbits = store(tmp_path, server, clock)
    orbits.update(orbits.due(ALL))
    assert [orbits[k].orbit is not None for k in ALL] == [True, False, True]
    assert orbits["meteor-m2-3"].problem
    clock.now += 13 * HOUR
    assert {"iss", "meteor-m2-4"} <= set(orbits.due(ALL))


def test_a_refusal_stops_all_requests_until_asked(
    tmp_path: Path, clock: Clock, server: Server
) -> None:
    """The usage policy: stop querying at any answer other than 200, and tell a human."""
    server.others[57166] = FetchRefusedError("HTTP 403")
    orbits = store(tmp_path, server, clock)
    orbits.update(ALL)
    assert server.asked == [25544, 57166]
    for _ in range(3):
        clock.now += 24 * HOUR
        assert orbits.due(ALL) == store(tmp_path, server, clock).due(ALL) == []
    # Asked for by the user. The one that was refused comes last, and is refused again.
    assert orbits.allowed(ALL) == ALL
    orbits.update(orbits.allowed(ALL))
    assert server.asked[2:] == [59051, 25544, 57166]
    assert orbits.due(ALL) == []
    assert orbits.allowed(ALL) == []
    assert orbits.next_allowed(ALL) == clock.now + 2 * HOUR
    # Once the server answers, everything goes on by itself.
    server.others.clear()
    clock.now += 13 * HOUR
    orbits.update(orbits.allowed(ALL))
    clock.now += 13 * HOUR
    assert store(tmp_path, server, clock).due(ALL) == ALL


def test_two_hours_pass_between_downloads_whatever_happens(
    tmp_path: Path, clock: Clock, server: Server
) -> None:
    times: dict[int, list[dt.datetime]] = {n: [] for n in ANSWERS}

    def download(url: str) -> str:
        text = server(url)
        times[server.asked[-1]].append(clock.now)
        return text

    for step in range(72 * 6):
        clock.now = START + step * 10 * MINUTE
        orbits = OrbitStore(SATELLITES, tmp_path, download, clock)  # as if restarted
        orbits.update(orbits.allowed(ALL) if step % 5 == 0 else orbits.due(ALL))
    for asked in times.values():
        assert len(asked) > 20
        assert min(b - a for a, b in pairwise(asked)) >= 2 * HOUR


def test_the_file_of_older_versions_is_used(tmp_path: Path, clock: Clock, server: Server) -> None:
    """Or updating radiokit could lead to a download too soon after the last one."""
    old = {"text": CSV, "fetched": START.isoformat(), "attempted": START.isoformat()}
    (tmp_path / "iss-orbit.json").write_text(json.dumps({**old, "problem": None, "refused": False}))
    orbits = store(tmp_path, server, clock)
    assert orbits["iss"].orbit is not None
    assert orbits.due(ALL) == ALL[1:]


def test_the_wrong_satellite_is_not_accepted() -> None:
    with pytest.raises(ValueError, match="no orbit data"):
        Orbit.parse(METEOR_3, 59051)
    assert orbit_url(59051).endswith("?CATNR=59051&FORMAT=csv")


# -- positions and passes ------------------------------------------------------------------------
#: Calculated for Greenwich on 2026-12-24 with PyEphem 4 (its own SGP4, no refraction) from the same
#: orbit data: rise, highest point, set, highest elevation, azimuth of rise and set.
PYEPHEM = {
    "iss": [
        ("2026-12-25 01:34:34", "2026-12-25 01:39:29", "2026-12-25 01:44:25", 18.8, 208, 78),
        ("2026-12-25 03:10:22", "2026-12-25 03:15:48", "2026-12-25 03:21:14", 63.0, 246, 78),
    ],
    "meteor-m2-3": [
        ("2026-12-25 07:16:32", "2026-12-25 07:21:08", "2026-12-25 07:25:42", 5.4, 39, 115),
        ("2026-12-25 08:55:01", "2026-12-25 09:02:33", "2026-12-25 09:10:01", 40.8, 19, 175),
        ("2026-12-25 10:35:06", "2026-12-25 10:42:27", "2026-12-25 10:49:46", 37.2, 10, 224),
    ],
    "meteor-m2-4": [
        ("2026-12-25 01:00:26", "2026-12-25 01:04:57", "2026-12-25 01:09:26", 5.1, 40, 113),
        ("2026-12-25 02:38:57", "2026-12-25 02:46:29", "2026-12-25 02:53:59", 39.5, 20, 174),
        ("2026-12-25 04:19:06", "2026-12-25 04:26:31", "2026-12-25 04:33:54", 38.7, 10, 223),
    ],
}


@pytest.mark.parametrize("satellite", ALL)
def test_passes_agree_with_another_program(satellite: str) -> None:
    ours = predictor(satellite).passes(dt.datetime(2026, 12, 25, 0, 10, tzinfo=dt.UTC), 1)
    for p, (rise, top, end, height, rise_azimuth, set_azimuth) in zip(
        ours, PYEPHEM[satellite], strict=False
    ):
        for mine, other in ((p.rise, rise), (p.culmination, top), (p.set, end)):
            expected = dt.datetime.fromisoformat(other + "+00:00")
            assert abs(mine - expected) < 2 * SECOND
        assert p.max_elevation == pytest.approx(height, abs=0.1)
        assert p.rise_azimuth == pytest.approx(rise_azimuth, abs=0.6)
        assert p.set_azimuth == pytest.approx(set_azimuth, abs=0.6)
        assert len(p.path) == 25
        assert p.path[0][0] == pytest.approx(p.rise_azimuth, abs=0.01)
        assert max(e for _, e in p.path) == pytest.approx(p.max_elevation, abs=1.5)


def test_coverage() -> None:
    assert coverage_km(420) == pytest.approx(2252, abs=1)
    assert coverage_km(820) == pytest.approx(3072, abs=1)  # Meteor
    assert coverage_km(0) == 0


@pytest.mark.parametrize("satellite", ALL)
def test_the_path_and_the_position_agree(satellite: str) -> None:
    p = predictor(satellite)
    points = p.track(START, MINUTE, 110)
    assert len(points) == 110
    for i in (0, 37, 109):
        point, there = points[i], p.position(START + i * MINUTE)
        flat = math.hypot(point.east, point.north)
        assert math.degrees(math.atan2(point.up, flat)) == pytest.approx(there.elevation, abs=0.01)
        azimuth = math.degrees(math.atan2(point.east, point.north)) % 360
        assert azimuth == pytest.approx(there.azimuth, abs=0.01)
        assert math.hypot(flat, point.up) == pytest.approx(there.range_km, abs=0.1)
    inclination = 51.7 if satellite == "iss" else 81.6
    assert max(abs(x.latitude) for x in points) == pytest.approx(inclination, abs=0.8)


@pytest.mark.parametrize(
    "place", [Observer(90, 0), Observer(-90, 0), Observer(-17, 180), Observer(-17, -180)]
)
def test_the_poles_and_the_180th_meridian_are_places_like_others(place: Observer) -> None:
    passes = predictor("meteor-m2-3", place).passes(START, 1)
    assert len(passes) >= (14 if abs(place.latitude) == 90 else 4)
    assert all(p.rise < p.culmination < p.set for p in passes)
    assert all(-180 <= t.longitude <= 180 for t in predictor("iss", place).track(START, MINUTE, 99))


# -- the service ---------------------------------------------------------------------------------
def test_without_a_location_there_is_nothing(setup: Setup, server: Server) -> None:
    setup.service._tick()
    assert server.requests == 0
    assert setup.sky["passes"] == []
    assert [s["name"] for s in setup.sky["satellites"]] == ["ISS", "Meteor-M N2-3", "Meteor-M N2-4"]
    assert all(s["track"] is None for s in setup.sky["satellites"])
    setup.locate()
    assert len(setup.sky["passes"]) == 40
    setup.service.set_location(None)
    assert setup.sky["passes"] == []
    assert all(s["track"] is None for s in setup.sky["satellites"])


def test_what_browsers_get(setup: Setup) -> None:
    setup.locate()
    for s in setup.sky["satellites"]:
        track = s["track"]
        last = track["start"] + track["step_s"] * (len(track["points"]) - 1)
        assert track["start"] < START.timestamp() - 60
        assert last > START.timestamp() + track["period_s"] + 600
        assert {len(p) for p in track["points"]} == {7}
        assert (2200 if s["id"] == "iss" else 3000) < track["points"][0][3] < 3150
    passes = setup.sky["passes"]
    assert [p["rise"] for p in passes] == sorted(p["rise"] for p in passes)
    assert {p["satellite"] for p in passes} == set(ALL)
    assert len({p["id"] for p in passes}) == len(passes)


def test_paths_are_sent_now_and_then_only(setup: Setup) -> None:
    setup.locate()
    first = setup.sky["satellites"][1]["track"]
    sent = len(setup.out.satellites)
    for s in range(1, 595):
        setup.at(START + s * SECOND)
    assert setup.sky["satellites"][1]["track"] is first
    assert len(setup.out.satellites) <= sent + 1  # (a pass ended)
    setup.at(START + 601 * SECOND)
    assert setup.sky["satellites"][1]["track"]["start"] == first["start"] + 600
    # After the computer was asleep, or its clock was corrected.
    for now in (START + 5 * HOUR, START - HOUR):
        setup.at(now)
        assert abs(setup.sky["satellites"][1]["track"]["start"] - now.timestamp()) < 300


def test_a_pass_keeps_its_id(setup: Setup, server: Server) -> None:
    """What is highlighted in the page stays so when the pass is calculated again."""
    setup.locate()
    before = {p["id"]: p["rise"] for p in setup.sky["passes"]}
    newer = CSV.replace("200.7669", "200.9").replace("23T15:20:44", "23T15:20:52")
    server.answer = newer
    setup.clock.now += 2.1 * HOUR
    setup.service.update_orbit()
    wait_for(lambda: server.requests == 6 and not setup.service._downloads()["updating"])
    setup.service._tick()
    after = {p["id"]: p["rise"] for p in setup.sky["passes"]}
    kept = [k for k in after if k in before and k.startswith("iss")]
    assert len(kept) >= 8
    assert any(after[k] != before[k] for k in kept)


def test_a_pass_leaves_the_list_when_it_is_over(setup: Setup) -> None:
    setup.locate()
    first = setup.sky["passes"][0]
    setup.at(dt.datetime.fromisoformat(first["set"]))
    assert setup.sky["passes"][0]["id"] == first["id"]
    setup.at(dt.datetime.fromisoformat(first["set"]) + 25 * SECOND)
    assert first["id"] not in [p["id"] for p in setup.sky["passes"]]


def test_hiding_a_satellite(setup: Setup, server: Server) -> None:
    setup.service.set_satellite("meteor-m2-3", False, "lrpt-137.1")
    setup.service.set_satellite("iss", False, "packet-70cm")
    setup.service.set_location(GREENWICH)
    wait_for(lambda: server.requests == 2 and setup.orbits["meteor-m2-4"].orbit is not None)
    setup.service._tick()
    assert sorted(server.asked) == [25544, 59051]  # the SSTV panel still needs the space station
    assert len(setup.state["passes"]) == 12
    assert {p["satellite"] for p in setup.sky["passes"]} == {"meteor-m2-4"}
    shown = {
        s["id"]: (s["shown"], s["downlink"], s["track"] is None) for s in setup.sky["satellites"]
    }
    assert shown == {
        "iss": (False, "packet-70cm", True),
        "meteor-m2-3": (False, "lrpt-137.1", True),
        "meteor-m2-4": (True, "lrpt-137.9", False),
    }
    again = setup.new_service().settings
    assert again.satellites["meteor-m2-3"].downlink == "lrpt-137.1"
    setup.service.set_satellite("meteor-m2-3", True, "lrpt-137.1")
    wait_for(lambda: setup.orbits["meteor-m2-3"].orbit is not None)
    setup.service._tick()
    assert {p["satellite"] for p in setup.sky["passes"]} == {"meteor-m2-3", "meteor-m2-4"}
    for satellite, downlink in (("noaa-19", "apt"), ("iss", "lrpt-137.9")):
        with pytest.raises(ValueError, match="no such"):
            setup.service.set_satellite(satellite, True, downlink)


def test_old_orbit_data_is_used_and_its_age_known(setup: Setup, server: Server) -> None:
    setup.locate()
    server.answer = OSError("no route")
    server.others = {57166: OSError("no route"), 59051: OSError("no route")}
    setup.at(START + 30 * 24 * HOUR)
    wait_for(lambda: server.requests == 6)
    wait_for(lambda: not setup.service._downloads()["updating"])
    setup.service._tick()
    assert setup.sky["satellites"][0]["epoch"].startswith("2026-12-23")
    assert "could not be reached" in setup.sky["satellites"][0]["problem"]
    assert len(setup.sky["passes"]) == 40


def test_an_orbit_that_can_no_longer_be_calculated(setup: Setup, server: Server) -> None:
    """The others go on."""
    server.answer = CSV.replace(".84233E-4", ".9")  # it would have come down long ago
    setup.locate()
    iss, *others = setup.sky["satellites"]
    assert iss["track"] is None
    assert all(s["track"] for s in others)
    assert {p["satellite"] for p in setup.sky["passes"]} == {"meteor-m2-3", "meteor-m2-4"}


def test_the_location_is_not_in_what_is_stored_about_orbits(setup: Setup) -> None:
    place = Location(latitude=51.4779, longitude=0.0123, altitude_m=46)
    setup.service.set_location(place)
    wait_for(lambda: setup.orbits["meteor-m2-4"].orbit is not None)
    files = list((setup.folder / "cache").iterdir())
    assert len(files) == 3
    assert not any(x in f.read_text() for f in files for x in ("51.47", "0.0123"))


def test_commands(port: int) -> None:
    with ws(port) as conn:
        state = until(conn, "satellites")
        assert [s["shown"] for s in state["satellites"]] == [True] * 3
        choice = {"cmd": "satellite", "satellite": "meteor-m2-4", "shown": False}
        assert request(conn, **choice, downlink="lrpt-137.1")["ok"]
        assert "no such" in str(request(conn, **choice, downlink="apt"))
