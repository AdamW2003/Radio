"""Make the signal of an RS41, for the simulated radio and tests. radiokit never transmits.

A real sonde measures and then counts. Here it is the other way around: :func:`counts_for` finds
the counts that mean a given temperature and humidity with an invented calibration. That makes the
simulation use the same calculations as real reception.
"""

from __future__ import annotations

import datetime as dt
import math
import struct
from collections.abc import Callable
from dataclasses import replace
from functools import cache

import numpy as np

from radiokit.dsp.types import ComplexArray, Float64Array
from radiokit.rs41 import message as msg
from radiokit.rs41.calibration import (
    PIECE_BYTES,
    PIECES,
    TABLE_BYTES,
    Calibration,
    Counts,
)
from radiokit.rs41.framing import PREAMBLE_BYTES, Block, scramble
from radiokit.rs41.geodesy import local_velocity, to_ecef

__all__ = [
    "calibration_table",
    "counts_for",
    "encrypted_block",
    "gfsk_frequency",
    "gps_time_block",
    "measurements_block",
    "modulate",
    "position_and_time_block",
    "position_block",
    "satellites_block",
    "status_block",
    "transmitted_bits",
    "with_pressure",
    "xdata_block",
]

BIT_RATE = 4800
#: Of the transmitter: to each side of the carrier, and bandwidth times bit length of its filter.
DEVIATION_HZ = 2400.0
_BT = 0.5

#: In the invented calibration, the pressure in hPa is this divided by the ratio of the counts.
_PRESSURE_SCALE = 200.0


def calibration_table(
    serial: str,
    *,
    kind: str = "RS41-SG",
    freq: float = 403e6,
    kill_after_s: int = 30_600,
    kill_countdown_s: int = -1,
) -> bytes:
    """An invented calibration. The numbers are simple, but of the same size as real ones."""
    table = bytearray(TABLE_BYTES)

    def put(at: int, form: str, *values: float | bytes) -> None:
        struct.pack_into("<" + form, table, at, *values)

    put(0x002, "H", round((freq - 400e6) / 10e3 * 64))
    put(0x00D, "8s", serial.encode())
    put(0x03D, "4f", 750.0, 1100.0, 0.0, 47.0)
    # Close to a platinum sensor with 1000 ohm at 0 °C.
    for at in (0x04D, 0x125):
        put(at, "10f", -243.9, 0.187, 8.2e-6, 1.279, *[0.0] * 6)
    put(0x075, "2f", 45.0, 5.0)
    put(0x07D + 24, "f", 100.0)  # humidity in % is 100 times the scaled capacitance
    put(0x218, "10s", kind.encode())
    put(0x25E, "7f", 0.0, _PRESSURE_SCALE, 0.0, 0.0, 0.0, 0.0, 1.0)
    put(0x316, "h", kill_after_s)
    put(0x320, "h", kill_countdown_s)
    return bytes(table)


def _search(reading: Callable[[int], float | None], wanted: float) -> int:
    """The count between the references, or a little beyond, that gives a reading."""
    low, high = 1, 400_000
    while high - low > 1:
        middle = (low + high) // 2
        value = reading(middle)
        if value is None:  # beyond what is accepted, on the side of the middle
            value = -math.inf if middle < 150_000 else math.inf
        low, high = (middle, high) if value < wanted else (low, middle)
    return low


@cache
def _simple() -> Calibration:
    calibration, table = Calibration(), calibration_table("X0000000")
    for i in range(PIECES):
        calibration.add(i, table[i * PIECE_BYTES : (i + 1) * PIECE_BYTES])
    return calibration


def counts_for(temperature_c: float, humidity: float, pressure_hpa: float | None = None) -> Counts:
    """What the sensors measure, for a sonde with a :func:`calibration_table`.

    Without ``pressure_hpa`` it has no pressure sensor.
    """
    calibration, references = _simple(), (130_000, 190_000)

    def warmth(value: int) -> Counts:
        return Counts((value, *references), (0, 0, 0), (value, *references))

    t = _search(lambda n: calibration.temperature(warmth(n)), temperature_c)

    def moisture(value: int) -> Counts:
        return Counts((t, *references), (value, 92_000, 152_000), (t, *references))

    counts = moisture(_search(lambda n: calibration.humidity(moisture(n), 1000), humidity))
    if pressure_hpa is None:
        return counts
    return with_pressure(counts, pressure_hpa)


def with_pressure(counts: Counts, pressure_hpa: float) -> Counts:
    """The same with what a pressure sensor measures."""
    low, high = 290_000, 415_000
    value = low + round(_PRESSURE_SCALE / max(pressure_hpa, 2.0) * (high - low))
    return replace(counts, pressure=(value, low, high), pressure_temperature=20.0)


