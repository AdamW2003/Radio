"""Where a balloon will land: real flights, invented ones, and what must not go wrong."""

from __future__ import annotations

import json
import math
import time
from pathlib import Path

import numpy as np
import pytest

from radiokit.adsb.cpr import distance_km
from radiokit.rs41.calibration import standard_pressure
from radiokit.rs41.landing import Landing, Sounding

FLIGHTS = json.loads((Path(__file__).parent / "landing_flights.json").read_text())["flights"]


def rise(
    sounding: Sounding, low: float = 100, high: float = 25_000, wind: tuple[float, float] = (10, 0)
) -> float:
    """Up at 5 m/s. Returns the time."""
    now = 0.0
    for altitude in np.arange(low, high, 5.0):
        sounding.add(now, float(altitude), wind, 5.0)
        now += 1
    return now


def thinness(altitude: float) -> float:
    def density(h: float) -> float:
        return standard_pressure(h) - standard_pressure(h + 10)

    return math.sqrt(density(0) / density(altitude))


def inside(place: tuple[float, float], outline: list[tuple[float, float]]) -> bool:
    x, y = place
    odd = False
    for (ax, ay), (bx, by) in zip(outline, outline[1:] + outline[:1], strict=True):
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            odd = not odd
    return odd


@pytest.mark.parametrize("flight", FLIGHTS, ids=lambda f: f["sounding"])
def test_real_flights(flight: dict[str, object]) -> None:
    """Published soundings by others, which weren't used to set any number in the simulation."""
    rows = np.array(flight["rows"])
    seconds = np.arange(0, rows[-1, 0])
    altitude, lat, lon, east, north = (
        np.interp(seconds, rows[:, 0], rows[:, i]) for i in range(1, 6)
    )
    climb = np.gradient(altitude)
    burst = int(altitude.argmax())
    end = (rows[-1, 2], rows[-1, 3])
    sounding, errors, found = Sounding(), {}, {}
    for i in range(seconds.size):
        sounding.add(i, float(altitude[i]), (float(east[i]), float(north[i])), float(climb[i]))
        for name, now in (
            ("burst", i == burst + 300),
            ("middle", i > burst and altitude[i] < 10_000),
            ("low", i > burst and altitude[i] < 4_000),
        ):
            if now and name not in errors:
                landing = sounding.landing((float(lat[i]), float(lon[i])), float(altitude[i]))
                assert landing is not None
                errors[name], found[name] = distance_km(landing.place, end), landing
                assert landing.wind_known > 0.95
    went = distance_km((lat[burst], lon[burst]), end)
    # Better than looking where it burst. It takes some minutes until the fall is steady.
    assert errors["burst"] < 0.6 * went
    assert errors["middle"] < 7 and errors["low"] < 2.5
    # It says itself how sure it is.
    assert found["low"].radius_km < found["middle"].radius_km < found["burst"].radius_km
    for name, landing in found.items():
        assert errors[name] < 1.5 * landing.radius_km


def test_a_calm_flight_ends_where_it_should() -> None:
    """The same wind everywhere, and a fall as in the textbook."""
    sounding = Sounding()
    now = rise(sounding, high=20_000)
    altitude, east = 20_000.0, 0.0
    while altitude > 12_000:
        fall = 5 * thinness(altitude)
        sounding.add(now, altitude, (10, 0), -fall)
        altitude, now, east = altitude - fall, now + 1, east + 10
    landing = sounding.landing((50.0, 5.0), altitude)
    assert landing is not None
    rest = 0.0
    while altitude > 100:
        altitude -= 5 * thinness(altitude)
        rest += 1
    assert landing.after_s[1] == pytest.approx(rest, rel=0.05)
    assert landing.after_s[0] < landing.after_s[1] < landing.after_s[2]
    # To the east, by the wind.
    assert distance_km((50.0, 5.0), landing.place) == pytest.approx(rest / 100, rel=0.06)
    assert landing.place[1] > 5 and landing.place[0] == pytest.approx(50, abs=0.01)
    assert landing.burst_m is None


