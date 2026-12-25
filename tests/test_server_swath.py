"""Where weather images belong on the map, and how well coastlines agree."""

from __future__ import annotations

import datetime as dt
import math
from typing import Any

import numpy as np
import pytest

pytest.importorskip("skyfield", reason="needs the 'ui' extra")

import meteor_scene
from fake_satdump import STRIP_S
from radiokit.server.orbit import Orbit, to_skyfield
from radiokit.server.swath import (
    LINE_S,
    WIDTH,
    Geometry,
    Swath,
    SwathError,
    compare_with_coast,
    read_coast,
    to_space,
)
from test_server_passes import METEOR_3, METEOR_4

ORBIT_3, ORBIT_4 = Orbit.parse(METEOR_3, 57166), Orbit.parse(METEOR_4, 59051)
DAY = dt.datetime(2026, 12, 25, tzinfo=dt.UTC)


def swath(
    minutes: float, strips: int = 100, orbit: Orbit = ORBIT_4, geometry: Geometry | None = None
) -> Swath:
    start = (DAY + dt.timedelta(minutes=minutes)).timestamp()
    return Swath(orbit, [start + i * STRIP_S for i in range(strips)], 8 * strips, geometry)


def below(orbit: Orbit, times: list[dt.datetime]) -> Any:
    """The points below the satellite."""
    from skyfield.api import wgs84

    point = wgs84.geographic_position_of(orbit.satellite.at(to_skyfield(times)))
    return to_space(point.latitude.degrees, point.longitude.degrees)


def when(latitude: float, longitude: float, orbit: Orbit = ORBIT_4) -> float:
    """Minutes into the day at which the satellite is closest to a place."""
    times = [DAY + dt.timedelta(minutes=i / 4) for i in range(4 * 1440)]
    distance = np.linalg.norm(below(orbit, times) - to_space(latitude, longitude), axis=1)
    assert distance.min() < 1000
    return int(distance.argmin()) / 4


def km(a: tuple[Any, Any], b: tuple[Any, Any]) -> Any:
    return np.linalg.norm(to_space(*a) - to_space(*b), axis=-1)


# -- geometry ------------------------------------------------------------------------------------
def test_the_middle_of_a_line_is_below_the_satellite() -> None:
    s = swath(600)
    x = WIDTH / 2 - 1 + 0.06 / 110.1 * WIDTH  # (makes up for the tilt that SatDump adds)
    for line in (0, 4, 399.5, 799):
        assert np.linalg.norm(to_space(*s.ground(x, line)) - below(ORBIT_4, [s.time(line)])[0]) < 1


def test_the_size_of_the_swath_is_that_of_the_instrument() -> None:
    """MSU-MR: 2800 km wide or more, and 1 km fine in the middle."""
    s = swath(600)
    edge = np.arange(WIDTH)
    points = to_space(*s.ground(edge, 400))
    assert 2800 < np.linalg.norm(np.diff(points, axis=0), axis=1).sum() < 3000
    assert km(s.ground(784, 400), s.ground(785, 400)) == pytest.approx(1.0, abs=0.05)
    assert km(s.ground(784, 400), s.ground(784, 401)) == pytest.approx(1.0, abs=0.05)


def test_right_and_left() -> None:
    """Flying south, east is on the left hand and has to be on the right side of the image."""
    south, north = swath(when(50, 10)), swath(when(50, 10) + 101.2 / 2)
    for s in (south, north):
        flying_north = s.ground(784, 799)[0] > s.ground(784, 0)[0]
        assert abs(s.ground(784, 400)[0]) < 75
        (_, west), (_, east) = s.ground(200, 400), s.ground(1300, 400)
        assert ((east - west + 180) % 360 - 180 > 0) == (not flying_north)


