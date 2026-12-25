"""Where the Sun is, and where a place in the sky is seen. No ephemeris is needed.

Showers come back at the same place of the Earth's orbit, not on the same day: that place is told
by the ecliptic longitude of the Sun, given here for the equinox J2000.0 as in published lists. The
formulas for it are those of J. Meeus, *Astronomical Algorithms* (chapter 25) and *Astronomical
Formulae for Calculators* (chapter 18, for the influence of the planets and the Moon). In the years
1950 to 2100 they are right within about 0.003 degrees, or 5 minutes.
"""

from __future__ import annotations

import datetime as dt
import math

__all__ = ["apex", "horizontal", "sun_longitude", "when_sun_at"]

_J2000 = dt.datetime(2000, 1, 1, 12, tzinfo=dt.UTC)
#: Terrestrial time minus UTC, in seconds. It changes by about a second in two years.
_DELTA_T = 69.0
_DAYS_PER_YEAR = 365.24219
_OBLIQUITY = 23.4393


def _days(when: dt.datetime) -> float:
    return (when - _J2000).total_seconds() / 86400


def sun_longitude(when: dt.datetime) -> float:
    """Geometric longitude of the Sun in degrees, equinox J2000.0."""
    t = (_days(when) + _DELTA_T / 86400) / 36525

    def sin(degrees: float) -> float:
        return math.sin(math.radians(degrees))

    mean = 280.46646 + 36000.76983 * t + 0.0003032 * t * t
    m = 357.52911 + 35999.05029 * t - 0.0001537 * t * t
    center = (
        (1.914602 - 0.004817 * t - 0.000014 * t * t) * sin(m)
        + (0.019993 - 0.000101 * t) * sin(2 * m)
        + 0.000289 * sin(3 * m)
    )
    # Venus, Jupiter and the Moon. These count centuries from 1900.
    s = t + 1.0000214
    planets = (
        0.00134 * math.cos(math.radians(153.23 + 22518.7541 * s))
        + 0.00154 * math.cos(math.radians(216.57 + 45037.5082 * s))
        + 0.00200 * math.cos(math.radians(312.69 + 32964.3577 * s))
        + 0.00179 * sin(350.74 + 445267.1142 * s - 0.00144 * s * s)
        + 0.00178 * sin(231.19 + 20.20 * s)
    )
    precession = 1.396971 * t + 0.0003086 * t * t
    return (mean + center + planets - precession) % 360


def when_sun_at(longitude: float, near: dt.datetime) -> dt.datetime:
    """The moment closest to ``near`` at which the Sun is at this longitude."""
    when = near
    for _ in range(6):
        ahead = (longitude - sun_longitude(when) + 180) % 360 - 180
        when += dt.timedelta(days=ahead * _DAYS_PER_YEAR / 360)
    return when


def _sidereal(when: dt.datetime) -> float:
    """Greenwich mean sidereal time in degrees."""
    d = _days(when)
    return (280.46061837 + 360.98564736629 * d) % 360


def horizontal(
    ra: float, dec: float, latitude: float, longitude: float, when: dt.datetime
) -> tuple[float, float]:
    """Azimuth and elevation in degrees of a place in the sky (J2000.0).

    Allows for precession, but not for refraction or anything smaller. Radiants are several degrees
    wide.
    """
    years = _days(when) / 365.25
    ra_now = ra + years * (
        0.012812 + 0.005567 * math.sin(math.radians(ra)) * math.tan(math.radians(_limited(dec)))
    )
    dec_now = dec + years * 0.005567 * math.cos(math.radians(ra))
    hour_angle = math.radians(_sidereal(when) + longitude - ra_now)
    d, phi = math.radians(dec_now), math.radians(latitude)
    up = math.sin(phi) * math.sin(d) + math.cos(phi) * math.cos(d) * math.cos(hour_angle)
    north = math.cos(phi) * math.sin(d) - math.sin(phi) * math.cos(d) * math.cos(hour_angle)
    east = -math.cos(d) * math.sin(hour_angle)
    return (
        math.degrees(math.atan2(east, north)) % 360,
        math.degrees(math.asin(max(-1.0, min(1.0, up)))),
    )


def _limited(dec: float) -> float:
    return max(-85.0, min(85.0, dec))


def apex(when: dt.datetime) -> tuple[float, float]:
    """Right ascension and declination of the point that the Earth flies toward."""
    longitude = math.radians(sun_longitude(when) - 90)
    tilt = math.radians(_OBLIQUITY)
    ra = math.atan2(math.sin(longitude) * math.cos(tilt), math.cos(longitude))
    return math.degrees(ra) % 360, math.degrees(math.asin(math.sin(longitude) * math.sin(tilt)))
