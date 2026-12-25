"""Showers against published values: IMO calendars 2020 to 2027 and the IAU Meteor Data Center."""

from __future__ import annotations

import datetime as dt
import math

import pytest

from radiokit.meteors.showers import Outlook, Shower, daily_rhythm, load_showers, outlook, sky
from radiokit.meteors.sun import apex, horizontal, sun_longitude, when_sun_at

GREENWICH = (51.4779, 0.0)
SYDNEY = (-33.8568, 151.2153)
#: On an island next to the 180th meridian.
SUVA = (-18.14, 178.44)
BY_CODE = {s.code: s for s in load_showers()}


def utc(*parts: int) -> dt.datetime:
    return dt.datetime(*parts, tzinfo=dt.UTC)  # type: ignore[arg-type]


# -- the Sun ---------------------------------------------------------------------------------------
#: Moments with a longitude of the Sun, as given in the texts of the IMO Meteor Shower Calendars.
PUBLISHED = [
    ((2016, 7, 28, 0, 7), 125.132),
    ((2020, 1, 4, 8, 20), 283.15),
    ((2020, 8, 16, 14, 18), 143.886),
    ((2020, 10, 8, 12, 30), 195.4),
    ((2020, 12, 14, 0, 50), 262.2),
    ((2022, 9, 1, 1, 0), 158.289),
    ((2024, 5, 23, 17, 55), 62.747),
    ((2024, 12, 21, 23, 49), 270.27),
    ((2025, 4, 7, 13, 35), 17.637),
    ((2025, 8, 12, 13, 15), 139.736),
    ((2025, 10, 8, 15, 52), 195.269),
    ((2026, 1, 1, 12, 46), 280.752),
    ((2026, 4, 22, 19, 40), 32.32),
]


@pytest.mark.parametrize(("when", "longitude"), PUBLISHED)
def test_the_sun_is_where_it_was_published(when: tuple[int, ...], longitude: float) -> None:
    assert sun_longitude(utc(*when)) == pytest.approx(longitude, abs=0.005)
    found = when_sun_at(longitude, utc(*when) + dt.timedelta(days=20))
    assert abs(found - utc(*when)) < dt.timedelta(minutes=8)


# -- dates -----------------------------------------------------------------------------------------
#: Peak dates from table 5 of the calendars of these years, for showers whose peak wasn't revised.
YEARS = range(2020, 2028)
PEAKS = {
    "QUA": "0104 0103 0103 0104 0104 0103 0103 0104",
    "ACE": "0208 0208 0208 0208 0209 0208 0208 0208",
    "LYR": "0422 0422 0422 0423 0422 0422 0422 0423",
    # (2021 has May 5, but with the same 45.5 degrees as 2025, which are reached on May 6.)
    "ETA": "0505 0506 0506 0506 0505 0506 0506 0506",
    "PER": "0812 0812 0813 0813 0812 0812 0813 0813",
    "AUR": "0831 0901 0901 0901 0831 0901 0901 0901",
    "SPE": "0909 0909 0909 0909 0909 0909 0909 0910",
    "DRA": "1008 1008 1009 1009 1008 1008 1009 1009",
    "ORI": "1021 1021 1021 1022 1021 1021 1021 1022",
    "LEO": "1117 1117 1117 1118 1117 1117 1117 1118",
    "HYD": "1209 1209 1209 1209 1209 1209 1209 1209",
    "GEM": "1214 1214 1214 1214 1214 1214 1214 1214",
    "URS": "1222 1222 1222 1223 1222 1222 1222 1223",
}


@pytest.mark.parametrize("code", PEAKS)
def test_peaks_are_on_the_published_days(code: str) -> None:
    for year, published in zip(YEARS, PEAKS[code].split(), strict=True):
        month, day = int(published[:2]), int(published[2:])
        expected = utc(year, month, day)
        peak = when_sun_at(BY_CODE[code].peak, expected)
        # Within that day, or by the rounding of the published longitude just beside it.
        slack = dt.timedelta(hours=13 if BY_CODE[code].peak % 1 == 0 else 1)
        assert expected - slack <= peak <= expected + dt.timedelta(days=1) + slack, (year, peak)