def satdump(orbit: Orbit, x: int, time: dt.datetime, c: dict[str, float]) -> tuple[float, float]:
    """SatDump's NormalLineSatProj and raytrace_to_earth, rewritten step by step in its own way."""
    from skyfield.api import wgs84
    from skyfield.framelib import itrs

    at = to_skyfield([time + dt.timedelta(seconds=c["timestamp_offset"])])[0]
    geocentric = orbit.satellite.at(at)
    turn = itrs.rotation_at(at)
    position, velocity = turn @ geocentric.position.km, turn @ geocentric.velocity.km_per_s
    point = wgs84.geographic_position_of(geocentric)
    nadir = wgs84.latlon(point.latitude.degrees, point.longitude.degrees).itrs_xyz.km - position

    def rotate(a: Any, b: Any, theta: float) -> Any:
        parallel = a @ b / (b @ b) * b
        ortho = a - parallel
        w = np.cross(b, ortho)
        size = np.linalg.norm(ortho)
        x1, x2 = math.cos(theta) / size, math.sin(theta) / np.linalg.norm(w)
        return size * (x1 * ortho + x2 * w) + parallel

    final_x = (WIDTH - 1) - x
    roll = -(((final_x - WIDTH / 2.0) / WIDTH) * c["scan_angle"]) + c["roll_offset"] - 0.06
    velocity = rotate(velocity, nadir, math.radians(c["yaw_offset"]))
    side = rotate(velocity, nadir, math.radians(90))
    u, v, w = rotate(
        rotate(nadir, velocity, math.radians(roll)), side, math.radians(c["pitch_offset"])
    )
    a = b = 6378.137
    e = 6356.752314245
    px, py, pz = position
    value = -(a**2) * b**2 * w * pz - a**2 * e**2 * v * py - b**2 * e**2 * u * px
    radical = (
        a**2 * b**2 * w**2 + a**2 * e**2 * v**2 - a**2 * v**2 * pz**2
        + 2 * a**2 * v * w * py * pz - a**2 * w**2 * py**2 + b**2 * e**2 * u**2
        - b**2 * u**2 * pz**2 + 2 * b**2 * u * w * px * pz - b**2 * w**2 * px**2
        - e**2 * u**2 * py**2 + 2 * e**2 * u * v * px * py - e**2 * v**2 * px**2
    )  # fmt: skip
    magnitude = a**2 * b**2 * w**2 + a**2 * e**2 * v**2 + b**2 * e**2 * u**2
    d = (value - a * b * e * math.sqrt(radical)) / magnitude
    x1, y1, z1 = px + d * u, py + d * v, pz + d * w
    # (On the ellipsoid itself this is exact.)
    return (
        math.degrees(math.atan2(z1, (e / a) ** 2 * math.hypot(x1, y1))),
        math.degrees(math.atan2(y1, x1)),
    )


CONFIGS = [
    # Of SatDump 1.2.2 for Meteor-M N2-3, and for N2-4.
    {"scan_angle": 110.1, "roll_offset": -0.31, "pitch_offset": -3.1, "yaw_offset": 0.75,
     "timestamp_offset": -0.3},
    {"scan_angle": 110.1, "roll_offset": -0.4, "pitch_offset": 0, "yaw_offset": 0,
     "timestamp_offset": 1},
]  # fmt: skip


@pytest.mark.parametrize(("orbit", "config"), list(zip((ORBIT_3, ORBIT_4), CONFIGS, strict=True)))
def test_places_agree_with_those_of_satdump(orbit: Orbit, config: dict[str, float]) -> None:
    geometry = Geometry.read({"type": "normal_single_line", **config})
    assert geometry is not None
    for minutes in (0, 333, 650.5):
        s = swath(minutes, 100, orbit, geometry)
        for x in (0, 300, 783, 1567):
            for line in (0, 401, 799):
                expected = satdump(orbit, x, s.time(line), config)
                assert km(s.ground(x, line), expected) < 0.1


def test_unknown_or_absurd_settings_are_not_used() -> None:
    good = {"type": "normal_single_line", **CONFIGS[0]}
    assert Geometry.read(good) == Geometry(
        scan=110.1, roll=-0.31, pitch=-3.1, yaw=0.75, delay_s=-0.3
    )
    for bad in (None, 5, {}, {**good, "type": "normal_per_ifov"}, {**good, "scan_angle": 1e9}):
        assert Geometry.read(bad) is None
    assert Geometry.read({**good, "roll_offset": "left"}) is None


#: Where it matters: usual, over both poles, and where the 180th meridian passes.
PLACES = {"Europe": (50, 10), "north": (81, 0), "south": (-81, 90), "180": (0, 179)}


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("geometry", [None, Geometry(roll=-0.31, pitch=-3.1, yaw=0.75)])
def test_there_and_back(place: str, geometry: Geometry | None) -> None:
    minutes = when(*PLACES[place])
    s = swath(minutes - 1.5, 146, geometry=geometry)
    x, line = np.meshgrid(np.linspace(0, WIDTH - 1, 40), np.linspace(0, s.lines - 1, 50))
    latitude, longitude = s.ground(x, line)
    assert np.isfinite(latitude).all()
    back = s.find(to_space(latitude, longitude))
    assert np.abs(back[0] - x).max() < 0.05
    assert np.abs(back[1] - line).max() < 0.05
    if place in ("north", "south"):  # the pole is in the image, and all longitudes with it
        assert abs(latitude).max() > 88
        assert np.isfinite(s.find(to_space(math.copysign(90, PLACES[place][0]), 0))[0])
    if place == "180":
        assert longitude.min() < -170
        assert longitude.max() > 170


def test_places_outside_are_not_found() -> None:
    s = swath(when(50, 10))
    latitude, longitude = s.ground(784, 400)
    everywhere = to_space(*np.meshgrid(np.arange(-89, 90, 3), np.arange(-180, 180, 3)))
    x, _ = s.find(everywhere)
    seen = everywhere[np.isfinite(x)]
    assert 0 < len(seen) < 100
    assert np.linalg.norm(seen - to_space(latitude, longitude), axis=1).max() < 1700
    assert np.isnan(s.find(-to_space(latitude, longitude))[0])  # the other side of the Earth


