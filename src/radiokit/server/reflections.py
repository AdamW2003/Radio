"""Whether a satellite whose orbit is known explains an echo.

A satellite that both the transmitter and the receiver see reflects a little, too. How its echo is
shifted follows from its orbit: by how fast the way from the transmitter to the satellite and on to
the receiver gets shorter.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence

import numpy as np

from radiokit.server.orbit import Observer, Orbit, Predictor

__all__ = ["satellite_behind"]

#: How wrong the receiver's frequency may be, as a part of it.
_ERROR = 5e-6
#: How far the shift may be from the calculated one, as a part of how much it changes, or in Hz.
_TOLERANCE = 0.12
_TOLERANCE_HZ = 25.0
#: An echo that slides less fits too many things.
_LEAST_SLIDE_HZ = 100.0
_POINTS = 6


def satellite_behind(
    orbits: Mapping[str, Orbit],
    receiver: Observer,
    transmitter: Observer,
    freq: float,
    path: Sequence[tuple[float, float]],
) -> str | None:
    """The name of the satellite that causes this echo, if one of ``orbits`` fits.

    Args:
        path: Times (seconds since 1970) and the shift that was measured then, in Hz.
    """
    if len(path) < _POINTS:
        return None
    chosen = [path[round(i)] for i in np.linspace(0, len(path) - 1, _POINTS)]
    measured = np.array([shift for _, shift in chosen])
    slide = float(np.ptp(measured))
    if slide < _LEAST_SLIDE_HZ:
        return None
    times = [dt.datetime.fromtimestamp(t, dt.UTC) for t, _ in chosen]
    for name, orbit in orbits.items():
        ends = [Predictor(orbit, place) for place in (receiver, transmitter)]
        middle = times[len(times) // 2]
        if any(end.position(middle).elevation < 0 for end in ends):
            continue
        expected = np.array(
            [sum(end.position(when).doppler_hz(freq) for end in ends) for when in times]
        )
        error = float(np.median(measured - expected))
        left = float(np.max(np.abs(measured - expected - error)))
        if abs(error) <= _ERROR * freq and left <= max(_TOLERANCE_HZ, _TOLERANCE * slide):
            return name
    return None
