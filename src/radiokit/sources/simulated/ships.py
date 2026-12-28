"""Simulated ships, buoys and base stations that send AIS."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from radiokit.dsp.types import Float64Array
from radiokit.sources.simulated.emitters import (
    KM_PER_DEG,
    KM_PER_S_PER_KT,
    TWO_PI,
    Emitter,
    amplitude,
)

__all__ = ["AisStation", "AisTraffic", "SimulatedShip", "ais_stations"]


@dataclass(frozen=True)
class AisStation:
    """Something that sends AIS messages at regular times, on both channels in turn.

    Attributes:
        reports: ``(first, every, message)``: when it is sent first and then how often, in
            seconds, and what makes the message for a time.
        relative_db: Strength relative to the emitter's ``power_dbfs``.
        offset_hz: Error of its transmitter's frequency.
    """

    reports: Sequence[tuple[float, float, Callable[[float], bytes]]]
    relative_db: float = 0.0
    offset_hz: float = 0.0


@dataclass(frozen=True)
class SimulatedShip:
    """Where a ship is that sails in a circle at constant speed. At speed 0 it lies still.

    Attributes:
        latitude, longitude: Middle of the circle, degrees.
        radius_km: Radius of the circle.
        speed_kn: Over ground.
        start_deg: Direction from the middle to the ship at time 0.
    """

    latitude: float
    longitude: float
    radius_km: float = 5.0
    speed_kn: float = 0.0
    start_deg: float = 0.0

    def _bearing(self, t: float) -> float:
        return self.start_deg + math.degrees(self.speed_kn * KM_PER_S_PER_KT * t / self.radius_km)

    def position(self, t: float) -> tuple[float, float]:
        """Latitude and longitude at time ``t``."""
        a = math.radians(self._bearing(t))
        lat = self.latitude + self.radius_km * math.cos(a) / KM_PER_DEG
        east = self.radius_km * math.sin(a) / KM_PER_DEG
        return lat, self.longitude + east / math.cos(math.radians(lat))

    def course(self, t: float) -> float:
        """Over ground at time ``t``, in degrees."""
        return (self._bearing(t) + 90) % 360


_AIS_STEPS = 20


@lru_cache(maxsize=64)
def _ais_phase(message: bytes) -> np.ndarray:
    """Phase of a transmission in radians, :data:`_AIS_STEPS` times per bit."""
    from radiokit.ais.demod import BIT_RATE, gmsk_frequency
    from radiokit.ais.framing import frame_bits, nrzi

    frequency = gmsk_frequency(nrzi(frame_bits(message)), _AIS_STEPS)
    return np.asarray(TWO_PI * np.cumsum(frequency) / (BIT_RATE * _AIS_STEPS))


@dataclass
class AisTraffic(Emitter):
    """What stations send on one of the two AIS channels (see :mod:`radiokit.ais`).

    ``channel`` is 0 for 161.975 MHz and 1 for 162.025 MHz. A station's messages alternate.
    """

    stations: Sequence[AisStation]
    channel: int
    power_dbfs: float = -22.0

    #: Longer than any message that is simulated.
    _LONGEST_S = 0.06

    def __post_init__(self) -> None:
        self.freq = (161.975e6, 162.025e6)[self.channel]
        self.bandwidth = 25e3

    def messages(self, begin: float, end: float) -> Iterator[tuple[float, bytes, AisStation]]:
        """What starts at a time from ``begin`` to before ``end``."""
        for station in self.stations:
            for i, (first, every, make) in enumerate(station.reports):
                for n in range(
                    max(0, math.ceil((begin - first) / every)), math.ceil((end - first) / every)
                ):
                    if (n + i) % 2 == self.channel:
                        start = first + n * every
                        yield start, make(start), station

    def baseband(self, t: Float64Array) -> np.ndarray:
        from radiokit.ais.demod import BIT_RATE

        out = np.zeros(t.size, dtype=np.complex128)
        if t.size == 0:
            return out
        rate = BIT_RATE * _AIS_STEPS
        for start, message, station in self.messages(
            float(t[0]) - self._LONGEST_S, float(t[-1]) + 1e-9
        ):
            phase = _ais_phase(message)
            i, j = np.searchsorted(t, (start, start + phase.size / rate))
            at = t[i:j] - start
            angle = np.interp(at * rate, np.arange(phase.size), phase)
            angle += TWO_PI * station.offset_hz * at
            out[i:j] += amplitude(station.relative_db) * np.exp(1j * angle)
        return out


def ais_stations() -> list[AisStation]:
    """Invented traffic between England and Belgium.

    No ship's number starts with 9, and no country has the digits 900 that the others contain.
    They send as often as real ones, but things that take minutes begin early.
    """
    from radiokit.ais import encoder as enc

    slot = 256 / 9600
    ferry = SimulatedShip(51.45, 2.55, radius_km=9, speed_kn=16, start_deg=200)
    sailor = SimulatedShip(51.62, 2.95, radius_km=4, speed_kn=5.5, start_deg=60)
    tug = SimulatedShip(51.35, 2.95, radius_km=3, speed_kn=9, start_deg=320)
    rescue = SimulatedShip(51.55, 2.3, radius_km=14, speed_kn=95, start_deg=20)

    def class_a(ship: SimulatedShip, mmsi: int) -> Callable[[float], bytes]:
        def make(t: float) -> bytes:
            course = ship.course(t)
            return enc.class_a_message(
                mmsi, *ship.position(t), speed_kn=ship.speed_kn, course=course,
                heading=course + 2, turn=0, status=0, second=int(t) % 60,
            )  # fmt: skip

        return make

    def class_b(t: float) -> bytes:
        return enc.class_b_message(
            900_000_003, *sailor.position(t), speed_kn=sailor.speed_kn, course=sailor.course(t)
        )

    def helicopter(t: float) -> bytes:
        return enc.rescue_aircraft_message(
            111_900_001, *rescue.position(t), altitude_m=150, speed_kn=rescue.speed_kn,
            course=rescue.course(t),
        )  # fmt: skip

    def always(message: bytes) -> Callable[[float], bytes]:
        return lambda t: message

    ferry_data = enc.static_a_message(
        900_000_001, name="TEST FERRY", callsign="TEST1", ship_type=60, size=(90, 30, 10, 10),
        draught_m=5.4, destination="NOWHERE", eta=(12, 31, 23, 59),
    )  # fmt: skip
    tanker_data = enc.static_a_message(
        900_000_002, name="DEMO TANKER", callsign="DEMO2", ship_type=80, size=(180, 30, 15, 17),
        draught_m=11.2, destination="EXAMPLE PORT",
    )  # fmt: skip
    tanker = enc.class_a_message(
        900_000_002, 51.52, 2.72, speed_kn=0.1, course=213, heading=48, turn=0, status=1
    )
    sailor_data = enc.static_b_messages(
        900_000_003, name="MOCK SAILOR", callsign="MOCK3", ship_type=36, size=(8, 4, 2, 2)
    )
    nowhere = enc.class_a_message(900_000_004, speed_kn=0.0, status=5)
    nowhere_data = enc.static_a_message(900_000_004, name="NO POSITION", ship_type=70)
    buoy = enc.aid_message(
        999_000_001, 51.58, 2.62, name="INVENTED BUOY", aid_type=30, off_position=False
    )
    wreck = enc.aid_message(
        999_000_002, 51.4, 2.75, name="IMAGINARY WRECK MARK", aid_type=28, virtual=True
    )
    base = enc.base_message(9_000_001, 51.35, 3.2)
    return [
        # The ferry and the base station send at the same time, on different channels.
        AisStation(
            [(1.0, 6, class_a(ferry, 900_000_001)), (3.0, 360, always(ferry_data))], offset_hz=300
        ),
        AisStation([(1.4, 360, always(tanker_data)), (2.5, 180, always(tanker))], relative_db=-4),
        AisStation(
            [
                (2.0, 30, class_b),
                (4.0, 360, always(sailor_data[0])),
                (4.5, 360, always(sailor_data[1])),
            ],
            relative_db=-9,
            offset_hz=-450,
        ),
        AisStation(
            [(3.5, 180, always(nowhere)), (5.0, 360, always(nowhere_data))], relative_db=-6
        ),
        # Its name comes late.
        AisStation(
            [
                (1.5, 10, class_a(tug, 900_000_005)),
                (120, 360, always(enc.static_a_message(900_000_005, name="FICTION TUG",
                                                       callsign="FAKE5", ship_type=52,
                                                       size=(10, 20, 5, 5)))),
            ],
            relative_db=-8,
        ),
        # One right after the other. These take two time slots.
        AisStation([(2.0 + slot, 180, always(buoy))], relative_db=-7),
        AisStation([(2.0 + 3 * slot, 180, always(wreck))], relative_db=-3),
        AisStation([(1.0 + slot, 10, always(base)), (1.0, 10, always(base))], relative_db=2),
        AisStation([(5.5, 10, helicopter)], relative_db=-5, offset_hz=700),
    ]  # fmt: skip