def status_block(
    serial: str,
    frame: int,
    table: bytes,
    *,
    battery_v: float = 2.9,
    descending: bool = False,
    encrypted: bool = False,
) -> Block:
    """The block that every frame has, with one piece of the calibration."""
    # The military version sends only the last piece.
    number = PIECES - 1 if encrypted else frame % PIECES
    data = struct.pack(
        "<H8sBHHBbHHBBB",
        frame & 0xFFFF, serial.encode(), round(battery_v * 10), 0, 1 | descending << 1,
        3 if encrypted else 0, 21, 0, 0, 7, PIECES - 1, number,
    )  # fmt: skip
    return Block(msg.STATUS, data + table[number * PIECE_BYTES : (number + 1) * PIECE_BYTES])


def measurements_block(counts: Counts) -> Block:
    groups = (
        counts.temperature,
        counts.humidity,
        counts.humidity_temperature,
        counts.pressure or (0, 0, 0),
    )
    data = b"".join(n.to_bytes(3, "little") for group in groups for n in group)
    warmth = struct.pack("<h", round(counts.pressure_temperature * 100))
    return Block(msg.MEASUREMENTS, data + bytes(2) + warmth + bytes(2))


def gps_time_block(time: dt.datetime) -> Block:
    """``time`` is GPS time, without a time zone."""
    since = time - dt.datetime(1980, 1, 6)
    ms = since // dt.timedelta(milliseconds=1)
    week = 7 * 86_400_000
    return Block(msg.GPS_TIME, struct.pack("<HI", ms // week, ms % week) + bytes(24))


def _movement(
    latitude: float,
    longitude: float,
    altitude_m: float,
    speed_ms: float,
    track: float,
    climb_ms: float,
) -> bytes:
    place = [round(100 * v) for v in to_ecef(latitude, longitude, altitude_m)]
    angle = math.radians(track)
    wanted = (speed_ms * math.sin(angle), speed_ms * math.cos(angle), climb_ms)
    # The rows of a rotation are the columns of the one back.
    axes = [
        local_velocity(latitude, longitude, axis)
        for axis in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    ]
    velocity = [round(100 * sum(a * w for a, w in zip(axis, wanted, strict=True))) for axis in axes]
    return struct.pack("<iiihhh", *place, *velocity)


def position_block(
    latitude: float,
    longitude: float,
    altitude_m: float,
    speed_ms: float = 0.0,
    track: float = 0.0,
    climb_ms: float = 0.0,
    satellites: int = 10,
) -> Block:
    movement = _movement(latitude, longitude, altitude_m, speed_ms, track, climb_ms)
    return Block(msg.POSITION, movement + bytes((satellites, 3, 15)))


def position_and_time_block(
    time: dt.datetime,
    latitude: float,
    longitude: float,
    altitude_m: float,
    speed_ms: float = 0.0,
    track: float = 0.0,
    climb_ms: float = 0.0,
) -> Block:
    """The newer format. ``time`` is UTC, without a time zone."""
    movement = _movement(latitude, longitude, altitude_m, speed_ms, track, climb_ms)
    clock = struct.pack(
        "<HBBBBB", time.year, time.month, time.day, time.hour, time.minute, time.second
    )
    return Block(msg.POSITION_AND_TIME, movement + clock + bytes(13))


def satellites_block(count: int) -> Block:
    seen = ((1 << count) - 1).to_bytes(21, "little")
    return Block(msg.SATELLITES, bytes(4) + seen + bytes(16))


def xdata_block(text: str) -> Block:
    return Block(msg.XDATA, b"\0" + text.encode("ascii"))


def encrypted_block(seed: int) -> Block:
    """Random bytes. A real one can't be read either."""
    return Block(0x80, np.random.default_rng(seed).bytes(167))


def transmitted_bits(frame: bytes) -> np.ndarray:
    """What is sent for a frame, as 0 and 1, with the preamble."""
    sent = b"\xaa" * PREAMBLE_BYTES + scramble(frame)
    return np.unpackbits(np.frombuffer(sent, np.uint8), bitorder="little")


def gfsk_frequency(bits: np.ndarray, per_bit: float) -> Float64Array:
    """Frequency over time in units of the deviation, with ``per_bit`` samples for each bit."""
    fine = 20  # steps per bit
    t = np.arange(-2 * fine, 2 * fine + 1) / fine
    width = math.sqrt(math.log(2)) / (2 * math.pi * _BT)
    h = np.exp(-(t**2) / (2 * width**2))
    steps = np.repeat(2.0 * bits - 1, fine)
    smooth = np.convolve(np.pad(steps, 2 * fine), h / h.sum(), mode="valid")
    at = (np.arange(math.ceil(bits.size * per_bit)) + 0.5) / per_bit * fine - 0.5
    out: Float64Array = np.interp(at, np.arange(smooth.size), smooth)
    return out


def modulate(frame: bytes, sample_rate: float) -> ComplexArray:
    """The transmission of a frame, around 0 Hz and with amplitude 1. ``frame`` has no mask."""
    frequency = gfsk_frequency(transmitted_bits(frame), sample_rate / BIT_RATE)
    phase = 2 * np.pi * DEVIATION_HZ * np.cumsum(frequency) / sample_rate
    out: ComplexArray = np.exp(1j * phase).astype(np.complex64)
    return out