def test_the_mesh_is_fine_enough() -> None:
    s = swath(when(81, 0) - 1.5, 146)
    mesh = s.mesh()
    assert (mesh["x"][0], mesh["x"][-1], mesh["y"][0], mesh["y"][-1]) == (0, WIDTH, 0, s.lines)
    points = np.array(mesh["points"])
    assert points.shape == (len(mesh["y"]), len(mesh["x"]), 2)
    corners = to_space(points[..., 0], points[..., 1])
    middle = (corners[:-1, :-1] + corners[1:, :-1] + corners[:-1, 1:] + corners[1:, 1:]) / 4
    x = (np.array(mesh["x"][:-1]) + mesh["x"][1:]) / 2 - 0.5
    y = (np.array(mesh["y"][:-1]) + mesh["y"][1:]) / 2 - 0.5
    truth = to_space(*s.ground(x[None, :], y[:, None]))
    error = np.linalg.norm(middle - truth, axis=-1)
    assert error.max() < 1  # km


# -- times ---------------------------------------------------------------------------------------
def test_lost_and_wrong_times_do_no_harm() -> None:
    start = DAY.timestamp() + 36_000
    good: list[float | None] = [start + i * STRIP_S for i in range(200)]
    damaged = list(good)
    damaged[0] = damaged[70] = None
    damaged[1:60:3] = [t + 3600 for t in good[1:60:3] if t]
    a, b = Swath(ORBIT_4, good, 1600), Swath(ORBIT_4, damaged, 1600)
    assert abs((a.time(0) - b.time(0)).total_seconds()) < 0.01
    assert abs((a.time(1599) - b.time(1599)).total_seconds()) < 0.01
    assert a.time(4).timestamp() == pytest.approx(start, abs=1e-3)
    assert (a.time(6.5) - a.time(0)).total_seconds() == pytest.approx(6.5 * LINE_S, abs=1e-4)


@pytest.mark.parametrize(
    "times", [[], [None] * 50, [DAY.timestamp()], [DAY.timestamp() + i * 7 for i in range(50)]]
)
def test_without_usable_times_there_is_no_place(times: list[float | None]) -> None:
    with pytest.raises(SwathError):
        Swath(ORBIT_4, times, 400)


def test_an_orbit_that_is_far_too_old_is_refused() -> None:
    decades = (DAY + dt.timedelta(days=365 * 60)).timestamp()
    with pytest.raises(SwathError, match="orbit"):
        Swath(ORBIT_4, [decades + i * STRIP_S for i in range(50)], 400)


# -- coastlines ----------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def coast() -> Any:
    return read_coast(meteor_scene.COAST)


@pytest.mark.parametrize("clouds", [0.0, 0.5])
def test_the_error_is_measured_by_the_coastlines(coast: Any, clouds: float) -> None:
    """The instrument is tilted by a known amount that the calculation doesn't know about."""
    minutes = when(55, 5) - 2
    exact = swath(minutes, 150)
    assert compare_with_coast(meteor_scene.render(exact, clouds=clouds), exact, coast) is not None
    tilted = swath(minutes, 150, geometry=Geometry(roll=0.5, pitch=-2.0))
    found = compare_with_coast(meteor_scene.render(tilted, clouds=clouds), exact, coast)
    assert found is not None
    truth = km(exact.ground(784, 600), tilted.ground(784, 600))
    assert truth == pytest.approx(30, abs=2)
    assert found.error_km == pytest.approx(truth, abs=3)
    assert found.along_km == pytest.approx(28.6, abs=3)
    assert found.across_km == pytest.approx(7.2, abs=2)
    # Read that much farther on, the image fits.
    x, line = 700.0, 500.0
    assert km(exact.ground(x, line), tilted.ground(x + found.dx, line + found.dy)) < 3


def test_a_right_position_has_a_small_error(coast: Any) -> None:
    s = swath(when(55, 5) - 2, 150)
    image = meteor_scene.render(s)
    image[200:240] = 0  # lost
    found = compare_with_coast(image, s, coast)
    assert found is not None
    assert found.error_km < 2


def test_clouds_alone_are_not_mistaken_for_coasts(coast: Any) -> None:
    s = swath(when(55, 5) - 2, 150)
    for clouds in (0.2, 0.6):
        image = meteor_scene.render(s, clouds=clouds, coasts=False)
        assert compare_with_coast(image, s, coast) is None
    assert compare_with_coast(np.zeros_like(image), s, coast) is None


def test_at_sea_nothing_can_be_compared(coast: Any) -> None:
    s = swath(when(-45, -120), 60)
    assert compare_with_coast(meteor_scene.render(s), s, coast) is None


def test_leaving_out_what_is_far_away_changes_nothing() -> None:
    lines, pixels = np.meshgrid(np.arange(-50, 850, 37.0), np.arange(-40, 1610, 97.0))
    s = swath(0)
    near = to_space(*s.ground(pixels, lines))
    near = near[np.isfinite(near).all(axis=-1)]
    for points in (near, -near, near[0], near[:0]):
        np.testing.assert_array_equal(s.find(points), s._find(points))
