"""Simulated weather balloons with an RS41."""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

import numpy as np

from radiokit.dsp.types import Float64Array
from radiokit.sources.simulated.emitters import TWO_PI, Emitter, amplitude

if TYPE_CHECKING:
    from radiokit.rs41.calibration import Counts

__all__ = ["SimulatedSonde", "SondeTraffic", "sondes"]


@dataclass(frozen=True)
class SimulatedSonde:
    """An invented weather balloon. Every three hours it is launched, bursts and lands.

    ``begin_s`` is how long it has been flying when the simulation starts. It doesn't fly faster
    than a real one, so that what it says about its speed agrees with where it is.
    """

    freq: float
    #: The last digits of the serial number. All begin with X and the number of the flight.
    number: int
    latitude: float
    longitude: float
    begin_s: float
    climb_ms: float = 5.0
    burst_m: float = 31_000.0
    speed_ms: float = 14.0
    track: float = 80.0
    kind: str = "RS41-SG"
    power_dbfs: float = -45.0
    #: When in each second its frame begins.
    phase_s: float = 0.1
    encrypted: bool = False
    #: Sends in the newer format, and data of an attached instrument.
    newer: bool = False
    instrument: bool = False

    #: Time from one launch to the next. It falls at 6 m/s near the ground, and faster higher up.
    _FLIGHT_S = 10_800
    _LANDING_MS = 6.0
    #: The air gets thinner by a factor of e over this many meters.
    _SCALE_M = 7_000.0

    @property
    def burst_s(self) -> float:
        """Time from launch to burst."""
        return self.burst_m / self.climb_ms

    def altitude(self, age: float) -> float:
        """Meters, ``age`` seconds after the launch."""
        if age < self.burst_s:
            return self.climb_ms * age
        # The speed of fall is proportional to 1 / sqrt(density).
        double = 2 * self._SCALE_M
        x = math.exp(-self.burst_m / double) + self._LANDING_MS * (age - self.burst_s) / double
        return max(0.0, -double * math.log(x))

    def climb(self, age: float) -> float:
        if age < self.burst_s:
            return self.climb_ms
        height = self.altitude(age)
        return -self._LANDING_MS * math.exp(height / (2 * self._SCALE_M)) if height > 0 else 0.0

    def course(self, age: float) -> float:
        """Where the wind blows to. That depends on the altitude, on the way down as well."""
        return (self.track + self.altitude(age) / 400) % 360

    def speed(self, age: float) -> float:
        """Of the wind, which is strongest at 11 km."""
        height = self.altitude(age)
        return self.speed_ms * (0.6 + 0.8 * math.exp(-(((height - 11_000) / 5_000) ** 2)))

    def position(self, age: float) -> tuple[float, float]:
        way, second = _drift(self), min(int(age), self._FLIGHT_S - 1)
        east, north = way[:, second] + (age - second) * (way[:, second + 1] - way[:, second])
        latitude = self.latitude + north / 111_200
        across = 111_200 * math.cos(math.radians(self.latitude))
        return float(latitude), self.longitude + float(east) / across

    def frame(self, second: int) -> bytes | None:
        """What it sends in a second of the simulation. ``None`` after it has landed."""
        from radiokit.rs41 import encoder as enc
        from radiokit.rs41.calibration import standard_pressure
        from radiokit.rs41.framing import build_frame

        flight, age = divmod(second + self.begin_s, self._FLIGHT_S)
        height = self.altitude(age)
        if height <= 0 and age > self.burst_s:
            return None
        serial = f"X{int(flight) % 1000:03d}{self.number:04d}"
        falling = age >= self.burst_s
        # It is switched on some time before the launch.
        number = int(age) + 1200
        table = enc.calibration_table(
            serial,
            kind=self.kind,
            freq=self.freq,
            kill_countdown_s=int(30_600 - (age - self.burst_s)) if falling else -1,
        )
        blocks = [
            enc.status_block(
                serial, number, table, battery_v=2.9 - age / 20_000, descending=falling,
                encrypted=self.encrypted,
            )
        ]  # fmt: skip
        if self.encrypted:
            return build_frame([*blocks, enc.encrypted_block(second)])
        temperature = 15 - 0.0065 * min(height, 11_000) + 0.0005 * max(0, height - 20_000)
        pressure = standard_pressure(height) if self.kind == "RS41-SGP" else None
        humidity = max(2.0, 70 - height / 200)
        # In whole degrees and percent, so that few different values have to be searched for.
        counts = _sonde_counts(round(temperature), round(humidity))
        if pressure is not None:
            counts = enc.with_pressure(counts, pressure)
        blocks.append(enc.measurements_block(counts))
        now = dt.datetime(2026, 1, 1) + dt.timedelta(seconds=second)
        movement = (*self.position(age), height, self.speed(age), self.course(age), self.climb(age))
        if self.newer:
            blocks += [enc.position_and_time_block(now, *movement), enc.satellites_block(14)]
        else:
            blocks += [enc.gps_time_block(now), enc.position_block(*movement, satellites=11)]
        if self.instrument:
            # Like an ozone sensor of type 05, but with numbers that count up.
            blocks.append(enc.xdata_block(f"0501{second % 65536:04X}0BB80064"))
        return build_frame(blocks, long=self.instrument)


