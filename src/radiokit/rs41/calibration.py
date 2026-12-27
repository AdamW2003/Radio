"""Temperature, humidity and pressure from what the sensors of an RS41 measure.

A sonde sends plain counts: of each sensor, and of two references whose values are known. What they
mean is different for every sonde. It is in a table of 816 bytes that is sent along in 51 pieces,
one per frame, so most of a minute passes until everything can be calculated.

Temperature sensors are resistors. Their resistance follows from the references, and the
temperature from that with polynomials. The humidity sensor is a capacitor with its own
thermometer. It is heated a little against ice, so its reading is converted to the temperature of
the air around. Its capacitance also depends slightly on the air pressure. Only the RS41-SGP has a
pressure sensor. For others, a pressure estimated from the altitude is good enough for this.

The layout of the table and the formulas come from the sources named in
:mod:`radiokit.rs41.framing`.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

__all__ = [
    "PIECES",
    "PIECE_BYTES",
    "TABLE_BYTES",
    "Calibration",
    "Counts",
    "standard_pressure",
]

PIECES = 51
PIECE_BYTES = 16
TABLE_BYTES = PIECES * PIECE_BYTES

#: What a sonde with instruments, or a very high one, can still measure. Anything else is an error.
_TEMPERATURES = (-110.0, 70.0)
_PRESSURES = (0.5, 1100.0)

#: Where things are in the table.
_FREQUENCY = 0x002
_KILL_AFTER = 0x316
_KILL_COUNTDOWN = 0x320
_KIND = 0x218
_RESISTORS = 0x03D  # low, high
_CAPACITORS = 0x045  # low, high
_TEMPERATURE = 0x04D  # 3 + 1 + 6 numbers
_HUMIDITY = 0x075  # 2 numbers
_HUMIDITY_MATRIX = 0x07D  # 7 x 6
_HUMIDITY_TEMPERATURE = 0x125  # 3 + 1 + 6
_PRESSURE = 0x25E  # 18
_HUMIDITY_PRESSURE = 0x2A6  # 3
_HUMIDITY_PRESSURE_MATRIX = 0x2BA  # 3 x 4


@dataclass(frozen=True)
class Counts:
    """What the sensors measured. Each is the sensor, the low and the high reference.

    ``pressure`` is ``None`` without a pressure sensor.
    """

    temperature: tuple[int, int, int]
    humidity: tuple[int, int, int]
    humidity_temperature: tuple[int, int, int]
    pressure: tuple[int, int, int] | None = None
    pressure_temperature: float = 0.0


def _ratio(counts: tuple[int, int, int]) -> float | None:
    """Where a sensor is between its references: 0 is the low one and 1 the high one."""
    value, low, high = counts
    if value == 0 or high <= low:
        return None
    return (value - low) / (high - low)


def _polynomial(coefficients: Iterable[float], x: float) -> float:
    out, power = 0.0, 1.0
    for c in coefficients:
        out += c * power
        power *= x
    return out


def _saturation(celsius: float) -> float:
    """Pressure of water vapor over water at 100% humidity, in Pa (Hyland and Wexler, 1983).

    The first line converts the temperature to the scale that the formula was made for.
    """
    k = celsius + 273.15
    t = -0.4931358 + 1.0046094296 * k - 1.3746454e-5 * k**2 + 1.2743214e-8 * k**3
    return math.exp(
        -5800.2206 / t + 1.3914993 + 6.5459673 * math.log(t)
        - 4.8640239e-2 * t + 4.1764768e-5 * t**2 - 1.4452093e-8 * t**3
    )  # fmt: skip


def standard_pressure(altitude_m: float) -> float:
    """Pressure in hPa at an altitude in the International Standard Atmosphere (1976)."""
    h = 6356766 * altitude_m / (6356766 + altitude_m)
    # Base altitude, its temperature and pressure, and change of temperature per meter.
    layers = (
        (0.0, 288.15, 1013.25, -0.0065),
        (11_000.0, 216.65, 226.3206, 0.0),
        (20_000.0, 216.65, 54.74889, 0.001),
        (32_000.0, 228.65, 8.680187, 0.0028),
        (47_000.0, 270.65, 1.109063, 0.0),
    )
    base, temperature, pressure, slope = [x for x in layers if x[0] <= h or x[0] == 0][-1]
    g = 0.0341632  # gravity times molar mass of air by the gas constant, K/m
    if slope == 0:
        return pressure * math.exp(-g * (h - base) / temperature)
    return float(pressure * (1 + slope * (h - base) / temperature) ** (-g / slope))


class Calibration:
    """The table of one sonde, as far as it has been received."""

    def __init__(self) -> None:
        self._table = bytearray(TABLE_BYTES)
        self._known = [False] * PIECES

    def add(self, number: int, piece: bytes) -> None:
        """Piece ``number`` of the table. Pieces with a wrong number or size are ignored."""
        if 0 <= number < PIECES and len(piece) == PIECE_BYTES:
            at = number * PIECE_BYTES
            self._table[at : at + PIECE_BYTES] = piece
            self._known[number] = True

    @property
    def received(self) -> int:
        """How many of the :data:`PIECES` are known."""
        return sum(self._known)

    def _bytes(self, at: int, size: int) -> bytes | None:
        first, last = at // PIECE_BYTES, (at + size - 1) // PIECE_BYTES
        return bytes(self._table[at : at + size]) if all(self._known[first : last + 1]) else None

    def _floats(self, at: int, count: int) -> tuple[float, ...] | None:
        data = self._bytes(at, 4 * count)
        values = data and struct.unpack(f"<{count}f", data)
        return values if values and all(map(math.isfinite, values)) else None

    def _seconds(self, at: int) -> int | None:
        data = self._bytes(at, 2)
        value = data and int.from_bytes(data, "little", signed=True)
        return value if value and value > 0 else None

    @property
    def kind(self) -> str | None:
        """The exact type, such as ``RS41-SGP``."""
        data = self._bytes(_KIND, 10)
        text = data.split(b"\0")[0].decode("ascii", "replace").strip() if data else ""
        return text if text.startswith("RS41") and text.isprintable() else None

    @property
    def frequency(self) -> float | None:
        """What the transmitter is set to, in Hz."""
        data = self._bytes(_FREQUENCY, 2)
        if data is None:
            return None
        freq = 400e6 + int.from_bytes(data, "little") / 64 * 10e3
        return freq if 400e6 < freq < 406.1e6 else None

    @property
    def kill_after_s(self) -> int | None:
        """How long after the burst (or the launch) the transmitter is set to switch off."""
        return self._seconds(_KILL_AFTER)

    @property
    def kill_countdown_s(self) -> int | None:
        """Time until the transmitter switches off. ``None`` if the timer isn't running."""
        return self._seconds(_KILL_COUNTDOWN)

    def _resistor(self, counts: tuple[int, int, int], at: int) -> float | None:
        """Temperature of a sensor, before the last correction."""
        ratio, references = _ratio(counts), self._floats(_RESISTORS, 2)
        numbers = self._floats(at, 4)
        if ratio is None or references is None or numbers is None:
            return None
        low, high = references
        return _polynomial(numbers[:3], (low + (high - low) * ratio) * numbers[3])

    def temperature(self, counts: Counts) -> float | None:
        """Of the air, in °C."""
        raw = self._resistor(counts.temperature, _TEMPERATURE)
        correction = self._floats(_TEMPERATURE + 16, 6)
        if raw is None or correction is None:
            return None
        return _within(raw + _polynomial(correction, raw), _TEMPERATURES)

    def humidity_temperature(self, counts: Counts) -> float | None:
        """Of the humidity sensor, in °C."""
        raw = self._resistor(counts.humidity_temperature, _HUMIDITY_TEMPERATURE)
        return None if raw is None else _within(raw, (-150.0, 150.0))

    def pressure(self, counts: Counts) -> float | None:
        """In hPa, or ``None`` without the sensor."""
        ratio = None if counts.pressure is None else _ratio(counts.pressure)
        p = self._floats(_PRESSURE, 18)
        if not ratio or p is None:
            return None
        r = counts.pressure_temperature
        weights = (
            _polynomial((p[0], p[7], p[11], p[15]), r),
            _polynomial((p[1], p[8], p[12], p[16]), r),
            _polynomial((p[2], p[9], p[13], p[17]), r),
            _polynomial((p[3], p[10], p[14]), r),
            p[4],
            p[5],
        )
        return _within(_polynomial(weights, p[6] / ratio), _PRESSURES)

    def humidity(self, counts: Counts, pressure_hpa: float) -> float | None:
        """Relative humidity of the air in %, over water."""
        air, sensor = self.temperature(counts), self.humidity_temperature(counts)
        ratio, references = _ratio(counts.humidity), self._floats(_CAPACITORS, 2)
        scale = self._floats(_HUMIDITY, 2)
        matrix = self._floats(_HUMIDITY_MATRIX, 42)
        correction = self._floats(_HUMIDITY_TEMPERATURE + 16, 6)
        effect = self._floats(_HUMIDITY_PRESSURE, 3)
        effect_matrix = self._floats(_HUMIDITY_PRESSURE_MATRIX, 12)
        if (
            air is None or sensor is None or ratio is None or references is None
            or scale is None or scale[0] == 0 or matrix is None or correction is None
            or effect is None or effect_matrix is None
        ):  # fmt: skip
            return None
        low, high = references
        c = ((low + (high - low) * ratio) / scale[0] - 1) * scale[1]
        # Relative to 20 °C, in units of 180 °C.
        t = (sensor + _polynomial(correction, sensor) - 20) / 180
        p = pressure_hpa / 1000
        shift = 0.0
        for i, x in enumerate(effect):
            if 1 + x * p == 0 or 1 + x == 0:
                return None
            weight = _polynomial(effect_matrix[4 * i : 4 * i + 4], t)
            shift += weight * (x * p / (1 + x * p) - x * c**i / (1 + x))
        rows = np.array(matrix).reshape(7, 6)
        at_sensor = _polynomial((_polynomial(row, t) for row in rows.tolist()), c - shift)
        value = at_sensor * _saturation(sensor) / _saturation(air)
        # Noise can take it a little beyond what is possible.
        inside = _within(value, (-10.0, 120.0))
        return None if inside is None else min(100.0, max(0.0, inside))


def _within(value: float, limits: tuple[float, float]) -> float | None:
    return value if limits[0] <= value <= limits[1] else None