def find(when: dt.datetime, code: str) -> Outlook:
    return next(o for o in outlook(when) if o.shower.code == code)


def test_activity_across_the_new_year() -> None:
    """The Quadrantids are active from December 28 to January 12."""
    for now in (utc(2026, 12, 30), utc(2027, 1, 5)):
        found = find(now, "QUA")
        assert found.active(now)
        assert found.begin.date() == dt.date(2026, 12, 28)
        assert found.peak.date() == dt.date(2027, 1, 4)
        assert found.end.date() == dt.date(2027, 1, 12)
    later = find(utc(2027, 1, 20), "QUA")
    assert not later.active(utc(2027, 1, 20))
    assert later.peak.year == 2028


@pytest.mark.parametrize("day", range(0, 366, 7))
def test_the_outlook_is_always_about_now_or_the_next_time(day: int) -> None:
    now = utc(2028, 1, 1, 3) + dt.timedelta(days=day)
    found = outlook(now)
    assert len(found) == len(load_showers())
    for o in found:
        assert o.begin < o.peak < o.end
        assert now < o.end
        assert o.begin - now < dt.timedelta(days=366)
        assert o.end - o.begin < dt.timedelta(days=70)
    active = [o.active(now) for o in found]
    assert active == sorted(active, reverse=True)  # the active ones first


def test_the_published_days_of_activity() -> None:
    def days(code: str, year: int) -> tuple[str, str]:
        found = find(utc(year, 1, 20), code)
        return found.begin.strftime("%b %d"), found.end.strftime("%b %d")

    for year in (2024, 2027, 2031):
        assert days("PER", year) == ("Jul 17", "Aug 24")
        assert days("GEM", year) == ("Dec 04", "Dec 20")
        assert days("LYR", year) == ("Apr 14", "Apr 30")


# -- radiants --------------------------------------------------------------------------------------
#: From table 6 of the IMO calendar for 2026: date, right ascension, declination.
RADIANTS = {
    "LYR": [("0415", 263, 34), ("0425", 274, 34)],
    "ETA": [("0425", 328, -5), ("0520", 349, 5)],
    "PER": [("0725", 22, 53), ("0810", 45, 57), ("0820", 57, 58)],
    "SDA": [("0715", 329, -19), ("0815", 352, -12)],
    "CAP": [("0715", 294, -14), ("0810", 318, -6)],
    "ORI": [("1010", 88, 15), ("1030", 101, 16)],
    "STA": [("0930", 25, 7), ("1115", 60, 16)],
    "NTA": [("1025", 43, 19), ("1125", 70, 24)],
    "LEO": [("1110", 147, 24), ("1125", 156, 20)],
    "PUP": [("1205", 122, -45), ("1215", 128, -45)],
    "HYD": [("1205", 122, 3), ("1220", 134, 0)],
    "GEM": [("1205", 103, 33), ("1220", 118, 32)],
    "ACE": [("0205", 206, -58), ("0220", 224, -62)],
    "ARI": [("0605", 42, 24), ("0610", 47, 24)],
}


def apart(a: tuple[float, float], b: tuple[float, float]) -> float:
    (ra, da), (rb, db) = [tuple(map(math.radians, p)) for p in (a, b)]
    cosine = math.sin(da) * math.sin(db) + math.cos(da) * math.cos(db) * math.cos(ra - rb)
    return math.degrees(math.acos(min(1.0, cosine)))


@pytest.mark.parametrize("code", RADIANTS)
def test_radiants_move_as_published(code: str) -> None:
    # The IMO and the Meteor Data Center disagree about how fast that of the CAP moves.
    limit = 6.0 if code == "CAP" else 3.5
    for date, ra, dec in RADIANTS[code]:
        when = utc(2026, int(date[:2]), int(date[2:]))
        assert apart(BY_CODE[code].radiant_at(sun_longitude(when)), (ra, dec)) < limit, date


def test_the_list_is_complete_and_has_its_sources() -> None:
    showers = load_showers()
    assert len(showers) == 34 == len({s.number for s in showers})
    assert sum(s.daytime for s in showers) == 9
    for s in showers:
        assert (s.zhr is not None) + s.variable + s.daytime >= 1, s.code
        assert (s.peak - s.active[0]) % 360 < (s.active[1] - s.active[0]) % 360, s.code


