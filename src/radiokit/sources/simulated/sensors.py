"""Simulated thermometers and tyre sensors at 433.92 MHz."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar

import numpy as np

from radiokit.dsp.types import Float64Array
from radiokit.sources.simulated.emitters import TWO_PI, Emitter, amplitude

__all__ = ["SensorTraffic", "SimulatedThermometer", "SimulatedTyre", "sensors"]


@dataclass(frozen=True)
class SimulatedThermometer:
    """An invented thermometer in the garden. The temperature rises and falls within 5 minutes."""

    number: int
    channel: int
    temperature_c: float
    humidity: int
    battery_ok: bool = True
    first_s: float = 1.0
    every_s: float = 20.0
    relative_db: float = 0.0
    offset_hz: float = 0.0

    #: Longer than any of its transmissions.
    longest_s: ClassVar[float] = 1.2

    def envelope(self, start: float, at: Float64Array) -> np.ndarray:
        """What it sends, at times since ``start``."""
        from radiokit.sensors.encoder import thermometer_pulses

        swing = math.sin(TWO_PI * start / 300)
        temperature = self.temperature_c + 1.5 * swing
        humidity = round(self.humidity - 4 * swing)
        edges = np.ravel(
            thermometer_pulses(self.number, temperature, humidity, self.channel, self.battery_ok)
        )
        return (np.searchsorted(edges, at, "right") % 2).astype(np.complex128)


@dataclass(frozen=True)
class SimulatedTyre:
    """An invented tyre pressure sensor. It sends each message three times."""

    number: int
    pressure_bar: float
    temperature_c: int
    first_s: float = 3.0
    every_s: float = 10.0
    relative_db: float = 0.0
    offset_hz: float = 0.0

    longest_s: ClassVar[float] = 0.2
    _DEVIATION_HZ: ClassVar[float] = 35e3
    _REPEAT_S: ClassVar[float] = 0.06

    def envelope(self, start: float, at: Float64Array) -> np.ndarray:
        """What it sends, at times since ``start``."""
        from radiokit.sensors.encoder import TYRE_BIT_S, tyre_bits

        bits = tyre_bits(self.number, self.pressure_bar, self.temperature_c)
        steps = np.where(np.array(list(bits)) == "1", 1, -1)
        turns = np.concatenate([[0], np.cumsum(steps)]) * self._DEVIATION_HZ * TYRE_BIT_S
        within = at % self._REPEAT_S
        phase = TWO_PI * np.interp(within / TYRE_BIT_S, np.arange(turns.size), turns)
        on = (within < steps.size * TYRE_BIT_S) & (at < 3 * self._REPEAT_S)
        return np.asarray(np.where(on, np.exp(1j * phase), 0))


@dataclass
class SensorTraffic(Emitter):
    """What wireless sensors send now and then (see :mod:`radiokit.sensors`)."""

    freq: float
    sensors: Sequence[SimulatedThermometer | SimulatedTyre]
    power_dbfs: float = -20.0

    def __post_init__(self) -> None:
        self.bandwidth = 200e3

    def baseband(self, t: Float64Array) -> np.ndarray:
        out = np.zeros(t.size, dtype=np.complex128)
        if t.size == 0:
            return out
        for s in self.sensors:
            first = max(0, math.ceil((t[0] - s.longest_s - s.first_s) / s.every_s))
            for n in range(first, math.floor((t[-1] - s.first_s) / s.every_s) + 1):
                start = s.first_s + n * s.every_s
                i, j = np.searchsorted(t, (start, start + s.longest_s))
                at = t[i:j] - start
                carrier = np.exp(1j * TWO_PI * s.offset_hz * at)
                out[i:j] += amplitude(s.relative_db) * s.envelope(start, at) * carrier
        return out


def sensors() -> list[SimulatedThermometer | SimulatedTyre]:
    """Two thermometers, one with a low battery, and two tyres, one of them rather flat."""
    return [
        SimulatedThermometer(0x5A, 1, 18.5, 60, offset_hz=12e3),
        SimulatedThermometer(0xC3, 2, 4.0, 82, battery_ok=False, first_s=6, relative_db=-5,
                             offset_hz=-25e3),
        SimulatedTyre(0xF0000001, 2.4, 21, offset_hz=-8e3),
        SimulatedTyre(0xF0000002, 1.7, 19, first_s=4.5, relative_db=-4, offset_hz=15e3),
    ]  # fmt: skip