def test_the_areas_hold_what_they_promise() -> None:
    sounding = Sounding()
    rise(sounding)
    landing = sounding.landing((50.0, 5.0), 25_000)
    assert landing is not None
    assert len(landing.points) == 50
    assert 12 <= sum(inside(p, landing.half) for p in landing.points) <= 38
    assert 40 <= sum(inside(p, landing.most) for p in landing.points) <= 50
    assert all(inside(p, landing.most) for p in landing.half)


def test_it_gets_surer_with_what_is_heard() -> None:
    def after(low: float, high: float) -> Landing:
        sounding = Sounding()
        rise(sounding, low, high)
        landing = sounding.landing((50.0, 5.0), high)
        assert landing is not None and landing.burst_m is not None
        assert landing.burst_m > high
        return landing

    early, late = after(100, 3_000), after(100, 27_000)
    assert early.radius_km > 1.3 * late.radius_km
    assert early.wind_known < 0.4 < 0.8 < late.wind_known
    # Of one that was only heard high up, the winds further down aren't known.
    halfway = after(20_000, 27_000)
    assert halfway.radius_km > 1.1 * late.radius_km
    assert halfway.wind_known < 0.5


def test_low_on_the_way_down_the_ground_is_still_below() -> None:
    sounding = Sounding()
    now = rise(sounding, low=60, high=3_000)
    for altitude in np.arange(3_000, 500, -5.0):
        sounding.add(now, float(altitude), (5, 5), -5)
        now += 1
    landing = sounding.landing((50.0, 5.0), 500)
    assert landing is not None
    assert landing.after_s[1] == pytest.approx(440 / 5, rel=0.15)
    assert landing.radius_km < 0.5


def test_a_gust_is_not_a_new_ascent() -> None:
    def fall(gust: bool) -> Landing:
        sounding = Sounding()
        now = rise(sounding, high=10_000)
        for i, altitude in enumerate(np.arange(10_000, 5_000, -8.0)):
            sounding.add(now + i, float(altitude), (10, 0), 3.0 if gust and i % 100 > 96 else -8.0)
        landing = sounding.landing((50.0, 5.0), 5_000)
        assert landing is not None and landing.burst_m is None
        return landing

    calm, gusty = fall(False), fall(True)
    assert gusty.radius_km == pytest.approx(calm.radius_km, rel=0.1)
    assert gusty.after_s[1] == pytest.approx(calm.after_s[1], rel=0.05)


def test_when_nothing_can_be_said() -> None:
    assert Sounding().landing((50.0, 5.0), 100) is None
    waiting, floating, beginning = Sounding(), Sounding(), Sounding()
    for i in range(200):
        waiting.add(i, 20, (0, 0), 0)
        floating.add(i, 15_000, (20, 0), 0.1)
    for i in range(5):
        beginning.add(i, 100 + 5 * i, (3, 0), 5)
    assert waiting.landing((50.0, 5.0), 20) is None
    assert floating.landing((50.0, 5.0), 15_000) is None
    assert beginning.landing((50.0, 5.0), 120) is None


@pytest.mark.parametrize("place", [(89.9, 10.0), (-89.99, 0.0), (0.0, 179.99), (10.0, -179.99)])
@pytest.mark.parametrize("altitude", [-50.0, 0.0, 600.0, 44_900.0, 45_100.0, 90_000.0])
def test_anywhere(place: tuple[float, float], altitude: float) -> None:
    """A sonde can claim anything. What comes out is always a place on the Earth."""
    for climb in (5.0, -5.0):
        sounding = Sounding()
        for i in range(100):
            sounding.add(i, altitude, (80, -90), climb)
        landing = sounding.landing(place, altitude)
        if landing is None:
            continue
        for lat, lon in [landing.place, *landing.half, *landing.most, *landing.points]:
            assert -90 <= lat <= 90 and -180 <= lon <= 180
        assert all(math.isfinite(x) and x >= 0 for x in (landing.radius_km, *landing.after_s))


def test_the_same_flight_gives_the_same_answer_and_soon() -> None:
    def make() -> Sounding:
        sounding = Sounding()
        rise(sounding)
        return sounding

    a, b = make(), make()
    first = a.landing((50.0, 5.0), 25_000)
    assert first == b.landing((50.0, 5.0), 25_000)
    t0 = time.perf_counter()
    for _ in range(10):
        a.landing((50.0, 5.0), 25_000)
    assert (time.perf_counter() - t0) / 10 < 0.2  # here it takes 0.01 s