# -- the sky of a place ----------------------------------------------------------------------------
def test_places_in_the_sky() -> None:
    # The celestial pole is as high as the latitude, in both hemispheres.
    for latitude, longitude in (GREENWICH, SYDNEY, SUVA):
        pole = 90.0 if latitude > 0 else -90.0
        azimuth, elevation = horizontal(0, pole, latitude, longitude, utc(2000, 1, 1, 12))
        assert elevation == pytest.approx(abs(latitude), abs=0.05)
        assert math.cos(math.radians(azimuth)) == pytest.approx(1 if latitude > 0 else -1, abs=1e-3)
    # An example of Meeus, Astronomical Algorithms, 13.b: Venus from Washington. His azimuth
    # counts from the south, and his position is that of the date.
    azimuth, elevation = horizontal(
        347.3193 + 0.163, -6.7199 + 0.071, 38.9214, -77.0656, utc(1987, 4, 10, 19, 21)
    )
    assert azimuth == pytest.approx(68.034 + 180, abs=0.1)
    assert elevation == pytest.approx(15.125, abs=0.1)


def highest(shower: Shower, place: tuple[float, float]) -> float:
    return sky(shower, *place, utc(2026, 12, 14)).highest


@pytest.mark.parametrize("place", [GREENWICH, SYDNEY, SUVA])
def test_how_high_radiants_get(place: tuple[float, float]) -> None:
    for shower in load_showers():
        peak = when_sun_at(shower.peak, utc(2026, 7, 1))
        found = sky(shower, *place, peak - dt.timedelta(hours=12))
        culmination = 90 - abs(place[0] - shower.radiant[1])
        assert found.highest == pytest.approx(culmination, abs=1.0), shower.code
        if culmination < 9:
            assert found.best is None
        elif culmination > 11:
            assert found.best is not None
            begin, end = found.best
            assert 0 < end - begin <= 86400


def test_some_radiants_never_rise() -> None:
    assert sky(BY_CODE["URS"], *SYDNEY, utc(2026, 12, 22)).highest < 0
    assert sky(BY_CODE["ACE"], *GREENWICH, utc(2026, 2, 8)).highest < 0
    assert sky(BY_CODE["URS"], *GREENWICH, utc(2026, 12, 22)).lowest > 0  # and some never set


def test_best_hours() -> None:
    """The radiant of the Geminids is highest at about 2 in the morning, by the Sun."""
    for (latitude, longitude), clock in ((GREENWICH, 0.0), (SYDNEY, 10.08), (SUVA, 11.9)):
        found = sky(BY_CODE["GEM"], latitude, longitude, utc(2026, 12, 13, 12))
        assert found.best is not None
        begin, end = found.best
        middle = dt.datetime.fromtimestamp((begin + end) / 2, dt.UTC) + dt.timedelta(hours=clock)
        assert middle.hour + middle.minute / 60 == pytest.approx(2.0, abs=0.4)


@pytest.mark.parametrize("place", [GREENWICH, SYDNEY, SUVA])
@pytest.mark.parametrize("month", [3, 6, 9, 12])
def test_the_daily_rhythm_is_the_same_everywhere(place: tuple[float, float], month: int) -> None:
    """Most meteors at about 6 in the morning by the Sun, and fewest in the evening."""
    points = daily_rhythm(*place, utc(2026, month, 21))
    top = max(points, key=lambda p: p[1])[0]
    by_sun = (top / 3600 + place[1] / 15) % 24
    assert by_sun == pytest.approx(6, abs=1)
    evening = min(points, key=lambda p: p[1])[0]
    assert abs(abs(top - evening) / 3600 - 12) <= 1


def test_the_apex_is_a_quarter_behind_the_sun() -> None:
    # In March the Sun is at 0 h, so the Earth flies toward 18 h, far in the south.
    ra, dec = apex(utc(2026, 3, 20, 14))
    assert ra == pytest.approx(270, abs=0.6)
    assert dec == pytest.approx(-23.44, abs=0.1)
