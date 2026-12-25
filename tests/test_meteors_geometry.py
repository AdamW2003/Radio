"""Which transmitter suits a place. All places are public ones."""

from __future__ import annotations

import pytest

from radiokit.adsb.cpr import distance_km
from radiokit.meteors.geometry import dipole_leg_m, prospect, rank, reflection_area
from radiokit.meteors.transmitters import Transmitter, built_in_transmitters

GREENWICH = (51.48, 0.0)
SYDNEY = (-33.86, 151.21)
KNOWN = built_in_transmitters()


def station(latitude: float, longitude: float, **more: object) -> Transmitter:
    return Transmitter.model_validate(
        {
            "id": "x",
            "name": "X",
            "freq": 100e6,
            "latitude": latitude,
            "longitude": longitude,
            **more,
        }
    )


def test_ranks_by_what_both_ends_see() -> None:
    ranked = rank(KNOWN.values(), GREENWICH)
    assert {p.transmitter.id for p in ranked[:3]} == {"graves", "brams", "gb3mba"}
    assert all(p.score > 0.1 for p in ranked[:3])
    assert ranked[-1].score == 0
    assert "Too far" in prospect(KNOWN["graves"], SYDNEY).sentence


def test_sentences_do_not_tell_where_the_place_is() -> None:
    for p in rank(KNOWN.values(), GREENWICH):
        assert not any(c.isdigit() for c in p.sentence)


def test_too_close_and_switched_off() -> None:
    assert "Too close" in prospect(station(51.6, 0.1), GREENWICH).sentence
    off = prospect(station(48.0, 5.0, on_air=False), GREENWICH)
    assert off.score == 0 and "switched off" in off.sentence
    unknown = Transmitter(id="x", name="X", freq=100e6)
    assert prospect(unknown, GREENWICH).distance_km is None


def test_beams_count() -> None:
    here = GREENWICH
    all_round = prospect(station(47.0, 0.0), here)
    toward = prospect(station(47.0, 0.0, beam=[270, 90]), here)
    away = prospect(station(41.0, 0.0, beam=[90, 270]), here)
    assert all_round.area and toward.area
    assert toward.score < all_round.score
    assert away.area is None and "points away" in away.sentence


def test_area_lies_between_the_two_and_within_reach_of_both() -> None:
    there = (47.0, 8.0)
    area = reflection_area(GREENWICH, there)
    assert area is not None
    for point in area.outline:
        assert distance_km(GREENWICH, point) < 850
        assert distance_km(there, point) < 850
    assert distance_km(area.center, (49.3, 4.2)) < 60
    assert reflection_area(GREENWICH, there) == area


@pytest.mark.parametrize("south", [1, -1])
def test_works_across_the_180th_meridian_and_in_both_hemispheres(south: int) -> None:
    here, there = (south * 17.0, 178.0), (south * 14.0, -175.0)
    area = reflection_area(here, there)
    assert area is not None
    assert abs(area.center[1]) > 175
    assert distance_km(area.center, here) < 500
    normal = reflection_area((south * 17.0, 0.0), (south * 14.0, 7.0))
    assert normal is not None and normal.size_km2 == pytest.approx(area.size_km2, rel=0.02)
    found = prospect(station(*there), here)
    assert found.face_deg is not None and (found.face_deg > 90) == (south > 0)


def test_dipole() -> None:
    assert dipole_leg_m(143.05e6) == pytest.approx(0.5, abs=0.01)