@lru_cache(maxsize=16)
def _drift(sonde: SimulatedSonde) -> np.ndarray:
    """How far to the east and north the wind has carried it, in m, for each second of a flight."""
    way = np.zeros((2, sonde._FLIGHT_S + 1))
    for age in range(sonde._FLIGHT_S):
        if sonde.altitude(age + 0.5) <= 0:
            break  # on the ground
        course = math.radians(sonde.course(age + 0.5))
        way[:, age + 1] = math.sin(course), math.cos(course)
        way[:, age + 1] *= sonde.speed(age + 0.5)
    return np.asarray(np.cumsum(way, axis=1))


@lru_cache(maxsize=256)
def _sonde_counts(temperature: int, humidity: int) -> Counts:
    from radiokit.rs41.encoder import counts_for

    return counts_for(temperature, humidity)


#: Steps per bit in which the phase is calculated.
_SONDE_STEPS = 8


@lru_cache(maxsize=16)
def _sonde_phase(sonde: SimulatedSonde, second: int) -> np.ndarray | None:
    """Phase of a transmission in radians."""
    from radiokit.rs41.encoder import DEVIATION_HZ, gfsk_frequency, transmitted_bits

    frame = sonde.frame(second)
    if frame is None:
        return None
    frequency = gfsk_frequency(transmitted_bits(frame), _SONDE_STEPS)
    return np.asarray(TWO_PI * DEVIATION_HZ * np.cumsum(frequency) / (4800 * _SONDE_STEPS))


@dataclass
class SondeTraffic(Emitter):
    """What a weather balloon sends (see :mod:`radiokit.rs41`): one frame per second."""

    sonde: SimulatedSonde

    def __post_init__(self) -> None:
        self.freq = self.sonde.freq
        self.power_dbfs = self.sonde.power_dbfs
        self.bandwidth = 10e3

    def baseband(self, t: Float64Array) -> np.ndarray:
        return self._signal(t, 0.0)

    def render(self, t: Float64Array, center_freq: float, sample_rate: float) -> np.ndarray:
        offset = self.freq - center_freq
        if abs(offset) - self.bandwidth / 2 > sample_rate / 2:
            return np.zeros(t.size, dtype=np.complex128)
        return np.asarray(amplitude(self.power_dbfs) * self._signal(t, offset))

    def _signal(self, t: Float64Array, offset: float) -> np.ndarray:
        """With the offset, which costs almost nothing here."""
        out = np.zeros(t.size, dtype=np.complex128)
        if t.size == 0:
            return out
        begin = self.sonde.phase_s
        for second in range(max(0, math.floor(t[0] - begin)), math.floor(t[-1] - begin) + 1):
            phase = _sonde_phase(self.sonde, second)
            if phase is None:
                continue
            rate = 4800 * _SONDE_STEPS
            start = second + begin
            i, j = np.searchsorted(t, (start, start + phase.size / rate))
            angle = np.interp((t[i:j] - start) * rate, np.arange(phase.size), phase)
            out[i:j] = np.exp(1j * (angle + TWO_PI * offset * t[i:j]))
        return out


def sondes() -> list[SimulatedSonde]:
    """Three on neighboring frequencies, of which one bursts after 50 seconds, and one far away."""
    return [
        SimulatedSonde(402.7e6, 1, 51.35, 1.35, begin_s=2600, kind="RS41-SGP"),
        SimulatedSonde(
            403.31e6, 2, 51.05, 2.2, begin_s=30_300 / 5.4 - 50, climb_ms=5.4, burst_m=30_300,
            speed_ms=9, track=20, power_dbfs=-49, phase_s=0.35, newer=True, instrument=True,
        ),
        SimulatedSonde(
            404.2e6, 3, 50.9, 1.0, begin_s=1500, kind="RS41-SGM", power_dbfs=-52, phase_s=0.6,
            encrypted=True,
        ),
        SimulatedSonde(405.5e6, 4, 50.6, 3.1, begin_s=300, power_dbfs=-54, phase_s=0.8),
    ]  # fmt: skip
