"""Simulated aircraft that send ADS-B."""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import numpy as np

from radiokit.dsp.types import Float64Array
from radiokit.sources.simulated.emitters import (
    KM_PER_DEG,
    KM_PER_S_PER_KT,
    TWO_PI,
    Emitter,
    amplitude,
)

__all__ = ["AdsbTraffic", "SimulatedAircraft", "aircraft"]


@dataclass(frozen=True)
class SimulatedAircraft:
    """An aircraft that flies in a circle at constant speed, climbing and descending in turn.

    Attributes:
        icao: 24-bit address.
        callsign: Up to eight capital letters and digits.
        latitude, longitude: Middle of the circle, degrees.
        radius_km: Radius of the circle.
        speed_kt: Ground speed.
        start_deg: Direction from the middle to the aircraft at time 0.
        clockwise: Which way it flies.
        altitude_ft: Mean altitude.
        climb_ft: How far it climbs above and descends below that.
        climb_s: Time for climbing and descending once.
        relative_db: Strength relative to the emitter's ``power_dbfs``.
        offset_hz: Error of its transmitter's frequency.
        sends_position: Some aircraft only send who they are and how fast.
        sends_airspeed: Send airspeed and heading instead of ground speed and track.
        category: Kind of aircraft; see :class:`radiokit.adsb.Message`.
        squawk: Four digits from 0 to 7.
        has_autopilot: Send what the autopilot is set to: the altitude at which climbing or
            descending ends.
    """

    icao: int
    callsign: str
    latitude: float
    longitude: float
    radius_km: float
    speed_kt: float
    start_deg: float = 0.0
    clockwise: bool = True
    altitude_ft: float = 30_000.0
    climb_ft: float = 0.0
    climb_s: float = 900.0
    relative_db: float = 0.0
    offset_hz: float = 0.0
    sends_position: bool = True
    sends_airspeed: bool = False
    category: str = "A3"
    squawk: str = "1000"
    has_autopilot: bool = False

    def position(self, t: float) -> tuple[float, float]:
        """Latitude and longitude at time ``t``."""
        a = math.radians(self._bearing(t))
        lat = self.latitude + self.radius_km * math.cos(a) / KM_PER_DEG
        east = self.radius_km * math.sin(a) / KM_PER_DEG
        return lat, self.longitude + east / math.cos(math.radians(lat))

    def track_deg(self, t: float) -> float:
        """Direction of flight at time ``t``."""
        return (self._bearing(t) + (90 if self.clockwise else -90)) % 360

    def altitude(self, t: float) -> float:
        """Altitude in feet at time ``t``."""
        return self.altitude_ft + self.climb_ft * math.sin(TWO_PI * t / self.climb_s)

    def vertical_rate_fpm(self, t: float) -> float:
        """Climb rate in feet per minute at time ``t``."""
        w = TWO_PI / self.climb_s
        return 60 * self.climb_ft * w * math.cos(w * t)

    def _bearing(self, t: float) -> float:
        turned = math.degrees(self.speed_kt * KM_PER_S_PER_KT * t / self.radius_km)
        return self.start_deg + (turned if self.clockwise else -turned)

    def messages(self, second: int) -> Iterator[tuple[float, bytes]]:
        """``(time, message)`` for everything sent from ``second`` until the next one.

        As in reality, position and velocity are sent twice a second, the callsign every five
        seconds and the rest every few seconds, at slightly irregular times.
        """
        from radiokit.adsb import encoder

        def at(slot: int) -> float:
            # A fixed function of the time, so that it doesn't matter who asks, or when.
            wobble = math.sin(12.9898 * (6 * second + slot) + self.icao % 977) * 43758.5453
            return second + slot / 6 + 0.1 * (wobble % 1)

        for half in (0, 1):
            t = at(3 * half)
            if self.sends_position:
                lat, lon = self.position(t)
                lon = (lon + 180) % 360 - 180
                odd = half == 1
                yield t, encoder.position_message(self.icao, lat, lon, self.altitude(t), odd)
            t = at(3 * half + 1)
            make = encoder.airspeed_message if self.sends_airspeed else encoder.velocity_message
            yield (
                t,
                make(self.icao, self.speed_kt, self.track_deg(t), self.vertical_rate_fpm(t)),
            )
        if (second + self.icao) % 5 == 0:
            yield at(2), encoder.identification_message(self.icao, self.callsign, self.category)
        turn = (second + self.icao) % 3
        if turn == 0:
            yield at(5), encoder.status_message(self.icao, self.squawk)
        elif turn == 1:
            yield at(5), encoder.equipment_message(self.icao)
        elif self.has_autopilot:
            t = at(5)
            target = self.altitude_ft + math.copysign(self.climb_ft, self.vertical_rate_fpm(t))
            yield t, encoder.autopilot_message(self.icao, target, 1013.6, self.track_deg(t))


@dataclass
class AdsbTraffic(Emitter):
    """Aircraft that send ADS-B messages (see :mod:`radiokit.adsb`)."""

    aircraft: Sequence[SimulatedAircraft]
    freq: float = 1090e6
    power_dbfs: float = -14.0

    _DURATION = 120e-6

    def __post_init__(self) -> None:
        self.bandwidth = 2e6

    def baseband(self, t: Float64Array) -> np.ndarray:
        from radiokit.adsb.encoder import half_bits

        out = np.zeros(t.size, dtype=np.complex128)
        if t.size == 0:
            return out
        begin, end = float(t[0]) - self._DURATION, float(t[-1])
        for second in range(max(0, math.floor(begin)), math.floor(end) + 1):
            for plane in self.aircraft:
                for start, message in plane.messages(second):
                    if not begin < start <= end:
                        continue
                    i, j = np.searchsorted(t, (start, start + self._DURATION))
                    at = t[i:j]
                    half = np.minimum(((at - start) / 0.5e-6).astype(np.int64), 239)
                    carrier = np.exp(1j * TWO_PI * plane.offset_hz * at)
                    out[i:j] += amplitude(plane.relative_db) * half_bits(message)[half] * carrier
        return out


def aircraft() -> list[SimulatedAircraft]:
    """Invented traffic near the Channel. The addresses are in a block no country uses."""
    return [
        SimulatedAircraft(0xF00001, "TEST1", 51.6, 2.6, 70, 450, 300, altitude_ft=36_000,
                          category="A5", squawk="2211", has_autopilot=True),
        SimulatedAircraft(0xF00002, "DEMO22", 50.8, 1.6, 45, 380, 80, clockwise=False,
                          altitude_ft=24_000, climb_ft=5_000, relative_db=-4, offset_hz=30e3,
                          squawk="5432", has_autopilot=True),
        SimulatedAircraft(0xF00003, "FAKE333", 51.1, 3.6, 30, 260, 190,
                          altitude_ft=9_000, climb_ft=4_000, climb_s=720, relative_db=-6,
                          offset_hz=-50e3, category="A2", squawk="0317", has_autopilot=True),
        SimulatedAircraft(0xF00004, "MOCK4", 52.2, 1.4, 25, 110, 20, clockwise=False,
                          altitude_ft=2_500, relative_db=-9, offset_hz=80e3, category="A1",
                          squawk="7000"),
        SimulatedAircraft(0xF00005, "SIM55", 51.9, 4.2, 55, 420, 240, altitude_ft=31_000,
                          relative_db=-12, sends_airspeed=True, squawk="1000"),
        SimulatedAircraft(0xF00006, "NOPOS6", 51.4, 2.2, 40, 300, 0, altitude_ft=18_000,
                          relative_db=-8, sends_position=False, category="A7"),
    ]  # fmt: skip
